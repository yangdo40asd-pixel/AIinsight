-- Optional additive migration for the database owner. Apply to the test schema first.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS turn_payload JSON NULL;
