-- Add selected marketing platforms and audience metrics to creator applications.
-- Run once against the Lumina PostgreSQL database after the Creator Programme migration.

BEGIN;

CREATE TABLE IF NOT EXISTS creator_application_marketing_channels (
    id UUID PRIMARY KEY,
    application_id UUID NOT NULL
        REFERENCES creator_applications(id) ON DELETE CASCADE,
    platform VARCHAR(20) NOT NULL
        CHECK (platform IN ('tiktok','facebook','instagram','twitch','kick')),
    platform_username VARCHAR(100) NOT NULL,
    followers INTEGER NOT NULL CHECK (followers >= 0),
    CONSTRAINT uq_creator_application_marketing_platform
        UNIQUE (application_id, platform)
);

CREATE INDEX IF NOT EXISTS ix_creator_application_marketing_channels_application_id
    ON creator_application_marketing_channels(application_id);

COMMIT;
