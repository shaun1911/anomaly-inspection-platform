"""ROI 配置管理 API。

两套并存，读的时候区域优先：

- ``/roi-zones``    —— 推荐：一个站位多个区域（v17）
- ``/roi-profiles`` —— 旧单框接口，保留给老客户端与脚本；保存区域时会同步写一份
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import roi_profiles
from .deps import get_conn
from .errors import ApiError

router = APIRouter(prefix="/api", tags=["roi"])


class RoiProfileIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "station": "S1", "roi_rect": [0, 0, 280, 400], "note": "S1 相机重装后",
    }]})

    station: str | None = None
    roi_rect: list[int]
    note: str | None = None
    actor: str = "web"


class ZoneIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "key": "z1", "name": "端面", "rect": [10, 20, 210, 140],
    }]})

    key: str = Field(min_length=1, max_length=32)
    name: str | None = Field(default=None, max_length=40)
    rect: list[int]


class RoiZonesIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "station": "S1",
        "zones": [
            {"key": "z1", "name": "端面", "rect": [10, 20, 210, 140]},
            {"key": "z2", "name": "内孔", "rect": [240, 20, 420, 140]},
        ],
        "note": "工装改版后重新标定",
    }]})

    station: str | None = None
    zones: list[ZoneIn]
    note: str | None = None
    actor: str = "web"


@router.get("/codes/{code}/roi-profiles")
def list_roi_profiles(code: str, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    try:
        return roi_profiles.list_profiles(conn, code)
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "核对编码", exc.status) from exc


@router.put("/codes/{code}/roi-profiles")
def save_roi_profile(
    code: str, body: RoiProfileIn, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    try:
        return roi_profiles.save_profile(
            conn, code, body.roi_rect, station=body.station, note=body.note, actor=body.actor
        )
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "检查 ROI 与站位", exc.status) from exc


@router.get("/codes/{code}/roi-zones")
def list_roi_zones(
    code: str,
    station: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    try:
        return roi_profiles.list_zones(conn, code, station)
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "核对编码", exc.status) from exc


@router.get("/codes/{code}/roi-zone-sets")
def list_roi_zone_sets(code: str, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    """所有站位的当前区域代（管理页一次拿全）。"""
    try:
        return roi_profiles.list_zone_sets(conn, code)
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "核对编码", exc.status) from exc


@router.put("/codes/{code}/roi-zones")
def save_roi_zones(
    code: str, body: RoiZonesIn, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    try:
        return roi_profiles.save_zones(
            conn,
            code,
            [zone.model_dump() for zone in body.zones],
            station=body.station,
            note=body.note,
            actor=body.actor,
        )
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "检查区域键与坐标", exc.status) from exc


@router.delete("/codes/{code}/roi-zones")
def clear_roi_zones(
    code: str,
    station: str | None = Query(default=None),
    actor: str = "web",
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    try:
        return roi_profiles.clear_zones(conn, code, station=station, actor=actor)
    except roi_profiles.RoiError as exc:
        raise ApiError(exc.code, str(exc), "核对编码", exc.status) from exc
