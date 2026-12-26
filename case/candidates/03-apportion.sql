-- Keep signed leftover cents on the invoice that earned them.
CREATE TABLE plan AS
SELECT id, part,
    cents / 3 + CASE WHEN part <= abs(cents % 3) THEN sign(cents) ELSE 0 END AS due
FROM invoices CROSS JOIN (SELECT 1 AS part UNION ALL SELECT 2 UNION ALL SELECT 3);
