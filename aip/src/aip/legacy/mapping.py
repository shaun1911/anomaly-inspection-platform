"""模型路径 → 编码 的映射：增删查、归一化匹配。

旧客户端只认「模型文件路径」，平台只认「编码」。两边对不上就没法推理，所以这张表是
兼容接口唯一的配置项。

匹配规则：**大小写与斜杠方向不敏感**（Windows 现场两种写法都会出现），其余原样比较；
``model_path`` 保留现场填写的原样用于回显与排错，``model_path_key`` 存归一化键用于唯一约束。
"""

from __future__ import annotations

import os
import sqlite3

from ..audit import record
from ..store import tx

_COLUMNS = (
    "id, model_path, code, station, zone_key, active, note, updated_by, updated_at"
)


def path_key(path: str) -> str:
    """归一化比较键：统一分隔符、去掉多余分隔符、转小写。

    Windows 下用 ``os.path.normpath`` 顺带处理 UNC 前缀与 ``..``；非 Windows（仅测试
    环境）退化为只统一分隔符，不影响本产品在产线的行为。
    """
    text = (path or "").strip()
    if not text:
        return ""
    if os.name == "nt":
        return os.path.normpath(text.replace("/", "\\")).lower()
    return text.replace("\\", "/").lower()


def _row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": int(row["id"]),
        "model_path": row["model_path"],
        "code": row["code"],
        "station": row["station"],
        "zone_key": row["zone_key"],
        "active": bool(row["active"]),
        "note": row["note"],
        "updated_by": row["updated_by"],
        "updated_at": row["updated_at"],
    }


def list_maps(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM legacy_model_map ORDER BY code, model_path"
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def lookup(conn: sqlite3.Connection, model_path: str) -> dict | None:
    """按模型路径找映射（含停用行，由调用方判断 ``active``）。"""
    key = path_key(model_path)
    if not key:
        return None
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM legacy_model_map WHERE model_path_key = ?",
        (key,),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def upsert(
    conn: sqlite3.Connection,
    *,
    model_path: str,
    code: str,
    station: str = "",
    zone_key: str | None = None,
    active: bool = True,
    note: str | None = None,
    actor: str = "web",
) -> dict:
    """新增或更新一条映射（按归一化模型路径）。

    ``zone_key`` 可选：给多 ROI 产品用——旧客户端每个 ROI 一个模型路径，可以映射到
    「同一编码的不同区域」，这样工位只需要一个编码，结果也能按区域分开看。
    """
    model_path = (model_path or "").strip()
    code = (code or "").strip()
    station = (station or "").strip()
    zone_key = (zone_key or "").strip() or None
    key = path_key(model_path)
    if not key:
        raise ValueError("模型路径不能为空")
    if not code:
        raise ValueError("编码不能为空")
    if not conn.execute("SELECT 1 FROM product_code WHERE code = ?", (code,)).fetchone():
        raise ValueError(f"编码不存在：{code}（先在「编码与模型」里建好）")

    with tx(conn):
        conn.execute(
            "INSERT INTO legacy_model_map"
            " (model_path, model_path_key, code, station, zone_key, active, note, updated_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(model_path_key) DO UPDATE SET"
            "  model_path = excluded.model_path,"
            "  code = excluded.code,"
            "  station = excluded.station,"
            "  zone_key = excluded.zone_key,"
            "  active = excluded.active,"
            "  note = excluded.note,"
            "  updated_by = excluded.updated_by,"
            "  updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')",
            (model_path, key, code, station, zone_key, 1 if active else 0, note, actor),
        )
        record(
            conn,
            actor=actor,
            action="legacy_map.upsert",
            entity="legacy_model_map",
            entity_id=key,
            payload={
                "code": code,
                "station": station,
                "zone": zone_key,
                "active": bool(active),
            },
        )
    found = lookup(conn, model_path)
    assert found is not None
    return found


def delete(conn: sqlite3.Connection, map_id: int, *, actor: str = "web") -> bool:
    with tx(conn):
        row = conn.execute(
            "SELECT model_path FROM legacy_model_map WHERE id = ?", (map_id,)
        ).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM legacy_model_map WHERE id = ?", (map_id,))
        record(
            conn,
            actor=actor,
            action="legacy_map.delete",
            entity="legacy_model_map",
            entity_id=map_id,
            payload={"model_path": row["model_path"]},
        )
    return True
