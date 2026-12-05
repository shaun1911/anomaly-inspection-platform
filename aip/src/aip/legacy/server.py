"""旧协议监听：裸 TCP（多种分帧）与 WebSocket。

两种入口共用 :func:`aip.legacy.service.handle`。推理是同步的（ONNX + sqlite），所以每个
请求丢进线程池，线程内自建 sqlite 连接（sqlite 连接不能跨线程共享）。

只用标准库 + ``websockets``（已经随 ``uvicorn[standard]`` 装在环境里）。监听地址与端口
来自设置，属于启动级：改了要重启服务才重新绑定。
"""

from __future__ import annotations

import asyncio
import logging
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import store
from ..settings import get_value
from . import protocol, service

log = logging.getLogger("aip.legacy")

MAX_MESSAGE = 8 * 1024 * 1024
RECENT_LIMIT = 50


def _unescape(text: str) -> str:
    """把设置里写的 ``\\r \\n \\0 \\xNN`` 变成真实字符。"""
    out: list[str] = []
    index = 0
    mapping = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "\\": "\\"}
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            nxt = text[index + 1]
            if nxt in mapping:
                out.append(mapping[nxt])
                index += 2
                continue
            if nxt in "xX" and index + 3 < len(text):
                try:
                    out.append(chr(int(text[index + 2 : index + 4], 16)))
                    index += 4
                    continue
                except ValueError:
                    pass
        out.append(char)
        index += 1
    return "".join(out)


def _delimiter(framing: str, custom: str) -> bytes:
    name = (framing or "Newline").strip().lower()
    if name == "newline":
        return b"\n"
    if name == "crlf":
        return b"\r\n"
    if name == "nul":
        return b"\0"
    if name == "custom":
        raw = _unescape(custom or "")
        if not raw:
            raise ValueError("legacy.tcp_delimiter 为空，无法按 Custom 分帧")
        return raw.encode("utf-8")
    return b"\n"


@dataclass
class LegacySettings:
    enabled: bool = False
    bind: str = "0.0.0.0"
    tcp_port: int = 9000
    ws_port: int = 9001
    framing: str = "Newline"
    delimiter: str = "\\n"
    allowed_roots: list[str] = field(default_factory=list)
    max_image_mb: int = 32


def read_settings(db_path: str | Path) -> LegacySettings:
    conn = store.connect(db_path)
    try:
        return LegacySettings(
            enabled=bool(get_value(conn, "legacy.enabled")),
            bind=str(get_value(conn, "legacy.bind") or "0.0.0.0"),
            tcp_port=int(get_value(conn, "legacy.tcp_port") or 0),
            ws_port=int(get_value(conn, "legacy.ws_port") or 0),
            framing=str(get_value(conn, "legacy.tcp_framing") or "Newline"),
            delimiter=str(get_value(conn, "legacy.tcp_delimiter") or "\\n"),
            allowed_roots=[str(x) for x in (get_value(conn, "legacy.allowed_roots") or [])],
            max_image_mb=int(get_value(conn, "legacy.max_image_mb") or 32),
        )
    finally:
        conn.close()


class _Recent:
    """最近请求环形缓冲（给管理页看「谁在连、发的是什么、映射到哪」）。"""

    def __init__(self, limit: int = RECENT_LIMIT) -> None:
        self._items: deque[dict] = deque(maxlen=limit)
        self._lock = threading.Lock()

    def add(self, item: dict) -> None:
        with self._lock:
            self._items.appendleft(item)

    def items(self, limit: int = RECENT_LIMIT) -> list[dict]:
        with self._lock:
            return list(self._items)[:limit]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


recent = _Recent()


async def _read_frame(
    reader: asyncio.StreamReader, framing: str, delimiter: bytes
) -> bytes | None:
    """读一条请求。``None`` 表示对端已关闭。"""
    name = (framing or "newline").strip().lower()
    if name == "length32":
        try:
            header = await reader.readexactly(4)
        except asyncio.IncompleteReadError:
            return None
        (length,) = struct.unpack(">I", header)
        if length > MAX_MESSAGE:
            raise ValueError(f"报文过大：{length}")
        try:
            return await reader.readexactly(length)
        except asyncio.IncompleteReadError:
            return None
    try:
        return await reader.readuntil(delimiter)
    except asyncio.IncompleteReadError as exc:
        return bytes(exc.partial) or None
    except asyncio.LimitOverrunError as exc:
        raise ValueError(f"报文超过 {MAX_MESSAGE} 字节") from exc


def _encode(text: str, framing: str, delimiter: bytes) -> bytes:
    payload = text.encode("utf-8")
    name = (framing or "newline").strip().lower()
    if name == "length32":
        return struct.pack(">I", len(payload)) + payload
    return payload + delimiter


class LegacyServer:
    """一个进程内一套监听。``start()`` 幂等：已启动再调用直接返回。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.settings = LegacySettings()
        self._tcp: asyncio.AbstractServer | None = None
        self._ws: Any = None
        self._delimiter = b"\n"
        self._errors: list[str] = []

    # ------------------------------------------------------------------ 状态
    @property
    def listening(self) -> dict:
        return {
            "tcp": self._tcp is not None,
            "websocket": self._ws is not None,
            "errors": list(self._errors),
        }

    def status(self) -> dict:
        s = self.settings
        return {
            "enabled": s.enabled,
            "bind": s.bind,
            "tcp_port": s.tcp_port,
            "ws_port": s.ws_port,
            "framing": s.framing,
            "allowed_roots": s.allowed_roots,
            "max_image_mb": s.max_image_mb,
            "listening": self.listening,
        }

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        self.settings = read_settings(self.db_path)
        self._errors.clear()
        if not self.settings.enabled:
            log.info("legacy adaptor disabled by settings")
            return
        try:
            self._delimiter = _delimiter(self.settings.framing, self.settings.delimiter)
        except ValueError as exc:
            self._errors.append(str(exc))
            log.error("legacy adaptor framing invalid: %s", exc)
            return

        if self.settings.tcp_port > 0:
            try:
                self._tcp = await asyncio.start_server(
                    self._handle_tcp, self.settings.bind, self.settings.tcp_port
                )
                log.info(
                    "legacy TCP listening on %s:%s framing=%s",
                    self.settings.bind,
                    self.settings.tcp_port,
                    self.settings.framing,
                )
            except OSError as exc:
                self._errors.append(f"TCP {self.settings.tcp_port} 监听失败：{exc}")
                log.error("legacy TCP bind failed: %s", exc)

        if self.settings.ws_port > 0:
            try:
                import websockets

                self._ws = await websockets.serve(
                    self._handle_ws, self.settings.bind, self.settings.ws_port
                )
                log.info(
                    "legacy WebSocket listening on %s:%s",
                    self.settings.bind,
                    self.settings.ws_port,
                )
            except ImportError:
                self._errors.append("未安装 websockets，WebSocket 监听未启动")
            except OSError as exc:
                self._errors.append(f"WebSocket {self.settings.ws_port} 监听失败：{exc}")
                log.error("legacy WS bind failed: %s", exc)

    async def stop(self) -> None:
        if self._tcp is not None:
            self._tcp.close()
            try:
                await self._tcp.wait_closed()
            except Exception:  # noqa: BLE001 - 关闭失败不影响退出
                log.debug("legacy TCP close failed", exc_info=True)
            self._tcp = None
        if self._ws is not None:
            try:
                self._ws.close()
                await self._ws.wait_closed()
            except Exception:  # noqa: BLE001
                log.debug("legacy WS close failed", exc_info=True)
            self._ws = None

    # ------------------------------------------------------------------ 处理
    def _process(self, text: str, remote: str) -> str:
        """同步处理一条报文：解析 → 推理 → 应答文本。异常一律转成 ERROR 文本。"""
        started = time.perf_counter()
        entry: dict = {
            "at": datetime.now().strftime("%H:%M:%S"),
            "remote": remote,
            "request": text[:400],
        }
        reply = ""
        try:
            request = protocol.parse_request(text)
            entry["model_path"] = request.model_path
            entry["image"] = request.image_path
            conn = store.connect(self.db_path)
            try:
                outcome = service.handle(
                    conn,
                    request,
                    service.Config(
                        allowed_roots=tuple(self.settings.allowed_roots),
                        max_image_mb=self.settings.max_image_mb,
                    ),
                )
            finally:
                conn.close()
            entry.update(
                {
                    "code": outcome.code,
                    "zone": outcome.zone_key,
                    "label": outcome.label,
                    "score": outcome.score,
                    "job_id": outcome.job_id,
                    "error": outcome.error,
                    "duplicate": outcome.duplicate,
                }
            )
            reply = outcome.text
        except protocol.ProtocolError as exc:
            entry["error"] = exc.code
            reply = protocol.render_error(exc.code, exc.detail)
        except Exception as exc:  # noqa: BLE001 - 连接不能因为单条报文崩掉
            log.exception("legacy request failed: %s", text[:200])
            entry["error"] = "internal_error"
            reply = protocol.render_error("internal_error", str(exc) or "处理失败")
        finally:
            entry["ms"] = int((time.perf_counter() - started) * 1000)
            recent.add(entry)
            log.info(
                "legacy request remote=%s model=%s image=%s code=%s label=%s error=%s ms=%s",
                remote,
                entry.get("model_path", "-"),
                entry.get("image", "-"),
                entry.get("code", "-"),
                entry.get("label", "-"),
                entry.get("error", "-"),
                entry["ms"],
            )
        return reply

    async def _handle_tcp(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        remote = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) and len(peer) >= 2 else str(peer)
        try:
            while True:
                try:
                    payload = await _read_frame(reader, self.settings.framing, self._delimiter)
                except (ConnectionResetError, asyncio.IncompleteReadError):
                    break
                except ValueError as exc:
                    writer.write(
                        _encode(
                            protocol.render_error("frame_invalid", str(exc)),
                            self.settings.framing,
                            self._delimiter,
                        )
                    )
                    await writer.drain()
                    break
                if payload is None:
                    break
                if self.settings.framing.strip().lower() in ("newline", "crlf"):
                    payload = payload.rstrip(b"\r\n")
                text = payload.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                reply = await asyncio.to_thread(self._process, text, remote)
                writer.write(_encode(reply, self.settings.framing, self._delimiter))
                await writer.drain()
        except Exception:  # noqa: BLE001 - 单连接异常不拖垮服务
            log.debug("legacy TCP connection failed", exc_info=True)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _handle_ws(self, websocket: Any) -> None:
        peer = getattr(websocket, "remote_address", None)
        remote = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) and len(peer) >= 2 else str(peer)
        try:
            async for message in websocket:
                if isinstance(message, bytes):
                    text = message.decode("utf-8", errors="replace").strip()
                else:
                    text = str(message).strip()
                if not text:
                    continue
                reply = await asyncio.to_thread(self._process, text, remote)
                await websocket.send(reply)
        except Exception:  # noqa: BLE001 - 客户端断开是常态
            log.debug("legacy WS connection ended", exc_info=True)


def clear_recent() -> None:
    recent.clear()
