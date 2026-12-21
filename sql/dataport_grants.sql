-- Виконайте у SQL Editor проєкту DataPort/VDM (ogopbpmxpxjzvzktxder),
-- якщо хочете, щоб статистика DataPort оновлювалась без service_role ключа:
GRANT USAGE ON SCHEMA public TO anon, authenticated;
GRANT SELECT ON public.v_cargo_analytics TO anon, authenticated;
GRANT SELECT ON public.v_port_vessels TO anon, authenticated;
GRANT SELECT ON public.fact_corridors_cargo TO anon, authenticated;
GRANT SELECT ON public.fact_corridors_vessels TO anon, authenticated;
GRANT SELECT ON public.fact_corridors_attacks TO anon, authenticated;
GRANT SELECT ON public.dataport_cache_meta TO anon, authenticated;
