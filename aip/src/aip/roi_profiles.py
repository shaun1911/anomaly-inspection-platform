"""ROI 配置：按「编码 + 站位」管理，一个站位可以有多块区域（zone）。

优先级（区域整代替换，当前代 = rev 最大的一代）：

    编码+具体站位 的区域集合
      → 编码默认（station_id=0）的区域集合
      → 旧 roi_profile（v15 单框，未迁移/回滚时才会走到）
      → 模型版本 config_rev

区域概念只决定「裁哪块」。模型与阈值仍按编码/版本走，不按区域 —— 一个产品一个模型，
区域多寡不改变训练与发布流程。这样现场「同产品多区域」不用拆成多个编码。
"""

from __future__ import annotations

import json
import re
import sqlite3

from .audit import record
from .store import tx

#: 区域数量上限（超过基本说明配置搞错了）
MAX_ZONES = 20
#: 区域键：进客户端、进结果表、进 URL，限制得紧一点
ZONE_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,32}$")
ZONE_NAME_MAX = 40


class RoiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _code_id(conn: sqlite3.Connection, code: str) -> int:
    row = conn.execute("SELECT id FROM product_code WHERE code = ?", (code,)).fetchone()
    if row is None:
        raise RoiError("unknown_code", f"未知编码 {code}", 404)
    return int(row["id"])


def _station_id(conn: sqlite3.Connection, name: str | None, create: bool = False) -> int:
    name = (name or "").strip()
    if not name:
        return 0
    row = conn.execute("SELECT id FROM station WHERE name = ?", (name,)).fetchone()
    if row is not None:
        return int(row["id"])
    if not create:
        return 0
    cur = conn.execute(
        "INSERT INTO station (name, health, last_seen_at) VALUES (?, 'ok',"
        " strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
        (name,),
    )
    return int(cur.lastrowid)


def validate_roi(roi: list[int]) -> list[int]:
    if not isinstance(roi, (list, tuple)) or len(roi) != 4:
        raise RoiError("bad_roi", "ROI 必须是 4 个整数：x1,y1,x2,y2", 400)
    try:
        x1, y1, x2, y2 = [int(v) for v in roi]
    except (TypeError, ValueError):
        raise RoiError("bad_roi", "ROI 必须是整数", 400) from None
    if x1 < 0 or y1 < 0 or x2 <= x1 or y2 <= y1:
        raise RoiError("bad_roi", "ROI 需满足 0<=x1<x2、0<=y1<y2", 400)
    return [x1, y1, x2, y2]


def validate_zones(zones: list[dict]) -> list[dict]:
    """校验一代区域集合，返回规整后的列表。"""
    if not isinstance(zones, list) or not zones:
        raise RoiError("no_zone", "至少需要一个区域", 400)
    if len(zones) > MAX_ZONES:
        raise RoiError("too_many_zones", f"区域最多 {MAX_ZONES} 个", 400)
    out: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(zones):
        if not isinstance(item, dict):
            raise RoiError("bad_zone", f"第 {index + 1} 个区域格式不对", 400)
        key = str(item.get("key") or "").strip()
        if not ZONE_KEY_RE.match(key):
            raise RoiError(
                "bad_zone_key",
                f"区域键「{key}」不合法：只能用字母、数字、下划线、点、连字符（1–32 位）",
                400,
            )
        if key.lower() in seen:
            raise RoiError("duplicate_zone_key", f"区域键重复：{key}", 400)
        seen.add(key.lower())
        name = str(item.get("name") or key).strip()[:ZONE_NAME_MAX] or key
        out.append({"key": key, "name": name, "rect": validate_roi(item.get("rect"))})
    return out


# ---------------------------------------------------------------- 旧单框接口（保留）


def list_profiles(conn: sqlite3.Connection, code: str) -> list[dict]:
    cid = _code_id(conn, code)
    rows = conn.execute(
        "SELECT p.id, p.station_id, s.name station, p.roi_rect, p.rev, p.note,"
        " p.updated_by, p.updated_at"
        " FROM roi_profile p LEFT JOIN station s ON s.id = p.station_id"
        " WHERE p.product_code_id = ? AND p.active = 1"
        " ORDER BY p.station_id",
        (cid,),
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["station"] = r["station"] or "(编码默认)"
        item["roi_rect"] = json.loads(r["roi_rect"])
        out.append(item)
    return out


def _write_profile_row(
    conn: sqlite3.Connection,
    cid: int,
    sid: int,
    roi: list[int],
    note: str | None,
    actor: str,
) -> tuple[int, int]:
    """在已开启的事务里写一代单框 ROI（旧接口与区域同步共用）。返回 (id, rev)。"""
    row = conn.execute(
        "SELECT COALESCE(MAX(rev), 0) AS rev FROM roi_profile"
        " WHERE product_code_id = ? AND station_id = ?",
        (cid, sid),
    ).fetchone()
    rev = int(row["rev"]) + 1
    conn.execute(
        "UPDATE roi_profile SET active = 0 WHERE product_code_id = ? AND station_id = ? AND active = 1",
        (cid, sid),
    )
    cur = conn.execute(
        "INSERT INTO roi_profile (product_code_id, station_id, roi_rect, rev, active,"
        " note, updated_by) VALUES (?, ?, ?, ?, 1, ?, ?)",
        (cid, sid, json.dumps(roi), rev, note, actor),
    )
    return int(cur.lastrowid), rev


def save_profile(
    conn: sqlite3.Connection,
    code: str,
    roi: list[int],
    station: str | None = None,
    note: str | None = None,
    actor: str = "web",
) -> dict:
    roi = validate_roi(roi)
    cid = _code_id(conn, code)
    with tx(conn):
        sid = _station_id(conn, station, create=True)
        row_id, rev = _write_profile_row(conn, cid, sid, roi, note, actor)
        record(
            conn,
            actor=actor,
            action="roi_profile.save",
            entity="roi_profile",
            entity_id=row_id,
            payload={"code": code, "station": station or None, "roi": roi, "rev": rev},
        )
    return {
        "id": row_id,
        "code": code,
        "station": station or "(编码默认)",
        "roi_rect": roi,
        "rev": rev,
    }


# ---------------------------------------------------------------- 区域集合


def _current_zone_rev(conn: sqlite3.Connection, cid: int, sid: int) -> int | None:
    row = conn.execute(
        "SELECT MAX(rev) AS rev FROM roi_zone WHERE product_code_id = ? AND station_id = ?",
        (cid, sid),
    ).fetchone()
    return None if row["rev"] is None else int(row["rev"])


def _zones_at(conn: sqlite3.Connection, cid: int, sid: int, rev: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, zone_key, name, rect, sort FROM roi_zone"
        " WHERE product_code_id = ? AND station_id = ? AND rev = ?"
        " ORDER BY sort, id",
        (cid, sid, rev),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "key": r["zone_key"],
            "name": r["name"] or r["zone_key"],
            "rect": json.loads(r["rect"]),
            "sort": int(r["sort"]),
        }
        for r in rows
    ]


def list_zones(
    conn: sqlite3.Connection, code: str, station: str | None = None
) -> dict:
    """返回某站位的当前区域代；没有就返回空集合（调用方决定是否回退）。"""
    cid = _code_id(conn, code)
    sid = _station_id(conn, station, create=False)
    rev = _current_zone_rev(conn, cid, sid)
    if rev is None:
        return {
            "code": code,
            "station": (station or "").strip() or None,
            "rev": None,
            "zones": [],
            "updated_by": None,
            "updated_at": None,
        }
    meta = conn.execute(
        "SELECT updated_by, updated_at FROM roi_zone"
        " WHERE product_code_id = ? AND station_id = ? AND rev = ?"
        " ORDER BY id LIMIT 1",
        (cid, sid, rev),
    ).fetchone()
    return {
        "code": code,
        "station": (station or "").strip() or None,
        "rev": rev,
        "zones": _zones_at(conn, cid, sid, rev),
        "updated_by": meta["updated_by"] if meta else None,
        "updated_at": meta["updated_at"] if meta else None,
    }


def save_zones(
    conn: sqlite3.Connection,
    code: str,
    zones: list[dict],
    station: str | None = None,
    note: str | None = None,
    actor: str = "web",
) -> dict:
    """整代替换一家人：新 rev = 旧 rev + 1，旧代保留可追。"""
    clean = validate_zones(zones)
    cid = _code_id(conn, code)
    with tx(conn):
        sid = _station_id(conn, station, create=True)
        prev = _current_zone_rev(conn, cid, sid)
        rev = (prev or 0) + 1
        for index, zone in enumerate(clean):
            conn.execute(
                "INSERT INTO roi_zone (product_code_id, station_id, rev, zone_key,"
                " name, rect, sort, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cid,
                    sid,
                    rev,
                    zone["key"],
                    zone["name"],
                    json.dumps(zone["rect"]),
                    index,
                    actor,
                ),
            )
        # 同步旧单框表，保证「读旧接口」的客户端与区域列表一致
        _write_profile_row(
            conn,
            cid,
            sid,
            clean[0]["rect"],
            note or f"区域同步（{len(clean)} 个，主区域 {clean[0]['key']}）",
            actor,
        )
        record(
            conn,
            actor=actor,
            action="roi_zone.save",
            entity="roi_zone",
            entity_id=f"{code}:{station or ''}:{rev}",
            payload={"code": code, "station": station or None, "rev": rev, "zones": clean},
        )
    return list_zones(conn, code, station)


def clear_zones(
    conn: sqlite3.Connection, code: str, station: str | None = None, actor: str = "web"
) -> dict:
    """撤掉某站位的区域集合 → 工位回退到编码默认 → 版本 ROI。"""
    cid = _code_id(conn, code)
    sid = _station_id(conn, station, create=False)
    removed = 0
    with tx(conn):
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM roi_zone WHERE product_code_id = ? AND station_id = ?",
            (cid, sid),
        ).fetchone()
        removed = int(row["c"])
        conn.execute(
            "DELETE FROM roi_zone WHERE product_code_id = ? AND station_id = ?",
            (cid, sid),
        )
        # 旧单框表同步失效，否则区域已删、旧接口还能读到旧框
        conn.execute(
            "UPDATE roi_profile SET active = 0 WHERE product_code_id = ? AND station_id = ?",
            (cid, sid),
        )
        record(
            conn,
            actor=actor,
            action="roi_zone.clear",
            entity="roi_zone",
            entity_id=f"{code}:{station or ''}",
            payload={"code": code, "station": station or None, "removed": removed},
        )
    return {"code": code, "station": (station or "").strip() or None, "removed": removed}


def list_zone_sets(conn: sqlite3.Connection, code: str) -> list[dict]:
    """列出该编码所有站位的当前区域代（管理页用，一次拿全）。"""
    cid = _code_id(conn, code)
    # 按站位分组取最大 rev：一代里的行是同一事务写入的，但 updated_at 可能差几毫秒，
    # 所以不能用 DISTINCT 拼元数据。
    rows = conn.execute(
        "SELECT z.station_id, s.name AS station, MAX(z.rev) AS rev"
        " FROM roi_zone z LEFT JOIN station s ON s.id = z.station_id"
        " WHERE z.product_code_id = ?"
        " GROUP BY z.station_id"
        " ORDER BY z.station_id",
        (cid,),
    ).fetchall()
    out: list[dict] = []
    for r in rows:
        sid = int(r["station_id"])
        rev = int(r["rev"])
        meta = conn.execute(
            "SELECT updated_by, updated_at FROM roi_zone"
            " WHERE product_code_id = ? AND station_id = ? AND rev = ?"
            " ORDER BY id LIMIT 1",
            (cid, sid, rev),
        ).fetchone()
        out.append(
            {
                "station_id": sid,
                "station": r["station"] or "",
                "rev": rev,
                "updated_by": meta["updated_by"] if meta else None,
                "updated_at": meta["updated_at"] if meta else None,
                "zones": _zones_at(conn, cid, sid, rev),
            }
        )
    return out


def resolve_for_station(
    conn: sqlite3.Connection, code: str, station: str | None
) -> dict | None:
    """返回当前编码+站位的区域集合；没有则回退旧单框；再没有返回 None。"""
    cid = _code_id(conn, code)
    sid = _station_id(conn, station, create=False) if station else 0

    candidates: list[tuple[str, int]] = []
    if sid:
        candidates.append(("code+station", sid))
    candidates.append(("code", 0))

    for source, target in candidates:
        rev = _current_zone_rev(conn, cid, target)
        if rev is None:
            continue
        zones = _zones_at(conn, cid, target, rev)
        if not zones:
            continue
        return {
            "id": zones[0]["id"],
            "rois": [{"key": z["key"], "name": z["name"], "rect": z["rect"]} for z in zones],
            "roi_rect": zones[0]["rect"],
            "rev": rev,
            "source": source,
            "updated_at": None,
        }

    row = None
    if sid:
        row = conn.execute(
            "SELECT id, station_id, roi_rect, rev, updated_at FROM roi_profile"
            " WHERE product_code_id = ? AND station_id = ? AND active = 1",
            (cid, sid),
        ).fetchone()
    source = "code+station"
    if row is None:
        row = conn.execute(
            "SELECT id, station_id, roi_rect, rev, updated_at FROM roi_profile"
            " WHERE product_code_id = ? AND station_id = 0 AND active = 1",
            (cid,),
        ).fetchone()
        source = "code"
    if row is None:
        return None
    rect = json.loads(row["roi_rect"])
    return {
        "id": int(row["id"]),
        "rois": [{"key": "default", "name": "默认区域", "rect": rect}],
        "roi_rect": rect,
        "rev": int(row["rev"]),
        "source": source,
        "updated_at": row["updated_at"],
    }


def zone_rect(
    conn: sqlite3.Connection, code: str, station: str | None, zone_key: str
) -> list[int] | None:
    """取某个区域的坐标；找不到返回 None（由调用方决定报错还是回退）。"""
    key = (zone_key or "").strip()
    if not key:
        return None
    found = resolve_for_station(conn, code, station)
    if found is None:
        return None
    for item in found["rois"]:
        if item["key"].lower() == key.lower():
            return item["rect"]
    return None
