-- 0017_roi_zone.sql — ROI 按「区域」管理（一个产品多个 ROI，按产品定义）
--
-- 起因：现场一个工位有多个 ROI，且不同产品的 ROI 集合不同。v15 的 roi_profile 只能
-- 存一个框，无法表达「同一编码多个区域」。这里把它升级成「区域集合」：
--
--   roi_zone(product_code_id, station_id, rev, zone_key, name, rect, sort)
--   一个 (编码, 站位, rev) 就是一代区域集合；当前代 = rev 最大的那一代。
--   整代替换，不做逐条改，所以历史天然可追（审计里存了整代内容）。
--
-- 兼容策略（expand）：
--   * roi_profile 保留不删，继续被旧接口 /api/codes/{code}/roi-profiles 读；
--     保存区域时会同步把第一个区域写回 roi_profile，避免两处不一致。
--   * 现场存量数据在这里回填成 key='default' 的一代，行为与升级前一致。
--
-- 顺带两列（都是本次真正要用的，不是预留）：
--   legacy_model_map.zone_key  —— 旧客户端每个 ROI 一个模型路径，可以映射到「同一编码的不同区域」
--   inference_result.zone_key  —— 判定结果按区域可查、可复核

CREATE TABLE roi_zone (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    product_code_id INTEGER NOT NULL REFERENCES product_code(id),
    station_id      INTEGER NOT NULL DEFAULT 0,
    rev             INTEGER NOT NULL,
    zone_key        TEXT    NOT NULL,
    name            TEXT,
    rect            TEXT    NOT NULL,
    sort            INTEGER NOT NULL DEFAULT 0,
    updated_by      TEXT,
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (product_code_id, station_id, rev, zone_key)
);

CREATE INDEX idx_roi_zone_latest ON roi_zone (product_code_id, station_id, rev);

-- 存量：每个 active 的 roi_profile 变成一代只有一个区域的数据
INSERT INTO roi_zone (
    product_code_id, station_id, rev, zone_key, name, rect, sort, updated_by, updated_at
)
SELECT product_code_id, station_id, rev, 'default', '默认区域', roi_rect, 0,
       updated_by, updated_at
FROM roi_profile;

ALTER TABLE legacy_model_map ADD COLUMN zone_key TEXT;
ALTER TABLE inference_result ADD COLUMN zone_key TEXT;
