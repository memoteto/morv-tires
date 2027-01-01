-- 0086: optional per-item override of the supply days and safety days used by the smart purchase plan.
-- A missing row, or a NULL column, means "not set here": the general setting applies. Zero is a real value.
-- Only whole numbers are accepted: a fraction is stored as REAL and refused, so it is never rounded silently.
CREATE TABLE item_reorder_settings (
  item_id     INTEGER PRIMARY KEY REFERENCES items(id),
  lead_days   INTEGER CHECK (lead_days IS NULL OR (typeof(lead_days) = 'integer' AND lead_days BETWEEN 0 AND 365)),
  safety_days INTEGER CHECK (safety_days IS NULL OR (typeof(safety_days) = 'integer' AND safety_days BETWEEN 0 AND 365)),
  updated_by  INTEGER REFERENCES users(id),
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
