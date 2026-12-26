CREATE TABLE events(tenant TEXT, local_id INTEGER, value TEXT, changed INTEGER) STRICT;
INSERT INTO events VALUES
 ('blue',1,'Luna',100),('amber',1,'Copper',120),
 ('blue',2,'Rain',130),('amber',2,'Dawn',125),
 ('blue',1,'Moon',115),('amber',2,'Gold',140),
 ('blue',3,'Sea',135),('blue',3,'Sky',135);
