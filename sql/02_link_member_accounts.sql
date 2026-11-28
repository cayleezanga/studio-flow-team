-- Studio Flow: one-time upgrade for customer accounts.
-- Run AFTER the seven-table schema and Django's auth migrations.
-- Run in the SAME Neon project used by your live Studio Flow website.
-- Preserves existing members, reservations, and payment records.
-- This script is safe to run again; it does not create a new business table.
BEGIN;

ALTER TABLE members ADD COLUMN IF NOT EXISTS user_id INTEGER;

CREATE UNIQUE INDEX IF NOT EXISTS members_user_id_unique
    ON members (user_id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'members_user_id_fkey'
          AND conrelid = 'members'::regclass
    ) THEN
        ALTER TABLE members
            ADD CONSTRAINT members_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES auth_user(id)
            ON DELETE RESTRICT;
    END IF;
END $$;

COMMIT;

-- Verify: the new column should appear; existing user_id values stay NULL.
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'members'
  AND column_name = 'user_id';
