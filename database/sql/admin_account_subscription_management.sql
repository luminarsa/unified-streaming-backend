-- Admin account subscription management.
-- Stores an optional voucher reference on an administrator-created subscription.
-- Safe to execute repeatedly.
ALTER TABLE subscriptions
    ADD COLUMN IF NOT EXISTS voucher_id VARCHAR(64);
