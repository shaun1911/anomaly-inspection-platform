"""旧协议报文：解析请求、拼应答。

请求（一行，由传输层的分帧切出）::

    net:<模型文件路径>#images:<裁剪图路径>#start

应答（首行；客户端按 ``;`` 切成三段）::

    Classification: OK;0.13700;1.0
                     ↑状态   ↑原始异常分数      ↑判定
                     （客户端忽略）      （1.0=OK / 0.0=NG）

**为什么第三段只有 0/1**：旧客户端会拿自己每个 ROI 的 ``ok_threshold`` 与第三段比较
（``>= 阈值 → OK``）。如果回真实置信度，判定权就跑到现场配置里去了，同一模型在不同
机台可能判出不同结果。回 1.0/0.0 后，任何 ``[0,1]`` 的阈值都会还原平台结论；真实分数
放第二段，客户端会照原样写进 Excel 的「接受内容」列，可追溯。

错误应答故意不带 ``Classification:``：客户端会把它记成「异常」而不是 NG，INI 里仍
汇总为 NG，但原始文本能看出发送/解析到底哪一步不对。
"""

from __future__ import annotations

from dataclasses import dataclass

REQUEST_PREFIX = "net:"
IMAGES_TOKEN = "#images:"
START_TOKEN = "#start"

_FORMAT_HINT = "应为 net:<模型路径>#images:<裁剪图路径>#start"


class ProtocolError(Exception):
    """报文不符合旧协议。``code`` 直接进日志与最近请求列表。"""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Request:
    model_path: str
    image_path: str


def parse_request(text: str) -> Request:
    """解析一行请求。失败抛 :class:`ProtocolError`。"""
    raw = (text or "").strip()
    if not raw:
        raise ProtocolError("empty_request", "空报文")
    if "\r" in raw or "\n" in raw or "\0" in raw:
        raise ProtocolError("bad_request", f"报文含换行或 NUL；{_FORMAT_HINT}")
    if not raw.startswith(REQUEST_PREFIX):
        raise ProtocolError("bad_prefix", f"报文必须以 net: 开头；{_FORMAT_HINT}")
    if not raw.endswith(START_TOKEN):
        raise ProtocolError("missing_start", f"报文必须以 #start 结尾；{_FORMAT_HINT}")

    body = raw[len(REQUEST_PREFIX) : -len(START_TOKEN)]
    model_path, token, image_path = body.partition(IMAGES_TOKEN)
    if not token:
        raise ProtocolError("missing_images", f"报文缺少 #images:；{_FORMAT_HINT}")

    model_path = model_path.strip()
    image_path = image_path.strip()
    if not model_path:
        raise ProtocolError("empty_model_path", "模型路径为空")
    if not image_path:
        raise ProtocolError("empty_image_path", "裁剪图路径为空")
    for value, label in ((model_path, "模型路径"), (image_path, "裁剪图路径")):
        if "#" in value:
            raise ProtocolError("bad_path", f"{label}不能包含 #：{value}")
        if len(value) > 1024:
            raise ProtocolError("bad_path", f"{label}过长（>1024）")
    return Request(model_path=model_path, image_path=image_path)


def render_result(label: str, score: float) -> str:
    """把平台判定编码成旧协议应答。``label`` 为 ``ok`` 时回 1.0，其余回 0.0。"""
    ok = label == "ok"
    return f"Classification: {'OK' if ok else 'NG'};{float(score):.5f};{'1.0' if ok else '0.0'}"


def render_error(code: str, message: str) -> str:
    """错误应答：不带 ``Classification:``，客户端会记为「异常」。"""
    detail = " ".join(str(message or "").split())
    return f"ERROR: {code}|{detail}"[:1000]
