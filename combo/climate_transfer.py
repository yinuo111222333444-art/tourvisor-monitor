"""Универсальный модуль скоринга погоды/моря и трансфера для «Тур+Авиа-В».

Два независимых блока (шкала 0..10), встроенные в общий Семейный рейтинг (0..100):
  1. МОДУЛЬ А (weather_sea_score, 0–10):
     Многолетняя статистика (5 лет Open-Meteo Historical Weather API + 4 года Open-Meteo Marine API)
     строго на выбранное окно дат поездки (±3 дня, динамически из settings.json):
       - осадки (вероятность дождливых дней, мм/день, ливни ≥10 мм, длительность часов дождя);
       - море и волны (ср./пик. высота волны, наветренность берега по направлению ветра,
         поправка на маленького ребёнка ≤10 лет, выраженные отливы/мелководье);
       - ветер и порывы;
       - температурный комфорт (вода SST и индекс жары / apparent temperature).
     Результаты кешируются в combo/climate_cache.json по ключу (зона, окно MMDD_MMDD).

  2. МОДУЛЬ Б (transfer_score, 0–10):
     Логистика от аэропорта прилёта до отеля с учётом:
       - реального времени в пути с поправкой на дневные пробки (OSRM / гаверсинус × трафик);
       - сложности маршрута (прямой авто / дальний хаб / паром / boat_only_access — Рейли и острова);
       - состава группы (≥5 чел. → минивэн 7+ мест, ориентир стоимости для DIY-сборок,
         доп. время на развоз в групповом автобусе ТО).
"""
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

COMBO_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(COMBO_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

ARCHIVE_WEATHER_URL = "https://archive-api.open-meteo.com/v1/archive"
MARINE_API_URL = "https://marine-api.open-meteo.com/v1/marine"
CACHE_PATH = os.path.join(COMBO_DIR, "climate_cache.json")
CACHE_TTL_SEC = 30 * 86400  # 30 дней — многолетняя статистика прошлых лет стабильна

# Профили прибрежных микролокаций:
# coast_deg — азимут, ОТКУДА на берег приходит открытое море/волна (270=запад, 90=восток, 0=север, 180=юг)
# shelter — защищённость бухты от открытой зыби (0.0 = открытый океан/море, 0.9 = закрытая бухта)
# shallow_tide — выраженные отливы / мелководье
# traffic_mult — типичный дневной коэффициент пробок относительно идеального расчёта OSRM
CLIMATE_ZONES = {
    "phuket_patong": {
        "name": "Пхукет · Патонг / Карон / Ката",
        "lat": 7.89, "lon": 98.29, "coast_deg": 270, "shelter": 0.15,
        "shallow_tide": False, "traffic_mult": 1.38, "local_airport": "HKT",
    },
    "phuket_north": {
        "name": "Пхукет · Лаян / Лагуна / Май Кхао",
        "lat": 8.03, "lon": 98.28, "coast_deg": 275, "shelter": 0.25,
        "shallow_tide": False, "traffic_mult": 1.22, "local_airport": "HKT",
    },
    "phuket_west": {
        "name": "Пхукет · Западный берег",
        "lat": 7.86, "lon": 98.28, "coast_deg": 270, "shelter": 0.15,
        "shallow_tide": False, "traffic_mult": 1.32, "local_airport": "HKT",
    },
    "khaolak": {
        "name": "Као Лак",
        "lat": 8.65, "lon": 98.24, "coast_deg": 270, "shelter": 0.10,
        "shallow_tide": False, "traffic_mult": 1.15, "local_airport": "HKT",
    },
    "samui_north": {
        "name": "Самуи · Чонг Мон / Бопхут / Маенам",
        "lat": 9.57, "lon": 100.08, "coast_deg": 15, "shelter": 0.65,
        "shallow_tide": False, "traffic_mult": 1.20, "local_airport": "USM",
    },
    "samui_east": {
        "name": "Самуи · Чавенг / Ламай",
        "lat": 9.52, "lon": 100.07, "coast_deg": 90, "shelter": 0.45,
        "shallow_tide": False, "traffic_mult": 1.25, "local_airport": "USM",
    },
    "krabi": {
        "name": "Краби · Клонг Муанг / Ао Нанг / Туб Каек",
        "lat": 8.05, "lon": 98.76, "coast_deg": 240, "shelter": 0.60,
        "shallow_tide": True, "traffic_mult": 1.18, "local_airport": "KBV",
    },
    "krabi_railay": {
        "name": "Краби · Рейли (только лодка)",
        "lat": 8.01, "lon": 98.84, "coast_deg": 235, "shelter": 0.55,
        "shallow_tide": True, "traffic_mult": 1.20, "local_airport": "KBV",
        "boat_only": True,
    },
    "danang_south": {
        "name": "Дананг · Нон Ныок / юг Ми Кхе",
        "lat": 16.01, "lon": 108.27, "coast_deg": 80, "shelter": 0.35,
        "shallow_tide": False, "traffic_mult": 1.22, "local_airport": "DAD",
    },
    "camranh_baidai": {
        "name": "Камрань · бухта Бай Дай",
        "lat": 12.06, "lon": 109.21, "coast_deg": 95, "shelter": 0.55,
        "shallow_tide": False, "traffic_mult": 1.12, "local_airport": "CXR",
    },
    "nhatrang_city": {
        "name": "Нячанг (город)",
        "lat": 12.24, "lon": 109.20, "coast_deg": 90, "shelter": 0.50,
        "shallow_tide": False, "traffic_mult": 1.28, "local_airport": "CXR",
    },
    "phuquoc": {
        "name": "Фукуок",
        "lat": 10.17, "lon": 103.94, "coast_deg": 255, "shelter": 0.40,
        "shallow_tide": False, "traffic_mult": 1.18, "local_airport": "PQC",
    },
    "muine": {
        "name": "Муйне / Фантьет",
        "lat": 10.94, "lon": 108.28, "coast_deg": 145, "shelter": 0.25,
        "shallow_tide": False, "traffic_mult": 1.15, "local_airport": "SGN",
    },
    "goa_south": {
        "name": "Южный Гоа",
        "lat": 15.22, "lon": 73.91, "coast_deg": 255, "shelter": 0.20,
        "shallow_tide": False, "traffic_mult": 1.22, "local_airport": "GOI",
    },
    "goa_north": {
        "name": "Северный Гоа",
        "lat": 15.56, "lon": 73.73, "coast_deg": 255, "shelter": 0.15,
        "shallow_tide": False, "traffic_mult": 1.30, "local_airport": "GOX",
    },
    "sharm": {
        "name": "Шарм-эль-Шейх",
        "lat": 27.91, "lon": 34.34, "coast_deg": 135, "shelter": 0.70,
        "shallow_tide": False, "traffic_mult": 1.12, "local_airport": "SSH",
    },
    "hurghada": {
        "name": "Хургада",
        "lat": 27.20, "lon": 33.86, "coast_deg": 75, "shelter": 0.55,
        "shallow_tide": False, "traffic_mult": 1.15, "local_airport": "HRG",
    },
}

# Координаты аэропортов прилёта для расчёта дистанции, если OSRM не был вызван (например, Tourvisor)
AIRPORT_COORDS = {
    "HKT": (8.1132, 98.3169),
    "KBV": (8.0991, 98.9862),
    "USM": (9.5478, 100.0623),
    "BKK": (13.6900, 100.7501),
    "DAD": (16.0439, 108.1994),
    "CXR": (11.9982, 109.2194),
    "PQC": (10.1698, 103.9931),
    "SGN": (10.8188, 106.6519),
    "GOI": (15.3808, 73.8314),
    "GOX": (15.7311, 73.8689),
    "SSH": (27.9773, 34.3950),
    "HRG": (27.1783, 33.7994),
}

_BOAT_ONLY_RE = re.compile(
    r"railay|рейли|тонсай|tonsai|phi\s*phi|пхи[\s-]*пхи|koh\s*lipe|ко\s*липе|"
    r"koh\s*tao|ко\s*тао|koh\s*yao|ко\s*яо|koh\s*racha|ко\s*рача|hon\s*tam|хон\s*там|"
    r"vinpearl\s+island|six\s+senses\s+ninh\s+van|anam\s+ninh\s+van",
    re.I,
)
_SHALLOW_TIDE_RE = re.compile(
    r"klong\s*muang|клонг\s*муанг|tub\s*kaek|туб\s*каек|tubkaek|ao\s*nang|ао\s*нанг|"
    r"panwa|панва|rawai|равай|nabq|набк",
    re.I,
)


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _angle_diff_deg(a, b):
    d = abs((a - b) % 360.0)
    return min(d, 360.0 - d)


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _lerp_piecewise(x, pts):
    """Кусочно-линейная интерполяция по отсортированным точкам [(x0, y0), (x1, y1), ...]."""
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[-1][0]:
        return pts[-1][1]
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0) if x1 != x0 else 0.0
            return y0 + t * (y1 - y0)
    return pts[-1][1]


def parse_family_profile(family_1room="2:7,13,15"):
    """Разбирает строку вида '2:7,13,15' в профиль путешественников."""
    s = str(family_1room or "2:7,13,15").strip()
    parts = s.split(":")
    try:
        adults = max(1, int(parts[0]))
    except Exception:
        adults = 2
    ages = []
    if len(parts) > 1 and parts[1].strip():
        for tok in re.split(r"[^0-9]+", parts[1]):
            if tok.isdigit():
                a = int(tok)
                if 0 <= a <= 17:
                    ages.append(a)
    total_pax = adults + len(ages)
    youngest = min(ages) if ages else None
    return {
        "adults": adults,
        "child_ages": ages,
        "total_pax": total_pax,
        "youngest_child": youngest,
        "has_young_child": youngest is not None and youngest <= 10,
        "needs_minivan": total_pax >= 5,
    }


def compute_date_window(date_from_ru, date_to_ru, nights_from=10, nights_to=14, pad_days=3):
    """По настройкам поездки возвращает окно (start_mmdd, end_mmdd, key, label) для многолетнего архива."""
    def _parse_ru(s):
        for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(str(s or "").strip(), fmt)
            except Exception:
                pass
        return None

    d1 = _parse_ru(date_from_ru) or datetime(2027, 4, 23)
    d2 = _parse_ru(date_to_ru) or d1
    avg_n = int(round(((nights_from or 10) + (nights_to or 14)) / 2.0))
    stay_start = d1
    stay_end = d2 + timedelta(days=avg_n)
    win_start = stay_start - timedelta(days=pad_days)
    win_end = stay_end + timedelta(days=pad_days)
    # Ограничиваем окно 24 днями, чтобы не размывать стык сезонов
    if (win_end - win_start).days > 24:
        mid = stay_start + (stay_end - stay_start) / 2
        win_start = mid - timedelta(days=11)
        win_end = mid + timedelta(days=11)

    s_mmdd = (win_start.month, win_start.day)
    e_mmdd = (win_end.month, win_end.day)
    key = f"{s_mmdd[0]:02d}{s_mmdd[1]:02d}_{e_mmdd[0]:02d}{e_mmdd[1]:02d}"
    label = f"{stay_start.strftime('%d.%m')}–{stay_end.strftime('%d.%m')}"
    return s_mmdd, e_mmdd, key, label


def _fetch_zone_climate_stats(lat, lon, coast_deg, s_mmdd, e_mmdd, session=None):
    """Запрашивает 5 лет Open-Meteo Archive Weather + 4 года Open-Meteo Marine на окно дат."""
    sess = session or requests
    sm, sd = s_mmdd
    em, ed = e_mmdd
    crosses_year = (em, ed) < (sm, sd)

    # 1) 5-летняя погода (осадки, часы осадков, ветер, порывы, направление ветра, heat index)
    rain_mm, rain_days, heavy_days, rain_hrs_on_wet = [], [], [], []
    wind_ms, gust_ms, heat_c, onshore_hits, dir_total = [], [], [], 0, 0

    for yr in (2022, 2023, 2024, 2025, 2026):
        yr_end = yr + 1 if crosses_year else yr
        if yr_end > 2026:
            continue
        start_s = f"{yr}-{sm:02d}-{sd:02d}"
        end_s = f"{yr_end}-{em:02d}-{ed:02d}"
        try:
            r = sess.get(
                ARCHIVE_WEATHER_URL,
                params={
                    "latitude": lat, "longitude": lon,
                    "start_date": start_s, "end_date": end_s,
                    "daily": "precipitation_sum,precipitation_hours,wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,apparent_temperature_max",
                    "timezone": "auto",
                },
                timeout=14,
            )
            if r.status_code != 200:
                continue
            d = (r.json() or {}).get("daily") or {}
            ps = d.get("precipitation_sum") or []
            ph = d.get("precipitation_hours") or []
            ws = d.get("wind_speed_10m_max") or []
            wg = d.get("wind_gusts_10m_max") or []
            wd = d.get("wind_direction_10m_dominant") or []
            at = d.get("apparent_temperature_max") or []
            for i in range(len(ps)):
                if ps[i] is not None:
                    v = float(ps[i])
                    rain_mm.append(v)
                    is_wet = v >= 2.0
                    rain_days.append(1 if is_wet else 0)
                    heavy_days.append(1 if v >= 10.0 else 0)
                    if is_wet and i < len(ph) and ph[i] is not None:
                        rain_hrs_on_wet.append(float(ph[i]))
                if i < len(ws) and ws[i] is not None:
                    wind_ms.append(float(ws[i]) / 3.6)
                if i < len(wg) and wg[i] is not None:
                    gust_ms.append(float(wg[i]) / 3.6)
                if i < len(at) and at[i] is not None:
                    heat_c.append(float(at[i]))
                if i < len(wd) and wd[i] is not None and coast_deg is not None:
                    dir_total += 1
                    if _angle_diff_deg(float(wd[i]), float(coast_deg)) <= 70.0:
                        onshore_hits += 1
        except Exception:
            continue

    # 2) 4-летние морские данные (волны, зыбь, температура воды SST)
    waves, swells, ssts = [], [], []
    for yr in (2023, 2024, 2025, 2026):
        yr_end = yr + 1 if crosses_year else yr
        if yr_end > 2026:
            continue
        start_s = f"{yr}-{sm:02d}-{sd:02d}"
        end_s = f"{yr_end}-{em:02d}-{ed:02d}"
        try:
            r = sess.get(
                MARINE_API_URL,
                params={
                    "latitude": lat, "longitude": lon,
                    "start_date": start_s, "end_date": end_s,
                    "daily": "wave_height_max,swell_wave_height_max",
                    "hourly": "sea_surface_temperature",
                    "timezone": "auto",
                },
                timeout=14,
            )
            if r.status_code != 200:
                continue
            j = r.json() or {}
            daily = j.get("daily") or {}
            waves.extend(float(v) for v in (daily.get("wave_height_max") or []) if v is not None)
            swells.extend(float(v) for v in (daily.get("swell_wave_height_max") or []) if v is not None)
            hourly = j.get("hourly") or {}
            ssts.extend(float(v) for v in (hourly.get("sea_surface_temperature") or []) if v is not None)
        except Exception:
            continue

    if not rain_mm and not waves:
        return None

    waves_sorted = sorted(waves)
    p90_wave = waves_sorted[int(0.9 * (len(waves_sorted) - 1))] if waves_sorted else None

    return {
        "n_days": len(rain_mm),
        "rain_prob": round(100.0 * sum(rain_days) / len(rain_days), 1) if rain_days else None,
        "heavy_pct": round(100.0 * sum(heavy_days) / len(heavy_days), 1) if heavy_days else None,
        "rain_mm": round(sum(rain_mm) / len(rain_mm), 1) if rain_mm else None,
        "rain_hrs": round(sum(rain_hrs_on_wet) / len(rain_hrs_on_wet), 1) if rain_hrs_on_wet else 0.0,
        "wind_ms": round(sum(wind_ms) / len(wind_ms), 1) if wind_ms else None,
        "gust_ms": round(sum(gust_ms) / len(gust_ms), 1) if gust_ms else None,
        "onshore_pct": round(100.0 * onshore_hits / dir_total, 1) if dir_total else 0.0,
        "heat_c": round(sum(heat_c) / len(heat_c), 1) if heat_c else None,
        "w_avg": round(sum(waves) / len(waves), 2) if waves else None,
        "w_p90": round(p90_wave, 2) if p90_wave is not None else None,
        "w_peak": round(max(waves), 2) if waves else None,
        "sw_avg": round(sum(swells) / len(swells), 2) if swells else None,
        "sst": round(sum(ssts) / len(ssts), 1) if ssts else None,
    }


def load_climate_db(date_from_ru, date_to_ru, nights_from=10, nights_to=14, refresh_if_stale=True):
    """Загружает кешированные 5-летние климатические профили на заданное окно дат."""
    s_mmdd, e_mmdd, win_key, win_label = compute_date_window(date_from_ru, date_to_ru, nights_from, nights_to)
    cache = {}
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                cache = json.load(f) or {}
        except Exception:
            cache = {}

    windows = cache.get("windows") if isinstance(cache, dict) else {}
    if not isinstance(windows, dict):
        windows = {}

    bucket = windows.get(win_key) or {}
    zones = bucket.get("zones") if isinstance(bucket, dict) else {}
    if not isinstance(zones, dict):
        zones = {}
    fetched_ts = float(bucket.get("fetched_ts") or 0) if isinstance(bucket, dict) else 0
    is_stale = (time.time() - fetched_ts) > CACHE_TTL_SEC
    missing = [z for z in CLIMATE_ZONES if z not in zones]

    if refresh_if_stale and (missing or is_stale):
        sess = requests.Session()
        target = list(CLIMATE_ZONES.keys()) if is_stale else missing
        updated = False
        for zid in target:
            meta = CLIMATE_ZONES[zid]
            st = _fetch_zone_climate_stats(meta["lat"], meta["lon"], meta["coast_deg"], s_mmdd, e_mmdd, session=sess)
            if st:
                zones[zid] = st
                updated = True
            time.sleep(0.12)
        if updated:
            windows[win_key] = {
                "fetched_ts": int(time.time()),
                "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "label": win_label,
                "zones": zones,
            }
            # Храним до 6 последних окон дат (на случай частой смены поездок)
            if len(windows) > 6:
                keys_sorted = sorted(windows.keys(), key=lambda k: windows[k].get("fetched_ts", 0))
                for old_k in keys_sorted[:-6]:
                    windows.pop(old_k, None)
            try:
                with open(CACHE_PATH, "w", encoding="utf-8") as f:
                    json.dump({"source": "Open-Meteo Archive Weather (5y) + Marine (4y)", "windows": windows}, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

    return {"win_key": win_key, "win_label": win_label, "zones": zones}


def resolve_climate_zone_id(country, resort, mz_id, hotel_name="", beach_quote=""):
    """Определяет ключ климатической зоны по микролокации/курорту/отелю."""
    blob = f"{resort or ''} {hotel_name or ''} {beach_quote or ''} {mz_id or ''}".lower()
    if _BOAT_ONLY_RE.search(blob) and ("краби" in blob or "krabi" in blob or "рейли" in blob or "railay" in blob):
        return "krabi_railay"
    if mz_id in CLIMATE_ZONES:
        return mz_id

    c_low = (country or "").lower()
    if "таиланд" in c_low:
        if any(k in blob for k in ("самуи", "samui")):
            if any(k in blob for k in ("чавенг", "chaweng", "ламай", "lamai")):
                return "samui_east"
            return "samui_north"
        if any(k in blob for k in ("краби", "krabi", "клонг муанг", "klong muang", "туб каек", "ао нанг", "ao nang")):
            return "krabi"
        if any(k in blob for k in ("као лак", "khao lak", "khaolak")):
            return "khaolak"
        if any(k in blob for k in ("лаян", "layan", "лагуна", "laguna", "май кхао", "mai khao", "банг тао", "bang tao")):
            return "phuket_north"
        if any(k in blob for k in ("патонг", "patong", "карон", "karon", "ката", "kata")):
            return "phuket_patong"
        return "phuket_west"

    if "вьетнам" in c_low:
        if any(k in blob for k in ("дананг", "danang", "da nang", "нон ныок", "ми кхе", "хойан")):
            return "danang_south"
        if any(k in blob for k in ("камран", "cam ranh", "бай дай", "bai dai")):
            return "camranh_baidai"
        if any(k in blob for k in ("фукуок", "phu quoc")):
            return "phuquoc"
        if any(k in blob for k in ("муйне", "mui ne", "фантьет", "phan thiet")):
            return "muine"
        return "nhatrang_city"

    if "гоа" in c_low:
        if any(k in blob for k in ("юг", "южн", "south", "кавелоссим", "бенаулим", "колва", "варка", "мобор")):
            return "goa_south"
        return "goa_north"

    if "египет" in c_low:
        if any(k in blob for k in ("шарм", "sharm", "наама", "набк", "шаркс")):
            return "sharm"
        return "hurghada"

    return None


def score_weather_and_sea(stats, zone_meta, family_profile, hotel_blob=""):
    """МОДУЛЬ А: рассчитывает weather_sea_score (0..10) и под-баллы по многолетней статистике."""
    if not stats:
        return None

    has_young = bool((family_profile or {}).get("has_young_child", True))
    k_child = 1.25 if has_young else 1.0
    shelter = float((zone_meta or {}).get("shelter", 0.35))
    shallow_tide = bool((zone_meta or {}).get("shallow_tide", False)) or bool(_SHALLOW_TIDE_RE.search(hotel_blob or ""))

    # 1. Осадки (rain_score: 0..10)
    # В реанализе ERA5 (Open-Meteo Archive) даже 2 мм за сутки дают высокую вероятность в тропиках;
    # поэтому отделяем короткий тропический ливень (5–9 мм/д) от настоящего муссона (15–30+ мм/д).
    rp = stats.get("rain_prob")
    rmm = stats.get("rain_mm") or 0.0
    rhrs = stats.get("rain_hrs") or 0.0
    hpct = stats.get("heavy_pct") or 0.0
    if rp is None:
        rain_score = 7.0
    else:
        base_rain = _lerp_piecewise(rp, [(0, 10.0), (15, 9.5), (35, 8.0), (55, 6.4), (75, 4.9), (90, 3.6)])
        pen_mm = min(2.2, max(0.0, (rmm - 2.0) * 0.11))
        pen_hrs = min(1.2, max(0.0, (rhrs - 4.0) * 0.18))
        pen_heavy = min(1.0, max(0.0, (hpct - 15.0) * 0.022))
        rain_score = _clamp(base_rain - pen_mm - pen_hrs - pen_heavy, 0.8, 10.0)

    # 2. Волны, наветренность и безопасность моря (sea_score: 0..10)
    w_avg = stats.get("w_avg")
    w_p90 = stats.get("w_p90") or stats.get("w_peak") or (w_avg or 0.4)
    onshore_ratio = (stats.get("onshore_pct") or 0.0) / 100.0
    if w_avg is None:
        sea_score = 7.0
    else:
        base_sea = _lerp_piecewise(w_avg, [(0.15, 10.0), (0.35, 9.6), (0.60, 8.4), (0.90, 6.4), (1.30, 3.8), (1.80, 1.5)])
        pen_peak = max(0.0, (w_p90 - 0.85) * 1.9) * k_child
        # На открытом наветренном берегу (shelter < 0.40) при влажной смене муссона (rp >= 65%)
        # резко растёт риск внезапного наката и отбойных течений (красные флаги).
        monsoon_surf_factor = 3.8 if (rp is not None and rp >= 65 and shelter < 0.40) else (1.4 if w_avg >= 0.60 else 0.5)
        pen_onshore = (0.50 + 0.50 * onshore_ratio) * (1.0 - shelter) * monsoon_surf_factor * k_child
        pen_tide = 1.1 if shallow_tide else 0.0
        sea_score = _clamp(base_sea - pen_peak - pen_onshore - pen_tide, 0.8, 10.0)

    # 3. Ветер (wind_score: 0..10)
    ws = stats.get("wind_ms") or 4.0
    gs = stats.get("gust_ms") or 9.0
    wind_score = 10.0 - max(0.0, ws - 4.2) * 0.7 - max(0.0, gs - 9.5) * 0.35
    if gs >= 11.0 and onshore_ratio > 0.45 and shelter < 0.40:
        wind_score -= 0.7
    wind_score = _clamp(wind_score, 1.5, 10.0)

    # 4. Температурный комфорт (comfort_score: 0..10)
    sst = stats.get("sst")
    heat_c = stats.get("heat_c") or 33.0
    comfort_score = 10.0
    if sst is not None:
        if sst < 24.5:
            comfort_score -= (24.5 - sst) * 1.1
        elif sst > 31.8:
            comfort_score -= 0.4
    if heat_c > 35.0:
        comfort_score -= (heat_c - 35.0) * 0.42
    elif heat_c < 24.0:
        comfort_score -= (24.0 - heat_c) * 0.5
    comfort_score = _clamp(comfort_score, 2.5, 10.0)

    # Итоговый балл weather_sea_score (0..10) + потолок при опасном сочетании муссона и открытого моря
    total = 0.40 * rain_score + 0.36 * sea_score + 0.12 * wind_score + 0.12 * comfort_score
    hazard_flag = None
    if rain_score <= 4.2 and sea_score <= 6.2 and shelter < 0.40:
        # Стык/разгар муссона на открытом берегу (напр. Патонг/запад Пхукета): высокий комфорт/ветер не маскируют риск
        total = min(total, min(rain_score, sea_score) + 1.1)
        hazard_flag = "monsoon_waves"
    elif rain_score <= 2.5:
        # Экстремальные муссонные ливни (20+ мм/день)
        total = min(total, rain_score + 1.6)
        hazard_flag = "heavy_rain"
    elif sea_score <= 4.2 and has_young:
        total = min(total, sea_score + 1.5)
        hazard_flag = "rough_sea"

    total = round(_clamp(total, 0.5, 10.0), 1)

    # Короткий ярлык и предупреждения
    tags = []
    alerts = []
    if rp is not None and rp >= 65:
        if shelter < 0.40:
            tags.append("дожди/волны")
            alerts.append({
                "k": "warn",
                "t": f"🌧️ Статистика 5 лет: дожди в {int(round(rp))}% дней (~{rmm} мм/д, ливни {int(round(hpct))}%) на открытом берегу — риск волн и течений" + (" (осторожно с 7-леткой)" if has_young else ""),
            })
        else:
            tags.append("частые грозы")
            alerts.append({
                "k": "warn",
                "t": f"⛈️ Статистика 5 лет: дожди/грозы в {int(round(rp))}% дней (~{rmm} мм/д), возможны отмены лодок и морских экскурсий",
            })
    elif rp is not None and rp >= 40:
        tags.append(f"дожди {int(round(rp))}%")
    else:
        tags.append("сухо и солнечно" if (rp is not None and rp <= 20) else "комфортно")

    if shallow_tide:
        tags.append("отливы")
        alerts.append({"k": "info", "t": "🌙 Мелководная бухта: выраженные отливы (купание лучше в прилив)"})
    if heat_c and heat_c >= 38.5:
        alerts.append({"k": "info", "t": f"🌡️ Высокая влажность и индекс жары (~{heat_c:.0f}°C ощущается днём)"})

    return {
        "sc": total,
        "rain": round(rain_score, 1),
        "sea": round(sea_score, 1),
        "wind": round(wind_score, 1),
        "comf": round(comfort_score, 1),
        "rp": int(round(rp)) if rp is not None else None,
        "rmm": rmm,
        "rhrs": rhrs,
        "w": w_avg,
        "wp": stats.get("w_peak"),
        "ws": ws,
        "t": sst,
        "hc": heat_c,
        "tide": shallow_tide,
        "haz": hazard_flag,
        "tag": " · ".join(tags[:2]),
        "alerts": alerts,
    }


def score_transfer(
    arrival_airport,
    zone_id,
    zone_meta,
    hotel_lat,
    hotel_lon,
    road_km,
    road_hours,
    source,
    family_profile,
    hotel_blob="",
):
    """МОДУЛЬ Б: рассчитывает transfer_score (0..10) от аэропорта прилёта до отеля."""
    ap = (arrival_airport or "").upper().strip()
    if not ap and zone_meta:
        ap = zone_meta.get("local_airport") or ""

    pax = int((family_profile or {}).get("total_pax", 5))
    has_young = bool((family_profile or {}).get("has_young_child", True))
    needs_minivan = pax >= 5
    is_tour = source != "diy_combo"

    boat_only = bool((zone_meta or {}).get("boat_only", False)) or bool(_BOAT_ONLY_RE.search(hotel_blob or ""))
    traffic_mult = float((zone_meta or {}).get("traffic_mult", 1.20))

    # 1. Дистанция и базовое время автотрансфера
    dist_km = float(road_km) if (road_km is not None and float(road_km) > 0) else None
    base_min = (float(road_hours) * 60.0) if (road_hours is not None and float(road_hours) > 0) else None

    if dist_km is None and ap in AIRPORT_COORDS:
        t_lat = hotel_lat if hotel_lat is not None else (zone_meta or {}).get("lat")
        t_lon = hotel_lon if hotel_lon is not None else (zone_meta or {}).get("lon")
        if t_lat is not None and t_lon is not None:
            straight = _haversine_km(AIRPORT_COORDS[ap][0], AIRPORT_COORDS[ap][1], float(t_lat), float(t_lon))
            dist_km = round(straight * 1.32, 1)

    if base_min is None and dist_km is not None:
        # Средняя скорость зависит от дистанции: в городе ~38 км/ч, по трассе ~62 км/ч
        avg_kmh = 40.0 if dist_km <= 30 else (52.0 if dist_km <= 80 else 62.0)
        base_min = (dist_km / avg_kmh) * 60.0

    # Проверка: прилёт в чужой/дальний аэропорт (например HKT → Краби, HKT → Самуи, SGN → Муйне)
    ferry_needed = False
    if zone_id in ("samui_north", "samui_east") and ap and ap != "USM":
        ferry_needed = True
        if base_min is None or base_min < 150:
            base_min = 210.0
            dist_km = dist_km or 260.0

    if base_min is None:
        base_min = 45.0
        dist_km = dist_km or 35.0

    # Реальное время с пробками
    dur_min = int(round(base_min * traffic_mult))
    # Групповой автобус ТО делает развоз по отелям (+15..25 мин)
    if is_tour and not boat_only:
        dur_min += 18 if dur_min <= 90 else 25
    # Пересадка на лодку / паром добавляет ожидание и посадку с багажом
    if boat_only:
        dur_min += 35
    if ferry_needed:
        dur_min += 75

    # 2. Балл за время в пути (0..10)
    time_score = _lerp_piecewise(
        dur_min,
        [(15, 10.0), (35, 9.2), (60, 8.0), (90, 6.6), (130, 4.8), (180, 3.0), (240, 1.5)],
    )

    # 3. Сложность маршрута (пересадки, лодка, дальний хаб)
    legs = 1
    modes = ["групп. автобус ТО" if is_tour else ("минивэн 7+м" if needs_minivan else "такси")]
    comp_pen = 0.0
    alerts = []

    if boat_only:
        legs = 2
        modes.append("лодка")
        comp_pen += 2.8 + (0.4 if has_young else 0.0) + (0.3 if needs_minivan else 0.0)
        alerts.append({
            "k": "warn",
            "t": "🚤 Только на лодке (boat_only_access): нет автодороги — пересадка с чемоданами, качка и риск задержек при грозах",
        })
    elif ferry_needed:
        legs = 2
        modes.append("паром")
        comp_pen += 2.6
        alerts.append({"k": "warn", "t": f"⛴️ Мультимодальный трансфер ({ap} → авто + паром): тяжело с 5 чел. и багажом"})

    is_remote_hub = bool(dist_km and dist_km >= 130)
    if is_remote_hub:
        comp_pen += 0.8
        alerts.append({
            "k": "warn",
            "t": f"🚐 Дальний аэропорт ({ap}, ~{int(round(dist_km))} км, ~{dur_min // 60}ч {dur_min % 60:02d}м с пробками): утомительный переезд",
        })

    # 4. Соответствие составу группы (vehicle_fit) + оценка стоимости минивэна для DIY
    veh_pen = 0.0
    est_cost_rub = 0
    if not is_tour:
        # Оценка стоимости индивидуального минивэна туда-обратно на 5 чел. (в RUB)
        base_rt = 2800 + int(round((dist_km or 35) * 65))
        if needs_minivan:
            base_rt = int(round(base_rt * 1.25))
        if boat_only:
            base_rt += 3500
        est_cost_rub = int(round(base_rt / 500.0) * 500)
        if needs_minivan and dist_km and dist_km >= 100:
            veh_pen += 0.4
    else:
        if dur_min >= 100 and has_young:
            veh_pen += 0.4

    tr_score = round(_clamp(time_score - comp_pen - veh_pen, 1.0, 10.0), 1)
    veh_lbl = "автобус ТО" if is_tour else ("минивэн" if needs_minivan else "такси")
    if boat_only:
        veh_lbl += "+лодка"
    elif ferry_needed:
        veh_lbl += "+паром"

    dur_lbl = f"~{dur_min} мин" if dur_min < 100 else f"~{dur_min // 60}ч {dur_min % 60:02d}м"

    return {
        "sc": tr_score,
        "min": dur_min,
        "km": int(round(dist_km)) if dist_km else None,
        "ap": ap,
        "legs": legs,
        "boat": boat_only,
        "ferry": ferry_needed,
        "rem": is_remote_hub,
        "veh": veh_lbl,
        "cost": est_cost_rub,
        "tag": f"{dur_lbl}, {veh_lbl}",
        "alerts": alerts,
    }


def run_calibration_demo(date_from="26.04.2027", date_to="26.04.2027", nights=9, family="2:7,13,15"):
    """Калибровочный прогон на реальных 5-летних данных Open-Meteo для эталонных кейсов."""
    db = load_climate_db(date_from, date_to, nights, nights, refresh_if_stale=True)
    fam = parse_family_profile(family)
    cases = [
        ("1. Патонг (Пхукет, прилёт HKT)", "phuket_patong", "HKT", 42, 0.92, "diy_combo", "Patong Beach"),
        ("2a. Краби · Клонг Муанг (прилёт KBV)", "krabi", "KBV", 36, 0.72, "diy_combo", "Klong Muang"),
        ("2b. Краби · Клонг Муанг (прилёт HKT)", "krabi", "HKT", 156, 2.55, "diy_combo", "Klong Muang"),
        ("2c. Краби · Рейли (прилёт KBV, лодка)", "krabi_railay", "KBV", 30, 0.65, "diy_combo", "Railay Beach"),
        ("3a. Дананг · Нон Ныок (прилёт DAD)", "danang_south", "DAD", 12, 0.28, "diy_combo", "Non Nuoc"),
        ("3b. Самуи · Чонг Мон (прилёт USM)", "samui_north", "USM", 6, 0.18, "diy_combo", "Choeng Mon"),
        ("3c. Шарм-эль-Шейх (прилёт SSH, тур ТО)", "sharm", "SSH", 15, 0.30, "tour_classic", "Sharm El Sheikh"),
    ]
    print(f"=== Калибровочный прогон ({db['win_label']}, 5 лет Open-Meteo, состав: {family}) ===")
    for title, zid, ap, km, hrs, src, blob in cases:
        zm = CLIMATE_ZONES[zid]
        ws = score_weather_and_sea(db["zones"].get(zid), zm, fam, hotel_blob=blob)
        tr = score_transfer(ap, zid, zm, zm["lat"], zm["lon"], km, hrs, src, fam, hotel_blob=blob)
        print(
            f"{title:40s} | Погода/море: {ws['sc']:4.1f}/10 "
            f"(дождь {ws['rain']}, море {ws['sea']}, ветер {ws['wind']}, комф {ws['comf']} | "
            f"дожд.{ws['rp']}% {ws['rmm']}мм, волна {ws['w']}м, вода {ws['t']}°C) "
            f"| Трансфер: {tr['sc']:4.1f}/10 ({tr['tag']}, ~{tr['cost']}₽)"
        )


if __name__ == "__main__":
    run_calibration_demo()
