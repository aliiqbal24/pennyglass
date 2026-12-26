SELECT tenant,local_id,count(*) AS copies FROM current GROUP BY tenant,local_id HAVING copies!=1;
