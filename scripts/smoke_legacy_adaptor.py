"""端到端自检：真起服务，用旧协议（TCP/WS）打一次，再验管理面。

    python scripts/_smoke_legacy.py

不写固定路径的持久数据：全部在临时目录里，跑完即删（日志打到 stdout）。
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "aip" / "src"))

from PIL import Image  # noqa: E402

from aip import store  # noqa: E402
from aip.settings import set_value  # noqa: E402


def free_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def http(url: str, payload: dict | None = None, method: str | None = None) -> tuple[int, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        return exc.code, exc.read().decode("utf-8", "replace")


def seed(db: Path, crop_dir: Path) -> None:
    conn = store.connect(db)
    store.migrate(conn)
    with store.tx(conn):
        code_id = int(
            conn.execute("INSERT INTO product_code (code) VALUES ('AB-1')").lastrowid
        )
        model_id = int(conn.execute("INSERT INTO model (code) VALUES ('M1')").lastrowid)
        version_id = int(
            conn.execute(
                "INSERT INTO model_version (model_id, version_no, status)"
                " VALUES (?, 1, 'assist')",
                (model_id,),
            ).lastrowid
        )
        conn.execute(
            "INSERT INTO binding (product_code_id, model_id) VALUES (?, ?)",
            (code_id, model_id),
        )
        conn.execute(
            "INSERT INTO config_rev (model_version_id, rev, roi_rect) VALUES (?, 1, ?)",
            (version_id, "[0, 0, 80, 60]"),
        )
        # 阈值抬到 1.0，让确定性假预测器必然判 ok
        conn.execute(
            "INSERT INTO threshold_rev (model_version_id, roi_rev, rev, th_lo, th_hi)"
            " VALUES (?, 1, 1, 1.0, 1.0)",
            (version_id,),
        )
    set_value(conn, "legacy.enabled", True, actor="smoke")
    set_value(conn, "legacy.bind", "127.0.0.1", actor="smoke")
    set_value(conn, "legacy.tcp_port", SMOKE["tcp"], actor="smoke")
    set_value(conn, "legacy.ws_port", SMOKE["ws"], actor="smoke")
    set_value(conn, "legacy.allowed_roots", [str(crop_dir)], actor="smoke")
    conn.close()


SMOKE: dict[str, int] = {}


def make_crop(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("L", (80, 60))
    pixels = image.load()
    for x in range(80):
        for y in range(60):
            pixels[x, y] = 210 if (x // 10 + y // 10) % 2 else 90
    image.save(path)


async def tcp_roundtrip(port: int, line: str) -> str:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(line.encode() + b"\n")
        await writer.drain()
        reply = await reader.readline()
        return reply.decode("utf-8", "replace").strip()
    finally:
        writer.close()
        await writer.wait_closed()


async def ws_roundtrip(port: int, line: str) -> str:
    import websockets

    async with websockets.connect(f"ws://127.0.0.1:{port}") as socket:
        await socket.send(line)
        return str(await socket.recv())


def wait_health(base: str, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = http(base + "/health")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.3)
    raise SystemExit("服务没起来")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aip-smoke-"))
    db = tmp / "aip.db"
    crop_dir = tmp / "crop"
    SMOKE["tcp"] = free_port()
    SMOKE["ws"] = free_port()
    http_port = free_port()
    base = f"http://127.0.0.1:{http_port}"

    seed(db, crop_dir)
    crop = crop_dir / "part-9001-1.png"
    make_crop(crop)

    env = dict(os.environ)
    env["AIP_WHITELIST"] = str(tmp / "no-whitelist.yaml")
    proc = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "scripts" / "dev_server.py"),
            "--port",
            str(http_port),
            "--db",
            str(db),
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    ok = True
    try:
        wait_health(base)

        status, body = http(base + "/api/legacy/status")
        print("status:", status, body)
        ok &= status == 200 and json.loads(body)["listening"]["tcp"] is True

        # 先建映射（HTTP 管理面），再发旧协议请求
        status, body = http(
            base + "/api/legacy/mappings",
            {"model_path": r"D:\models\ab-1-v1.onnx", "code": "AB-1", "station": "S1"},
            "PUT",
        )
        print("mapping:", status, body)
        ok &= status == 200

        line = f"net:{r'D:\models\ab-1-v1.onnx'}#images:{crop}#start"
        reply = asyncio.run(tcp_roundtrip(SMOKE["tcp"], line))
        print("tcp reply:", reply)
        ok &= reply.startswith("Classification: OK;") and reply.endswith(";1.0")

        reply = asyncio.run(ws_roundtrip(SMOKE["ws"], line))
        print("ws reply:", reply)
        ok &= reply.startswith("Classification:")

        # 多区域：换型接口要能给出 rois（单区域产品是 key=default）
        status, body = http(base + "/station/config?code=AB-1&station=S1")
        cfg = json.loads(body)
        print("station config:", status, json.dumps(cfg, ensure_ascii=False)[:300])
        ok &= status == 200 and isinstance(cfg.get("rois"), list) and bool(cfg["rois"])

        # 存一代区域后，换型接口应返回它，roi_rect 仍等于第一个
        status, body = http(
            base + "/api/codes/AB-1/roi-zones",
            {
                "station": "S1",
                "zones": [
                    {"key": "z1", "name": "端面", "rect": [0, 0, 40, 30]},
                    {"key": "z2", "name": "内孔", "rect": [40, 0, 80, 30]},
                ],
            },
            "PUT",
        )
        print("save zones:", status, body[:200])
        ok &= status == 200
        status, body = http(base + "/station/config?code=AB-1&station=S1")
        cfg = json.loads(body)
        print("station config (zones):", [z["key"] for z in cfg.get("rois", [])], cfg.get("roi_source"))
        ok &= [z["key"] for z in cfg.get("rois", [])] == ["z1", "z2"]
        ok &= cfg.get("roi_rect") == [0, 0, 40, 30]

        status, body = http(base + "/api/legacy/recent?limit=5")
        print("recent:", status, body[:600])
        recent = json.loads(body)
        ok &= len(recent) >= 2 and recent[0]["label"] in ("ok", "ng", "gray")

        status, body = http(base + "/api/legacy/probe", {"request": line}, "POST")
        print("probe:", status, body)
        ok &= status == 200 and json.loads(body)["mapped"] is True

        status, page = http(base + "/admin")
        ok &= status == 200 and "旧协议兼容" in page
        print("admin page bytes:", len(page))

        status, body = http(base + "/api/legacy/mappings/DELETE-INVALID", None, "DELETE")
        print("delete missing:", status, body)
        ok &= status in (404, 422)

        status, body = http(base + "/health")
        print("health:", status, body)
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        tail = "\n".join((out or "").splitlines()[-40:])
        print("---- server tail ----")
        print(tail)
        print("---- tmp:", tmp)

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
