-- Per-item stock history reads one item's layers; without a plain item index SQLite may scan every item's history.
CREATE INDEX cost_layers_item ON cost_layers(item_id);
