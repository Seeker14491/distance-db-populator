-- Replaces the hash indexes on the `steam_id` of leaderboard entries with B-tree ones. Each player has
-- many entries, which a B-tree stores in much less space, and it can also be used to count the entries
-- of every player.
--
-- Nothing needs to be stopped to run this. Each table is done in its own transaction, so that it can't
-- deadlock with the populator. The populator may have to wait while an index is created, and queries
-- while the old one is dropped.
BEGIN;

CREATE INDEX new_steam_id_idx ON sprint_leaderboard_entries (steam_id);

DROP INDEX sprint_leaderboard_entries_steam_id_idx;

ALTER INDEX new_steam_id_idx
RENAME TO sprint_leaderboard_entries_steam_id_idx;

COMMIT;

BEGIN;

CREATE INDEX new_steam_id_idx ON challenge_leaderboard_entries (steam_id);

DROP INDEX challenge_leaderboard_entries_steam_id_idx;

ALTER INDEX new_steam_id_idx
RENAME TO challenge_leaderboard_entries_steam_id_idx;

COMMIT;

BEGIN;

CREATE INDEX new_steam_id_idx ON stunt_leaderboard_entries (steam_id);

DROP INDEX stunt_leaderboard_entries_steam_id_idx;

ALTER INDEX new_steam_id_idx
RENAME TO stunt_leaderboard_entries_steam_id_idx;

COMMIT;
