-- 0016_down.sql — 回退旧协议兼容适配
DROP INDEX IF EXISTS idx_legacy_model_map_code;
DROP TABLE IF EXISTS legacy_model_map;
DELETE FROM schema_version WHERE version = 16;
