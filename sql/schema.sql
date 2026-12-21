-- Схема таблиць оперативного дашборду МІВТ / ДМВВТ (eis-portal-github)

CREATE TABLE IF NOT EXISTS public.sar_metrics (
    id BIGSERIAL PRIMARY KEY,
    reference_date DATE NOT NULL DEFAULT CURRENT_DATE,
    ministry TEXT NOT NULL DEFAULT 'Міністерство з відновлення, інфраструктури та транспорту України',
    department TEXT NOT NULL DEFAULT 'Департамент морського та внутрішнього водного транспорту',
    distress_24h INTEGER NOT NULL DEFAULT 0,
    distress_ytd INTEGER NOT NULL DEFAULT 0,
    ops_24h INTEGER NOT NULL DEFAULT 0,
    ops_ytd INTEGER NOT NULL DEFAULT 0,
    rescued_24h INTEGER NOT NULL DEFAULT 0,
    rescued_ytd INTEGER NOT NULL DEFAULT 0,
    escort_24h INTEGER NOT NULL DEFAULT 0,
    escort_ytd INTEGER NOT NULL DEFAULT 0,
    safety_24h INTEGER NOT NULL DEFAULT 0,
    safety_ytd INTEGER NOT NULL DEFAULT 0,
    units_on_duty INTEGER NOT NULL DEFAULT 0,
    units_total INTEGER NOT NULL DEFAULT 18,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.operating_ports (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    locode TEXT NOT NULL,
    status_type TEXT NOT NULL DEFAULT 'unrestricted',
    status_label TEXT NOT NULL DEFAULT 'Без обмежень',
    format_work TEXT NOT NULL DEFAULT 'Цілодобово (24/7)',
    berths_active TEXT NOT NULL DEFAULT '0 / 0',
    draft_max TEXT NOT NULL DEFAULT '—',
    note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.channels_status (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    short_desc TEXT NOT NULL DEFAULT '',
    status_type TEXT NOT NULL DEFAULT 'open',
    status_label TEXT NOT NULL DEFAULT 'Відкрито',
    max_draft TEXT NOT NULL DEFAULT '—',
    mode TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.seaports (
    locode TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    basin TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    status_label TEXT NOT NULL DEFAULT 'Відкритий',
    facilities_count INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.port_facilities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    port_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    status_label TEXT NOT NULL DEFAULT 'Відкритий',
    security_level TEXT NOT NULL DEFAULT 'MARSEC 1',
    act_code TEXT NOT NULL DEFAULT '',
    act_valid BOOLEAN NOT NULL DEFAULT TRUE,
    plan_status TEXT NOT NULL DEFAULT 'active',
    plan_label TEXT NOT NULL DEFAULT 'Діючий',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.sar_units (
    id BIGSERIAL PRIMARY KEY,
    unit_name TEXT NOT NULL,
    base_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'На чергуванні',
    readiness TEXT NOT NULL DEFAULT 'Готовність 30 хв',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.sar_kpi_events (
    id BIGSERIAL PRIMARY KEY,
    kpi_key TEXT NOT NULL,
    kpi_title TEXT NOT NULL DEFAULT '',
    event_time TEXT NOT NULL DEFAULT '',
    vessel TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    action_text TEXT NOT NULL DEFAULT '',
    status_label TEXT NOT NULL DEFAULT 'Виконано',
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.vessel_breakdown (
    id BIGSERIAL PRIMARY KEY,
    category TEXT NOT NULL,
    total_vessels INTEGER NOT NULL DEFAULT 0,
    issc_issued INTEGER NOT NULL DEFAULT 0,
    flag_state TEXT NOT NULL DEFAULT 'Україна',
    note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.convention_vessels (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    imo_number TEXT,
    flag_state TEXT NOT NULL DEFAULT 'Україна',
    cert_expiry TEXT,
    conclusion TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
DECLARE
    tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'sar_metrics',
        'operating_ports',
        'channels_status',
        'seaports',
        'port_facilities',
        'sar_units',
        'sar_kpi_events',
        'vessel_breakdown',
        'convention_vessels'
    ]
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS "Public read access" ON public.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY "Public read access" ON public.%I FOR SELECT TO anon, authenticated USING (true);',
            tbl
        );
    END LOOP;
END
$$;
