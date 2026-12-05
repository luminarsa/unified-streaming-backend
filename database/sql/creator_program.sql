-- Lumina Creator Programme supporting schema
-- Run once against the existing Lumina PostgreSQL database.
-- This script does not delete or rewrite existing account/payment data.

BEGIN;

CREATE TABLE IF NOT EXISTS creator_applications (
    id UUID PRIMARY KEY,
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    display_name VARCHAR(120) NOT NULL,
    promotion_description TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected','withdrawn')),
    reviewed_by_account_id UUID REFERENCES accounts(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    review_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_creator_applications_account_id ON creator_applications(account_id);
CREATE INDEX IF NOT EXISTS ix_creator_applications_status ON creator_applications(status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_creator_pending_application ON creator_applications(account_id) WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS creator_profiles (
    id UUID PRIMARY KEY,
    account_id UUID NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    status VARCHAR(20) NOT NULL DEFAULT 'approved'
        CHECK (status IN ('approved','suspended','terminated')),
    approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    suspended_at TIMESTAMPTZ,
    terminated_at TIMESTAMPTZ,
    debt_balance_zar NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (debt_balance_zar >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_creator_profiles_account_id ON creator_profiles(account_id);

CREATE TABLE IF NOT EXISTS creator_referral_codes (
    id UUID PRIMARY KEY,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE CASCADE,
    code VARCHAR(30) NOT NULL UNIQUE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deactivated_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_creator_referral_codes_creator_id ON creator_referral_codes(creator_id);

CREATE TABLE IF NOT EXISTS referral_attributions (
    id UUID PRIMARY KEY,
    referred_account_id UUID NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE RESTRICT,
    referral_code_id UUID NOT NULL REFERENCES creator_referral_codes(id) ON DELETE RESTRICT,
    attributed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    risk_flag BOOLEAN NOT NULL DEFAULT FALSE,
    risk_reason VARCHAR(200)
);
CREATE INDEX IF NOT EXISTS ix_referral_attributions_referred_account_id ON referral_attributions(referred_account_id);
CREATE INDEX IF NOT EXISTS ix_referral_attributions_creator_id ON referral_attributions(creator_id);

CREATE TABLE IF NOT EXISTS creator_commission_ledger (
    id UUID PRIMARY KEY,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE RESTRICT,
    referred_account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
    referral_attribution_id UUID NOT NULL REFERENCES referral_attributions(id) ON DELETE RESTRICT,
    payment_transaction_id UUID UNIQUE REFERENCES payment_transactions(id) ON DELETE RESTRICT,
    cycle_number INTEGER NOT NULL CHECK (cycle_number BETWEEN 1 AND 3),
    commission_rate NUMERIC(6,4) NOT NULL CHECK (commission_rate BETWEEN 0 AND 1),
    captured_amount NUMERIC(12,2) NOT NULL CHECK (captured_amount >= 0),
    commission_amount NUMERIC(12,2) NOT NULL CHECK (commission_amount >= 0),
    currency VARCHAR(3) NOT NULL,
    fx_rate_to_zar NUMERIC(18,8) CHECK (fx_rate_to_zar > 0),
    commission_amount_zar NUMERIC(12,2) CHECK (commission_amount_zar >= 0),
    status VARCHAR(20) NOT NULL DEFAULT 'available'
        CHECK (status IN ('pending','available','reserved','paid','reversed','offset')),
    reversal_of_id UUID REFERENCES creator_commission_ledger(id) ON DELETE RESTRICT,
    description VARCHAR(250),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_creator_commission_ledger_creator_id ON creator_commission_ledger(creator_id);
CREATE INDEX IF NOT EXISTS ix_creator_commission_ledger_referred_account_id ON creator_commission_ledger(referred_account_id);
CREATE INDEX IF NOT EXISTS ix_creator_commission_ledger_status ON creator_commission_ledger(status);

CREATE TABLE IF NOT EXISTS creator_benefit_periods (
    id UUID PRIMARY KEY,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE CASCADE,
    subscription_id UUID REFERENCES subscriptions(id) ON DELETE SET NULL,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL CHECK (period_end > period_start),
    qualifying_referrals INTEGER NOT NULL DEFAULT 0 CHECK (qualifying_referrals >= 0),
    renewed BOOLEAN NOT NULL DEFAULT FALSE,
    processed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (creator_id, period_start)
);
CREATE INDEX IF NOT EXISTS ix_creator_benefit_periods_creator_id ON creator_benefit_periods(creator_id);

CREATE TABLE IF NOT EXISTS creator_payout_batches (
    id UUID PRIMARY KEY,
    batch_key VARCHAR(80) NOT NULL UNIQUE,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'prepared'
        CHECK (status IN ('prepared','exported','completed','cancelled')),
    usd_to_zar_rate NUMERIC(18,8) NOT NULL CHECK (usd_to_zar_rate > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    exported_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS creator_payout_items (
    id UUID PRIMARY KEY,
    batch_id UUID NOT NULL REFERENCES creator_payout_batches(id) ON DELETE CASCADE,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE RESTRICT,
    amount NUMERIC(12,2) NOT NULL CHECK (amount >= 100),
    currency VARCHAR(3) NOT NULL,
    payout_method VARCHAR(30),
    payout_reference VARCHAR(200),
    failure_reason TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved','paid','failed','cancelled')),
    paid_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (batch_id, creator_id, currency)
);
CREATE INDEX IF NOT EXISTS ix_creator_payout_items_batch_id ON creator_payout_items(batch_id);
CREATE INDEX IF NOT EXISTS ix_creator_payout_items_creator_id ON creator_payout_items(creator_id);

CREATE TABLE IF NOT EXISTS creator_payout_allocations (
    id UUID PRIMARY KEY,
    payout_item_id UUID NOT NULL REFERENCES creator_payout_items(id) ON DELETE CASCADE,
    commission_entry_id UUID NOT NULL UNIQUE REFERENCES creator_commission_ledger(id) ON DELETE RESTRICT,
    amount NUMERIC(12,2) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_creator_payout_allocations_payout_item_id ON creator_payout_allocations(payout_item_id);

CREATE TABLE IF NOT EXISTS creator_payout_profiles (
    id UUID PRIMARY KEY,
    creator_id UUID NOT NULL UNIQUE REFERENCES creator_profiles(id) ON DELETE CASCADE,
    payout_method VARCHAR(30) NOT NULL CHECK (payout_method IN ('payshap','capitec','eft')),
    account_holder_name VARCHAR(160) NOT NULL,
    bank_name VARCHAR(100),
    account_number_encrypted TEXT,
    branch_code VARCHAR(20),
    payshap_phone_encrypted TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS creator_audit_logs (
    id UUID PRIMARY KEY,
    creator_id UUID REFERENCES creator_profiles(id) ON DELETE SET NULL,
    account_id UUID REFERENCES accounts(id) ON DELETE SET NULL,
    action VARCHAR(80) NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_creator_audit_logs_creator_id ON creator_audit_logs(creator_id);
CREATE INDEX IF NOT EXISTS ix_creator_audit_logs_account_id ON creator_audit_logs(account_id);

ALTER TABLE accounts ALTER COLUMN referral_code_used TYPE VARCHAR(30);

ALTER TABLE payment_transactions
    ADD COLUMN IF NOT EXISTS gross_amount NUMERIC(12,2),
    ADD COLUMN IF NOT EXISTS discount_amount NUMERIC(12,2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS referral_attribution_id UUID REFERENCES referral_attributions(id) ON DELETE SET NULL;

COMMIT;
