-- Adds the filename of each level. An official level's name and filename can differ, as filenames
-- can't contain some characters: the level "Storm 2: Neon Thunder" is in the file
-- "Storm 2 Neon Thunder.bytes". Until now, `name` held an official level's filename without the
-- `.bytes` extension, so that's what the filename is set from here. The populator then sets the
-- name the game shows on its next run.
--
-- Stop the populator and level processor before running this, and deploy the versions that set
-- and read `filename` after it: the previous populator can't add or update levels once `filename`
-- is NOT NULL.
BEGIN;

ALTER TABLE levels
ADD COLUMN filename character varying;

UPDATE levels
SET
    filename = w.raw_details ->> 'filename'
FROM
    workshop_level_details w
WHERE
    w.level_id = levels.id;

UPDATE levels
SET
    filename = name || '.bytes'
WHERE
    id NOT IN (
        SELECT
            level_id
        FROM
            workshop_level_details
    );

ALTER TABLE levels
ALTER COLUMN filename
SET NOT NULL;

COMMENT ON COLUMN levels.filename IS 'The level''s filename, including the `.bytes` extension. Leaderboard names are made from it rather than from the name. For official levels it''s usually the name plus `.bytes`, but not when the name has characters filenames can''t, as in "Storm 2: Neon Thunder" (`Storm 2 Neon Thunder.bytes`). For workshop levels it''s `filename` in `workshop_level_details.raw_details`.';

-- A view's `SELECT *` is expanded when the view is created, so the views are recreated to add the
-- new column.
CREATE OR REPLACE VIEW
    official_levels AS
SELECT
    *
FROM
    levels
WHERE
    id NOT IN (
        SELECT
            level_id
        FROM
            workshop_level_details
    );

CREATE OR REPLACE VIEW
    workshop_levels AS
SELECT
    *
FROM
    levels
WHERE
    id IN (
        SELECT
            level_id
        FROM
            workshop_level_details
    );

COMMIT;
