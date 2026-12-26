PRAGMA temp_store=MEMORY;
-- Independent oracle. Highest change stamp wins, then most recently appended.
CREATE TEMP TABLE expected AS
SELECT tenant, local_id, value FROM events e
WHERE NOT EXISTS (
  SELECT 1 FROM events newer WHERE newer.tenant=e.tenant AND newer.local_id=e.local_id
  AND (newer.changed, newer.rowid) > (e.changed,e.rowid)
);
