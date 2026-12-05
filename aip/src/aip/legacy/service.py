"""一次旧协议请求：白名单 → 读图 → 映射 → 门禁 → 解析 → 判定 → 应答文本。

判定走 :mod:`aip.serving.run`，与 ``/infer`` 完全同一条链路（同一个版本选择、同一份
阈值、同一张结果表）。因此旧客户端提交的每一张裁片，都会在管理页的判定/复核/判例里
留下与其他客户端一致的记录——这是接这批旧设备时最重要的性质：**不能有影子通道**。
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .. import roi_profiles, whitelist
from ..inference.service import GATE_MESSAGES, check_gate
from ..serving.run import (
    ModelUnavailable,
    ResolveFailure,
    crop_dir_for_conn,
    predict,
    prepare,
    resolve_code,
)
from ..settings import gate_config
from ..storage import is_locked
from ..store import tx
from . import mapping, protocol
from .protocol import Request

#: 映射没填站位时用的站位名（会出现在结果与复核里）
DEFAULT_STATION = "legacy"


@dataclass(frozen=True)
class Config:
    """一次调用需要的运行参数（从设置里读一次，避免每请求查库）。"""

    allowed_roots: tuple[str, ...] = ()
    max_image_mb: int = 32


@dataclass(frozen=True)
class Outcome:
    text: str
    code: str | None = None
    label: str | None = None
    score: float | None = None
    job_id: int | None = None
    error: str | None = None
    duplicate: bool = False
    zone_key: str | None = None


def _fail(code: str, message: str) -> Outcome:
    return Outcome(text=protocol.render_error(code, message), error=code)


def _allowed(image: Path, roots: tuple[str, ...]) -> bool:
    """图片必须落在白名单目录内（realpath 归一后比较，拒绝 ``..`` 逃逸）。"""
    if not roots:
        return False
    target = os.path.normcase(os.path.realpath(str(image)))
    for root in roots:
        root_text = (root or "").strip()
        if not root_text:
            continue
        base = os.path.normcase(os.path.realpath(root_text))
        try:
            if os.path.commonpath([target, base]) == base:
                return True
        except ValueError:  # 不同盘符
            continue
    return False


def _read_image(request: Request, config: Config) -> tuple[Path, bytes] | Outcome:
    path = Path(request.image_path)
    if not _allowed(path, config.allowed_roots):
        return _fail(
            "image_not_allowed",
            f"裁剪图不在允许目录内：{request.image_path}（在 设置→接入→旧协议允许读取的目录 里添加）",
        )
    try:
        stat = path.stat()
    except OSError:
        return _fail("image_not_found", f"裁剪图不存在：{request.image_path}")
    if stat.st_size <= 0:
        return _fail("image_empty", f"裁剪图为空：{request.image_path}")
    limit = max(1, int(config.max_image_mb)) * 1024 * 1024
    if stat.st_size > limit:
        return _fail(
            "image_too_large",
            f"裁剪图 {stat.st_size // 1024 // 1024} MB 超过上限 {config.max_image_mb} MB",
        )
    try:
        payload = path.read_bytes()
    except OSError as exc:
        return _fail("image_unreadable", f"裁剪图读取失败：{exc}")
    return path, payload


def handle(conn: sqlite3.Connection, request: Request, config: Config) -> Outcome:
    """处理一条旧协议请求。任何失败都转成 ``ERROR:`` 应答，不抛给连接层。"""
    if is_locked():
        return _fail("maintenance", "存储迁移中，暂停推图")

    found = mapping.lookup(conn, request.model_path)
    if found is None:
        return _fail(
            "unmapped_model",
            f"模型路径未映射到编码：{request.model_path}",
        )
    if not found["active"]:
        return _fail("mapping_disabled", f"该映射已停用：{request.model_path}")
    code = found["code"]
    station = found["station"] or DEFAULT_STATION
    zone_key = found.get("zone_key")

    if not whitelist.is_allowed(code):
        return _fail("not_in_shift", f"编码 {code} 不在本班白名单")

    if zone_key:
        # 映射里写了区域就得真存在：写错时当场报，而不是把结果挂到空区域上
        if roi_profiles.zone_rect(conn, code, station, zone_key) is None:
            return _fail(
                "unknown_zone",
                f"映射指向的区域 {zone_key} 在编码 {code} 站位 {station} 不存在",
            )

    read = _read_image(request, config)
    if isinstance(read, Outcome):
        return read
    image_path, payload = read

    digest = hashlib.sha256(payload).hexdigest()
    key = f"legacy:{code}:{station}:{zone_key or '-'}:{digest}"
    prior = conn.execute(
        "SELECT j.id, j.status, r.score, r.label FROM inference_job j"
        " LEFT JOIN inference_result r ON r.job_id = j.id"
        " WHERE j.idempotency_key = ?",
        (key,),
    ).fetchone()
    if prior is not None and prior["status"] == "done" and prior["label"] is not None:
        return Outcome(
            text=protocol.render_result(prior["label"], prior["score"]),
            code=code,
            label=prior["label"],
            score=prior["score"],
            job_id=int(prior["id"]),
            duplicate=True,
            zone_key=zone_key,
        )
    job_key = key if prior is None else f"{key}:{uuid4().hex[:8]}"

    gate_reason = check_gate(image_path, gate_config(conn))
    if gate_reason is not None:
        message, action = GATE_MESSAGES.get(gate_reason, ("裁片不合格", "重新取图"))
        return _fail(gate_reason, f"{message}（{action}）")

    try:
        resolved = resolve_code(conn, code)
    except ResolveFailure as exc:
        return _fail(exc.code, exc.message)

    try:
        prepared = prepare(conn, resolved, station)
    except ModelUnavailable as exc:
        return _fail(exc.reason, exc.detail)

    crop_path = crop_dir_for_conn(conn) / f"{digest}.png"
    try:
        crop_path.write_bytes(payload)
    except OSError as exc:
        return _fail("crop_write_failed", f"裁片落盘失败：{exc}")

    with tx(conn):
        st = conn.execute("SELECT id FROM station WHERE name = ?", (station,)).fetchone()
        if st is None:
            station_id = int(
                conn.execute("INSERT INTO station (name) VALUES (?)", (station,)).lastrowid
            )
        else:
            station_id = int(st["id"])
        job_id = int(
            conn.execute(
                "INSERT INTO inference_job"
                " (code, part_no, batch_no, batch_source, station_id, idempotency_key, status)"
                " VALUES (?, NULL, NULL, NULL, ?, ?, 'queued')",
                (code, station_id, job_key),
            ).lastrowid
        )

    try:
        predict(
            conn,
            job_id=job_id,
            resolved=resolved,
            crop_path=crop_path,
            prepared=prepared,
            zone_key=zone_key,
        )
    except Exception as exc:  # noqa: BLE001 - 推理失败要转成旧协议错误文本
        return _fail("inference_failed", str(exc) or "推理失败")

    result = conn.execute(
        "SELECT score, label FROM inference_result WHERE job_id = ?", (job_id,)
    ).fetchone()
    if result is None:
        return _fail("inference_failed", "推理结束但没有结果行")
    label = str(result["label"])
    score = float(result["score"])
    return Outcome(
        text=protocol.render_result(label, score),
        code=code,
        label=label,
        score=score,
        job_id=job_id,
        zone_key=zone_key,
    )
