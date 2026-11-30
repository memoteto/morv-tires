-- ربط تصرفات المعيب بمرتجع المورد: سطر المرتجع يشير إلى القطعة، والمستند يشير إلى المرتجع.
ALTER TABLE purchase_return_lines ADD COLUMN segment_id INTEGER REFERENCES defective_stock(id);
ALTER TABLE defective_disposals ADD COLUMN purchase_return_id INTEGER REFERENCES purchase_returns(id);
ALTER TABLE defective_disposal_lines ADD COLUMN purchase_return_line_id INTEGER REFERENCES purchase_return_lines(id);
