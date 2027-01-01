-- Add the stand-alone accessory item kind and its two ledger accounts.
CREATE TABLE items_v77 (
  id              INTEGER PRIMARY KEY,
  kind            TEXT NOT NULL CHECK (kind IN ('tire', 'battery', 'accessory', 'service')),
  code            TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(trim(code)) > 0),
  barcode         TEXT UNIQUE CHECK (barcode IS NULL OR length(barcode) >= 4),
  name            TEXT NOT NULL CHECK (length(trim(name)) > 0),
  name_norm       TEXT NOT NULL,
  brand           TEXT,
  model           TEXT,
  price_retail    INTEGER NOT NULL CHECK (price_retail > 0),
  price_wholesale INTEGER NOT NULL CHECK (price_wholesale > 0),
  price_super     INTEGER NOT NULL CHECK (price_super > 0),
  min_qty         INTEGER NOT NULL DEFAULT 0 CHECK (min_qty >= 0),
  notes           TEXT,
  active          INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  updated_at      TEXT,
  tax_treatment   TEXT NOT NULL DEFAULT 'standard' CHECK (tax_treatment IN ('standard', 'exempt', 'zero')),
  tax_rate        INTEGER CHECK (tax_rate IS NULL OR tax_rate >= 0)
);
INSERT INTO items_v77 (id, kind, code, barcode, name, name_norm, brand, model, price_retail, price_wholesale,
                       price_super, min_qty, notes, active, created_at, updated_at, tax_treatment, tax_rate)
  SELECT id, kind, code, barcode, name, name_norm, brand, model, price_retail, price_wholesale,
         price_super, min_qty, notes, active, created_at, updated_at, tax_treatment, tax_rate FROM items;
DROP TABLE items;
ALTER TABLE items_v77 RENAME TO items;
CREATE INDEX items_name_norm ON items(name_norm);
CREATE INDEX items_kind ON items(kind, active);

CREATE TABLE item_fields_v77 (
  kind       TEXT NOT NULL CHECK (kind IN ('common', 'tire', 'battery', 'accessory', 'service')),
  key        TEXT NOT NULL,
  label      TEXT NOT NULL,
  example    TEXT,
  ftype      TEXT NOT NULL CHECK (ftype IN ('text', 'num', 'sel', 'bool', 'size')),
  options    TEXT,
  show       INTEGER NOT NULL DEFAULT 1 CHECK (show IN (0, 1)),
  required   INTEGER NOT NULL DEFAULT 0 CHECK (required IN (0, 1)),
  print      INTEGER NOT NULL DEFAULT 0 CHECK (print IN (0, 1)),
  filter     INTEGER NOT NULL DEFAULT 0 CHECK (filter IN (0, 1)),
  builtin    INTEGER NOT NULL DEFAULT 0 CHECK (builtin IN (0, 1)),
  sort_order INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (kind, key)
);
INSERT INTO item_fields_v77 SELECT kind, key, label, example, ftype, options, show, required, print, filter,
                                   builtin, sort_order FROM item_fields;
DROP TABLE item_fields;
ALTER TABLE item_fields_v77 RENAME TO item_fields;

INSERT INTO accounts (code, name, parent_code, kind, normal_side, postable) VALUES
  ('4160', 'مبيعات الإكسسوارات', '41', 'revenue', 'credit', 1),
  ('5170', 'تكلفة الإكسسوارات المباعة', '51', 'expense', 'debit', 1);
UPDATE accounts SET name = 'مخزون البضاعة' WHERE code = '1410';
