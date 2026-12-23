-- 0079: one optional item field for the country of a brand, and a clearer label for the origin field.
INSERT INTO item_fields (kind, key, label, example, ftype, options, show, required, print, filter, builtin, sort_order)
SELECT 'common', 'brand_country', 'بلد العلامة', 'اليابان', 'text', NULL, 1, 0, 0, 0, 0,
       COALESCE(max(sort_order), 0) + 1
FROM item_fields WHERE kind = 'common';
-- Only the untouched default label changes; stored values and a label the owner edited stay as they are.
UPDATE item_fields SET label = 'بلد التصنيع', example = 'تايلاند'
WHERE kind = 'common' AND key = 'origin' AND label = 'بلد المنشأ';
