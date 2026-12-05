"""ROI 多区域（v17）验收：一个编码多个区域、按站位回退、逐区域推图、旧协议映射到区域。"""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from aip import roi_profiles, store, whitelist
from aip.api.app import create_app


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AIP_WHITELIST", str(tmp_path / "none.yaml"))
    whitelist.reset_cache()
    path = tmp_path / "api.db"
    conn = store.connect(path)
    store.migrate(conn)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


def _seed(client, code: str = "AB-1", th: tuple[float, float] = (1.0, 1.0)) -> str:
    client.post("/api/codes", json={"code": code, "family": "支架类"})
    model = client.post("/api/models", json={"code": f"M-{code}"}).json()
    version = client.post(f"/api/models/{model['id']}/versions", json={"version_no": 1}).json()
    client.put(f"/api/models/{model['id']}/versions/1/status", json={"status": "assist"})
    client.post("/api/bindings", json={"code": code, "model_id": model["id"]})
    client.post(
        "/api/configs",
        json={"model_version_id": version["id"], "rev": 1, "roi_rect": [0, 0, 280, 400]},
    )
    client.post(
        "/api/thresholds",
        json={
            "model_version_id": version["id"],
            "roi_rev": 1,
            "rev": 1,
            "th_lo": th[0],
            "th_hi": th[1],
        },
    )
    return code


TWO_ZONES = [
    {"key": "z1", "name": "端面", "rect": [0, 0, 60, 40]},
    {"key": "z2", "name": "内孔", "rect": [60, 0, 120, 40]},
]


def _png(width: int, height: int, name: str = "x.png") -> tuple[str, bytes]:
    image = Image.new("L", (width, height), 180)
    pixels = image.load()
    for x in range(width):
        for y in range(height):
            pixels[x, y] = 210 if (x // 6 + y // 6) % 2 else 90
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return name, buf.getvalue()


# ---------------------------------------------------------------- 区域集合


def test_save_and_list_zones(client):
    code = _seed(client)
    saved = client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["rev"] == 1
    assert [z["key"] for z in body["zones"]] == ["z1", "z2"]
    assert body["zones"][0]["rect"] == [0, 0, 60, 40]

    listed = client.get(f"/api/codes/{code}/roi-zones", params={"station": "S1"}).json()
    assert [z["key"] for z in listed["zones"]] == ["z1", "z2"]


def test_zones_are_whole_set_revisions(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    second = client.put(
        f"/api/codes/{code}/roi-zones",
        json={"station": "S1", "zones": [{"key": "z1", "name": "端面", "rect": [5, 5, 65, 45]}]},
    ).json()
    assert second["rev"] == 2
    assert len(second["zones"]) == 1  # 整代替换，不是追加


def test_zone_validation(client):
    code = _seed(client)
    bad_key = client.put(
        f"/api/codes/{code}/roi-zones",
        json={"station": "S1", "zones": [{"key": "bad key!", "rect": [0, 0, 10, 10]}]},
    )
    assert bad_key.status_code == 400
    assert bad_key.json()["error_code"] == "bad_zone_key"

    dup = client.put(
        f"/api/codes/{code}/roi-zones",
        json={
            "station": "S1",
            "zones": [
                {"key": "z1", "rect": [0, 0, 10, 10]},
                {"key": "Z1", "rect": [0, 0, 20, 20]},
            ],
        },
    )
    assert dup.status_code == 400
    assert dup.json()["error_code"] == "duplicate_zone_key"

    empty = client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": []})
    assert empty.status_code == 400

    bad_rect = client.put(
        f"/api/codes/{code}/roi-zones",
        json={"station": "S1", "zones": [{"key": "z1", "rect": [10, 10, 10, 20]}]},
    )
    assert bad_rect.status_code == 400
    assert bad_rect.json()["error_code"] == "bad_roi"


def test_legacy_single_rect_endpoint_stays_in_sync(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    profiles = client.get(f"/api/codes/{code}/roi-profiles").json()
    assert len(profiles) == 1
    assert profiles[0]["roi_rect"] == [0, 0, 60, 40]  # 第一个区域
    assert profiles[0]["station"] == "S1"


def test_clear_zones_falls_back_to_version(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    cleared = client.delete(f"/api/codes/{code}/roi-zones", params={"station": "S1"})
    assert cleared.status_code == 200
    assert cleared.json()["removed"] == 2

    cfg = client.get("/station/config", params={"code": code, "station": "S1"}).json()
    assert cfg["roi_source"] == "version"
    assert cfg["roi_rect"] == [0, 0, 280, 400]
    assert [z["key"] for z in cfg["rois"]] == ["default"]


# ---------------------------------------------------------------- 优先级


def test_zone_sets_lists_all_stations(client):
    code = _seed(client)
    client.put(
        f"/api/codes/{code}/roi-zones",
        json={"station": "", "zones": [{"key": "c1", "rect": [0, 0, 100, 100]}]},
    )
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})

    sets = client.get(f"/api/codes/{code}/roi-zone-sets").json()
    assert [s["station"] for s in sets] == ["", "S1"]
    assert [len(s["zones"]) for s in sets] == [1, 2]
    assert all(s["rev"] == 1 for s in sets)


def test_station_zones_win_over_code_default(client):
    code = _seed(client)
    client.put(
        f"/api/codes/{code}/roi-zones",
        json={"station": "", "zones": [{"key": "c1", "rect": [0, 0, 100, 100]}]},
    )
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})

    s1 = client.get("/station/config", params={"code": code, "station": "S1"}).json()
    assert s1["roi_source"] == "code+station"
    assert [z["key"] for z in s1["rois"]] == ["z1", "z2"]

    s2 = client.get("/station/config", params={"code": code, "station": "S2"}).json()
    assert s2["roi_source"] == "code"
    assert [z["key"] for z in s2["rois"]] == ["c1"]


def test_station_config_keeps_roi_rect_for_old_clients(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    cfg = client.get("/station/config", params={"code": code, "station": "S1"}).json()
    assert cfg["roi_rect"] == cfg["rois"][0]["rect"]


# ---------------------------------------------------------------- 推理带区域


def _infer(client, code: str, station: str, width: int, height: int, zone: str | None = None):
    name, payload = _png(width, height)
    data = {"code": code, "station": station, "sync": "1"}
    if zone:
        data["zone"] = zone
    return client.post(
        "/infer",
        params={"sync": 1},
        data=data,
        files={"image": (name, payload, "image/png")},
    )


def test_infer_records_zone(client, db):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})

    resp = _infer(client, code, "S1", 60, 40, zone="z1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["zone"] == "z1"

    conn = store.connect(db)
    try:
        row = conn.execute(
            "SELECT zone_key, label FROM inference_result ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert row["zone_key"] == "z1"


def test_infer_without_zone_still_works(client):
    code = _seed(client)
    resp = _infer(client, code, "S1", 280, 400)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["zone"] is None


def test_infer_unknown_zone_is_rejected(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    resp = _infer(client, code, "S1", 60, 40, zone="nope")
    assert resp.status_code == 422
    assert resp.json()["error_code"] == "unknown_zone"


def test_infer_same_image_in_two_zones_makes_two_jobs(client, db):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    name, payload = _png(60, 40)

    first = client.post(
        "/infer",
        params={"sync": 1},
        data={"code": code, "station": "S1", "zone": "z1"},
        files={"image": (name, payload, "image/png")},
    )
    second = client.post(
        "/infer",
        params={"sync": 1},
        data={"code": code, "station": "S1", "zone": "z2"},
        files={"image": (name, payload, "image/png")},
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["job_id"] != second.json()["job_id"]
    assert second.json().get("duplicate") is not True


def test_crop_size_checked_against_zone_rect(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    client.post("/api/settings/bulk", json={"values": {"infer.crop_size_tolerance": 2}})

    wrong = _infer(client, code, "S1", 120, 40, zone="z1")  # z1 是 60 宽
    assert wrong.status_code == 422
    assert wrong.json()["error_code"] == "crop_roi_mismatch"

    right = _infer(client, code, "S1", 60, 40, zone="z1")
    assert right.status_code == 200, right.text


# ---------------------------------------------------------------- 旧数据回填


def test_backfill_from_single_rect_profile(tmp_path):
    """v16 的 roi_profile 升到 v17 后应该等价于 key=default 的一代区域。"""
    db = tmp_path / "v16.db"
    conn = store.connect(db)
    assert store.migrate(conn, target=16) == 16
    with store.tx(conn):
        code_id = int(
            conn.execute("INSERT INTO product_code (code) VALUES ('OLD-1')").lastrowid
        )
        conn.execute(
            "INSERT INTO roi_profile (product_code_id, station_id, roi_rect, rev, active)"
            " VALUES (?, 0, ?, 1, 1)",
            (code_id, json.dumps([1, 2, 30, 40])),
        )
    assert store.migrate(conn) == 17

    zones = roi_profiles.list_zones(conn, "OLD-1")
    assert zones["rev"] == 1
    assert [(z["key"], z["rect"]) for z in zones["zones"]] == [("default", [1, 2, 30, 40])]

    resolved = roi_profiles.resolve_for_station(conn, "OLD-1", None)
    assert resolved is not None
    assert resolved["roi_rect"] == [1, 2, 30, 40]
    conn.close()


# ---------------------------------------------------------------- 旧协议映射到区域


def test_legacy_mapping_can_target_zone(client):
    code = _seed(client)
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    saved = client.put(
        "/api/legacy/mappings",
        json={
            "model_path": r"D:\models\z2.onnx",
            "code": code,
            "station": "S1",
            "zone_key": "z2",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["zone_key"] == "z2"

    probe = client.post(
        "/api/legacy/probe", json={"request": "net:d:/models/Z2.onnx#images:a.png#start"}
    ).json()
    assert probe["zone_key"] == "z2"


def test_legacy_unknown_zone_fails_fast(client, tmp_path):
    from aip.legacy import protocol
    from aip.legacy.service import Config, handle

    code = _seed(client)
    client.put(
        "/api/legacy/mappings",
        json={"model_path": "M.onnx", "code": code, "zone_key": "ghost"},
    )
    db = tmp_path / "api.db"
    conn = store.connect(db)
    try:
        found = conn.execute(
            "SELECT station FROM legacy_model_map WHERE code = ?", (code,)
        ).fetchone()
        assert found is not None
        parsed = protocol.parse_request("net:M.onnx#images:x.png#start")
        outcome = handle(
            conn,
            parsed,
            Config(allowed_roots=(str(tmp_path),), max_image_mb=32),
        )
    finally:
        conn.close()
    assert outcome.error == "unknown_zone"


def test_results_and_pending_expose_zone(client):
    code = _seed(client, th=(0.0, 0.0))  # 任何分数都判 NG，便于验证待复核
    client.put(f"/api/codes/{code}/roi-zones", json={"station": "S1", "zones": TWO_ZONES})
    resp = _infer(client, code, "S1", 60, 40, zone="z1")
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["label"] == "ng"

    listed = client.get("/results", params={"code": code, "limit": 5}).json()
    assert listed[0]["zone"] == "z1"

    pending = client.get("/review/pending", params={"station": "S1"}).json()
    assert pending["items"][0]["zone"] == "z1"
