-- 0085: every warranty gets a unique internal number (WR-000123); the maker's serial becomes optional and separate.
-- `serial` stays the lookup key the existing triggers and returns use: the maker's serial when typed, else the number.
ALTER TABLE battery_warranties ADD COLUMN warranty_no TEXT;
ALTER TABLE battery_warranties ADD COLUMN maker_serial TEXT;
-- A retried posting names the same key and unit slot, so it finds its own rows instead of recording twice.
ALTER TABLE battery_warranties ADD COLUMN record_key TEXT;
ALTER TABLE battery_warranties ADD COLUMN unit_no INTEGER;
-- The history guard is lifted only for this backfill and recreated, stricter, right after it.
DROP TRIGGER battery_warranties_close_only;
UPDATE battery_warranties SET warranty_no = 'WR-' || printf('%06d', id), maker_serial = serial;
CREATE UNIQUE INDEX battery_warranties_no ON battery_warranties(warranty_no);
CREATE UNIQUE INDEX battery_warranties_record ON battery_warranties(record_key, sale_line_id, unit_no)
  WHERE record_key IS NOT NULL;
CREATE TRIGGER battery_warranties_need_no BEFORE INSERT ON battery_warranties
WHEN NEW.warranty_no IS NULL OR NEW.warranty_no NOT GLOB 'WR-[0-9][0-9][0-9][0-9][0-9][0-9]*'
BEGIN SELECT RAISE(ABORT, 'ضمان: رقم الضمان الداخلي مطلوب'); END;
-- Same rule as before (only the closing return may be set, once), now covering the new columns too.
CREATE TRIGGER battery_warranties_close_only BEFORE UPDATE ON battery_warranties
WHEN OLD.closed_return_id IS NOT NULL OR NEW.closed_return_id IS NULL
  OR NEW.id <> OLD.id OR NEW.sale_line_id <> OLD.sale_line_id OR NEW.serial <> OLD.serial
  OR NEW.start_date <> OLD.start_date OR NEW.end_date <> OLD.end_date OR NEW.terms <> OLD.terms
  OR NEW.source <> OLD.source OR NEW.replaces_id IS NOT OLD.replaces_id
  OR NEW.user_id IS NOT OLD.user_id OR NEW.at <> OLD.at
  OR NEW.warranty_no IS NOT OLD.warranty_no OR NEW.maker_serial IS NOT OLD.maker_serial
  OR NEW.record_key IS NOT OLD.record_key OR NEW.unit_no IS NOT OLD.unit_no
BEGIN SELECT RAISE(ABORT, 'ضمان مسجّل: لا تعديل سوى الإغلاق بمرتجع مرة واحدة'); END;
