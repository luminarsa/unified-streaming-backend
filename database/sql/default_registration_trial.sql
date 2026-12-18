-- Make referral code attribution optional: every registration now receives
-- the default three-day trial, even when no promo code is supplied.
-- Safe to rerun.
BEGIN;

ALTER TABLE referral_trials
    ALTER COLUMN referral_code_used DROP NOT NULL;

COMMIT;
