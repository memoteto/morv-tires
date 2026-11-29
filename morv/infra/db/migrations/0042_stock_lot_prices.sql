-- Optional sale prices per batch; an absent price falls back to the item's own price, so no row is backfilled.
-- Lots stay immutable (cost and quantities untouched); these prices are editable and never reach FIFO layers.
CREATE TABLE stock_lot_prices (
  lot_id          INTEGER PRIMARY KEY REFERENCES stock_lots(id),
  price_retail    INTEGER CHECK (price_retail IS NULL OR price_retail > 0),
  price_wholesale INTEGER CHECK (price_wholesale IS NULL OR price_wholesale > 0),
  price_super     INTEGER CHECK (price_super IS NULL OR price_super > 0),
  user_id         INTEGER REFERENCES users(id),
  updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
  CHECK (price_retail IS NOT NULL OR price_wholesale IS NOT NULL OR price_super IS NOT NULL)
);
