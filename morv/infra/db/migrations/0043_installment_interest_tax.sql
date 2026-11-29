-- Interest VAT snapshot on a contract: nullable, so contracts made without it carry no trace of it.
-- Columns are written once at posting (contracts are immutable) and describe how the tax was computed.
ALTER TABLE installment_contracts ADD COLUMN tax_method TEXT
  CHECK (tax_method IS NULL OR tax_method IN ('before_tax', 'after_tax'));
ALTER TABLE installment_contracts ADD COLUMN tax_reference_bp INTEGER CHECK (tax_reference_bp IS NULL OR tax_reference_bp > 0);
ALTER TABLE installment_contracts ADD COLUMN tax_reference_date TEXT
  CHECK (tax_reference_date IS NULL OR tax_reference_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]');
ALTER TABLE installment_contracts ADD COLUMN tax_rate_bp INTEGER CHECK (tax_rate_bp IS NULL OR tax_rate_bp > 0);
ALTER TABLE installment_contracts ADD COLUMN tax_base INTEGER CHECK (tax_base IS NULL OR tax_base > 0);
ALTER TABLE installment_contracts ADD COLUMN tax_reference_interest INTEGER
  CHECK (tax_reference_interest IS NULL OR tax_reference_interest >= 0);
ALTER TABLE installment_contracts ADD COLUMN tax_taxable_interest INTEGER
  CHECK (tax_taxable_interest IS NULL OR tax_taxable_interest >= 0);
ALTER TABLE installment_contracts ADD COLUMN tax_amount INTEGER CHECK (tax_amount IS NULL OR tax_amount >= 0);
ALTER TABLE installment_contracts ADD COLUMN tax_pay_method TEXT
  CHECK (tax_pay_method IS NULL OR tax_pay_method IN ('cash', 'card', 'transfer', 'wallet'));

CREATE TRIGGER installment_contracts_tax_shape BEFORE INSERT ON installment_contracts
WHEN NEW.tax_method IS NOT NULL OR NEW.tax_amount IS NOT NULL OR NEW.tax_reference_bp IS NOT NULL
  OR NEW.tax_reference_date IS NOT NULL OR NEW.tax_rate_bp IS NOT NULL OR NEW.tax_base IS NOT NULL
  OR NEW.tax_reference_interest IS NOT NULL OR NEW.tax_taxable_interest IS NOT NULL OR NEW.tax_pay_method IS NOT NULL
BEGIN
  SELECT RAISE(ABORT, 'ضريبة الفوائد: بيانات الحساب ناقصة أو غير متسقة')
  WHERE NEW.tax_method IS NULL OR NEW.tax_amount IS NULL OR NEW.tax_reference_bp IS NULL
     OR NEW.tax_reference_date IS NULL OR NEW.tax_rate_bp IS NULL OR NEW.tax_base IS NULL
     OR NEW.tax_reference_interest IS NULL OR NEW.tax_taxable_interest IS NULL
     OR NEW.tax_taxable_interest <> max(0, NEW.markup - NEW.tax_reference_interest)
     OR (NEW.tax_amount > 0 AND NEW.tax_pay_method IS NULL);
END;
