-- Incremental schema for affiliate performance milestone bonuses.
-- Safe to run on the existing Creator Programme database.

BEGIN;

CREATE TABLE IF NOT EXISTS creator_milestone_bonuses (
    id UUID PRIMARY KEY,
    creator_id UUID NOT NULL REFERENCES creator_profiles(id) ON DELETE RESTRICT,
    milestone_count INTEGER NOT NULL
        CHECK (milestone_count IN (50, 200, 500)),
    amount_zar NUMERIC(12,2) NOT NULL CHECK (amount_zar > 0),
    status VARCHAR(20) NOT NULL DEFAULT 'unclaimed'
        CHECK (status IN ('unclaimed', 'available', 'reserved', 'paid', 'offset', 'reversed', 'superseded')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    claimed_at TIMESTAMPTZ,
    paid_at TIMESTAMPTZ,
    reversed_at TIMESTAMPTZ,
    reversal_reason TEXT,
    CONSTRAINT uq_creator_milestone_bonus UNIQUE (creator_id, milestone_count)
);
CREATE INDEX IF NOT EXISTS ix_creator_milestone_bonuses_creator_id
    ON creator_milestone_bonuses(creator_id);
-- Keep this migration safe if an earlier version of the bonus table was created.
ALTER TABLE creator_milestone_bonuses
    ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;

ALTER TABLE creator_milestone_bonuses
    DROP CONSTRAINT IF EXISTS creator_milestone_bonuses_status_check;
ALTER TABLE creator_milestone_bonuses
    DROP CONSTRAINT IF EXISTS ck_creator_milestone_status;
ALTER TABLE creator_milestone_bonuses
    ADD CONSTRAINT ck_creator_milestone_status
    CHECK (status IN ('unclaimed', 'available', 'reserved', 'paid', 'offset', 'reversed', 'superseded'));

ALTER TABLE creator_payout_allocations
    ALTER COLUMN commission_entry_id DROP NOT NULL;

ALTER TABLE creator_payout_allocations
    ADD COLUMN IF NOT EXISTS bonus_entry_id UUID
        REFERENCES creator_milestone_bonuses(id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_creator_payout_allocation_bonus_entry
    ON creator_payout_allocations(bonus_entry_id)
    WHERE bonus_entry_id IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_creator_payout_allocation_one_source'
    ) THEN
        ALTER TABLE creator_payout_allocations
            ADD CONSTRAINT ck_creator_payout_allocation_one_source
            CHECK (
                (commission_entry_id IS NOT NULL AND bonus_entry_id IS NULL)
                OR
                (commission_entry_id IS NULL AND bonus_entry_id IS NOT NULL)
            );
    END IF;
END $$;

COMMIT;
