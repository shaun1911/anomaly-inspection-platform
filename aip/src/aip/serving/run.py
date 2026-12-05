"""推理链路共用内核：编码解析、取模型、执行判定。

``/infer``（HTTP）与旧协议兼容接口（``aip.legacy``）必须走同一条解析与判定链路，
否则同一张裁片会因为入口不同得出不同结论。这里放两处共用的部分：

- :func:`resolve_code` —— 编码 → 在用版本、ROI rev、判定阈值（**唯一一处**版本选择 SQL）
- :func:`prepare` —— 取模型（缓存 + 审计）并建预测器（失败即抛出，此时还没有建作业行）
- :func:`predict` —— 把一次预测落进 ``inference_result`` 并更新作业状态
- :func:`crop_dir_for_conn` —— 裁片目录（与库同级的 ``crops/``）

顺序是有意的：**先拿到模型，再建作业**。反过来一旦模型取不到，就会留下一条永远
``queued`` 的作业行，而按图片哈希去重的入口会把后续同图请求都指到这条死作业上。

本模块不依赖 ``aip.api``；错误用 :class:`ResolveFailure` / :class:`ModelUnavailable`
表达，由入口翻译成 HTTP 错误体或旧协议的 ``ERROR:`` 文本。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..inference.onnx import PredictorUnavailable, build_predictor
from ..inference.service import process_job
from ..serving.cache import acquire_and_audit, cache
from ..settings import get_value

#: 没有阈值行时的兜底（与历史默认一致）
DEFAULT_TH = (0.4, 0.7)


class ResolveFailure(Exception):
    """编码无法解析成可推理的版本。字段与 HTTP 错误体一一对应。"""

    def __init__(self, code: str, message: str, action: str, status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.action = action
        self.status = status


class ModelUnavailable(Exception):
    """模型取不到（未装 onnxruntime、缓存满、加载失败）。"""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Resolution:
    version_id: int
    roi_rev: int
    th_lo: float
    th_hi: float
    model_id: int
    version_no: int
    onnx_path: str | None
    onnx_input_range: str | None
    onnx_aggregate: str | None
    roi_rect: list[int] | None


@dataclass(frozen=True)
class Prepared:
    session: Any
    predictor: Any


def resolve_code(conn: sqlite3.Connection, code: str) -> Resolution:
    """编码 → (在用版本, ROI rev, 阈值)。找不到就抛 :class:`ResolveFailure`。"""
    row = conn.execute(
        "SELECT b.model_id FROM product_code p"
        " JOIN binding b ON b.product_code_id = p.id AND b.active_to IS NULL"
        " WHERE p.code = ?",
        (code,),
    ).fetchone()
    if row is None:
        raise ResolveFailure("unknown_code", f"未知或未绑定的编码 {code}", "核对标签或让技师绑定", 422)

    version = conn.execute(
        "SELECT id, model_id, version_no, onnx_path, onnx_input_range, onnx_aggregate"
        " FROM model_version WHERE model_id = ? AND status IN ('shadow','assist')"
        " ORDER BY version_no DESC LIMIT 1",
        (row["model_id"],),
    ).fetchone()
    if version is None:
        raise ResolveFailure("no_active_version", "该模型没有可用版本", "让技师发布版本", 409)

    config = conn.execute(
        "SELECT rev, roi_rect FROM config_rev WHERE model_version_id = ? ORDER BY rev DESC LIMIT 1",
        (version["id"],),
    ).fetchone()
    if config is None:
        raise ResolveFailure("no_config", "该版本没有 ROI 配置", "让技师补配置", 409)

    threshold = conn.execute(
        "SELECT th_lo, th_hi FROM threshold_rev WHERE model_version_id = ? AND roi_rev = ?"
        " ORDER BY rev DESC LIMIT 1",
        (version["id"], config["rev"]),
    ).fetchone()
    th_lo, th_hi = (threshold["th_lo"], threshold["th_hi"]) if threshold else DEFAULT_TH

    return Resolution(
        version_id=int(version["id"]),
        roi_rev=int(config["rev"]),
        th_lo=float(th_lo),
        th_hi=float(th_hi),
        model_id=int(version["model_id"]),
        version_no=int(version["version_no"]),
        onnx_path=version["onnx_path"],
        onnx_input_range=version["onnx_input_range"],
        onnx_aggregate=version["onnx_aggregate"],
        roi_rect=json.loads(config["roi_rect"]) if config["roi_rect"] else None,
    )


def prepare(conn: sqlite3.Connection, resolved: Resolution, station: str) -> Prepared:
    """取模型（缓存 + 审计）并建预测器。"""
    cache.configure(
        get_value(conn, "serving.cache_ttl_min"),
        get_value(conn, "serving.cache_max"),
    )
    try:
        session, _ = acquire_and_audit(
            conn, resolved.model_id, resolved.version_no, resolved.onnx_path, station
        )
    except PredictorUnavailable as exc:
        raise ModelUnavailable("predictor_unavailable", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - CacheFull 或加载失败
        raise ModelUnavailable("model_load_failed", str(exc)) from exc

    predictor = build_predictor(
        session,
        input_range=resolved.onnx_input_range or get_value(conn, "infer.onnx_input_range"),
        aggregate=resolved.onnx_aggregate or get_value(conn, "infer.onnx_aggregate"),
    )
    return Prepared(session=session, predictor=predictor)


def predict(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    resolved: Resolution,
    crop_path: Path,
    prepared: Prepared,
    zone_key: str | None = None,
) -> None:
    """预测并把结果落库。失败会把作业标记为 ``failed`` 后抛出。"""
    process_job(
        conn,
        job_id=job_id,
        model_version_id=resolved.version_id,
        crop_path=crop_path,
        predictor=prepared.predictor,
        th_lo=resolved.th_lo,
        th_hi=resolved.th_hi,
        zone_key=zone_key,
    )


def crop_dir_for_conn(conn: sqlite3.Connection) -> Path:
    """裁片目录：与库文件同级的 ``crops/``。"""
    row = conn.execute("PRAGMA database_list").fetchone()
    target = Path(row[2]).parent / "crops"
    target.mkdir(parents=True, exist_ok=True)
    return target
