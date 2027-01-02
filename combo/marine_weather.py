"""Загрузка и кэширование морских данных Open-Meteo Marine (высота волн и температура воды).

Использует исторический архив Open-Meteo Marine за последние 2 года на целевые даты
поездки (25 апреля – 5 мая), чтобы показывать реальную статистику волн и температуры
воды в конкретных бухтах без ежечасной нагрузки на API (кэш combo/marine_cache.json).
"""
import json
import os
import time
from datetime import datetime, timezone

import requests

COMBO_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(COMBO_DIR)

import sys
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import shared_config as SC

CACHE_PATH = os.path.join(COMBO_DIR, "marine_cache.json")
MARINE_API_URL = "https://marine-api.open-meteo.com/v1/marine"
CACHE_TTL_SEC = 30 * 86400  # 30 дней — исторические данные за прошлые сезоны стабильны


def _classify_waves(avg_m, peak_m):
    if avg_m is None:
        return "unknown", "нет данных"
    if avg_m <= 0.55 and (peak_m or 0) <= 0.95:
        return "calm", "спокойное море (комфортно для 7 лет)"
    if avg_m <= 0.85 and (peak_m or 0) <= 1.35:
        return "moderate", "умеренная волна"
    return "rough", "волны / зыбь (осторожно с детьми)"


def _fetch_point_stats(lat, lon, years=(2025, 2026), session=None):
    sess = session or requests
    waves = []
    swells = []
    ssts = []
    for yr in years:
        try:
            r = sess.get(
                MARINE_API_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "start_date": f"{yr}-04-25",
                    "end_date": f"{yr}-05-05",
                    "daily": "wave_height_max,swell_wave_height_max",
                    "hourly": "sea_surface_temperature",
                    "timezone": "auto",
                },
                timeout=12,
            )
            if r.status_code != 200:
                continue
            d = r.json() or {}
            daily = d.get("daily") or {}
            waves.extend(v for v in (daily.get("wave_height_max") or []) if v is not None)
            swells.extend(v for v in (daily.get("swell_wave_height_max") or []) if v is not None)
            hourly = d.get("hourly") or {}
            ssts.extend(v for v in (hourly.get("sea_surface_temperature") or []) if v is not None)
        except Exception:
            continue

    if not waves:
        return None
    w_avg = round(sum(waves) / len(waves), 2)
    w_peak = round(max(waves), 2)
    sw_avg = round(sum(swells) / len(swells), 2) if swells else None
    sst = round(sum(ssts) / len(ssts), 1) if ssts else None
    st, lbl = _classify_waves(w_avg, w_peak)
    return {
        "w_avg": w_avg,
        "w_peak": w_peak,
        "sw_avg": sw_avg,
        "sst": sst,
        "st": st,
        "lbl": lbl,
        "period": "25.04–05.05 (2025–2026)",
    }


def load_marine_data(refresh_if_stale=True):
    """Возвращает словарь {zone_id: stats} из кэша, обновляя его при необходимости."""
    cached = {}
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                cached = json.load(f) or {}
        except Exception:
            cached = {}

    zones = cached.get("zones") if isinstance(cached, dict) else {}
    if not isinstance(zones, dict):
        zones = {}

    fetched_ts = float(cached.get("fetched_ts") or 0) if isinstance(cached, dict) else 0
    missing_keys = [k for k in SC.MARINE_POINTS if k not in zones]
    is_stale = (time.time() - fetched_ts) > CACHE_TTL_SEC

    if not refresh_if_stale or (not missing_keys and not is_stale):
        return zones

    sess = requests.Session()
    updated = False
    target_keys = list(SC.MARINE_POINTS.keys()) if is_stale else missing_keys
    for key in target_keys:
        pt = SC.MARINE_POINTS[key]
        res = _fetch_point_stats(pt["lat"], pt["lon"], session=sess)
        if res:
            res["zone_name"] = pt["name"]
            zones[key] = res
            updated = True
        time.sleep(0.15)

    if updated:
        payload = {
            "fetched_ts": int(time.time()),
            "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "source": "Open-Meteo Marine API",
            "zones": zones,
        }
        try:
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    return zones


def match_marine_zone(country, resort, mz_id, marine_db):
    """Подбирает морскую статистику Open-Meteo для карточки по микрозоне/курорту."""
    if not marine_db:
        return None
    if mz_id and mz_id in marine_db:
        return marine_db[mz_id]

    r_low = f"{resort or ''} {mz_id or ''}".lower()
    c_low = (country or "").lower()

    if "таиланд" in c_low:
        if any(k in r_low for k in ("самуи", "samui", "чонг", "бопхут", "маенам")):
            return marine_db.get("samui_north")
        if any(k in r_low for k in ("краби", "krabi", "ао нанг")):
            return marine_db.get("krabi")
        if any(k in r_low for k in ("лаян", "лагуна", "май кхао", "банг тао", "phuket_north")):
            return marine_db.get("phuket_north")
        return marine_db.get("phuket_west") or marine_db.get("phuket_north")

    if "вьетнам" in c_low:
        if any(k in r_low for k in ("дананг", "danang", "нон ныок", "ми кхе", "хойан")):
            return marine_db.get("danang_south")
        if any(k in r_low for k in ("камран", "бай дай", "cam ranh", "bai dai")):
            return marine_db.get("camranh_baidai")
        if any(k in r_low for k in ("фукуок", "phu quoc")):
            return marine_db.get("phuquoc")
        if any(k in r_low for k in ("муйне", "фантьет", "mui ne", "phan thiet")):
            return marine_db.get("muine")
        return marine_db.get("nhatrang_city")

    if "гоа" in c_low:
        if any(k in r_low for k in ("юг", "южн", "south", "кавелоссим", "бенаулим", "колва", "варка", "мобор")):
            return marine_db.get("goa_south")
        return marine_db.get("goa_north") or marine_db.get("goa_south")

    if "египет" in c_low:
        if any(k in r_low for k in ("шарм", "sharm", "наама", "набк", "шаркс")):
            return marine_db.get("sharm")
        return marine_db.get("hurghada")

    return None
