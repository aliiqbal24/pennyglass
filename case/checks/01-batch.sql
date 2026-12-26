WITH totals AS (
    SELECT (SELECT sum(cents) FROM original) AS expected, sum(due) AS actual FROM plan
)
SELECT expected, actual FROM totals WHERE expected IS NOT actual;
