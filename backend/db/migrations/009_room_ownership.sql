-- Unassigned historical rooms have no proven owner. Do not assign them on first access.
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS owner_id VARCHAR;
CREATE INDEX IF NOT EXISTS ix_rooms_owner_id ON rooms (owner_id);
