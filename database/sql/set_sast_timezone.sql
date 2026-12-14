-- Run once in the Neon/Beekeeper SQL editor using the same PostgreSQL
-- role that Lumina uses. New sessions for this role will default to SAST.
ALTER ROLE CURRENT_USER SET timezone TO 'Africa/Johannesburg';

-- Verify the setting in a NEW database connection after reconnecting.
SHOW timezone;
