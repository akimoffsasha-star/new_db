-- Трекер відновлення інфраструктури (ДМВВТ)
-- Виконати у SQL Editor ОСНОВНОГО проєкту Supabase (bwbbchtyrjuapmgffwnb). Скрипт можна запускати повторно.
-- УВАГА: дашборд публічний (GitHub Pages), тому не вносіть сюди службову, режимну або персональну інформацію.

CREATE TABLE IF NOT EXISTS public.recovery_projects (
    id                BIGSERIAL PRIMARY KEY,
    code              TEXT UNIQUE,                                   -- внутрішній код, напр. REC-ODS-001
    name              TEXT NOT NULL,                                 -- назва об'єкта / проєкту
    port_locode       TEXT,                                          -- UN/LOCODE порту (UAODS, UAIZM ...), якщо застосовно
    location          TEXT NOT NULL DEFAULT '',                      -- порт, канал, шлюз, ділянка ВВШ
    object_type       TEXT NOT NULL DEFAULT 'other'
        CHECK (object_type IN ('berth','terminal','channel','lock','bridge','navaid','power','road_rail','dredging','vessel','other')),
    damage_level      TEXT NOT NULL DEFAULT 'unknown'
        CHECK (damage_level IN ('unknown','minor','moderate','severe','destroyed')),
    status            TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('assessment','planned','tender','in_progress','completed','paused','cancelled')),
    priority          SMALLINT NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 3),   -- 1 — найвищий
    progress_pct      SMALLINT NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
    budget_uah        NUMERIC(16,2) CHECK (budget_uah IS NULL OR budget_uah >= 0),    -- кошторис, грн
    spent_uah         NUMERIC(16,2) CHECK (spent_uah  IS NULL OR spent_uah  >= 0),    -- освоєно, грн
    funding_source    TEXT NOT NULL DEFAULT '',                       -- державний бюджет, донор, концесія, власні кошти
    contractor        TEXT NOT NULL DEFAULT '',
    responsible_unit  TEXT NOT NULL DEFAULT '',                      -- АМПУ, Укрводшлях, Департамент ...
    damaged_on        DATE,                                          -- дата пошкодження
    start_date        DATE,
    planned_end       DATE,
    actual_end        DATE,
    prozorro_id       TEXT NOT NULL DEFAULT '',                      -- ID тендера / посилання на Prozorro чи DREAM
    note              TEXT NOT NULL DEFAULT '',
    is_public         BOOLEAN NOT NULL DEFAULT TRUE,                 -- FALSE — не віддавати на дашборд
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT recovery_dates_ok CHECK (planned_end IS NULL OR start_date IS NULL OR planned_end >= start_date),
    CONSTRAINT recovery_spent_le_budget CHECK (budget_uah IS NULL OR spent_uah IS NULL OR spent_uah <= budget_uah * 1.5)
);

CREATE INDEX IF NOT EXISTS recovery_projects_status_idx   ON public.recovery_projects (status, priority);
CREATE INDEX IF NOT EXISTS recovery_projects_port_idx     ON public.recovery_projects (port_locode);
CREATE INDEX IF NOT EXISTS recovery_projects_end_idx      ON public.recovery_projects (planned_end) WHERE status NOT IN ('completed','cancelled');

-- автоматичне оновлення updated_at
CREATE OR REPLACE FUNCTION public.recovery_set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := NOW();
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_recovery_projects_updated ON public.recovery_projects;
CREATE TRIGGER trg_recovery_projects_updated
    BEFORE UPDATE ON public.recovery_projects
    FOR EACH ROW EXECUTE FUNCTION public.recovery_set_updated_at();

-- Права: читання — anon (лише публічні рядки через RLS), запис — тільки service_role (обходить RLS)
ALTER TABLE public.recovery_projects ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS recovery_projects_read_public ON public.recovery_projects;
CREATE POLICY recovery_projects_read_public ON public.recovery_projects
    FOR SELECT TO anon, authenticated USING (is_public);

GRANT USAGE ON SCHEMA public TO anon, authenticated;
GRANT SELECT ON public.recovery_projects TO anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.recovery_projects FROM anon, authenticated;
GRANT ALL ON public.recovery_projects TO service_role;
GRANT USAGE, SELECT ON SEQUENCE public.recovery_projects_id_seq TO service_role;

-- Зведення для дашборду (по статусах і в цілому)
CREATE OR REPLACE VIEW public.v_recovery_summary AS
SELECT
    COUNT(*)                                                         AS total,
    COUNT(*) FILTER (WHERE status = 'completed')                     AS completed,
    COUNT(*) FILTER (WHERE status = 'in_progress')                   AS in_progress,
    COUNT(*) FILTER (WHERE status IN ('assessment','planned','tender')) AS preparing,
    COUNT(*) FILTER (WHERE status = 'paused')                        AS paused,
    COUNT(*) FILTER (WHERE status NOT IN ('completed','cancelled')
                       AND planned_end < CURRENT_DATE)               AS overdue,
    COALESCE(SUM(budget_uah) FILTER (WHERE status <> 'cancelled'), 0) AS budget_uah,
    COALESCE(SUM(spent_uah)  FILTER (WHERE status <> 'cancelled'), 0) AS spent_uah,
    ROUND(AVG(progress_pct) FILTER (WHERE status <> 'cancelled'), 1)  AS avg_progress_pct
FROM public.recovery_projects
WHERE is_public;

ALTER VIEW public.v_recovery_summary SET (security_invoker = false);
GRANT SELECT ON public.v_recovery_summary TO anon, authenticated, service_role;

-- Приклад внесення (замініть на реальні дані; НЕ запускайте з вигаданими значеннями):
-- INSERT INTO public.recovery_projects
--   (code, name, port_locode, location, object_type, damage_level, status, priority, progress_pct,
--    budget_uah, spent_uah, funding_source, contractor, responsible_unit, damaged_on, start_date, planned_end)
-- VALUES
--   ('REC-XXX-001', 'Назва об''єкта', 'UAODS', 'Одеський МТП, причал №…', 'berth', 'severe', 'in_progress', 1, 35,
--    0, 0, 'Державний бюджет', 'Підрядник', 'АМПУ', '2026-01-01', '2026-03-01', '2026-12-31');
