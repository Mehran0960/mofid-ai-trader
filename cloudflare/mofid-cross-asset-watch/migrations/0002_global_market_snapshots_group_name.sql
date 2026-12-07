-- D1 migration 0002: persist the asset class for each global quote.
-- Applied to the existing mofid-equity-shadow database on 2026-12-07.
ALTER TABLE global_market_snapshots ADD COLUMN group_name TEXT;
