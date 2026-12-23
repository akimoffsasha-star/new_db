from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

try:
    from zoneinfo import ZoneInfo

    KYIV_TZ = ZoneInfo("Europe/Kyiv")
except Exception:
    KYIV_TZ = timezone.utc

DEFAULT_MAIN_SUPABASE_URL = "https://bwbbchtyrjuapmgffwnb.supabase.co"
PAGE_SIZE = 1000


def _current_kyiv_date() -> str:
    return datetime.now(KYIV_TZ).strftime("%d.%m.%Y")


def _current_kyiv_timestamp() -> str:
    return datetime.now(KYIV_TZ).strftime("%d.%m.%Y %H:%M:%S")


def _current_iso_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_fallback_payload() -> dict[str, Any]:
    return {
        "reference_date": _current_kyiv_date(),
        "ministry": "Міністерство з відновлення, інфраструктури та транспорту України",
        "department": "Департамент морського та внутрішнього водного транспорту",
        "sar": {
            "distress24h": 0,
            "distressYtd": 0,
            "ops24h": 0,
            "opsYtd": 0,
            "rescued24h": 0,
            "rescuedYtd": 0,
            "escort24h": 0,
            "escortYtd": 0,
            "safety24h": 0,
            "safetyYtd": 0,
            "unitsOnDuty": 0,
            "unitsTotal": 1,
        },
        "vesselsSummary": {"total": 0, "isscIssued": 0},
        "operatingPorts": [],
        "channels": [],
        "allPortsRegistry": [],
        "portFacilities": [],
        "sarUnits": [],
        "sarKpiDetails": {},
        "vesselBreakdown": [],
        "portCargoStats": [],
        "vesselCallsByPort": [],
        "corridorStats": [],
        "canalQueues": [],
        "attacksLatest": None,
        "attacksRecent": [],
        "ampuIncidents": [],
        "dataportMeta": {},
    }


def _dedupe_by(items: list[dict[str, Any]], key_fn: Callable[[dict[str, Any]], str]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = key_fn(item).strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _map_deduped_rows(
    rows: list[dict[str, Any]],
    mapper: Callable[[dict[str, Any]], dict[str, Any]],
    key_fn: Callable[[dict[str, Any]], str],
) -> list[dict[str, Any]]:
    """Узгоджено перетворює рядки БД у форму дашборду та прибирає дублікати."""
    return _dedupe_by([mapper(row) for row in rows], key_fn)


def _classify_cluster(port_name: str, explicit_cluster: str | None = None) -> str:
    if explicit_cluster and explicit_cluster.strip():
        return explicit_cluster.strip()
    low = (port_name or "").lower()
    if re.search(r"(одес|чорномор|південн)", low):
        return "Велика Одеса"
    if re.search(r"(ізмаїл|рені|усть-дунайськ)", low):
        return "Дунайський кластер"
    return "Інші порти"


def validate_dashboard_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["Payload must be a JSON object."]

    required_keys = [
        "reference_date",
        "ministry",
        "department",
        "sar",
        "operatingPorts",
        "channels",
        "allPortsRegistry",
        "portFacilities",
        "sarUnits",
        "sarKpiDetails",
        "vesselBreakdown",
    ]
    for key in required_keys:
        if key not in payload:
            errors.append(f"Missing required key: {key}")

    sar = payload.get("sar")
    if not isinstance(sar, dict):
        errors.append("Field 'sar' must be an object.")
    else:
        on_duty = sar.get("unitsOnDuty", 0)
        total_units = sar.get("unitsTotal", 0)
        if not isinstance(on_duty, int) or not isinstance(total_units, int) or total_units <= 0:
            errors.append("SAR units must be positive integers.")
        elif on_duty < 0 or on_duty > total_units:
            errors.append("SAR unitsOnDuty must be between 0 and unitsTotal.")
        if sar.get("safety24h", 0) < 0 or sar.get("safetyYtd", 0) < 0:
            errors.append("SAR counters cannot be negative.")

    vs = payload.get("vesselsSummary")
    if vs is not None:
        if not isinstance(vs, dict):
            errors.append("vesselsSummary must be an object.")
        else:
            total_v = vs.get("total", 0)
            issc_v = vs.get("isscIssued", 0)
            if not isinstance(total_v, int) or not isinstance(issc_v, int) or total_v < 0 or issc_v < 0:
                errors.append("vesselsSummary counts must be non-negative integers.")
            elif total_v > 0 and issc_v > total_v:
                errors.append("vesselsSummary.isscIssued cannot exceed vesselsSummary.total.")

    for list_key in (
        "operatingPorts",
        "channels",
        "allPortsRegistry",
        "portFacilities",
        "sarUnits",
        "vesselBreakdown",
        "portCargoStats",
        "vesselCallsByPort",
        "corridorStats",
        "canalQueues",
        "attacksRecent",
        "ampuIncidents",
    ):
        if list_key in payload and not isinstance(payload[list_key], list):
            errors.append(f"Field '{list_key}' must be a list.")

    if "dataportMeta" in payload and not isinstance(payload["dataportMeta"], dict):
        errors.append("Field 'dataportMeta' must be an object.")

    return errors


def _build_headers(
    api_key: str,
    schema: str = "public",
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {
        "apikey": api_key,
        "Accept": "application/json",
    }
    if api_key.count(".") == 2:
        headers["Authorization"] = f"Bearer {api_key}"
    if schema and schema != "public":
        headers["Accept-Profile"] = schema
        headers["Content-Profile"] = schema
    if extra:
        headers.update(extra)
    return headers


def _fetch_table(
    supabase_url: str,
    api_key: str,
    table: str,
    order_by: str = "sort_order.asc",
    schema: str = "public",
    paginate: bool = True,
) -> list[dict[str, Any]]:
    base_url = f"{supabase_url.rstrip('/')}/rest/v1/{quote(table)}?select=*"
    if order_by:
        base_url += f"&order={quote(order_by)}"

    all_rows: list[dict[str, Any]] = []
    offset = 0

    while True:
        extra = {
            "Range-Unit": "items",
            "Range": f"{offset}-{offset + PAGE_SIZE - 1}",
        }
        req = Request(base_url, headers=_build_headers(api_key, schema=schema, extra=extra))
        try:
            with urlopen(req, timeout=25) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
                batch = parsed if isinstance(parsed, list) else []
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} fetching {schema}.{table}: {detail}") from exc

        all_rows.extend(batch)
        if not paginate or len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    return all_rows


def _try_fetch_optional_table(
    supabase_url: str,
    api_key: str,
    table: str,
    order_by: str = "id.asc",
    schema: str = "public",
) -> list[dict[str, Any]] | None:
    try:
        return _fetch_table(supabase_url, api_key, table, order_by=order_by, schema=schema)
    except Exception as exc:
        print(f"[WARN] Optional fetch {schema}.{table} skipped: {exc}")
        return None


def _try_call_rpc(
    supabase_url: str,
    api_key: str,
    rpc_name: str,
    schema: str = "ops_hub",
) -> Any | None:
    url = f"{supabase_url.rstrip('/')}/rest/v1/rpc/{quote(rpc_name)}"
    req = Request(
        url,
        data=b"{}",
        headers=_build_headers(api_key, schema=schema, extra={"Content-Type": "application/json"}),
        method="POST",
    )
    try:
        with urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _stamp_reference_date_in_db(main_url: str, service_key: str) -> bool:
    """Оновлює sar_metrics.reference_date на поточну київську дату (щоб у БД не лишалась стара дата)."""
    if not service_key:
        return False
    url = f"{main_url.rstrip('/')}/rest/v1/sar_metrics?id=eq.1"
    headers = _build_headers(
        service_key,
        extra={
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        },
    )
    body = {"reference_date": _current_kyiv_date()}
    req = Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="PATCH")
    try:
        with urlopen(req, timeout=20):
            return True
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"[WARN] Could not update sar_metrics.reference_date: HTTP {exc.code}: {detail}")
        return False
    except Exception as exc:
        print(f"[WARN] Could not update sar_metrics.reference_date: {exc}")
        return False


def _push_dataport_snapshot_to_ops_hub(
    main_url: str,
    service_key: str,
    ext_data: dict[str, Any],
) -> bool:
    url = f"{main_url.rstrip('/')}/rest/v1/dataport_snapshot?on_conflict=id"
    body = {
        "id": 1,
        "cargo_stats": ext_data.get("portCargoStats") or [],
        "vessel_calls": ext_data.get("vesselCallsByPort") or [],
        "corridor_by_port": ext_data.get("corridorStats") or [],
        "attacks_latest": ext_data.get("attacksLatest"),
        "attacks_recent": ext_data.get("attacksRecent") or [],
        "updated_at": _current_iso_timestamp(),
    }
    headers = _build_headers(
        service_key,
        schema="ops_hub",
        extra={
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )
    req = Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=20):
            return True
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"[WARN] Could not push ops_hub.dataport_snapshot: HTTP {exc.code}: {detail}")
        return False
    except Exception as exc:
        print(f"[WARN] Could not push ops_hub.dataport_snapshot: {exc}")
        return False


def _build_vessels_summary_and_breakdown(
    supabase_url: str,
    api_key: str,
    breakdown_rows: list[dict[str, Any]],
    fallback_summary: dict[str, Any],
    fallback_breakdown: list[dict[str, Any]],
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    conv_rows = _try_fetch_optional_table(supabase_url, api_key, "convention_vessels", "id.asc")
    if conv_rows:
        active_rows = _dedupe_by(
            [r for r in conv_rows if r.get("is_active") is not False],
            lambda r: str(r.get("name") or r.get("id") or ""),
        )
        if active_rows:
            total_v = len(active_rows)
            bad_tokens = ("недійсн", "анульов", "призупин", "відмов")
            issc_cnt = sum(
                1
                for r in active_rows
                if str(r.get("cert_expiry") or "").strip()
                and not any(bad in str(r.get("conclusion") or "").lower() for bad in bad_tokens)
            )
            return (
                {"total": total_v, "isscIssued": issc_cnt},
                [
                    {
                        "category": "Конвенційні судна під прапором України (реєстр PortSecurity / SOLAS гл. XI-2)",
                        "total": total_v,
                        "issc": issc_cnt,
                        "flag": "Україна",
                        "note": f"Активних записів у convention_vessels: {total_v} (із чинним свідоцтвом: {issc_cnt})",
                    }
                ],
            )

    clean_rows = _dedupe_by(
        breakdown_rows,
        lambda r: f"{r.get('category', '')}|{r.get('flag', '')}",
    )
    if clean_rows:
        total_v = sum(int(v["total"]) for v in clean_rows)
        total_issc = sum(int(v["issc"]) for v in clean_rows)
        if total_v > 0:
            return {"total": total_v, "isscIssued": total_issc}, clean_rows

    clean_fallback = [
        r for r in fallback_breakdown
        if "vessels_annual_stats" not in str(r.get("note") or "")
    ]
    return (
        {
            "total": int(fallback_summary.get("total", 0)),
            "isscIssued": int(fallback_summary.get("isscIssued", 0)),
        },
        _dedupe_by(clean_fallback, lambda r: f"{r.get('category', '')}|{r.get('flag', '')}"),
    )


def _is_grain_metric(metric_type: str) -> bool:
    mt = (metric_type or "").lower()
    return bool(re.search(r"(зерн|grain)", mt)) and not bool(re.search(r"(не\s*зерн|non.?grain|інш|other)", mt))


def _aggregate_dataport_direct(dp_url: str, dp_key: str) -> dict[str, Any]:
    """Читає останні та історичні зрізи з DataPort (з розбивкою по періодах YYYY-MM без змішування)."""
    out: dict[str, Any] = {}
    meta: dict[str, str] = {}

    cargo_rows = _try_fetch_optional_table(dp_url, dp_key, "v_cargo_analytics", "fact_id.asc")
    if cargo_rows is not None:
        agg: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
            lambda: {
                "latest_date": "",
                "total_kt": 0.0,
                "export_kt": 0.0,
                "import_kt": 0.0,
                "transit_kt": 0.0,
                "cabotage_kt": 0.0,
                "grain_kt": 0.0,
                "prev_year_kt": 0.0,
            }
        )
        max_cargo_date = ""
        for r in cargo_rows:
            unit = str(r.get("unit") or "тис. тонн")
            if "teu" in unit.lower():
                continue
            port = str(r.get("port_name") or "").strip()
            if not port:
                continue
            rdate = str(r.get("report_date") or "")[:10]
            if rdate > max_cargo_date:
                max_cargo_date = rdate
            cluster = _classify_cluster(port, r.get("cluster"))
            period = rdate[:7] if len(rdate) >= 7 else str(r.get("period_str") or "")
            vol = float(r.get("volume") or 0.0)
            prev_yr = float(r.get("volume_prev_year") or 0.0)
            direction = str(r.get("direction") or "").lower()
            grp = (str(r.get("group_level_1") or "") + " " + str(r.get("group_level_2") or "")).lower()

            bucket = agg[(port, cluster, period)]
            if rdate > bucket["latest_date"]:
                bucket["latest_date"] = rdate
            bucket["total_kt"] += vol
            bucket["prev_year_kt"] += prev_yr
            if "експорт" in direction:
                bucket["export_kt"] += vol
            elif "імпорт" in direction:
                bucket["import_kt"] += vol
            elif "транзит" in direction:
                bucket["transit_kt"] += vol
            elif "внутр" in direction:
                bucket["cabotage_kt"] += vol
            if "зерн" in grp or "хліб" in grp:
                bucket["grain_kt"] += vol

        stats = [
            {
                "port_name": k[0],
                "cluster_name": k[1],
                "period": k[2],
                "latest_date": v["latest_date"],
                **{mk: round(float(mv), 2) for mk, mv in v.items() if mk != "latest_date"},
            }
            for k, v in agg.items()
        ]
        stats.sort(key=lambda x: (x["period"], x["total_kt"]), reverse=True)
        out["portCargoStats"] = stats
        if max_cargo_date:
            meta["cargoLatestDate"] = max_cargo_date
        print(f"DataPort: aggregated {len(cargo_rows)} rows -> {len(stats)} portCargoStats slices (latest={max_cargo_date}).")

    v_rows = _try_fetch_optional_table(dp_url, dp_key, "v_port_vessels", "report_date.desc,port_name.asc")
    if v_rows is not None:
        v_agg: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
            lambda: {"vessels_count": 0, "latest_date": ""}
        )
        max_calls_date = ""
        for r in v_rows:
            port = str(r.get("port_name") or "").strip()
            if not port:
                continue
            rdate = str(r.get("report_date") or "")[:10]
            if rdate > max_calls_date:
                max_calls_date = rdate
            cluster = _classify_cluster(port, r.get("cluster"))
            period = rdate[:7] if len(rdate) >= 7 else str(r.get("period_str") or "")
            b = v_agg[(port, cluster, period)]
            b["vessels_count"] += int(r.get("vessels_count") or 0)
            if rdate > b["latest_date"]:
                b["latest_date"] = rdate

        calls = [
            {
                "port_name": k[0],
                "cluster_name": k[1],
                "period": k[2],
                "latest_date": v["latest_date"],
                "vessels_count": v["vessels_count"],
            }
            for k, v in v_agg.items()
        ]
        calls.sort(key=lambda x: (x["period"], x["vessels_count"]), reverse=True)
        out["vesselCallsByPort"] = calls
        if max_calls_date:
            meta["callsLatestDate"] = max_calls_date
        print(f"DataPort: aggregated {len(v_rows)} rows -> {len(calls)} vesselCallsByPort slices (latest={max_calls_date}).")

    cc_rows = _try_fetch_optional_table(dp_url, dp_key, "fact_corridors_cargo", "report_date.desc,port_name.asc")
    cv_rows = _try_fetch_optional_table(dp_url, dp_key, "fact_corridors_vessels", "report_date.desc,port_name.asc")
    if cc_rows is not None or cv_rows is not None:
        # Групуємо по (port_name, period), щоб не складати всі роки докупи!
        c_slices: dict[tuple[str, str], dict[str, Any]] = defaultdict(
            lambda: {"total_explicit": 0.0, "total_all": 0.0, "grain_kt": 0.0, "vessels_count": 0, "latest_date": ""}
        )
        max_corr_date = ""
        for r in cc_rows or []:
            port = str(r.get("port_name") or "").strip()
            if not port:
                continue
            rdate = str(r.get("report_date") or "")[:10]
            period = rdate[:7] if len(rdate) >= 7 else str(r.get("period_str") or "")
            if rdate > max_corr_date:
                max_corr_date = rdate
            b = c_slices[(port, period)]
            if rdate > b["latest_date"]:
                b["latest_date"] = rdate
            mt = str(r.get("metric_type") or "").lower()
            vol = float(r.get("volume") or 0.0)
            b["total_all"] += vol
            if re.search(r"(всього|total|загалом)", mt):
                b["total_explicit"] += vol
            if _is_grain_metric(mt):
                b["grain_kt"] += vol

        for r in cv_rows or []:
            port = str(r.get("port_name") or "").strip()
            if not port:
                continue
            rdate = str(r.get("report_date") or "")[:10]
            period = rdate[:7] if len(rdate) >= 7 else str(r.get("period_str") or "")
            if rdate > max_corr_date:
                max_corr_date = rdate
            b = c_slices[(port, period)]
            if rdate > b["latest_date"]:
                b["latest_date"] = rdate
            b["vessels_count"] += int(r.get("vessels_count") or 0)

        corr_list = []
        for (port, period), d in c_slices.items():
            tot = round(d["total_explicit"] if d["total_explicit"] > 0 else d["total_all"], 2)
            grn = round(d["grain_kt"], 2)
            vcnt = int(d["vessels_count"])
            if tot == 0 and vcnt == 0:
                continue
            corr_list.append(
                {
                    "port_name": port,
                    "period": period,
                    "latest_date": d["latest_date"],
                    "total_kt": tot,
                    "grain_kt": grn,
                    "non_grain_kt": round(max(0.0, tot - grn), 2),
                    "vessels_count": vcnt,
                }
            )
        corr_list.sort(key=lambda x: (x["period"], x["total_kt"]), reverse=True)
        out["corridorStats"] = corr_list
        if max_corr_date:
            meta["corridorLatestDate"] = max_corr_date
        print(f"DataPort: aggregated {len(corr_list)} corridorStats slices by period (latest={max_corr_date}).")

    atk_rows = _try_fetch_optional_table(dp_url, dp_key, "fact_corridors_attacks", "attack_date.desc")
    if atk_rows:
        out["attacksRecent"] = atk_rows[:200]
        out["attacksLatest"] = atk_rows[0]
        if atk_rows[0].get("attack_date"):
            meta["attacksLatestDate"] = str(atk_rows[0]["attack_date"])[:10]

    out["dataportMeta"] = meta
    return out


def _derive_dataport_meta(ext: dict[str, Any]) -> dict[str, str]:
    meta = dict(ext.get("dataportMeta") or {})
    if not meta.get("cargoLatestDate"):
        dates = [str(r.get("latest_date") or r.get("period") or "") for r in (ext.get("portCargoStats") or [])]
        dates = [d for d in dates if d]
        if dates:
            meta["cargoLatestDate"] = max(dates)
    if not meta.get("callsLatestDate"):
        dates = [str(r.get("latest_date") or r.get("period") or "") for r in (ext.get("vesselCallsByPort") or [])]
        dates = [d for d in dates if d]
        if dates:
            meta["callsLatestDate"] = max(dates)
    if not meta.get("corridorLatestDate"):
        dates = [str(r.get("latest_date") or r.get("period") or "") for r in (ext.get("corridorStats") or [])]
        dates = [d for d in dates if d]
        if dates:
            meta["corridorLatestDate"] = max(dates)
    if not meta.get("attacksLatestDate") and isinstance(ext.get("attacksLatest"), dict):
        ad = str(ext["attacksLatest"].get("attack_date") or ext["attacksLatest"].get("event_date") or "")[:10]
        if ad:
            meta["attacksLatestDate"] = ad
    return meta


def _fetch_ops_hub_view(main_url: str, key: str, view: str) -> tuple[list[dict[str, Any]] | None, str]:
    """Читає в'юху ops_hub (дані з Ops-Reporting). Повертає (рядки, "") або (None, причина)."""
    try:
        return _fetch_table(main_url, key, view, order_by="", schema="ops_hub"), ""
    except Exception as exc:
        msg = str(exc)
        if "HTTP 406" in msg or "PGRST106" in msg:
            msg = ("Схема ops_hub не відкрита в API Supabase: Settings → API → Exposed schemas "
                   "додайте ops_hub. " + msg)
        print(f"[WARN] ops_hub.{view} не прочитано: {msg}")
        return None, msg[:400]


def _collect_extended_integrations(
    main_url: str,
    main_key: str,
    main_service_key: str,
    fallback: dict[str, Any],
) -> dict[str, Any]:
    ext: dict[str, Any] = {
        "portCargoStats": fallback.get("portCargoStats", []),
        "vesselCallsByPort": fallback.get("vesselCallsByPort", []),
        "corridorStats": fallback.get("corridorStats", []),
        "canalQueues": fallback.get("canalQueues", []),
        "attacksLatest": fallback.get("attacksLatest"),
        "attacksRecent": fallback.get("attacksRecent", []),
        "ampuIncidents": fallback.get("ampuIncidents", []),
        "dataportMeta": fallback.get("dataportMeta", {}),
    }

    # Дані Ops-Reporting (бюлетень АМПУ) через в'юхи ops_hub. Статус кожного джерела — у JSON,
    # щоб дашборд показував причину, якщо синхронізація не спрацювала (а не мовчки старий знімок).
    ops_sources: list[dict[str, Any]] = []
    ops_key = main_service_key or main_key
    if main_url and ops_key:
        for view, target in (("v_canal_queues", "canalQueues"), ("v_ampu_incidents", "ampuIncidents")):
            rows, err = _fetch_ops_hub_view(main_url, ops_key, view)
            if rows is None:
                ops_sources.append({"table": f"ops_hub.{view}", "ok": False, "rows": 0, "note": err})
            else:
                ext[target] = rows
                ops_sources.append({
                    "table": f"ops_hub.{view}", "ok": True, "rows": len(rows),
                    "note": "Завантажено з Ops-Reporting" if rows else "Немає записів у в'юсі (перевірте бюлетень АМПУ)",
                })
    else:
        for view in ("v_canal_queues", "v_ampu_incidents"):
            ops_sources.append({"table": f"ops_hub.{view}", "ok": False, "rows": 0,
                                "note": "Немає підключення до Supabase (показано збережений знімок)"})
    ext["opsReportingSync"] = {"at": _current_kyiv_timestamp(), "sources": ops_sources}

    dp_url = os.environ.get("DATAPORT_SUPABASE_URL", "").strip()
    dp_key = (
        os.environ.get("DATAPORT_SUPABASE_SERVICE_ROLE_KEY", "").strip()
        or os.environ.get("DATAPORT_SUPABASE_ANON_KEY", "").strip()
    )
    if dp_url and dp_key:
        dp_data = _aggregate_dataport_direct(dp_url, dp_key)
        ext.update(dp_data)
        ext["dataportMeta"] = _derive_dataport_meta(ext)
        if main_url and main_service_key and dp_data:
            if _push_dataport_snapshot_to_ops_hub(main_url, main_service_key, ext):
                print("OK: pushed DataPort snapshot to ops_hub.dataport_snapshot.")
        return ext

    if main_url and main_key:
        cargo = _try_call_rpc(main_url, main_key, "get_port_cargo_summary", schema="ops_hub")
        if isinstance(cargo, list) and cargo:
            ext["portCargoStats"] = cargo

        calls = _try_call_rpc(main_url, main_key, "get_vessel_calls_summary", schema="ops_hub")
        if isinstance(calls, list) and calls:
            ext["vesselCallsByPort"] = calls

        corr_atk = _try_call_rpc(main_url, main_key, "get_corridor_and_attacks_summary", schema="ops_hub")
        if isinstance(corr_atk, dict):
            if isinstance(corr_atk.get("corridor_by_port"), list) and corr_atk["corridor_by_port"]:
                ext["corridorStats"] = corr_atk["corridor_by_port"]
            if corr_atk.get("attacks_latest") is not None:
                ext["attacksLatest"] = corr_atk["attacks_latest"]
            if isinstance(corr_atk.get("attacks_recent"), list) and corr_atk["attacks_recent"]:
                ext["attacksRecent"] = corr_atk["attacks_recent"]

    ext["dataportMeta"] = _derive_dataport_meta(ext)
    return ext


def build_payload_from_supabase(
    supabase_url: str,
    api_key: str,
    service_key: str,
    fallback: dict[str, Any],
) -> dict[str, Any]:
    metrics_rows = _fetch_table(supabase_url, api_key, "sar_metrics", "id.asc")
    if not metrics_rows:
        raise RuntimeError("Table sar_metrics returned no rows.")
    m = metrics_rows[0]

    op_ports = _map_deduped_rows(
        _fetch_table(supabase_url, api_key, "operating_ports", "sort_order.asc"),
        lambda r: {
            "id": r["id"],
            "name": r["name"],
            "locode": r["locode"],
            "statusType": r["status_type"],
            "statusLabel": r["status_label"],
            "format": r["format_work"],
            "berthsActive": r["berths_active"],
            "draftMax": r["draft_max"],
            "note": r["note"],
        },
        lambda p: str(p.get("id") or p.get("locode") or p.get("name") or ""),
    )

    ch_rows = _map_deduped_rows(
        _fetch_table(supabase_url, api_key, "channels_status", "sort_order.asc"),
        lambda r: {
            "id": r["id"],
            "name": r["name"],
            "shortDesc": r["short_desc"],
            "statusType": r["status_type"],
            "statusLabel": r["status_label"],
            "maxDraft": r["max_draft"],
            "mode": r["mode"],
            "details": r["details"],
        },
        lambda c: str(c.get("id") or c.get("name") or ""),
    )

    ports_reg = _map_deduped_rows(
        _fetch_table(supabase_url, api_key, "seaports", "sort_order.asc"),
        lambda r: {
            "name": r["name"],
            "locode": r["locode"],
            "basin": r["basin"],
            "status": r["status"],
            "statusLabel": r["status_label"],
            "facilities": int(r["facilities_count"]),
            "note": r["note"],
        },
        lambda p: str(p.get("locode") or p.get("name") or ""),
    )

    fac_rows = _map_deduped_rows(
        _fetch_table(supabase_url, api_key, "port_facilities", "sort_order.asc"),
        lambda r: {
            "id": r["id"],
            "name": r["name"],
            "port": r["port_name"],
            "status": r["status"],
            "statusLabel": r["status_label"],
            "secLevel": r["security_level"],
            "actCode": r["act_code"],
            "actValid": bool(r["act_valid"]),
            "planStatus": r["plan_status"],
            "planLabel": r["plan_label"],
        },
        lambda f: str(f.get("id") or f"{f.get('port', '')}|{f.get('name', '')}"),
    )

    units_rows = _map_deduped_rows(
        _fetch_table(supabase_url, api_key, "sar_units", "sort_order.asc"),
        lambda r: {
            "unit": r["unit_name"],
            "base": r["base_name"],
            "status": r["status"],
            "readiness": r["readiness"],
        },
        lambda u: f"{u.get('unit', '')}|{u.get('base', '')}",
    )

    kpi_details: dict[str, Any] = {
        key: {"title": base_block.get("title", key), "events": []}
        for key, base_block in (fallback.get("sarKpiDetails") or {}).items()
    }
    for r in _fetch_table(supabase_url, api_key, "sar_kpi_events", "sort_order.asc"):
        k = r["kpi_key"]
        if k not in kpi_details:
            kpi_details[k] = {"title": r.get("kpi_title", k), "events": []}
        elif r.get("kpi_title"):
            kpi_details[k]["title"] = r["kpi_title"]
        kpi_details[k]["events"].append(
            {
                "time": r["event_time"],
                "vessel": r["vessel"],
                "channel": r["channel"],
                "action": r["action_text"],
                "status": r["status_label"],
            }
        )
    for k, block in kpi_details.items():
        block["events"] = _dedupe_by(
            block["events"],
            lambda ev: f"{ev.get('time', '')}|{ev.get('vessel', '')}|{ev.get('action', '')}",
        )

    vessels_rows = [
        {
            "category": r["category"],
            "total": int(r["total_vessels"]),
            "issc": int(r["issc_issued"]),
            "flag": r.get("flag_state", "Україна"),
            "note": r["note"],
        }
        for r in _fetch_table(supabase_url, api_key, "vessel_breakdown", "sort_order.asc")
    ]

    vessels_summary, final_vessels_rows = _build_vessels_summary_and_breakdown(
        supabase_url,
        api_key,
        vessels_rows,
        fallback.get("vesselsSummary") or {},
        fallback.get("vesselBreakdown") or [],
    )

    ext_data = _collect_extended_integrations(supabase_url, api_key, service_key, fallback)

    payload: dict[str, Any] = {
        "reference_date": _current_kyiv_date(),  # завжди поточна дата синхронізації (Київ)
        "synced_at": _current_kyiv_timestamp(),
        "ministry": m.get("ministry") or fallback["ministry"],
        "department": m.get("department") or fallback["department"],
        "sar": {
            "distress24h": int(m["distress_24h"]),
            "distressYtd": int(m["distress_ytd"]),
            "ops24h": int(m["ops_24h"]),
            "opsYtd": int(m["ops_ytd"]),
            "rescued24h": int(m["rescued_24h"]),
            "rescuedYtd": int(m["rescued_ytd"]),
            "escort24h": int(m["escort_24h"]),
            "escortYtd": int(m["escort_ytd"]),
            "safety24h": int(m["safety_24h"]),
            "safetyYtd": int(m["safety_ytd"]),
            "unitsOnDuty": int(m["units_on_duty"]),
            "unitsTotal": int(m["units_total"]),
        },
        "vesselsSummary": vessels_summary,
        "operatingPorts": op_ports or fallback["operatingPorts"],
        "channels": ch_rows or fallback["channels"],
        "allPortsRegistry": ports_reg or fallback["allPortsRegistry"],
        "portFacilities": fac_rows or fallback["portFacilities"],
        "sarUnits": units_rows or fallback["sarUnits"],
        "sarKpiDetails": kpi_details,
        "vesselBreakdown": final_vessels_rows,
    }
    payload.update(ext_data)
    return payload


def sync_data(json_path: Path) -> tuple[dict[str, Any], str]:
    if json_path.exists():
        current = json.loads(json_path.read_text(encoding="utf-8"))
    else:
        current = _default_fallback_payload()

    supabase_url = (
        os.environ.get("SUPABASE_URL", "").strip()
        or os.environ.get("NEXT_PUBLIC_SUPABASE_URL", "").strip()
    )
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    anon_key = (
        os.environ.get("SUPABASE_ANON_KEY", "").strip()
        or os.environ.get("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "").strip()
    )
    supabase_key = anon_key or service_key

    if supabase_url and supabase_key:
        try:
            payload = build_payload_from_supabase(supabase_url, supabase_key, service_key, current)
            source_mode = "supabase"
        except (URLError, RuntimeError, KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Supabase sync failed: {exc}") from exc
    else:
        payload = dict(current)
        payload["reference_date"] = _current_kyiv_date()  # не залишати стару дату з JSON
        ext_only = _collect_extended_integrations(
            supabase_url or DEFAULT_MAIN_SUPABASE_URL,
            supabase_key,
            service_key,
            current,
        )
        payload.update(ext_only)
        payload["synced_at"] = _current_kyiv_timestamp()
        source_mode = "dataport-only" if os.environ.get("DATAPORT_SUPABASE_URL") else "local-fallback"

    if source_mode == "supabase" and service_key:
        _stamp_reference_date_in_db(supabase_url, service_key)

    errors = validate_dashboard_payload(payload)
    if errors:
        raise ValueError("Dashboard payload validation failed: " + "; ".join(errors))

    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    temp_path = json_path.with_name(json_path.name + ".tmp")
    temp_path.write_text(serialized, encoding="utf-8")
    temp_path.replace(json_path)
    return payload, source_mode


def _run_edge_case_tests(json_path: Path) -> None:
    sample = json.loads(json_path.read_text(encoding="utf-8"))
    assert validate_dashboard_payload(sample) == []

    bad_units = json.loads(json.dumps(sample))
    bad_units["sar"]["unitsOnDuty"] = 999
    assert any("unitsOnDuty" in e for e in validate_dashboard_payload(bad_units))

    neg_val = json.loads(json.dumps(sample))
    neg_val["sar"]["safetyYtd"] = -5
    assert any("negative" in e for e in validate_dashboard_payload(neg_val))

    bad_issc = json.loads(json.dumps(sample))
    bad_issc["vesselsSummary"] = {"total": 10, "isscIssued": 15}
    assert any("isscIssued" in e for e in validate_dashboard_payload(bad_issc))

    assert len(validate_dashboard_payload("not-a-dict")) == 1  # type: ignore[arg-type]


if __name__ == "__main__":
    base = Path(__file__).resolve().parent / "dashboard-data.json"
    data, mode = sync_data(base)
    _run_edge_case_tests(base)
    vs = data.get("vesselsSummary") or {}
    meta = data.get("dataportMeta") or {}
    print(
        f"OK ({mode}): synced & validated {len(data['allPortsRegistry'])} ports, "
        f"{len(data['portFacilities'])} facilities, vessels={vs.get('total')}/ISSC={vs.get('isscIssued')}, "
        f"cargoRows={len(data.get('portCargoStats') or [])}, callsRows={len(data.get('vesselCallsByPort') or [])}, "
        f"corridorRows={len(data.get('corridorStats') or [])}, meta={meta}."
    )