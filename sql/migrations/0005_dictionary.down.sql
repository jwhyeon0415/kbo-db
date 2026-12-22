DO $do$
DECLARE r record;
BEGIN
    FOR r IN
        SELECT format('COMMENT ON %s %I.%I IS NULL', CASE c.relkind WHEN 'v' THEN 'VIEW' ELSE 'TABLE' END, n.nspname, c.relname) AS run
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('kbo', 'statcast', 'ops', 'vendor_b', 'mart', 'public') AND c.relkind IN ('r', 'p', 'v')
          AND obj_description(c.oid, 'pg_class') IS NOT NULL
        UNION ALL
        SELECT format('COMMENT ON COLUMN %I.%I.%I IS NULL', n.nspname, c.relname, a.attname)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE n.nspname IN ('kbo', 'statcast', 'ops', 'vendor_b', 'mart', 'public') AND c.relkind IN ('r', 'p', 'v')
          AND a.attnum > 0 AND NOT a.attisdropped AND col_description(c.oid, a.attnum) IS NOT NULL
    LOOP
        EXECUTE r.run;
    END LOOP;
END
$do$;
ALTER TABLE statcast.loaded_days DROP COLUMN rules;
