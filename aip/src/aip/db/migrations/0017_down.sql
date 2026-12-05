-- 0017_down.sql — 回退到单 ROI（v16 形态）
DROP INDEX IF EXISTS idx_roi_zone_latest;
DROP TABLE IF EXISTS roi_zone;
ALTER TABLE legacy_model_map DROP COLUMN zone_key;
ALTER TABLE inference_result DROP COLUMN zone_key;
DELETE FROM schema_version WHERE version = 17;
