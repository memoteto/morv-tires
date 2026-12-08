-- Preserve the optional original document independently of posted financial fields.
CREATE TABLE purchase_originals (
  invoice_id INTEGER PRIMARY KEY REFERENCES purchase_invoices(id),
  filename TEXT NOT NULL CHECK (length(filename) BETWEEN 1 AND 180),
  media_type TEXT NOT NULL CHECK (media_type IN ('application/pdf','image/png','image/jpeg')),
  content BLOB NOT NULL CHECK (typeof(content)='blob' AND length(content) BETWEEN 1 AND 5242880),
  sha256 TEXT NOT NULL CHECK (length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
  user_id INTEGER NOT NULL REFERENCES users(id),
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
CREATE TRIGGER purchase_originals_no_update BEFORE UPDATE ON purchase_originals
BEGIN SELECT RAISE(ABORT, 'لا تعدل الفاتورة الأصلية المحفوظة'); END;
CREATE TRIGGER purchase_originals_no_delete BEFORE DELETE ON purchase_originals
BEGIN SELECT RAISE(ABORT, 'لا تحذف الفاتورة الأصلية المحفوظة'); END;
