"""旧协议兼容接口（NocodeRoi 0.1.0）验收。

覆盖四层：
- 报文：能解析客户端真实发出的那一行，坏报文给出可定位的 code；
- 应答：判定权留在平台（第三段只回 1.0/0.0），原始分数放第二段；
- 服务：映射、白名单、目录白名单、门禁、去重、三态落库；
- 管理面：映射维护与试解析的 HTTP 契约。
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from aip import store, whitelist
from aip.api.app import create_app
from aip.legacy import mapping, protocol
from aip.legacy import server as legacy_server
from aip.legacy.protocol import ProtocolError
from aip.legacy.service import Config, handle


@pytest.fixture(autouse=True)
def _no_whitelist(tmp_path, monkeypatch):
    monkeypatch.setenv("AIP_WHITELIST", str(tmp_path / "none.yaml"))
    whitelist.reset_cache()
    legacy_server.clear_recent()
    yield
    legacy_server.clear_recent()


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "legacy.db"
    conn = store.connect(path)
    store.migrate(conn)
    conn.close()
    return path


@pytest.fixture()
def conn(db):
    connection = store.connect(db)
    yield connection
    connection.close()


def _seed(conn: sqlite3.Connection, *, code: str = "AB-1", th=(0.4, 0.7)) -> None:
    with store.tx(conn):
        code_id = int(
            conn.execute("INSERT INTO product_code (code) VALUES (?)", (code,)).lastrowid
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
            "INSERT INTO config_rev (model_version_id, rev, roi_rect)"
            " VALUES (?, 1, ?)",
            (version_id, "[0, 0, 64, 64]"),
        )
        conn.execute(
            "INSERT INTO threshold_rev (model_version_id, roi_rev, rev, th_lo, th_hi)"
            " VALUES (?, 1, 1, ?, ?)",
            (version_id, th[0], th[1]),
        )


def _image(path, *, bright: int = 200) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("L", (64, 64))
    pixels = image.load()
    for x in range(64):
        for y in range(64):
            pixels[x, y] = bright if (x // 8 + y // 8) % 2 else max(0, bright - 120)
    image.save(path)
    return str(path)


def _request(model: str, image: str) -> str:
    return f"net:{model}#images:{image}#start"


# ---------------------------------------------------------------- 报文


def test_parse_real_client_request():
    parsed = protocol.parse_request(
        r"net:D:\models\cp-v4.onnx#images:\\share\crop\a-1.bmp#start"
    )
    assert parsed.model_path == r"D:\models\cp-v4.onnx"
    assert parsed.image_path == r"\\share\crop\a-1.bmp"


def test_parse_tolerates_surrounding_whitespace():
    parsed = protocol.parse_request("  net:M#images:I.jpg#start\r\n")
    assert parsed.model_path == "M"
    assert parsed.image_path == "I.jpg"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "empty_request"),
        ("hello", "bad_prefix"),
        ("net:M#images:I", "missing_start"),
        ("net:M#start", "missing_images"),
        ("net:#images:I#start", "empty_model_path"),
        ("net:M#images:#start", "empty_image_path"),
        ("net:M#a#images:I#start", "bad_path"),
    ],
)
def test_parse_rejects_bad_requests(text, code):
    with pytest.raises(ProtocolError) as exc:
        protocol.parse_request(text)
    assert exc.value.code == code


def test_render_result_encodes_platform_verdict():
    ok = protocol.render_result("ok", 0.1234)
    ng = protocol.render_result("ng", 0.9876)
    gray = protocol.render_result("gray", 0.5)
    # 客户端按 ';' 切三段，第三段与自己的阈值比较
    assert ok.split(";") == ["Classification: OK", "0.12340", "1.0"]
    assert ng.split(";") == ["Classification: NG", "0.98760", "0.0"]
    assert gray.split(";")[2] == "0.0"  # 灰区对旧客户端表现为 NG
    for value in (ok, ng, gray):
        assert value.split(";")[1].strip()  # 原始分数可追溯


def test_render_error_is_not_classification():
    text = protocol.render_error("unmapped_model", "模型未映射\n第二行")
    assert text.startswith("ERROR: unmapped_model|")
    assert "\n" not in text  # 必须单行，否则客户端分帧会错位


# ---------------------------------------------------------------- 映射


def test_mapping_matches_case_and_slash_insensitively(conn):
    _seed(conn)
    mapping.upsert(conn, model_path=r"D:\Models\CP-V4.onnx", code="AB-1", station="S1")
    for probe in (r"d:\models\cp-v4.onnx", "D:/Models/CP-V4.onnx"):
        found = mapping.lookup(conn, probe)
        assert found is not None
        assert found["code"] == "AB-1"
        assert found["station"] == "S1"


def test_mapping_rejects_unknown_code(conn):
    with pytest.raises(ValueError):
        mapping.upsert(conn, model_path="M", code="NOPE")


def test_mapping_upsert_replaces_same_path(conn):
    _seed(conn)
    first = mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    second = mapping.upsert(conn, model_path="m.ONNX", code="AB-1", station="S9")
    assert first["id"] == second["id"]
    assert second["station"] == "S9"
    assert len(mapping.list_maps(conn)) == 1


def test_mapping_delete(conn):
    _seed(conn)
    item = mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    assert mapping.delete(conn, item["id"]) is True
    assert mapping.list_maps(conn) == []
    assert mapping.delete(conn, item["id"]) is False


# ---------------------------------------------------------------- 服务


def _serve(conn, txt, tmp_path, *, max_mb: int = 32):
    """直接调用服务层，跳过传输层。"""
    parsed = protocol.parse_request(txt)
    return handle(
        conn,
        parsed,
        Config(allowed_roots=(str(tmp_path),), max_image_mb=max_mb),
    )


def test_ok_request_writes_job_and_returns_one(conn, tmp_path):
    _seed(conn, th=(1.0, 1.0))  # 任何分数都 < th_lo → ok
    mapping.upsert(conn, model_path="M.onnx", code="AB-1", station="S1")
    image = _image(tmp_path / "crop" / "a.png")

    outcome = _serve(conn, _request("m.onnx", image), tmp_path)

    assert outcome.error is None
    assert outcome.label == "ok"
    assert outcome.text.split(";")[2] == "1.0"
    assert outcome.job_id is not None
    job = conn.execute(
        "SELECT code, idempotency_key, station_id FROM inference_job WHERE id = ?",
        (outcome.job_id,),
    ).fetchone()
    assert job["code"] == "AB-1"
    # 旧协议请求的作业用 legacy: 前缀的幂等键标记，便于事后按 SQL 追溯来源
    assert job["idempotency_key"].startswith(f"legacy:AB-1:S1:")
    station = conn.execute(
        "SELECT name FROM station WHERE id = ?", (job["station_id"],)
    ).fetchone()
    assert station["name"] == "S1"


def test_gray_is_ng_to_client_but_stays_gray_in_db(conn, tmp_path):
    _seed(conn, th=(0.0, 1.0))  # 0 <= score < 1 → gray
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "b.png")

    outcome = _serve(conn, _request("M.onnx", image), tmp_path)

    assert outcome.label == "gray"
    assert outcome.text.split(";")[2] == "0.0"  # 对客户端拦下
    row = conn.execute(
        "SELECT label FROM inference_result WHERE job_id = ?", (outcome.job_id,)
    ).fetchone()
    assert row["label"] == "gray"  # 复核页仍能看到灰区


def test_ng_request(conn, tmp_path):
    _seed(conn, th=(-1.0, -1.0))  # score >= th_hi → ng
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "c.png")
    outcome = _serve(conn, _request("M.onnx", image), tmp_path)
    assert outcome.label == "ng"
    assert outcome.text.split(";")[2] == "0.0"


def test_duplicate_request_returns_same_job(conn, tmp_path):
    _seed(conn, th=(1.0, 1.0))
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "d.png")

    first = _serve(conn, _request("M.onnx", image), tmp_path)
    second = _serve(conn, _request("M.onnx", image), tmp_path)

    assert second.duplicate is True
    assert second.job_id == first.job_id
    assert second.text == first.text


def test_unmapped_model_is_reported(conn, tmp_path):
    _seed(conn)
    image = _image(tmp_path / "crop" / "e.png")
    outcome = _serve(conn, _request("nope.onnx", image), tmp_path)
    assert outcome.error == "unmapped_model"
    assert outcome.text.startswith("ERROR: unmapped_model|")


def test_disabled_mapping_is_reported(conn, tmp_path):
    _seed(conn)
    mapping.upsert(conn, model_path="M.onnx", code="AB-1", active=False)
    image = _image(tmp_path / "crop" / "f.png")
    assert _serve(conn, _request("M.onnx", image), tmp_path).error == "mapping_disabled"


def test_image_outside_allowed_roots_is_rejected(conn, tmp_path):
    _seed(conn)
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    outside = _image(tmp_path.parent / "elsewhere" / "g.png")
    outcome = _serve(conn, _request("M.onnx", outside), tmp_path)
    assert outcome.error == "image_not_allowed"


def test_empty_allowed_roots_denies_everything(conn, tmp_path):
    _seed(conn)
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "h.png")
    parsed = protocol.parse_request(_request("M.onnx", image))
    outcome = handle(conn, parsed, Config(allowed_roots=(), max_image_mb=32))
    assert outcome.error == "image_not_allowed"


def test_missing_image_is_reported(conn, tmp_path):
    _seed(conn)
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    outcome = _serve(conn, _request("M.onnx", str(tmp_path / "crop" / "ghost.png")), tmp_path)
    assert outcome.error == "image_not_found"


def test_dark_crop_is_gated(conn, tmp_path):
    _seed(conn)
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "dark.png", bright=4)
    outcome = _serve(conn, _request("M.onnx", image), tmp_path)
    assert outcome.error == "crop_too_dark"
    assert conn.execute("SELECT count(*) c FROM inference_job").fetchone()["c"] == 0


def test_missing_active_version_is_reported(conn, tmp_path):
    _seed(conn)
    with store.tx(conn):
        conn.execute("UPDATE model_version SET status = 'candidate'")
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "i.png")
    outcome = _serve(conn, _request("M.onnx", image), tmp_path)
    assert outcome.error == "no_active_version"


# ---------------------------------------------------------------- 管理面


@pytest.fixture()
def client(db):
    app = create_app(db)
    with TestClient(app) as test_client:
        yield test_client

def test_mapping_api_roundtrip(client):
    client.post("/api/codes", json={"code": "AB-1"})
    saved = client.put(
        "/api/legacy/mappings",
        json={"model_path": r"D:\models\cp.onnx", "code": "AB-1", "station": "S1"},
    )
    assert saved.status_code == 200
    assert saved.json()["station"] == "S1"

    listed = client.get("/api/legacy/mappings").json()
    assert len(listed) == 1

    deleted = client.delete(f"/api/legacy/mappings/{listed[0]['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/legacy/mappings").json() == []


def test_mapping_api_rejects_unknown_code(client):
    resp = client.put(
        "/api/legacy/mappings", json={"model_path": "M.onnx", "code": "NOPE"}
    )
    assert resp.status_code == 422
    assert resp.json()["error_code"] == "invalid_mapping"


def test_probe_reports_mapping_and_shift(client):
    client.post("/api/codes", json={"code": "AB-1"})
    client.put("/api/legacy/mappings", json={"model_path": "M.onnx", "code": "AB-1"})

    ok = client.post(
        "/api/legacy/probe", json={"request": "net:m.ONNX#images:x.png#start"}
    )
    assert ok.status_code == 200
    assert ok.json()["mapped"] is True
    assert ok.json()["code"] == "AB-1"
    assert ok.json()["in_shift"] is True

    bad = client.post("/api/legacy/probe", json={"request": "garbage"})
    assert bad.status_code == 422
    assert bad.json()["error_code"] == "bad_prefix"


def test_status_reports_disabled_by_default(client):
    body = client.get("/api/legacy/status").json()
    assert body["enabled"] is False
    assert body["listening"]["tcp"] is False


# ---------------------------------------------------------------- 传输层


def _free_port() -> int:
    import socket

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def _serve_transport(db, monkeypatch, tmp_path, *, framing: str, ws: bool) -> tuple[int, str]:
    """在临时端口上真起一套监听，返回 (端口, 请求行)。"""
    tcp_port = 0 if ws else _free_port()
    ws_port = _free_port() if ws else 0
    settings = legacy_server.LegacySettings(
        enabled=True,
        bind="127.0.0.1",
        tcp_port=tcp_port,
        ws_port=ws_port,
        framing=framing,
        delimiter="\\n",
        allowed_roots=[str(tmp_path)],
        max_image_mb=32,
    )
    monkeypatch.setattr(legacy_server, "read_settings", lambda _p: settings)
    return (ws_port if ws else tcp_port), framing


def test_tcp_newline_roundtrip(db, conn, tmp_path, monkeypatch):
    import asyncio
    import struct

    _seed(conn, th=(1.0, 1.0))
    mapping.upsert(conn, model_path="M.onnx", code="AB-1", station="S1")
    image = _image(tmp_path / "crop" / "t1.png")
    port, _ = _serve_transport(db, monkeypatch, tmp_path, framing="Newline", ws=False)

    async def scenario():
        server = legacy_server.LegacyServer(db)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(_request("M.onnx", image).encode() + b"\n")
            await writer.drain()
            line = await reader.readuntil(b"\n")
            writer.close()
            await writer.wait_closed()
            return line
        finally:
            await server.stop()

    line = asyncio.run(scenario())
    assert line.startswith(b"Classification: OK;")
    assert line.rstrip(b"\n").endswith(b";1.0")


def test_tcp_length32_roundtrip(db, conn, tmp_path, monkeypatch):
    import asyncio
    import struct

    _seed(conn, th=(1.0, 1.0))
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "t2.png")
    port, _ = _serve_transport(db, monkeypatch, tmp_path, framing="Length32", ws=False)
    payload = _request("M.onnx", image).encode()

    async def scenario():
        server = legacy_server.LegacyServer(db)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(struct.pack(">I", len(payload)) + payload)
            await writer.drain()
            header = await reader.readexactly(4)
            (length,) = struct.unpack(">I", header)
            body = await reader.readexactly(length)
            writer.close()
            await writer.wait_closed()
            return body
        finally:
            await server.stop()

    body = asyncio.run(scenario())
    assert body.startswith(b"Classification:")


def test_websocket_roundtrip(db, conn, tmp_path, monkeypatch):
    import asyncio

    import websockets

    _seed(conn, th=(1.0, 1.0))
    mapping.upsert(conn, model_path="M.onnx", code="AB-1")
    image = _image(tmp_path / "crop" / "t3.png")
    port, _ = _serve_transport(db, monkeypatch, tmp_path, framing="Newline", ws=True)

    async def scenario():
        server = legacy_server.LegacyServer(db)
        await server.start()
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}") as socket:
                await socket.send(_request("M.onnx", image))
                return await socket.recv()
        finally:
            await server.stop()

    reply = asyncio.run(scenario())
    assert str(reply).startswith("Classification: OK;")


def test_bad_frame_gets_error_reply(db, conn, tmp_path, monkeypatch):
    import asyncio

    _seed(conn)
    image = _image(tmp_path / "crop" / "t4.png")
    port, _ = _serve_transport(db, monkeypatch, tmp_path, framing="Newline", ws=False)

    async def scenario():
        server = legacy_server.LegacyServer(db)
        await server.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"garbage\n")
            await writer.drain()
            line = await reader.readuntil(b"\n")
            writer.close()
            await writer.wait_closed()
            return line
        finally:
            await server.stop()

    line = asyncio.run(scenario())
    assert line.startswith(b"ERROR: bad_prefix|")
    assert legacy_server.recent.items(), "最近请求里应留下一条记录"
