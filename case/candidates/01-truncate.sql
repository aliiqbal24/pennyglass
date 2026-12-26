-- Integer division loses the remainder.
CREATE TABLE plan AS
SELECT id, part, cents / 3 AS due
FROM invoices CROSS JOIN (SELECT 1 AS part UNION ALL SELECT 2 UNION ALL SELECT 3);
