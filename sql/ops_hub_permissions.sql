-- 1. Права на існуючі в'юхи ops_hub (АМПУ інциденти та черги каналів)
GRANT USAGE ON SCHEMA ops_hub TO anon, authenticated, service_role;
GRANT SELECT ON ops_hub.v_canal_queues TO anon, authenticated, service_role;
GRANT SELECT ON ops_hub.v_ampu_incidents TO anon, authenticated, service_role;

ALTER VIEW ops_hub.v_ampu_incidents SET (security_invoker = false);
ALTER VIEW ops_hub.v_canal_queues SET (security_invoker = false);

-- 2. Відкриваємо звіти КП «МПРС» з Ops-Reporting (щоб тягнулися свіжі дати після 14.12)
CREATE OR REPLACE VIEW ops_hub.v_mprs_indicators AS
SELECT * FROM ops_reporting.mprs_indicators;

CREATE OR REPLACE VIEW ops_hub.v_operational_reports AS
SELECT * FROM ops_reporting.operational_reports;

GRANT SELECT ON ops_hub.v_mprs_indicators TO anon, authenticated, service_role;
GRANT SELECT ON ops_hub.v_operational_reports TO anon, authenticated, service_role;
ALTER VIEW ops_hub.v_mprs_indicators SET (security_invoker = false);
ALTER VIEW ops_hub.v_operational_reports SET (security_invoker = false);
