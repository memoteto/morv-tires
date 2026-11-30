-- بيع المعيب: ربط تصرف البيع بالفاتورة وسطر التصرف بسطر الفاتورة. لا تغيير على بيانات قائمة.
ALTER TABLE defective_disposals ADD COLUMN sale_id INTEGER REFERENCES sales(id);
ALTER TABLE defective_disposal_lines ADD COLUMN sale_line_id INTEGER REFERENCES sale_lines(id);
CREATE INDEX defective_disposal_lines_sale_line ON defective_disposal_lines(sale_line_id);
