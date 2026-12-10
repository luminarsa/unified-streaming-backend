-- Lumina 1Voucher encrypted customer-submission and admin-review migration.
-- Safe to execute repeatedly against the existing PostgreSQL database.

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS onevoucher_strikes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS terminated_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS onevoucher_payments (
    entry_uuid UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    subscription_id UUID NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    plan_id UUID NOT NULL REFERENCES plans(id) ON DELETE RESTRICT,
    payment_transaction_id UUID NOT NULL REFERENCES payment_transactions(id) ON DELETE CASCADE,
    voucher_id VARCHAR(64) NOT NULL UNIQUE,
    voucher_pin_encrypted TEXT,
    redemption_state VARCHAR(20) NOT NULL DEFAULT 'unredeemed',
    redemption_status VARCHAR(30) NOT NULL DEFAULT 'pending',
    provider_transaction_id VARCHAR(200),
    redeemed_amount NUMERIC(12, 2),
    currency VARCHAR(3) NOT NULL DEFAULT 'ZAR',
    failure_code VARCHAR(100),
    failure_message TEXT,
    admin_reviewed BOOLEAN NOT NULL DEFAULT FALSE,
    reviewed_by_admin_id UUID REFERENCES admin_accounts(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    admin_notes TEXT,
    strike_applied BOOLEAN NOT NULL DEFAULT FALSE,
    strike_reversed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Upgrade the earlier fingerprint-only table without deleting its history.
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS voucher_pin_encrypted TEXT;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS admin_reviewed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS reviewed_by_admin_id UUID REFERENCES admin_accounts(id) ON DELETE SET NULL;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS admin_notes TEXT;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS strike_applied BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE onevoucher_payments ADD COLUMN IF NOT EXISTS strike_reversed BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE onevoucher_payments DROP CONSTRAINT IF EXISTS check_onevoucher_redemption_status;
ALTER TABLE onevoucher_payments
    ADD CONSTRAINT check_onevoucher_redemption_status
    CHECK (redemption_status IN ('pending', 'successful', 'failed', 'invalidated'));

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_account_id ON onevoucher_payments(account_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_subscription_id ON onevoucher_payments(subscription_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_plan_id ON onevoucher_payments(plan_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_transaction_id ON onevoucher_payments(payment_transaction_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_review_queue
    ON onevoucher_payments(admin_reviewed, created_at);

-- Permanent voucher-use registry. Unlike onevoucher_payments, this table
-- deliberately has no cascading foreign keys: a voucher remains blocked even
-- if its original account, subscription, or payment record is later deleted.
CREATE TABLE IF NOT EXISTS onevoucher_voucher_registry (
    voucher_fingerprint VARCHAR(64) PRIMARY KEY,
    first_account_id UUID,
    first_subscription_id UUID,
    first_payment_transaction_id UUID,
    first_submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Preserve every fingerprint already collected by the existing submission
-- table when upgrading an installation.
INSERT INTO onevoucher_voucher_registry (
    voucher_fingerprint,
    first_account_id,
    first_subscription_id,
    first_payment_transaction_id,
    first_submitted_at
)
SELECT
    voucher_id,
    account_id,
    subscription_id,
    payment_transaction_id,
    created_at
FROM onevoucher_payments
ON CONFLICT (voucher_fingerprint) DO NOTHING;

CREATE INDEX IF NOT EXISTS ix_onevoucher_voucher_registry_account_id
    ON onevoucher_voucher_registry(first_account_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_voucher_registry_subscription_id
    ON onevoucher_voucher_registry(first_subscription_id);
CREATE INDEX IF NOT EXISTS ix_onevoucher_voucher_registry_transaction_id
    ON onevoucher_voucher_registry(first_payment_transaction_id);

CREATE OR REPLACE FUNCTION set_onevoucher_payments_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_onevoucher_payments_updated_at ON onevoucher_payments;
CREATE TRIGGER trg_onevoucher_payments_updated_at
BEFORE UPDATE ON onevoucher_payments
FOR EACH ROW EXECUTE FUNCTION set_onevoucher_payments_updated_at();
