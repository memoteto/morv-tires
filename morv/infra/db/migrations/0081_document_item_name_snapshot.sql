-- 0081: the item name a posted document line carried when it was posted; no backfill, old lines stay NULL.
-- Readers fall back to the live item name only where the snapshot is NULL; posted rows are never edited.
ALTER TABLE sale_lines ADD COLUMN item_name TEXT;
ALTER TABLE purchase_lines ADD COLUMN item_name TEXT;
ALTER TABLE sale_return_lines ADD COLUMN item_name TEXT;
ALTER TABLE purchase_return_lines ADD COLUMN item_name TEXT;
