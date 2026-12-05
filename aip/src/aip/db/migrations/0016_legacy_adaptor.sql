-- 0016_legacy_adaptor.sql — 旧协议兼容适配（NocodeRoi 0.1.0）
--
-- 旧客户端每个 ROI 带一个「模型文件路径」发请求：
--     net:<model_path>#images:<crop_path>#start
-- 平台不知道模型文件，只认识「编码」。这张表就是两者的桥：
-- 一条记录 = 一个旧模型路径 → 一个编码（+ 可选站位）。
--
-- model_path_key 是归一化后的比较键（小写、统一分隔符），用于大小写与斜杠不敏感的匹配；
-- model_path 保留现场填写的原样，便于排错与回显。

CREATE TABLE legacy_model_map (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    model_path     TEXT    NOT NULL,
    model_path_key TEXT    NOT NULL UNIQUE,
    code           TEXT    NOT NULL,
    station        TEXT    NOT NULL DEFAULT '',
    active         INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    note           TEXT,
    updated_by     TEXT,
    updated_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX idx_legacy_model_map_code ON legacy_model_map (code);
