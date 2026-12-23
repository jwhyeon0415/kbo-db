DROP TABLE mart.team_woba, mart.woba_seasons, mart.woba_weights, mart.run_expectancy;
DROP VIEW statcast.v_plate_appearances, kbo.v_team_metrics;
DELETE FROM ops.load_runs WHERE pipeline = 'metrics';
ALTER TABLE ops.load_runs DROP CONSTRAINT load_runs_pipeline_check;
ALTER TABLE ops.load_runs ADD CONSTRAINT load_runs_pipeline_check CHECK (pipeline IN ('kbo', 'statcast', 'vendor_b'));
