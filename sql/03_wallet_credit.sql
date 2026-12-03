-- Studio Flow one-time wallet upgrade (run AFTER 02_link_member_accounts.sql).
-- No new business tables; demo-only credit. Existing balances/data are retained.
-- Back up database first. Run ONLY in Studio Flow Neon, NOT Scarlet Roasters.
BEGIN;

-- Existing members receive $100 on first upgrade. New members start at $100.
ALTER TABLE members
    ADD COLUMN IF NOT EXISTS wallet_balance NUMERIC(8,2) DEFAULT 100.00;
UPDATE members SET wallet_balance = 100.00 WHERE wallet_balance IS NULL;
ALTER TABLE members ALTER COLUMN wallet_balance SET DEFAULT 100.00;
ALTER TABLE members ALTER COLUMN wallet_balance SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.members'::regclass
          AND conname = 'members_wallet_balance_nonnegative'
    ) THEN
        ALTER TABLE members ADD CONSTRAINT members_wallet_balance_nonnegative
            CHECK (wallet_balance >= 0);
    END IF;
END $$;

-- 'Wallet' is a demo payment method (no external processor).
-- Preserve other existing payment method values, change only the CHECK rule.
DO $$
DECLARE old_check RECORD;
BEGIN
    FOR old_check IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'public.payments'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%payment_method%'
    LOOP
        EXECUTE format('ALTER TABLE public.payments DROP CONSTRAINT %I', old_check.conname);
    END LOOP;
    ALTER TABLE public.payments ADD CONSTRAINT payments_payment_method_allowed
        CHECK (payment_method IS NULL OR payment_method IN ('Card', 'Cash', 'Other', 'Wallet'));
END $$;

COMMIT;

-- Verification (read-only):
SELECT member_id, email, wallet_balance FROM members ORDER BY member_id LIMIT 10;
SELECT conname, pg_get_constraintdef(oid)
FROM pg_constraint WHERE conrelid = 'public.members'::regclass
  AND conname = 'members_wallet_balance_nonnegative';
