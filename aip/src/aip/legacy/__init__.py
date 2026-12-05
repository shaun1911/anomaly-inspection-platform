"""旧协议兼容适配（NocodeRoi 0.1.0）。

现场已装的旧客户端按 ``net:<模型路径>#images:<裁剪图>#start`` 请求一个「模型」，
平台只认识「编码」。本包提供：

- :mod:`aip.legacy.protocol` —— 报文解析与应答拼接（判定权留在平台）
- :mod:`aip.legacy.mapping`  —— 模型路径 → 编码 的映射维护
- :mod:`aip.legacy.service`  —— 一次请求：白名单、读图、门禁、解析、判定
- :mod:`aip.legacy.server`   —— 裸 TCP / WebSocket 监听与最近请求记录
"""

from __future__ import annotations

__all__ = ["protocol", "mapping", "service", "server"]
