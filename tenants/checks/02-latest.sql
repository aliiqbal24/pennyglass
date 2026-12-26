SELECT e.tenant,e.local_id,e.value AS expected,c.value AS actual
FROM expected e JOIN current c USING(tenant,local_id)
WHERE c.value IS NOT e.value;
