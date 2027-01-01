-- Leave every existing supplier unconfirmed; do not infer eligibility from registration.
ALTER TABLE suppliers ADD COLUMN vat_deductible INTEGER
  CHECK (vat_deductible IN (0, 1) AND vat_status = 'registered' OR vat_deductible IS NULL);
