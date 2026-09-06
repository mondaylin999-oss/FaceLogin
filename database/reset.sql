-- ===========================================================================
--  FaceLogin -- DESTRUCTIVE reset
--
--  !!  THIS DELETES EVERY ACCOUNT, EVERY FACE EMBEDDING AND EVERY LOG ENTRY.
--  !!  There is no undo. Take a backup first:
--  !!      pg_dump -U postgres face_login > face_login_backup.sql
--
--  You almost never need this. To upgrade an existing database, use
--  database/migrate_existing.sql, which keeps all your data.
--
--  Use this only when you deliberately want a clean slate -- for example
--  before recording a demo, or after experimenting with the schema.
--
--  After running it, run database/schema.sql to recreate the tables.
-- ===========================================================================

BEGIN;

DROP TABLE IF EXISTS login_logs CASCADE;
DROP TABLE IF EXISTS face_data  CASCADE;
DROP TABLE IF EXISTS users      CASCADE;

-- Alembic's bookkeeping table, if you used flask db upgrade.
DROP TABLE IF EXISTS alembic_version CASCADE;

COMMIT;

SELECT 'All FaceLogin tables dropped. Now run database/schema.sql.' AS status;
