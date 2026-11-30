-- Migration 0045 (P07 stage 1): the two NRV accounts only; no table, column or data change.
-- 1490 is a contra-asset under 14 (credit balance); 5150 is an expense under 51.

INSERT INTO accounts (code, name, parent_code, kind, normal_side, postable) VALUES
  ('1490', 'مخصص هبوط قيمة المخزون',      '14', 'asset',   'credit', 1),
  ('5150', 'خسائر هبوط قيمة المخزون',     '51', 'expense', 'debit',  1);
