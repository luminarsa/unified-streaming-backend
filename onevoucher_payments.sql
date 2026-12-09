-- Lumina 1Voucher payment-attempt table.
-- Run this once against the same PostgreSQL database used by the backend.

CREATE TABLE IF NOT EXISTS onevoucher_payments (
    entry_uuid UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    account_id UUID NOT NULL
        REFERENCES accounts(id) ON DELETE CASCADE,

    subscription_id UUID NOT NULL
        REFERENCES subscriptions(id) ON DELETE RESTRICT,

    plan_id UUID NOT NULL
        REFERENCES plans(id) ON DELETE RESTRICT,

    payment_transaction_id UUID NOT NULL
        REFERENCES payment_transactions(id) ON DELETE RESTRICT,

    -- SHA-256 fingerprint of the PIN. The raw 16-digit PIN is never stored.
    voucher_id VARCHAR(64) NOT NULL UNIQUE,

    redemption_state VARCHAR(20) NOT NULL DEFAULT 'unredeemed',
    redemption_status VARCHAR(20) NOT NULL DEFAULT 'pending',

    provider_transaction_id VARCHAR(200),
    redeemed_amount NUMERIC(12, 2),
    currency VARCHAR(3) NOT NULL DEFAULT 'ZAR',

    failure_code VARCHAR(100),
    failure_message TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT check_onevoucher_redemption_state
        CHECK (redemption_state IN ('redeemed', 'unredeemed')),

    CONSTRAINT check_onevoucher_redemption_status
        CHECK (redemption_status IN ('pending', 'successful', 'failed')),

    CONSTRAINT check_onevoucher_redeemed_amount
        CHECK (redeemed_amount IS NULL OR redeemed_amount >= 0),

    CONSTRAINT check_onevoucher_currency_zar
        CHECK (currency = 'ZAR')
);

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_account_id
    ON onevoucher_payments(account_id);

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_subscription_id
    ON onevoucher_payments(subscription_id);

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_plan_id
    ON onevoucher_payments(plan_id);

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_transaction_id
    ON onevoucher_payments(payment_transaction_id);

CREATE INDEX IF NOT EXISTS ix_onevoucher_payments_voucher_id
    ON onevoucher_payments(voucher_id);

-- Keep updated_at correct for updates made outside SQLAlchemy too.
CREATE OR REPLACE FUNCTION set_onevoucher_payments_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_onevoucher_payments_updated_at
    ON onevoucher_payments;

CREATE TRIGGER trg_onevoucher_payments_updated_at
BEFORE UPDATE ON onevoucher_payments
FOR EACH ROW
EXECUTE FUNCTION set_onevoucher_payments_updated_at();
