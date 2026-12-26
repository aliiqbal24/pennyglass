CREATE TABLE current AS
SELECT tenant,local_id,value FROM (
 SELECT *, row_number() OVER (PARTITION BY tenant,local_id ORDER BY changed DESC, rowid ASC) AS pos
 FROM events
) WHERE pos=1;
