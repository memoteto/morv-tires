-- Interest VAT can be collected at signing or spread over the instalments; the choice is fixed in the contract.
-- rows.amount stays principal + markup (EIR reads it), so the tax sits beside it and is due together with it.
ALTER TABLE installment_contracts ADD COLUMN tax_collection TEXT
  CHECK (tax_collection IS NULL OR tax_collection IN ('upfront', 'monthly'));
ALTER TABLE installment_rows ADD COLUMN tax INTEGER NOT NULL DEFAULT 0 CHECK (tax >= 0);

DROP TRIGGER installment_contracts_tax_shape;
CREATE TRIGGER installment_contracts_tax_shape BEFORE INSERT ON installment_contracts
WHEN NEW.tax_method IS NOT NULL OR NEW.tax_amount IS NOT NULL OR NEW.tax_reference_bp IS NOT NULL
  OR NEW.tax_reference_date IS NOT NULL OR NEW.tax_rate_bp IS NOT NULL OR NEW.tax_base IS NOT NULL
  OR NEW.tax_reference_interest IS NOT NULL OR NEW.tax_taxable_interest IS NOT NULL OR NEW.tax_pay_method IS NOT NULL
  OR NEW.tax_collection IS NOT NULL
BEGIN
  SELECT RAISE(ABORT, 'ضريبة الفوائد: بيانات الحساب ناقصة أو غير متسقة')
  WHERE NEW.tax_method IS NULL OR NEW.tax_amount IS NULL OR NEW.tax_reference_bp IS NULL
     OR NEW.tax_reference_date IS NULL OR NEW.tax_rate_bp IS NULL OR NEW.tax_base IS NULL
     OR NEW.tax_reference_interest IS NULL OR NEW.tax_taxable_interest IS NULL OR NEW.tax_collection IS NULL
     OR NEW.tax_taxable_interest <> max(0, NEW.markup - NEW.tax_reference_interest)
     OR (NEW.tax_amount > 0 AND NEW.tax_collection = 'upfront' AND NEW.tax_pay_method IS NULL)
     OR (NEW.tax_collection = 'monthly' AND NEW.tax_pay_method IS NOT NULL);
END;

CREATE TRIGGER installment_rows_tax_shape BEFORE INSERT ON installment_rows
WHEN NEW.tax > 0
BEGIN
  SELECT RAISE(ABORT, 'ضريبة القسط تلزم عقدًا موزعًا الضريبة على الأقساط')
  WHERE coalesce((SELECT tax_collection FROM installment_contracts WHERE id = NEW.contract_id), '') <> 'monthly';
END;
