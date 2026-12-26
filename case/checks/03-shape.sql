SELECT p.id FROM plan p LEFT JOIN original o USING(id)
GROUP BY p.id HAVING count(o.id) != 3 OR count(DISTINCT part) != 3
  OR min(part) != 1 OR max(part) != 3 OR max(due)-min(due)>1 OR sum(typeof(due)!='integer')>0;
