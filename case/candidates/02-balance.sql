-- Typical reconciliation shortcut. Make the total match at batch level.
-- This incorrectly transfers pennies between customers.
CREATE TABLE plan AS
WITH base AS (
    SELECT id, part, cents / 3 AS due
    FROM invoices CROSS JOIN (SELECT 1 AS part UNION ALL SELECT 2 UNION ALL SELECT 3)
), drift AS (
    SELECT (SELECT sum(cents) FROM invoices)-sum(due) AS residual FROM base
)
SELECT id, part, due + (row_number() OVER (ORDER BY id,part) <= residual) AS due
FROM base CROSS JOIN drift;
