"""为 admin.html 的「渲染快照」生成 fixture。

做法：临时库 → 迁移 → 播种一份有代表性的数据 → 用 TestClient 调各页面会 GET 的接口
→ 把响应原样写进 scripts/web_fixtures.json。

为什么不让 Node 那边手写假数据：字段漏一个，页面就静默走进"加载失败"分支，快照比较
就会变成两边都比错误分支——白测。这里用真接口，形状永远和当前后端一致。

    python scripts/web_fixtures.py

改完表结构或接口，重跑一次再更新基线快照。
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "aip" / "src"))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

CODE = "AB-1"
STATION = "S1"

#: (fixture 键, 实际请求 URL)。键是「前缀」：Node 端按最长前缀匹配，
#: 所以带参数的列表接口只存一份基路径，页面怎么拼 query 都能命中。
FIXTURE_URLS: list[tuple[str, str]] = [
    ("/health", "/health"),
    ("/api/stats/today", "/api/stats/today"),
    ("/api/overview", "/api/overview"),
    ("/api/audit/recent", "/api/audit/recent?limit=8"),
    ("/api/audit", "/api/audit?limit=20&offset=0"),
    ("/api/models", "/api/models"),
    ("/api/datasets", "/api/datasets"),
    ("/review/queue", "/review/queue?group_by=part&sort=oldest&limit=50"),
    ("/api/metrics", "/api/metrics"),
    ("/api/model-cache", "/api/model-cache"),
    ("/api/codes/page", "/api/codes/page?limit=20&offset=0&q=&include_archived=false"),
    ("/api/codes", "/api/codes"),
    ("/api/bindings", "/api/bindings"),
    ("/api/families", "/api/families"),
    ("/api/families/1/models", "/api/families/1/models"),
    ("/api/cases/page", "/api/cases/page?limit=20&offset=0"),
    ("/api/cases/conflicts", "/api/cases/conflicts"),
    ("/api/cases", "/api/cases?code=AB-1&limit=200"),
    ("/api/codes/AB-1/detail", "/api/codes/AB-1/detail"),
    ("/api/codes/AB-1/timeline", "/api/codes/AB-1/timeline?limit=20"),
    ("/api/codes/AB-1/roi-zone-sets", "/api/codes/AB-1/roi-zone-sets"),
    ("/api/settings", "/api/settings"),
    ("/review/history", "/review/history?limit=20&offset=0"),
    ("/review/skipped", "/review/skipped"),
    ("/api/feedback", "/api/feedback?status=open&limit=20&offset=0"),
    ("/api/blind/batches/1", "/api/blind/batches/1"),
    ("/api/blind/batches", "/api/blind/batches"),
    ("/api/train", "/api/train"),
    ("/api/stations", "/api/stations"),
    ("/api/legacy/mappings", "/api/legacy/mappings"),
    ("/api/legacy/status", "/api/legacy/status"),
    ("/api/legacy/recent", "/api/legacy/recent?limit=8"),
    ("/api/maintenance/storage", "/api/maintenance/storage"),
    ("/results/1/references", "/results/1/references"),
]


def make_image(path: Path, shade: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (48, 32), (shade, shade, shade))
    pixels = image.load()
    for x in range(48):
        for y in range(32):
            pixels[x, y] = (shade, max(0, shade - 60), 120)
    image.save(path)


def seed(client: TestClient, data_dir: Path) -> None:
    """播种一份足以让每个页面都渲染出「有数据」状态的数据。"""
    from aip import store

    # 编码 / 模型 / 版本 / 绑定 / 配置 / 阈值
    assert client.post("/api/codes", json={"code": CODE, "family": "支架类", "part": "全型"}).status_code == 201
    assert client.post("/api/codes", json={"code": "AB-2", "family": "支架类"}).status_code == 201
    model = client.post("/api/models", json={"code": "M-AB1", "name": "支架检测"}).json()
    version = client.post(f"/api/models/{model['id']}/versions", json={"version_no": 1}).json()
    client.put(f"/api/models/{model['id']}/versions/1/status", json={"status": "assist"})
    client.post("/api/bindings", json={"code": CODE, "model_id": model["id"]})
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
            "th_lo": 0.4,
            "th_hi": 0.7,
            "reason": "播种",
        },
    )
    client.put(
        f"/api/codes/{CODE}/roi-zones",
        json={
            "station": STATION,
            "zones": [
                {"key": "z1", "name": "端面", "rect": [0, 0, 140, 200]},
                {"key": "z2", "name": "内孔", "rect": [140, 0, 280, 200]},
            ],
            "note": "播种",
        },
    )

    # 判例（需要真实文件）
    case_ids = []
    for index, (verdict, shade) in enumerate((("ng", 40), ("ok", 200), ("ng", 90))):
        path = data_dir / "cases" / f"c{index}.png"
        make_image(path, shade)
        resp = client.post(
            "/api/cases",
            json={
                "code": CODE,
                "crop_path": str(path),
                "verdict": verdict,
                "adjudicator": "admin",
                "reason": "划痕" if verdict == "ng" else None,
                "source": "manual",
                "part_no": f"P-20261206-{index:03d}",
            },
        )
        assert resp.status_code in (200, 201), resp.text
        case_ids.append(resp.json()["id"])

    # 数据集（草稿，含成员）
    dataset = client.post(
        "/api/datasets", json={"model_id": model["id"], "name": "D-播种"}
    ).json()
    client.post(f"/api/datasets/{dataset['id']}/items", json={"case_ids": case_ids})

    # 判定结果 + 复核队列（直接落库，省得造图走推理）
    db = data_dir / "aip.db"
    conn = store.connect(db)
    try:
        with store.tx(conn):
            existing = conn.execute(
                "SELECT id FROM station WHERE name = ?", (STATION,)
            ).fetchone()
            station_id = (
                int(existing["id"])
                if existing is not None
                else int(
                    conn.execute(
                        "INSERT INTO station (name) VALUES (?)", (STATION,)
                    ).lastrowid
                )
            )
            for index, label in enumerate(("ng", "gray", "ok")):
                job_id = int(
                    conn.execute(
                        "INSERT INTO inference_job"
                        " (code, part_no, batch_no, batch_source, station_id,"
                        "  idempotency_key, status)"
                        " VALUES (?, ?, 'B-20261206', 'station', ?, ?, 'done')",
                        (CODE, f"P-20261206-{index:03d}", station_id, f"seed-{index}"),
                    ).lastrowid
                )
                score = {"ng": 0.82, "gray": 0.55, "ok": 0.12}[label]
                conn.execute(
                    "INSERT INTO inference_result"
                    " (job_id, model_version_id, score, label, boxes_json, crop_path,"
                    "  original_w, original_h, zone_key)"
                    " VALUES (?, ?, ?, ?, '[]', ?, 140, 200, ?)",
                    (
                        job_id,
                        version["id"],
                        score,
                        label,
                        str(data_dir / "cases" / "c0.png"),
                        "z1" if index != 1 else "z2",
                    ),
                )
            conn.execute(
                "INSERT INTO feedback (result_id, verdict, note, source)"
                " VALUES (1, 'ok', '现场复判 OK', 'online')"
            )
    finally:
        conn.close()

    # 旧协议映射（页面「接入」组会读）
    client.put(
        "/api/legacy/mappings",
        json={"model_path": r"D:\models\ab1.onnx", "code": CODE, "station": STATION, "zone_key": "z1"},
    )

    # 抽检批次（周次 + 抽样）
    client.post(
        "/api/blind/batches",
        json={"week": "2026-W49", "sample_size": 30, "code": CODE, "sampled_by": "admin"},
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="aip-fixtures-"))
    data_dir = tmp / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db = data_dir / "aip.db"
    os.environ["AIP_WHITELIST"] = str(tmp / "none.yaml")
    os.environ["AIP_DB"] = str(db)

    from aip import store, whitelist
    from aip.api.app import create_app

    whitelist.reset_cache()
    conn = store.connect(db)
    store.migrate(conn)
    conn.close()

    app = create_app(db)
    client = TestClient(app)
    seed(client, data_dir)

    fixtures: dict[str, object] = {}
    failures: list[str] = []
    for key, url in FIXTURE_URLS:
        resp = client.get(url)
        if resp.status_code != 200:
            failures.append(f"{url} -> {resp.status_code} {resp.text[:200]}")
            continue
        fixtures[key] = resp.json()

    out = ROOT / "scripts" / "web_fixtures.json"
    text = json.dumps(fixtures, ensure_ascii=False, indent=1)
    # 播种用的是临时目录：把机器相关的绝对路径换掉，fixture 才能进仓库、快照才稳定
    text = text.replace(str(data_dir).replace("\\", "\\\\"), "<DATA>")
    text = text.replace(str(data_dir), "<DATA>")
    out.write_text(text, encoding="utf-8")
    print(f"fixtures: {len(fixtures)}/{len(FIXTURE_URLS)} -> {out}")
    for failure in failures:
        print("  FAIL " + failure)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
