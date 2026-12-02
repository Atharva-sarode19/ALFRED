-- Reminders that ALFRED should also say aloud (the browser speaks them with the existing TTS endpoint).
-- Existing rows stay silent: only notifications created as spoken reminders set this.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS speak BOOLEAN NOT NULL DEFAULT FALSE;
