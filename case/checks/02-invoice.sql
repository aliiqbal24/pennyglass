-- Report every mismatch, even if batch totals balance.
SELECT o.id, o.cents AS expected, SUM(p.due) AS actual
FROM original o LEFT JOIN plan p USING(id)
GROUP BY o.id HAVING expected IS NOT actual ORDER BY o.id;
