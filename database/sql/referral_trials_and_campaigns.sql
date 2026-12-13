-- Lumina referral trials, campaign attribution and registration uniqueness.
-- Safe to rerun. Review duplicate existing phone/email values before applying.

BEGIN;

ALTER TABLE creator_referral_codes
    ADD COLUMN IF NOT EXISTS trial_days INTEGER NOT NULL DEFAULT 3;

ALTER TABLE accounts
    ADD COLUMN IF NOT EXISTS campaign_source_identifier VARCHAR(100);
CREATE INDEX IF NOT EXISTS ix_accounts_campaign_source_identifier
    ON accounts(campaign_source_identifier);

CREATE TABLE IF NOT EXISTS campaign_referral_passes (
    id UUID PRIMARY KEY,
    pass_code VARCHAR(30) NOT NULL UNIQUE,
    source_identifier VARCHAR(100) NOT NULL UNIQUE,
    campaign_name VARCHAR(120) NOT NULL,
    trial_days INTEGER NOT NULL DEFAULT 3 CHECK (trial_days >= 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    expires_at TIMESTAMPTZ,
    max_uses INTEGER CHECK (max_uses IS NULL OR max_uses > 0),
    uses_count INTEGER NOT NULL DEFAULT 0 CHECK (uses_count >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS referral_trials (
    id UUID PRIMARY KEY,
    account_id UUID NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    referral_code_used VARCHAR(30) NOT NULL,
    campaign_source_identifier VARCHAR(100),
    trial_days INTEGER NOT NULL CHECK (trial_days > 0),
    started_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','active','expired','converted','revoked')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        (status = 'pending' AND started_at IS NULL AND expires_at IS NULL)
        OR (status <> 'pending' AND started_at IS NOT NULL AND expires_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS ix_referral_trials_status_expiry
    ON referral_trials(status, expires_at);
CREATE INDEX IF NOT EXISTS ix_referral_trials_source
    ON referral_trials(campaign_source_identifier);

-- Canonicalize existing phone values before enforcing global uniqueness.
-- South African local 0XXXXXXXXX and 0027XXXXXXXXX forms become +27XXXXXXXXX.
UPDATE accounts
SET phone_number = CASE
    WHEN regexp_replace(phone_number, '[^0-9]', '', 'g') ~ '^0[1-9][0-9]{8}
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_email_lower
    ON accounts (LOWER(BTRIM(email)));
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_phone_number
    ON accounts (phone_number)
    WHERE phone_number IS NOT NULL AND BTRIM(phone_number) <> '';

COMMIT;

        THEN '+27' || substring(regexp_replace(phone_number, '[^0-9]', '', 'g') FROM 2)
    WHEN regexp_replace(phone_number, '[^0-9]', '', 'g') ~ '^0027[1-9][0-9]{8}
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_email_lower
    ON accounts (LOWER(BTRIM(email)));
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_phone_number
    ON accounts (phone_number)
    WHERE phone_number IS NOT NULL AND BTRIM(phone_number) <> '';

COMMIT;

        THEN '+' || substring(regexp_replace(phone_number, '[^0-9]', '', 'g') FROM 3)
    WHEN phone_number LIKE '+%'
        THEN '+' || regexp_replace(phone_number, '[^0-9]', '', 'g')
    ELSE phone_number
END
WHERE phone_number IS NOT NULL AND BTRIM(phone_number) <> '';

-- Existing emails are already unique case-sensitively; this closes the
-- case-variant gap. Phone values are globally unique when supplied.
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_email_lower
    ON accounts (LOWER(BTRIM(email)));
CREATE UNIQUE INDEX IF NOT EXISTS uq_accounts_phone_number
    ON accounts (phone_number)
    WHERE phone_number IS NOT NULL AND BTRIM(phone_number) <> '';

COMMIT;
