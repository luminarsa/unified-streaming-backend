-- Run once in Neon/Beekeeper using the same PostgreSQL role as Lumina.
-- This sets the current editor session and the role's default for future sessions.
SET TIME ZONE 'Africa/Johannesburg';
ALTER ROLE CURRENT_USER SET timezone TO 'Africa/Johannesburg';

-- The current connection should now report Africa/Johannesburg.
SHOW timezone;
