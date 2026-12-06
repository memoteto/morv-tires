-- Optional transactional email address and explicit address-bound consent.
ALTER TABLE customers ADD COLUMN email TEXT NOT NULL DEFAULT '';
ALTER TABLE customers ADD COLUMN email_ok INTEGER NOT NULL DEFAULT 0
  CHECK (email_ok IN (0, 1) AND (email_ok = 0 OR length(email) > 0));
ALTER TABLE suppliers ADD COLUMN email TEXT NOT NULL DEFAULT '';
ALTER TABLE suppliers ADD COLUMN email_ok INTEGER NOT NULL DEFAULT 0
  CHECK (email_ok IN (0, 1) AND (email_ok = 0 OR length(email) > 0));
