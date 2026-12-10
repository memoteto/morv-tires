-- NULL identifies historical contracts without a saved clause snapshot.
ALTER TABLE installment_contracts ADD COLUMN contract_clauses TEXT;
