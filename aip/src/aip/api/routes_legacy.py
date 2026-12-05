"""旧协议兼容接口的管理面：映射维护、状态、最近请求、试解析。

兼容接口本身不是 HTTP（旧客户端走裸 TCP/WebSocket），这里的 HTTP 路由只负责**配置与观察**，
不改判定链路。
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import whitelist
from ..legacy import mapping, protocol
from ..legacy import server as legacy_server
from ..legacy.server import LegacyServer
from .deps import get_conn
from .errors import ApiError

router = APIRouter(prefix="/api/legacy", tags=["legacy"])


class MapIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "model_path": r"D:\models\vptxdf-cp-v4.onnx",
                    "code": "VPTXDF-18B955-CP",
                    "station": "S1",
                    "active": True,
                }
            ]
        }
    )

    model_path: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=1, max_length=128)
    station: str = Field(default="", max_length=64)
    zone_key: str | None = Field(default=None, max_length=32)
    active: bool = True
    note: str | None = Field(default=None, max_length=500)


class ProbeIn(BaseModel):
    request: str = Field(min_length=1, max_length=4000, description="整行旧协议请求")


def _server(request: Request) -> LegacyServer | None:
    return getattr(request.app.state, "legacy", None)


@router.get("/mappings")
def list_mappings(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return mapping.list_maps(conn)


@router.put("/mappings")
def upsert_mapping(body: MapIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return mapping.upsert(
            conn,
            model_path=body.model_path,
            code=body.code,
            station=body.station,
            zone_key=body.zone_key,
            active=body.active,
            note=body.note,
        )
    except ValueError as exc:
        raise ApiError(
            "invalid_mapping", str(exc), "检查编码是否存在、模型路径是否为空", 422
        ) from exc


@router.delete("/mappings/{map_id}")
def delete_mapping(map_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not mapping.delete(conn, map_id):
        raise ApiError("mapping_not_found", f"映射 {map_id} 不存在", "刷新列表后重试", 404)
    return {"deleted": map_id}


@router.get("/status")
def status(request: Request) -> dict:
    server = _server(request)
    if server is None:
        return {
            "enabled": False,
            "listening": {"tcp": False, "websocket": False, "errors": ["兼容服务未启动"]},
        }
    return server.status()


@router.get("/recent")
def recent(limit: int = 20) -> list[dict]:
    return legacy_server.recent.items(max(1, min(int(limit), legacy_server.RECENT_LIMIT)))


@router.post("/probe")
def probe(body: ProbeIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """只解析 + 查映射，不推理、不读图。现场接线时先确认这一步。"""
    try:
        parsed = protocol.parse_request(body.request)
    except protocol.ProtocolError as exc:
        raise ApiError(
            exc.code, exc.detail, "按 net:<模型路径>#images:<裁剪图路径>#start 发送", 422
        ) from exc
    found = mapping.lookup(conn, parsed.model_path)
    return {
        "model_path": parsed.model_path,
        "image_path": parsed.image_path,
        "mapped": found is not None,
        "code": found["code"] if found else None,
        "station": found["station"] if found else None,
        "zone_key": found["zone_key"] if found else None,
        "active": bool(found["active"]) if found else None,
        "in_shift": whitelist.is_allowed(found["code"]) if found else None,
    }
