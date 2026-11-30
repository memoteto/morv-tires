-- P07 stage 3: the NRV writedown released with each cost allocation (positive on consumption, negative on return).
-- The allocation row is already immutable, so the release recorded here is permanent and path-independent.

ALTER TABLE cost_allocations ADD COLUMN writedown_released INTEGER NOT NULL DEFAULT 0
  CHECK ((cost >= 0 AND writedown_released >= 0 AND writedown_released <= cost)
      OR (cost < 0 AND writedown_released <= 0 AND writedown_released >= cost));
