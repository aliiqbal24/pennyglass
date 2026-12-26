-- Private, connection-local reference, captured in the live process.
PRAGMA temp_store=MEMORY;
CREATE TEMP TABLE original AS SELECT * FROM invoices;
