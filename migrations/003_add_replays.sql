-- Adds the Steam file IDs of replays, and the URLs the replays of the top leaderboard entries can be
-- downloaded from, which `distance-db-replay-processor` looks up.
--
-- Deploy a DistanceSteamDataServer that provides replay IDs first. Stop the populator before running
-- this, and deploy the version that sets `replay_ugc_id` after it: the previous populator can't store
-- leaderboard entries once the column is added. The next populator run stores every leaderboard again
-- to set the IDs.
BEGIN;

ALTER TABLE sprint_leaderboard_entries
ADD COLUMN replay_ugc_id character varying;

ALTER TABLE challenge_leaderboard_entries
ADD COLUMN replay_ugc_id character varying;

ALTER TABLE stunt_leaderboard_entries
ADD COLUMN replay_ugc_id character varying;

COMMENT ON COLUMN sprint_leaderboard_entries.replay_ugc_id IS 'Steam''s ID of the replay file (its UGC ID). NULL if the entry has no replay. It''s text since it can be too large for a bigint.';

COMMENT ON COLUMN challenge_leaderboard_entries.replay_ugc_id IS 'Steam''s ID of the replay file (its UGC ID). NULL if the entry has no replay. It''s text since it can be too large for a bigint.';

COMMENT ON COLUMN stunt_leaderboard_entries.replay_ugc_id IS 'Steam''s ID of the replay file (its UGC ID). NULL if the entry has no replay. It''s text since it can be too large for a bigint.';

CREATE TABLE
    replay_files (
        ugc_id character varying PRIMARY KEY,
        url character varying,
        file_name character varying,
        file_size bigint,
        looked_up_at timestamp with time zone NOT NULL,
        error character varying,
        retry_at timestamp with time zone,
        CHECK (num_nonnulls(url, error) = 1),
        CHECK (num_nulls(error, retry_at) IN (0, 2))
    );

COMMENT ON TABLE replay_files IS 'Where replays can be downloaded from. Only the replays of the top entries of each leaderboard are looked up. Rows of replays that are no longer in the top are kept.';

COMMENT ON COLUMN replay_files.ugc_id IS 'Steam''s ID of the replay file, as in `replay_ugc_id` of the leaderboard entries.';

COMMENT ON COLUMN replay_files.url IS 'URL of the replay in the game''s `.bytes` format, on Steam''s servers. It ends with the SHA-1 of the file. NULL if the lookup failed.';

COMMENT ON COLUMN replay_files.file_name IS 'Name the game gave the file when uploading it, which is the name of the leaderboard.';

COMMENT ON COLUMN replay_files.file_size IS 'Size of the file in bytes.';

COMMENT ON COLUMN replay_files.looked_up_at IS 'When the replay was last looked up.';

COMMENT ON COLUMN replay_files.error IS 'Whether Steam does not have the replay, or the lookup failed. NULL if it succeeded.';

COMMENT ON COLUMN replay_files.retry_at IS 'When the replay will be looked up again, after a lookup failed.';

CREATE VIEW
    top_replays AS
SELECT
    e.mode,
    e.level_id,
    e.rank,
    e.steam_id,
    e.time,
    e.score,
    f.ugc_id,
    f.url,
    f.file_name,
    f.file_size
FROM
    (
        SELECT
            'sprint' AS mode,
            level_id,
            rank,
            steam_id,
            time,
            NULL::integer AS score,
            replay_ugc_id
        FROM
            sprint_leaderboard_entries
        UNION ALL
        SELECT
            'challenge' AS mode,
            level_id,
            rank,
            steam_id,
            time,
            NULL::integer AS score,
            replay_ugc_id
        FROM
            challenge_leaderboard_entries
        UNION ALL
        SELECT
            'stunt' AS mode,
            level_id,
            rank,
            steam_id,
            NULL::integer AS time,
            score,
            replay_ugc_id
        FROM
            stunt_leaderboard_entries
    ) e
    JOIN replay_files f ON f.ugc_id = e.replay_ugc_id
WHERE
    f.url IS NOT NULL;

COMMENT ON VIEW top_replays IS 'Replays of the top entries of each leaderboard, with the URLs to download them from. Replays that are no longer in the top can be included, so filter on rank.';

GRANT
SELECT
    ON replay_files,
    top_replays TO reader;

COMMIT;
