"""Генератор единого мобильного PWA-приложения «Тур+Авиа-В» (docs/combo/index.html).

Объединяет на одном экране (100dvh без скролла):
  1) Готовые пакетные туры из Tourvisor (data/history.json) — с отделением классических ТО от GDS-сборщиков (PAC Group);
  2) Самостоятельные сборки Авиасейлс + Trip.com (aviasales/data/history.json) с учётом 5 мест и 2 багажей;
  3) Жёсткое правило для Египта: ТОЛЬКО пакетные туры от классических туроператоров с гарантиями ТО;
  4) Фильтр защиты от пересадок в странах Персидского залива (ОАЭ, Доха/Катар, Бахрейн, Кувейт, Оман, Саудовская Аравия и др.).
"""
import json
import math
import os
import struct
import sys
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

COMBO_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(COMBO_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config as C

APP_NAME = "Тур+Авиа-В"
COUNTRIES_ORDER = ["Египет", "Таиланд", "Вьетнам", "Гоа"]


def parse_ts(ts_str):
    if not ts_str:
        return None
    s = str(ts_str).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def fmt_ts(dt_obj):
    return dt_obj.strftime("%Y-%m-%d %H:%M") if dt_obj else ""


def is_gds_operator(op_name, is_regular=False):
    op_low = (op_name or "").strip().lower()
    if any(g in op_low for g in C.GDS_PACKAGER_OPERATORS):
        return True
    if not is_regular:
        return False
    return not any(cl in op_low for cl in C.CLASSIC_TOUR_OPERATORS)


def detect_gulf_from_tour(card):
    """Определяет статус транзита Персидского залива по сегментам и авиакомпаниям тура Tourvisor."""
    if card.get("has_gulf_transit"):
        return "gulf_risk", list(card.get("gulf_ports") or ["Перс.залив"]), list(card.get("transit_ports") or [])

    segs = card.get("segments") or {}
    transit_ports = list(card.get("transit_ports") or [])
    gulf_hits = []

    if not transit_ports:
        for key in ("forward", "reverse"):
            legs = segs.get(key) or []
            if len(legs) > 1:
                for leg in legs[:-1]:
                    p = (leg.get("arr_port") or "").upper().strip()
                    if p and p not in transit_ports:
                        transit_ports.append(p)
                for leg in legs[1:]:
                    p = (leg.get("dep_port") or "").upper().strip()
                    if p and p not in transit_ports:
                        transit_ports.append(p)

    for key in ("forward", "reverse"):
        for leg in (segs.get(key) or []):
            fn = (leg.get("flight_no") or "").upper().strip()
            if fn[:2] in C.PERSIAN_GULF_AIRLINE_CODES and fn[:2] not in gulf_hits:
                gulf_hits.append(fn[:2])

    for p in transit_ports:
        if p in C.PERSIAN_GULF_TRANSIT_AIRPORTS and p not in gulf_hits:
            gulf_hits.append(p)

    if transit_ports:
        al_low = str(card.get("airlines") or "").lower()
        for mk in C.PERSIAN_GULF_AIRLINE_MARKERS:
            if mk in al_low and not gulf_hits:
                gulf_hits.append(mk.upper())
                break

    if gulf_hits:
        return "gulf_risk", gulf_hits, transit_ports
    stops = card.get("stops")
    if stops == 0:
        return "safe_direct", [], []
    if transit_ports:
        return "safe_verified", [], transit_ports
    return "check_transit", [], []


def detect_gulf_from_aviasales(item):
    """Определяет статус транзита Персидского залива для сборки Aviasales + Trip.com."""
    stops = int(item.get("stops") or 0)
    al_str = str(item.get("airlines") or "").lower()
    gulf_hits = []
    segs = item.get("segments") or {}
    for key in ("forward", "reverse"):
        for leg in (segs.get(key) or []):
            fn = (leg.get("flight_no") or "").upper().strip()
            if fn[:2] in C.PERSIAN_GULF_AIRLINE_CODES and fn[:2] not in gulf_hits:
                gulf_hits.append(fn[:2])
    for mk in C.PERSIAN_GULF_AIRLINE_MARKERS:
        if mk in al_str and not gulf_hits:
            gulf_hits.append(mk.upper())
            break
    if gulf_hits:
        return "gulf_risk", gulf_hits, []
    if stops == 0:
        return "safe_direct", [], []
    return "check_transit", [], []


def normalize_tourvisor_card(card, country_name):
    """Приводит карточку тура Tourvisor к единому формату «Тур+Авиа-В»."""
    op = card.get("tour_operator") or ""
    tier = card.get("operator_tier")
    if tier not in ("classic", "gds"):
        tier = "gds" if is_gds_operator(op, bool(card.get("is_regular"))) else "classic"
    source = "tour_classic" if tier == "classic" else "tour_gds"

    gulf_status, gulf_ports, transit_ports = detect_gulf_from_tour(card)
    stops = card.get("stops")
    fl_badge = card.get("flight_badge") or ("✈️прям" if stops == 0 else (f"✈️{stops}п" if stops is not None else "✈️—"))

    return {
        "source": source,
        "source_label": f"Тур ТО · {op}" if source == "tour_classic" else f"GDS · {op}",
        "source_short": "📦Тур" if source == "tour_classic" else "🔄GDS",
        "country": country_name,
        "departure_city": card.get("departure_city") or "",
        "total_price_rub": int(round(card.get("total_price_rub") or 0)),
        "price_breakdown": card.get("price_breakdown") or "",
        "price_actualized": bool(card.get("price_actualized", True)),
        "search_price_rub": card.get("search_price_rub"),
        "rooms_config": card.get("rooms_config") or "",
        "rooms_short": card.get("rooms_short") or ("2н" if "2" in str(card.get("rooms_config") or "") else "1н"),
        "hotel_id": card.get("hotel_id"),
        "hotel_name": card.get("hotel_name") or "",
        "hotel_stars": int(card.get("hotel_stars") or 0),
        "hotel_rating": float(card.get("hotel_rating") or 0),
        "rating_scale": 5,
        "resort": card.get("resort") or "",
        "room_name": card.get("room_name") or "",
        "meal_type": card.get("meal_type") or "",
        "checkin_date": card.get("checkin_date") or "",
        "nights": int(card.get("nights") or 0),
        "tour_operator": op,
        "stops": stops,
        "max_layover_hours": card.get("max_layover_hours"),
        "airlines": card.get("airlines") or "",
        "baggage": card.get("baggage") or "Уточнять у оператора",
        "baggage_included": card.get("baggage_included"),
        "flight_badge": fl_badge,
        "flight_summary": card.get("flight_summary") or "",
        "segments": card.get("segments") or {},
        "gulf_status": gulf_status,
        "gulf_ports": gulf_ports,
        "transit_ports": transit_ports,
        "beach_distance_m": int(card.get("beach_distance_m") or 0),
        "has_shuttle": bool(card.get("has_shuttle")),
        "beach_badge": card.get("beach_badge") or (f"🏖️ {card.get('beach_distance_m')}м" if card.get("beach_distance_m") else "🏖️ 1-я л."),
        "beach_label": card.get("beach_label") or "",
        "beach_quote": card.get("beach_quote") or "",
        "road_km": None,
        "maps_url": card.get("maps_url") or "",
        "tour_url_room1": card.get("tour_url_room1") or "",
        "tour_url_room2": card.get("tour_url_room2") or "",
        "aviasales_url": "",
        "aviasales_url_bag": "",
        "aviasales_url_nobag": "",
        "trip_url_room1": "",
        "trip_url_room2": "",
        "flight_price_rub": None,
        "hotel_price_rub": None,
        "flight_breakdown": "",
        "hotel_breakdown": "",
    }


def normalize_aviasales_combo(item, country_name):
    """Приводит сборку Авиасейлс + Trip.com к единому формату «Тур+Авиа-В»."""
    gulf_status, gulf_ports, transit_ports = detect_gulf_from_aviasales(item)
    stops = int(item.get("stops") or 0)
    fl_badge = "✈️прям" if stops == 0 else f"✈️{stops}п"
    beach_m = int(item.get("beach_distance_m") or 0)
    has_sh = bool(item.get("has_shuttle"))
    beach_badge = "🚌 шаттл" if has_sh else (f"🏖️ {beach_m}м" if beach_m else "🏖️ пляж")
    rc = item.get("rooms_config") or "2 номера"
    r_short = "2н" if "2" in rc else "1н"
    fl_p = int(round(item.get("flight_price_rub") or 0))
    ht_p = int(round(item.get("hotel_price_rub") or 0))
    tot_p = int(round(item.get("total_price_rub") or (fl_p + ht_p)))

    orig_iata = (item.get("origin_iata") or "").strip().lower()
    dest_iata = (item.get("arrival_airport") or "").strip().lower()
    dep_iso = item.get("depart_date") or item.get("checkin_date") or ""
    ret_iso = item.get("return_date") or ""
    trip_flights_url = ""
    if orig_iata and dest_iata and dep_iso and ret_iso:
        trip_flights_url = (
            f"https://ru.trip.com/flights/showfarefirst?"
            f"dcity={orig_iata}&acity={dest_iata}&ddate={dep_iso}&rdate={ret_iso}"
            f"&triptype=rt&class=y&quantity=4&childqty=1&curr=RUB"
        )

    return {
        "source": "diy_combo",
        "source_label": "Сборка · Aviasales + Trip.com",
        "source_short": "🧩Сборка",
        "country": country_name,
        "departure_city": item.get("departure_city") or "",
        "total_price_rub": tot_p,
        "price_breakdown": item.get("price_breakdown") or f"{tot_p:,} ₽ (Авиа {fl_p:,} + Отель {ht_p:,})".replace(",", " "),
        "price_actualized": True,
        "search_price_rub": tot_p,
        "rooms_config": rc,
        "rooms_short": r_short,
        "hotel_id": item.get("hotel_id"),
        "hotel_name": item.get("hotel_name") or "",
        "hotel_stars": int(item.get("hotel_stars") or 0),
        "hotel_rating": float(item.get("hotel_rating") or 0),
        "rating_scale": 10,
        "resort": item.get("resort") or "",
        "room_name": item.get("room_name") or "",
        "meal_type": item.get("meal_type") or "RO",
        "checkin_date": dep_iso,
        "return_date": ret_iso,
        "nights": int(item.get("nights") or 0),
        "tour_operator": "Aviasales + Trip.com",
        "stops": stops,
        "max_layover_hours": None,
        "airlines": item.get("airlines") or "Aviasales",
        "baggage": item.get("baggage") or "2 багажа по 23 кг включены в расчёт",
        "baggage_included": True,
        "flight_badge": fl_badge,
        "flight_summary": f"{item.get('origin_iata', '')}→{item.get('arrival_airport', '')} ({'прямой' if stops == 0 else str(stops) + ' перес.'})",
        "segments": item.get("segments") or {},
        "gulf_status": gulf_status,
        "gulf_ports": gulf_ports,
        "transit_ports": transit_ports,
        "beach_distance_m": beach_m,
        "has_shuttle": has_sh,
        "beach_badge": beach_badge,
        "beach_label": item.get("beach_label") or f"Пляж в {beach_m} м",
        "beach_quote": item.get("beach_quote") or "",
        "road_km": item.get("road_km"),
        "road_hours": item.get("road_hours"),
        "arrival_airport": item.get("arrival_airport") or "",
        "origin_iata": item.get("origin_iata") or "",
        "maps_url": item.get("maps_url") or "",
        "tour_url_room1": "",
        "tour_url_room2": "",
        "aviasales_url": item.get("aviasales_url") or "",
        "aviasales_url_bag": item.get("aviasales_url_bag") or "",
        "aviasales_url_nobag": item.get("aviasales_url_nobag") or "",
        "trip_flights_url": trip_flights_url,
        "trip_url_room1": item.get("trip_url_room1") or "",
        "trip_url_room2": item.get("trip_url_room2") or "",
        "flight_price_rub": fl_p,
        "hotel_price_rub": ht_p,
        "flight_breakdown": item.get("flight_breakdown") or "",
        "hotel_breakdown": item.get("hotel_breakdown") or "",
    }


def load_json_runs(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            db = json.load(f)
        if isinstance(db, dict) and isinstance(db.get("runs"), list):
            return db["runs"]
    except Exception:
        pass
    return []


def collect_tv_offers(tv_run, cn):
    """Извлекает дедуплицированные предложения из одного замера Tourvisor."""
    seen = set()
    out = []
    raw_list = []
    if tv_run:
        tbl = (tv_run.get("table_offers") or {}).get(cn) or []
        top = (tv_run.get("countries") or {}).get(cn) or []
        raw_list = list(top) + list(tbl)
    for c in raw_list:
        card = normalize_tourvisor_card(c, cn)
        # Египет: СТРОГО только классические туроператоры с гарантиями (без GDS-сборщиков)
        if cn == "Египет" and card["source"] != "tour_classic":
            continue
        k = (card["source"], card["departure_city"], card["hotel_name"], card["checkin_date"], card["nights"], card["total_price_rub"])
        if k in seen:
            continue
        seen.add(k)
        out.append(card)
    return out


def collect_av_offers(av_run, cn):
    """Извлекает сборки Авиасейлс + Trip.com для страны (для Египта всегда пусто — только пакетный тур ТО!).
    Игнорирует самые первые устаревшие замеры без поправки на 5 мест и 2 багажа (group_markup_pct is None)."""
    if cn == "Египет" or not av_run:
        return []
    bucket = (av_run.get("countries") or {}).get(cn) or {}
    combos = bucket.get("combo") or []
    seen = set()
    out = []
    for item in combos:
        if item.get("group_markup_pct") is None:
            continue
        card = normalize_aviasales_combo(item, cn)
        k = (card["departure_city"], card["hotel_name"], card["checkin_date"], card["nights"], card["total_price_rub"])
        if k in seen:
            continue
        seen.add(k)
        out.append(card)
    return out


def build_unified_runs(tv_runs, av_runs):
    """Объединяет хронологию Tourvisor и Aviasales в единые срезы (сопоставляя ближайшие замеры в окне ±6ч)."""
    tv_parsed = [(parse_ts(r.get("timestamp_msk")), r) for r in tv_runs if parse_ts(r.get("timestamp_msk"))]
    av_parsed = [(parse_ts(r.get("timestamp_msk")), r) for r in av_runs if parse_ts(r.get("timestamp_msk"))]
    tv_parsed.sort(key=lambda x: x[0])
    av_parsed.sort(key=lambda x: x[0])

    # Берём временные точки (кластеризуем замеры ближе 150 мин в один объединённый срез)
    events = []
    for dt, r in tv_parsed:
        events.append((dt, "tv", r))
    for dt, r in av_parsed:
        events.append((dt, "av", r))
    events.sort(key=lambda x: x[0])

    clusters = []
    for dt, kind, r in events:
        if clusters and abs((dt - clusters[-1]["dt"]).total_seconds()) <= 9000 and clusters[-1][kind] is None:
            clusters[-1][kind] = r
            if dt > clusters[-1]["dt"]:
                clusters[-1]["dt"] = dt
        else:
            clusters.append({"dt": dt, "tv": r if kind == "tv" else None, "av": r if kind == "av" else None})

    # Для каждого среза подставляем последний известный срез второго источника, если он не старше 18 часов
    last_tv = None
    last_tv_dt = None
    last_av = None
    last_av_dt = None
    unified = []

    for cl in clusters:
        dt = cl["dt"]
        if cl["tv"] is not None:
            last_tv = cl["tv"]
            last_tv_dt = dt
        if cl["av"] is not None:
            last_av = cl["av"]
            last_av_dt = dt

        tv_use = cl["tv"] or (last_tv if last_tv_dt and (dt - last_tv_dt).total_seconds() <= 64800 else None)
        av_use = cl["av"] or (last_av if last_av_dt and (dt - last_av_dt).total_seconds() <= 64800 else None)

        usd = (tv_use or {}).get("usd_rub") or (av_use or {}).get("usd_rub")
        kzt = (tv_use or {}).get("kzt_rub") or (av_use or {}).get("kzt_rub")

        countries_map = {}
        for cn in COUNTRIES_ORDER:
            offers = collect_tv_offers(tv_use, cn) + collect_av_offers(av_use, cn)
            offers.sort(key=lambda x: x["total_price_rub"])
            # Ограничиваем объём JSON на один исторический срез: топ-25 предложений на страну
            # (гарантированно сохраняя и туры ТО, и сборки Авиа+Отель, и разные города)
            kept = []
            by_src_city = {}
            for o in offers:
                sk = (o["source"], o["departure_city"])
                cnt = by_src_city.get(sk, 0)
                if cnt >= 3:
                    continue
                by_src_city[sk] = cnt + 1
                kept.append(o)
                if len(kept) >= 24:
                    break
            countries_map[cn] = kept

        unified.append({
            "timestamp_msk": fmt_ts(dt),
            "tv_ts": (tv_use or {}).get("timestamp_msk") or "",
            "av_ts": (av_use or {}).get("timestamp_msk") or "",
            "usd_rub": usd,
            "kzt_rub": kzt,
            "countries": countries_map,
        })

    # Храним последние 120 срезов, чтобы HTML всегда оставался быстрым на смартфоне
    return unified[-120:]


# ---------------------------------------------------------------------------
# Генерация PNG-иконок PWA «Тур+Авиа-В» (бирюзово-золотой градиент + щит/самолёт)
# ---------------------------------------------------------------------------

def _png_chunk(chunk_type, data):
    c = chunk_type + data
    return struct.pack("!I", len(data)) + c + struct.pack("!I", zlib.crc32(c) & 0xFFFFFFFF)


def make_combo_icon_png(size):
    rows = []
    cx = cy = size / 2.0
    rad = size * 0.44
    for y in range(size):
        row = bytearray([0])
        ny = (y - cy) / rad
        for x in range(size):
            nx = (x - cx) / rad
            # Фон — глубокий индиго -> бирюзовый градиент
            t = (x + y) / (2.0 * size)
            r = int(11 + 12 * t)
            g = int(24 + 62 * t)
            b = int(48 + 70 * t)

            # Светящееся кольцо
            d = math.hypot(nx, ny)
            if 0.78 <= d <= 0.90:
                r, g, b = 16, 185, 129  # изумрудный щит
            elif d < 0.78:
                # Внутренний круг
                r = int(15 + 10 * t)
                g = int(32 + 40 * t)
                b = int(66 + 44 * t)
                # Золотое солнце (верхний правый сектор)
                ds = math.hypot(nx - 0.25, ny + 0.28)
                if ds < 0.23:
                    r, g, b = 245, 158, 11
                # Белый силуэт самолёта / крыла + волна моря
                # Волна моря снизу
                wave_y = 0.24 + 0.06 * math.sin(nx * 6.0)
                if ny > wave_y and ny < 0.62:
                    r, g, b = 56, 189, 248
                # Фюзеляж/крыло по центру
                if (-0.42 <= nx <= 0.40 and abs(ny + 0.02 + 0.22 * nx) < 0.065) or (
                    -0.12 <= nx <= 0.14 and abs(ny + 0.05 - 0.95 * nx) < 0.065
                ):
                    r, g, b = 248, 250, 252

            row.extend((r, g, b, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, 9))
        + _png_chunk(b"IEND", b"")
    )


def write_pwa_assets(out_dir):
    manifest = {
        "name": f"{APP_NAME} — Туры и Авиа+Отель",
        "short_name": APP_NAME,
        "description": "Единый мониторинг готовых туров (Tourvisor) и сборок Авиасейлс+Trip.com без пересадок в Персидском заливе",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0b1120",
        "theme_color": "#0b1120",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    sw_js = """const CACHE_NAME = 'tour-avia-v-cache-v1';
const ASSETS = ['./', './index.html', './manifest.json', './icon-192.png', './icon-512.png'];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(ASSETS)).catch(() => {}));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  if (event.request.url.endsWith('.apk')) return;
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        if (resp && resp.status === 200 && resp.type === 'basic') {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, clone)).catch(() => {});
        }
        return resp;
      })
      .catch(() => caches.match(event.request).then((m) => m || caches.match('./index.html')))
  );
});
"""
    with open(os.path.join(out_dir, "sw.js"), "w", encoding="utf-8") as f:
        f.write(sw_js)

    for sz in (192, 512):
        with open(os.path.join(out_dir, f"icon-{sz}.png"), "wb") as f:
            f.write(make_combo_icon_png(sz))


def repo_slug():
    return os.environ.get("GITHUB_REPOSITORY") or "yinuo111222333444-art/tourvisor-monitor"


def build_html(runs, tv_settings, av_settings):
    built_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m %H:%M")
    default_favorites = (tv_settings.get("favorites") if isinstance(tv_settings, dict) else None) or {
        "cities": ["Астана"],
        "resorts": ["Дананг", "Самуи"],
        "airlines": ["Air Astana", "Cathay Pacific"],
    }
    payload = {
        "app_name": APP_NAME,
        "built_msk": built_msk,
        "repo": repo_slug(),
        "countries": COUNTRIES_ORDER,
        "gulf_ports_list": sorted(C.PERSIAN_GULF_TRANSIT_AIRPORTS),
        "default_favorites": default_favorites,
        "tv_settings": tv_settings,
        "av_settings": av_settings,
        "runs": runs,
    }
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="theme-color" content="#0b1120">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="{APP_NAME}">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>{APP_NAME} — Туры + Авиа и Отели</title>
<link rel="manifest" href="manifest.json">
<link rel="icon" type="image/png" href="icon-192.png">
<link rel="apple-touch-icon" href="icon-192.png">
<style>
:root {{
  --bg: #0b1120;
  --surface: #131c31;
  --surface-2: #1b2742;
  --border: rgba(148, 163, 184, 0.17);
  --text: #f1f5f9;
  --muted: #94a3b8;
  --eg: #f59e0b;
  --th: #10b981;
  --vn: #38bdf8;
  --goa: #a855f7;
  --usd: #f43f5e;
  --good: #22c55e;
  --bad: #ef4444;
  --warn: #fb923c;
  --primary: #2563eb;
}}
* {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
html, body {{
  margin: 0; padding: 0; width: 100%; height: 100dvh; overflow: hidden;
  background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  font-size: 13px; line-height: 1.22;
}}
.app {{
  height: 100dvh; max-width: 680px; margin: 0 auto;
  padding: env(safe-area-inset-top, 4px) 7px 0;
  display: flex; flex-direction: column; gap: 4px; overflow: hidden;
}}

/* Верхняя полоса */
.topbar {{
  flex: 0 0 auto; height: 32px;
  display: flex; align-items: center; justify-content: space-between; gap: 5px;
  padding: 0 7px; background: var(--surface); border: 1px solid var(--border); border-radius: 9px;
}}
.topbar-left {{
  display: flex; align-items: center; gap: 6px; min-width: 0; white-space: nowrap; overflow: hidden;
}}
.brand {{
  font-weight: 800; font-size: 12.5px; letter-spacing: -0.01em;
  background: linear-gradient(90deg, #10b981, #38bdf8, #f59e0b);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent;
}}
.ts-pill {{ font-size: 10px; color: var(--muted); font-variant-numeric: tabular-nums; }}
.rates {{ display: flex; gap: 5px; font-size: 10.5px; font-variant-numeric: tabular-nums; }}
.rates span {{ color: #cbd5e1; }}
.rates b {{ color: #fff; font-weight: 700; }}
.icon-btn {{
  width: 24px; height: 24px; border-radius: 6px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text); display: inline-flex;
  align-items: center; justify-content: center; cursor: pointer; font-size: 12px; padding: 0;
}}

/* Панель режимов (Тур / Авиа+Отель / Залив / GDS) */
.mode-strip {{
  flex: 0 0 auto;
  display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 3px;
}}
.mbtn {{
  border: 1px solid var(--border); background: var(--surface); color: var(--muted);
  border-radius: 7px; padding: 4px 2px; font-size: 9.2px; font-weight: 700;
  cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: center;
}}
.mbtn.on {{ background: rgba(56, 189, 248, 0.18); border-color: #38bdf8; color: #e0f2fe; }}
.mbtn.safe.on {{ background: rgba(16, 185, 129, 0.18); border-color: #10b981; color: #d1fae5; }}
.mbtn.gds.on {{ background: rgba(245, 158, 11, 0.18); border-color: #f59e0b; color: #fef3c7; }}

/* Вкладки */
.views {{ flex: 1 1 0; min-height: 0; position: relative; overflow: hidden; }}
.view {{ position: absolute; inset: 0; display: none; flex-direction: column; gap: 4px; overflow: hidden; }}
.view.active {{ display: flex; }}
.view.scroll-view {{ overflow-y: auto; -webkit-overflow-scrolling: touch; padding-bottom: 10px; }}

/* 4 плитки стран в один ряд */
.tiles {{
  flex: 0 0 auto;
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px;
}}
.tile {{
  background: var(--surface); border: 1px solid var(--border);
  border-top: 2.5px solid var(--accent, var(--border));
  border-radius: 9px; padding: 4px 5px; cursor: pointer;
  display: flex; flex-direction: column; gap: 1px; min-width: 0;
}}
.tile.active {{ background: var(--surface-2); border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent) inset; }}
.tile.dim {{ opacity: 0.45; }}
.tile-head {{ display: flex; align-items: center; justify-content: space-between; gap: 2px; }}
.tile-name {{ font-size: 9.8px; font-weight: 800; color: var(--accent); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.tile-delta {{ font-size: 8.8px; font-weight: 700; font-variant-numeric: tabular-nums; }}
.tile-delta.down {{ color: var(--good); }}
.tile-delta.up {{ color: var(--bad); }}
.tile-delta.flat {{ color: var(--muted); }}
.tile-price {{ font-size: 13.5px; font-weight: 800; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.tile-meta {{ font-size: 8.8px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.tile-src {{ font-size: 8.6px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.tile-src.classic {{ color: #6ee7b7; }}
.tile-src.diy {{ color: #c4b5fd; }}
.tile-src.gds {{ color: #fcd34d; }}

/* График */
.chart-card {{
  flex: 0.92 1 0; min-height: 0;
  background: var(--surface); border: 1px solid var(--border); border-radius: 9px;
  padding: 4px 6px 2px; display: flex; flex-direction: column; gap: 2px; overflow: hidden;
}}
.chart-bar {{
  flex: 0 0 auto; display: flex; align-items: center; justify-content: space-between;
  gap: 4px; font-size: 9px; color: var(--muted); white-space: nowrap; overflow: hidden;
}}
.legend {{ display: flex; align-items: center; gap: 5px; }}
.leg-item {{ display: inline-flex; align-items: center; gap: 2.5px; color: #cbd5e1; font-weight: 700; }}
.dot {{ width: 6px; height: 6px; border-radius: 50%; display: inline-block; }}
.dot.dash {{ width: 8px; height: 0; border-radius: 0; border-top: 2px dashed var(--usd); }}
.corr {{ font-variant-numeric: tabular-nums; overflow: hidden; text-overflow: ellipsis; }}
.corr b {{ color: #e2e8f0; }}
.chart-wrap {{ flex: 1 1 0; min-height: 0; position: relative; width: 100%; }}
.chart-wrap canvas {{ display: block; width: 100% !important; height: 100% !important; }}

/* Блок лучших вариантов (4 плотные строки без скролла) */
.hotels-wrap {{
  flex: 1.15 1 0; min-height: 0;
  display: flex; flex-direction: column; gap: 3px; overflow: hidden;
}}
.section-bar {{
  flex: 0 0 auto; height: 19px; display: flex; align-items: center; justify-content: space-between;
  gap: 6px; padding: 0 3px; font-size: 10px; color: var(--muted);
}}
.section-bar.hist {{
  background: rgba(245, 158, 11, 0.14); border: 1px solid rgba(245, 158, 11, 0.35);
  border-radius: 6px; padding: 0 6px; color: #fde68a;
}}
.pill-btn {{
  border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
  border-radius: 6px; padding: 1px 6px; font-size: 9.5px; font-weight: 700; cursor: pointer;
}}
.pill-btn.active {{ border-color: #38bdf8; color: #bae6fd; }}
.hotels-list {{
  flex: 1 1 0; min-height: 0;
  display: flex; flex-direction: column; gap: 3px; overflow: hidden;
}}
.hrow {{
  flex: 1 1 0; min-height: 0;
  background: var(--surface); border: 1px solid var(--border);
  border-left: 3px solid var(--accent, var(--border));
  border-radius: 8px; padding: 3px 6px;
  display: flex; align-items: center; justify-content: space-between; gap: 5px;
  cursor: pointer; overflow: hidden;
}}
.hrow:active {{ background: var(--surface-2); }}
.hrow-body {{ flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; justify-content: center; gap: 1.5px; }}
.hrow-l1, .hrow-l2 {{
  display: flex; align-items: center; gap: 4px; min-width: 0; white-space: nowrap; overflow: hidden;
}}
.cbadge {{
  font-size: 9px; font-weight: 800; padding: 1px 4px; border-radius: 4px;
  background: rgba(255,255,255,0.08); color: var(--accent); flex-shrink: 0;
}}
.src-pill {{
  font-size: 8.8px; font-weight: 800; padding: 1px 4px; border-radius: 4px; flex-shrink: 0;
}}
.src-pill.tour_classic {{ background: rgba(16, 185, 129, 0.18); color: #6ee7b7; border: 1px solid rgba(16,185,129,0.35); }}
.src-pill.diy_combo {{ background: rgba(139, 92, 246, 0.22); color: #ddd6fe; border: 1px solid rgba(139,92,246,0.4); }}
.src-pill.tour_gds {{ background: rgba(245, 158, 11, 0.18); color: #fde68a; border: 1px solid rgba(245,158,11,0.35); }}
.hprice {{ font-size: 13px; font-weight: 800; color: #fff; font-variant-numeric: tabular-nums; flex-shrink: 0; }}
.hcity {{ font-size: 10px; color: #cbd5e1; font-weight: 600; flex-shrink: 0; }}
.hdates {{ font-size: 9.5px; color: var(--muted); font-variant-numeric: tabular-nums; flex-shrink: 0; }}
.hname {{ font-size: 10.5px; font-weight: 700; color: #e2e8f0; overflow: hidden; text-overflow: ellipsis; min-width: 0; flex: 1 1 auto; }}
.hstars {{ font-size: 9.5px; color: #fbbf24; font-weight: 700; flex-shrink: 0; }}
.htag {{ font-size: 9.5px; color: #cbd5e1; flex-shrink: 0; }}
.htag.warn {{ color: var(--warn); font-weight: 700; }}
.htag.safe {{ color: #6ee7b7; font-weight: 700; }}
.hopen {{ color: var(--muted); font-size: 12px; flex-shrink: 0; }}
.empty-row {{
  flex: 1 1 0; display: flex; align-items: center; justify-content: center; text-align: center;
  color: var(--muted); font-size: 11px; padding: 8px;
  background: var(--surface); border: 1px dashed var(--border); border-radius: 8px;
}}

/* Таблицы */
.subtabs {{ flex: 0 0 auto; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 4px; }}
.subtab {{
  border: 1px solid var(--border); background: var(--surface); color: var(--muted);
  border-radius: 8px; padding: 6px 3px; font-size: 11px; font-weight: 700; cursor: pointer; text-align: center;
}}
.subtab.active {{ background: var(--surface-2); color: var(--accent, var(--text)); border-color: var(--accent, var(--primary)); }}
.tbl-controls {{ flex: 0 0 auto; display: flex; gap: 5px; }}
.tbl-input {{
  flex: 1 1 auto; min-width: 0; background: var(--surface); border: 1px solid var(--border);
  border-radius: 8px; color: var(--text); padding: 6px 8px; font-size: 11.5px; outline: none;
}}
.tbl-select {{
  background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
  color: var(--text); padding: 6px; font-size: 11px; outline: none;
}}
.tbl-scroll {{
  flex: 1 1 0; min-height: 0; overflow-y: auto; -webkit-overflow-scrolling: touch;
  background: var(--surface); border: 1px solid var(--border); border-radius: 9px;
}}
.hist-table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
.hist-table th {{
  position: sticky; top: 0; background: var(--surface-2); color: var(--muted);
  font-size: 9.5px; text-transform: uppercase; text-align: left; padding: 6px 5px;
  border-bottom: 1px solid var(--border); z-index: 2;
}}
.hist-table td {{ padding: 6px 5px; border-bottom: 1px solid rgba(148,163,184,0.1); vertical-align: middle; }}
.hist-table tr.t-group td {{
  background: rgba(56, 189, 248, 0.09); border-top: 1px solid rgba(56,189,248,0.22);
  border-bottom: 1px solid rgba(56,189,248,0.18); padding: 5px 6px; cursor: default;
}}
.t-group-flex {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; }}
.t-group-title {{ font-size: 11px; font-weight: 800; color: #7dd3fc; }}
.t-group-meta {{ font-size: 10px; color: var(--muted); font-variant-numeric: tabular-nums; }}
.hist-table tr {{ cursor: pointer; }}
.t-sub {{ display: block; font-size: 9.5px; color: var(--muted); margin-top: 1px; }}
.t-price {{ font-weight: 800; color: #fff; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.t-hotel {{ font-weight: 700; color: #e2e8f0; max-width: 145px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

/* Настройки */
.set-card {{
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 10px; display: flex; flex-direction: column; gap: 7px;
}}
.set-title {{ font-size: 12px; font-weight: 800; color: #bae6fd; text-transform: uppercase; letter-spacing: 0.03em; }}
.rule-box {{
  background: rgba(16, 185, 129, 0.1); border: 1px solid rgba(16, 185, 129, 0.28);
  border-radius: 8px; padding: 7px 9px; font-size: 11.5px; color: #d1fae5; line-height: 1.35;
}}
.rule-box.warn {{
  background: rgba(245, 158, 11, 0.1); border-color: rgba(245, 158, 11, 0.3); color: #fef3c7;
}}
.inp {{
  width: 100%; background: var(--surface-2); border: 1px solid var(--border);
  border-radius: 8px; color: var(--text); padding: 7px 9px; font-size: 12px; outline: none;
}}
.btn-row {{ display: grid; grid-template-columns: 1fr; gap: 6px; }}
.btn-main {{
  border: 0; border-radius: 9px; padding: 10px; font-size: 12.5px; font-weight: 800;
  color: #fff; background: linear-gradient(135deg, #059669, #0284c7); cursor: pointer; text-align: center;
}}
.btn-sec {{
  border: 1px solid var(--border); border-radius: 9px; padding: 9px; font-size: 12px; font-weight: 700;
  color: #e2e8f0; background: var(--surface-2); cursor: pointer; text-align: center; text-decoration: none; display: block;
}}
.hint {{ font-size: 10.5px; color: var(--muted); line-height: 1.35; }}
.status-msg {{ font-size: 11px; padding: 7px 9px; border-radius: 8px; display: none; }}
.status-msg.ok {{ display: block; background: rgba(34,197,94,0.16); color: #86efac; border: 1px solid rgba(34,197,94,0.35); }}
.status-msg.err {{ display: block; background: rgba(239,68,68,0.16); color: #fca5a5; border: 1px solid rgba(239,68,68,0.35); }}
.status-msg.info {{ display: block; background: rgba(56,189,248,0.16); color: #bae6fd; border: 1px solid rgba(56,189,248,0.35); }}
.chips {{ display: flex; flex-wrap: wrap; gap: 4px; }}
.chip {{
  border: 1px solid var(--border); background: var(--surface-2); color: #cbd5e1;
  border-radius: 7px; padding: 3px 7px; font-size: 10.5px; font-weight: 600;
}}
.chip-btn {{
  border: 1px solid var(--border); background: var(--surface-2); color: #cbd5e1;
  border-radius: 7px; padding: 4px 8px; font-size: 10.5px; font-weight: 600;
  cursor: pointer; display: inline-flex; align-items: center; gap: 4px;
}}
.chip-btn.fav-on {{
  background: rgba(245, 158, 11, 0.18); border-color: rgba(245, 158, 11, 0.55); color: #fde68a; font-weight: 700;
}}
.chip-btn.sug {{ background: rgba(255,255,255,0.03); color: var(--muted); font-size: 10px; padding: 3px 7px; }}
.chip-btn.sug:active {{ background: rgba(245,158,11,0.16); color: #fde68a; }}
.fav-field {{ display: flex; flex-direction: column; gap: 5px; padding-top: 4px; border-top: 1px solid rgba(148,163,184,0.12); }}
.fav-field:first-of-type {{ border-top: 0; padding-top: 0; }}
.fav-lbl {{ font-size: 11px; font-weight: 700; color: #e2e8f0; }}
.fav-add-row {{ display: flex; gap: 5px; }}
.fav-add-row .inp {{ padding: 6px 8px; font-size: 11.5px; }}

/* Закреплённый блок «⭐ Любимые» вверху Таблиц */
.fav-board {{
  background: linear-gradient(180deg, rgba(245, 158, 11, 0.11), rgba(19, 28, 49, 0.96));
  border-bottom: 1.5px solid rgba(245, 158, 11, 0.38);
  padding: 7px 7px 6px;
  display: flex; flex-direction: column; gap: 5px;
}}
.fav-board-head {{
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
}}
.fav-board-title {{ font-size: 11px; font-weight: 800; color: #fde68a; letter-spacing: 0.01em; }}
.fav-board-acts {{ display: flex; gap: 4px; }}
.fav-sec {{
  background: rgba(11, 17, 32, 0.55); border: 1px solid rgba(245, 158, 11, 0.22);
  border-radius: 8px; overflow: hidden;
}}
.fav-sec-head {{
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 4px 7px; background: rgba(245, 158, 11, 0.1);
  font-size: 10.5px; font-weight: 800; color: #fef3c7;
}}
.fav-cnt {{ font-size: 9.5px; font-weight: 700; padding: 1px 5px; border-radius: 5px; }}
.fav-cnt.ok {{ background: rgba(16, 185, 129, 0.2); color: #6ee7b7; }}
.fav-cnt.none {{ background: rgba(148, 163, 184, 0.16); color: #94a3b8; }}
.fav-hit {{
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 5px 7px; border-top: 1px solid rgba(148, 163, 184, 0.1);
  border-left: 2.5px solid #f59e0b; cursor: pointer; font-size: 10.8px;
}}
.fav-hit:active {{ background: rgba(245, 158, 11, 0.14); }}
.fav-hit-main {{ min-width: 0; flex: 1 1 auto; display: flex; flex-direction: column; gap: 1px; }}
.fav-hit-l1 {{ display: flex; align-items: center; gap: 4px; white-space: nowrap; overflow: hidden; }}
.fav-hit-l2 {{ font-size: 9.8px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.fav-miss {{
  padding: 5px 7px; border-top: 1px solid rgba(148, 163, 184, 0.08);
  font-size: 10px; color: var(--muted); display: flex; flex-wrap: wrap; align-items: center; gap: 4px;
}}
.fav-jump {{
  border: 1px solid rgba(56, 189, 248, 0.4); background: rgba(56, 189, 248, 0.14);
  color: #bae6fd; border-radius: 5px; padding: 1px 6px; font-size: 9.5px; font-weight: 700; cursor: pointer;
}}
.fav-star {{ color: #fbbf24; font-size: 10px; margin-right: 2px; }}
.hist-table tr.is-fav td:first-child {{ border-left: 2.5px solid #f59e0b; }}

/* Нижняя навигация */
.bottom-nav {{
  flex: 0 0 auto; height: calc(46px + env(safe-area-inset-bottom, 0px));
  padding-bottom: env(safe-area-inset-bottom, 0px);
  display: grid; grid-template-columns: repeat(3, 1fr);
  background: var(--surface); border-top: 1px solid var(--border);
  border-radius: 11px 11px 0 0; margin: 0 -7px;
}}
.nav-btn {{
  border: 0; background: transparent; color: var(--muted);
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 1px; cursor: pointer; font-size: 10px; font-weight: 700; padding: 3px 0;
}}
.nav-btn .ico {{ font-size: 15px; line-height: 1.1; }}
.nav-btn.active {{ color: #38bdf8; }}

/* Модалка */
.modal-bg {{
  position: fixed; inset: 0; background: rgba(2,6,23,0.75); backdrop-filter: blur(4px);
  display: none; align-items: flex-end; justify-content: center; z-index: 100; padding: 8px;
}}
.modal-bg.open {{ display: flex; }}
.sheet {{
  width: 100%; max-width: 560px; max-height: 88dvh; overflow-y: auto;
  background: #111a2e; border: 1px solid rgba(148,163,184,0.28); border-radius: 16px;
  padding: 13px 13px calc(13px + env(safe-area-inset-bottom, 0px));
  display: flex; flex-direction: column; gap: 9px;
}}
.sheet-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
.sheet-title {{ font-size: 15.5px; font-weight: 800; line-height: 1.25; }}
.sheet-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
.close-btn {{
  width: 28px; height: 28px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text); font-size: 15px; cursor: pointer; flex-shrink: 0;
}}
.sheet-price {{ background: var(--surface-2); border-radius: 10px; padding: 9px 11px; display: flex; flex-direction: column; gap: 3px; }}
.sheet-price .big {{ font-size: 19px; font-weight: 800; color: #fff; }}
.sheet-price .sub {{ font-size: 11.5px; color: #cbd5e1; }}
.sheet-box {{
  background: rgba(255,255,255,0.03); border: 1px solid var(--border);
  border-radius: 10px; padding: 8px 10px; display: flex; flex-direction: column; gap: 4px; font-size: 12px;
}}
.sheet-box.ok {{ border-color: rgba(16,185,129,0.45); background: rgba(16,185,129,0.08); }}
.sheet-box.warn {{ border-color: rgba(251,146,60,0.5); background: rgba(251,146,60,0.09); }}
.sheet-box.bad {{ border-color: rgba(239,68,68,0.5); background: rgba(239,68,68,0.1); }}
.box-label {{ font-size: 10px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); font-weight: 700; }}
.sheet-actions {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr)); gap: 7px; }}
.act-btn {{
  display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  padding: 9px 8px; border-radius: 9px; text-decoration: none; font-weight: 700; font-size: 12px; text-align: center;
}}
.act-primary {{ background: #2563eb; color: #fff; }}
.act-emerald {{ background: #059669; color: #fff; }}
.act-violet {{ background: #7c3aed; color: #fff; }}
.act-map {{ background: var(--surface-2); color: #e2e8f0; border: 1px solid var(--border); }}
.toast {{
  position: fixed; bottom: 58px; left: 50%; transform: translateX(-50%);
  background: #1e293b; color: #f8fafc; border: 1px solid rgba(148,163,184,0.35);
  padding: 7px 12px; border-radius: 9px; font-size: 11.5px; z-index: 200; display: none; max-width: 92vw; text-align: center;
}}
</style>
</head>
<body>
<div class="app">
  <header class="topbar">
    <div class="topbar-left">
      <span class="brand">{APP_NAME}</span>
      <span class="ts-pill" id="topTs">—</span>
      <div class="rates" id="topRates"></div>
    </div>
    <button class="icon-btn" id="pwaBtn" type="button" title="Установить приложение">📲</button>
  </header>

  <div class="mode-strip">
    <button class="mbtn on" data-src="all" type="button">🏆 Лучшее</button>
    <button class="mbtn" data-src="tour" type="button">📦 Туры ТО</button>
    <button class="mbtn" data-src="diy" type="button">🧩 Авиа+Отель</button>
    <button class="mbtn safe on" id="toggleGulfBtn" type="button">🛡️ Без ОАЭ/Дохи</button>
    <button class="mbtn gds on" id="toggleNoGdsBtn" type="button">🚫 Без PAC</button>
  </div>

  <div class="views">
    <!-- ВКЛАДКА 1: ГРАФИКИ И ОБЗОР -->
    <main class="view active" id="view-charts">
      <section class="tiles" id="tiles"></section>

      <section class="chart-card">
        <div class="chart-bar">
          <div class="legend">
            <span class="leg-item"><i class="dot" style="background:var(--eg)"></i>ЕГ</span>
            <span class="leg-item"><i class="dot" style="background:var(--th)"></i>ТЙ</span>
            <span class="leg-item"><i class="dot" style="background:var(--vn)"></i>ВТ</span>
            <span class="leg-item"><i class="dot" style="background:var(--goa)"></i>ГОА</span>
            <span class="leg-item"><i class="dot dash"></i>$</span>
          </div>
          <div class="corr" id="corrBar"></div>
        </div>
        <div class="chart-wrap">
          <canvas id="mainChart"></canvas>
        </div>
      </section>

      <section class="hotels-wrap">
        <div class="section-bar" id="secBar"></div>
        <div class="hotels-list" id="hotelsList"></div>
      </section>
    </main>

    <!-- ВКЛАДКА 2: ТАБЛИЦЫ ПО СТРАНАМ И ГОРОДАМ -->
    <section class="view" id="view-tables">
      <div class="subtabs" id="tblCountryTabs"></div>
      <div class="tbl-controls">
        <input class="tbl-input" id="tblSearch" type="search" placeholder="Поиск: город, отель, курорт, оператор…">
        <select class="tbl-select" id="tblSort">
          <option value="date_desc">Свежие</option>
          <option value="price_asc">Дешевле</option>
        </select>
      </div>
      <div class="tbl-scroll">
        <div id="favPinBoard"></div>
        <table class="hist-table">
          <thead>
            <tr>
              <th>Даты · Тип</th>
              <th>Цена</th>
              <th>Отель · Пляж</th>
              <th>Рейс</th>
            </tr>
          </thead>
          <tbody id="tblBody"></tbody>
        </table>
      </div>
    </section>

    <!-- ВКЛАДКА 3: НАСТРОЙКИ И УПРАВЛЕНИЕ -->
    <section class="view scroll-view" id="view-settings">
      <div class="set-card" style="border-color:rgba(245,158,11,0.38);">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <div class="set-title" style="color:#fde68a;">⭐ Любимые (обязательный показ в таблице)</div>
          <button class="pill-btn" id="resetFavBtn" type="button">Сбросить</button>
        </div>
        <div class="hint">Всё указанное ниже всегда закрепляется вверху вкладки «Таблицы» (если есть в замере — показывает лучшие цены; если нет — явно пишет, чего нет, и подсказывает другие страны). Изменения сохраняются мгновенно.</div>

        <div class="fav-field">
          <div class="fav-lbl">✈️ Любимые города вылета</div>
          <div class="chips" id="favCitiesChips"></div>
          <div class="fav-add-row">
            <input class="inp" id="favCityInp" type="text" placeholder="Например: Астана, Челябинск, Москва…">
            <button class="pill-btn active" id="favCityAddBtn" type="button">+ Добавить</button>
          </div>
          <div class="chips" id="favCitiesSug"></div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">🏝️ Любимые города отдыха / курорты</div>
          <div class="chips" id="favResortsChips"></div>
          <div class="fav-add-row">
            <input class="inp" id="favResortInp" type="text" placeholder="Например: Дананг, Пхукет, Самуи, Нячанг…">
            <button class="pill-btn active" id="favResortAddBtn" type="button">+ Добавить</button>
          </div>
          <div class="chips" id="favResortsSug"></div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">🛫 Любимые авиакомпании</div>
          <div class="chips" id="favAirlinesChips"></div>
          <div class="fav-add-row">
            <input class="inp" id="favAirlineInp" type="text" placeholder="Эйр Астана, Cathay, VietJet, Аэрофлот…">
            <button class="pill-btn active" id="favAirlineAddBtn" type="button">+ Добавить</button>
          </div>
          <div class="chips" id="favAirlinesSug"></div>
        </div>
      </div>

      <div class="set-card">
        <div class="set-title">Принципы безопасности «{APP_NAME}»</div>
        <div class="rule-box">
          <b>🛡️ Египет — только готовый пакетный тур от туроператора:</b> самостоятельные сборки и GDS-агрегаторы для Египта жёстко отключены ради гарантий туроператора (чартер/блок, трансфер, страховка, защита при отменах).
        </div>
        <div class="rule-box warn">
          <b>✈️ Защита от Персидского залива:</b> фильтр <b>«🛡️ Без ОАЭ/Дохи»</b> блокирует пересадки в ОАЭ (DXB/SHJ/AUH), Катаре (DOH), Бахрейне (BAH), Кувейте (KWI), Омане (MCT), Саудовской Аравии (RUH/JED) и их авиалинии. Для стыковочных сборок Aviasales, где календарь не раскрывает хаб, ставится предупреждение «⚠️ проверь стык.».
        </div>
        <div class="rule-box">
          <b>🚫 Отделение PAC Group и GDS-сборщиков:</b> фильтр <b>«🚫 Без PAC»</b> скрывает динамических GDS-сборщиков в Tourvisor, чтобы сравнивать настоящие пакетные туры классических ТО напрямую с честной сборкой Авиасейлс + Trip.com (с учётом 5 мест и 2 багажей).
        </div>
      </div>

      <div class="set-card">
        <div class="set-title">Активные города вылета (Россия + Казахстан)</div>
        <div class="chips" id="activeCitiesView"></div>
        <div class="hint" id="datesSummary"></div>
      </div>

      <div class="set-card">
        <div class="set-title">Обновление цен в 1 клик (Туры + Авиа)</div>
        <div style="display:flex;gap:5px;">
          <input class="inp" id="ghTokenInput" type="password" placeholder="Вставьте GitHub Token (хранится только на этом телефоне)">
          <button class="pill-btn" id="clearTokenBtn" type="button">Очистить</button>
        </div>
        <div id="setStatus" class="status-msg"></div>
        <div class="btn-row">
          <button class="btn-main" id="runBothBtn" type="button">🔄 Запустить сбор: Tourvisor + Aviasales</button>
          <a class="btn-sec" href="../">⚙️ Настройки фильтров «Турвизор-В» (Туры) ↗</a>
          <a class="btn-sec" href="../aviasales/">⚙️ Настройки «Авиасейлс-В» (Авиа + Отели) ↗</a>
          <button class="btn-sec" id="installPwaCardBtn" type="button">📲 Установить «{APP_NAME}» на экран (PWA)</button>
          <a class="btn-sec" href="./combo-v.apk" download="Tour-Avia-V.apk">📦 Скачать APK «{APP_NAME}» для Android (на почту / другой телефон)</a>
        </div>
      </div>
    </section>
  </div>

  <nav class="bottom-nav">
    <button class="nav-btn active" data-tab="charts" type="button"><span class="ico">📊</span><span>Обзор</span></button>
    <button class="nav-btn" data-tab="tables" type="button"><span class="ico">📋</span><span>Таблицы</span></button>
    <button class="nav-btn" data-tab="settings" type="button"><span class="ico">⚙️</span><span>Управление</span></button>
  </nav>
</div>

<div class="modal-bg" id="modalBg" role="dialog" aria-modal="true">
  <div class="sheet" id="sheet"></div>
</div>
<div class="toast" id="toast"></div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
<script>
const APP = {data_json};
const COLORS = {{ "Египет": "#f59e0b", "Таиланд": "#10b981", "Вьетнам": "#38bdf8", "Гоа": "#a855f7" }};
const SHORT_CN = {{ "Египет": "ЕГ", "Таиланд": "ТЙ", "Вьетнам": "ВТ", "Гоа": "ГОА" }};
const SHORT_CITY = {{
  "Екатеринбург": "Екб", "Челябинск": "Чел", "Уфа": "Уфа", "Казань": "Каз",
  "Москва": "Мск", "Новосибирск": "Нск", "Омск": "Омск", "С.Петербург": "СПб",
  "Самара": "Сам", "Тюмень": "Тюм", "Пермь": "Пермь", "Астана": "Аст",
  "Алматы": "Алм", "Костанай": "Кост", "Актобе": "Акт", "Шымкент": "Шым"
}};
const TOKEN_KEY = "tv_v_github_token";

let activeTab = "charts";
let sourceMode = "all";   // all | tour | diy
let noGulf = true;
let noGds = true;
let selectedRunIdx = Math.max(0, APP.runs.length - 1);
let selectedCountry = null;
let tblCountry = "Египет";
let chart = null;

function esc(s) {{
  return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}}
function fmtRub(n) {{ return n ? Math.round(n).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g, " ") + " ₽" : "—"; }}
function fmtK(n) {{ return n ? Math.round(n / 1000) + "т" : "—"; }}
function shortCity(c) {{ return SHORT_CITY[c] || (c ? c.slice(0, 4) : ""); }}
function shortTs(ts) {{
  if (!ts) return "—";
  const m = ts.match(/^\\d{{4}}-(\\d{{2}})-(\\d{{2}})\\s+(\\d{{2}}:\\d{{2}})/);
  return m ? `${{m[2]}}.${{m[1]}} ${{m[3]}}` : ts.slice(0, 16);
}}
function shortDate(iso) {{
  if (!iso) return "";
  const m = iso.match(/^\\d{{4}}-(\\d{{2}})-(\\d{{2}})/);
  return m ? `${{m[2]}}.${{m[1]}}` : iso;
}}
function showToast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg; t.style.display = "block";
  clearTimeout(window._tT); window._tT = setTimeout(() => {{ t.style.display = "none"; }}, 3000);
}}

function filterOffers(run, cn) {{
  if (!run || !run.countries) return [];
  const raw = run.countries[cn] || [];
  return raw.filter((o) => {{
    if (cn === "Египет" && o.source !== "tour_classic") return false;
    if (noGds && o.source === "tour_gds") return false;
    if (noGulf && o.gulf_status === "gulf_risk") return false;
    if (sourceMode === "tour" && o.source === "diy_combo") return false;
    if (sourceMode === "diy" && cn !== "Египет" && o.source !== "diy_combo") return false;
    return true;
  }}).sort((a, b) => (a.total_price_rub || 0) - (b.total_price_rub || 0));
}}

function bestOffer(run, cn) {{
  const list = filterOffers(run, cn);
  return list.length ? list[0] : null;
}}

function pearson(xs, ys) {{
  if (xs.length < 2) return null;
  const n = xs.length;
  const mx = xs.reduce((a,b)=>a+b,0)/n, my = ys.reduce((a,b)=>a+b,0)/n;
  let num=0, dx=0, dy=0;
  for (let i=0;i<n;i++) {{ const a=xs[i]-mx, b=ys[i]-my; num+=a*b; dx+=a*a; dy+=b*b; }}
  const den = Math.sqrt(dx*dy);
  return den === 0 ? null : num / den;
}}

// PWA
let deferredPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => {{ e.preventDefault(); deferredPrompt = e; }});
async function handleInstallPwa() {{
  if (deferredPrompt) {{
    deferredPrompt.prompt();
    try {{ await deferredPrompt.userChoice; }} catch (_) {{}}
    deferredPrompt = null;
  }} else {{
    showToast("Меню браузера (⋮) → «Добавить на гл. экран» или скачайте APK ниже");
  }}
}}
document.getElementById("pwaBtn").addEventListener("click", handleInstallPwa);
document.getElementById("installPwaCardBtn").addEventListener("click", handleInstallPwa);
if ("serviceWorker" in navigator) {{ navigator.serviceWorker.register("./sw.js").catch(() => {{}}); }}

// Фильтры верхней полосы
document.querySelectorAll(".mbtn[data-src]").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    sourceMode = btn.dataset.src;
    document.querySelectorAll(".mbtn[data-src]").forEach((b) => b.classList.toggle("on", b.dataset.src === sourceMode));
    renderAll();
  }});
}});
document.getElementById("toggleGulfBtn").addEventListener("click", (e) => {{
  noGulf = !noGulf;
  e.currentTarget.classList.toggle("on", noGulf);
  renderAll();
}});
document.getElementById("toggleNoGdsBtn").addEventListener("click", (e) => {{
  noGds = !noGds;
  e.currentTarget.classList.toggle("on", noGds);
  renderAll();
}});

// Навигация
function switchTab(tab) {{
  activeTab = tab;
  document.querySelectorAll(".view").forEach((el) => el.classList.remove("active"));
  document.getElementById("view-" + tab).classList.add("active");
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  if (tab === "tables") renderTableView();
  if (tab === "settings") renderSettingsView();
  if (tab === "charts" && chart) chart.resize();
}}
document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

function renderHeader(run) {{
  document.getElementById("topTs").textContent = run ? shortTs(run.timestamp_msk) : APP.built_msk;
  const rEl = document.getElementById("topRates");
  if (!run) {{ rEl.innerHTML = ""; return; }}
  const parts = [];
  if (run.usd_rub) parts.push(`<span>$<b>${{Number(run.usd_rub).toFixed(1)}}</b></span>`);
  if (run.kzt_rub) parts.push(`<span>₸<b>${{Number(run.kzt_rub).toFixed(3)}}</b></span>`);
  rEl.innerHTML = parts.join("");
}}

function renderCorr() {{
  const parts = [];
  APP.countries.forEach((cn) => {{
    const xs = [], ys = [];
    APP.runs.forEach((r) => {{
      const o = bestOffer(r, cn);
      if (o && o.total_price_rub && r.usd_rub) {{ xs.push(o.total_price_rub); ys.push(r.usd_rub); }}
    }});
    const val = pearson(xs, ys);
    if (val !== null) parts.push(`${{SHORT_CN[cn]}} <b>${{val.toFixed(2)}}</b>`);
  }});
  document.getElementById("corrBar").innerHTML = parts.length ? "r: " + parts.join(" · ") : "r: ≥2 замера";
}}

function renderTiles(run, prevRun) {{
  const wrap = document.getElementById("tiles");
  wrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const c = bestOffer(run, cn);
    const p = prevRun ? bestOffer(prevRun, cn) : null;
    let dHtml = `<span class="tile-delta flat">·</span>`;
    if (c && p && c.total_price_rub && p.total_price_rub) {{
      const dk = Math.round((c.total_price_rub - p.total_price_rub) / 1000);
      if (dk < 0) dHtml = `<span class="tile-delta down">▼${{dk}}</span>`;
      else if (dk > 0) dHtml = `<span class="tile-delta up">▲+${{dk}}</span>`;
      else dHtml = `<span class="tile-delta flat">=0</span>`;
    }}
    const srcCls = !c ? "" : (c.source === "tour_classic" ? "classic" : (c.source === "diy_combo" ? "diy" : "gds"));
    const srcLbl = !c ? (cn === "Египет" ? "🛡️Тур ТО" : "нет") : (c.source === "tour_classic" ? "📦Тур ТО" : (c.source === "diy_combo" ? "🧩Сборка" : "🔄GDS"));
    const el = document.createElement("div");
    el.className = "tile" + (selectedCountry === cn ? " active" : "") + (selectedCountry && selectedCountry !== cn ? " dim" : "");
    el.style.setProperty("--accent", COLORS[cn] || "#94a3b8");
    el.innerHTML = `
      <div class="tile-head"><span class="tile-name">${{esc(cn)}}</span>${{dHtml}}</div>
      <div class="tile-price">${{c ? fmtK(c.total_price_rub) + "₽" : "—"}}</div>
      <div class="tile-meta">${{c ? esc(shortCity(c.departure_city)) + "·" + esc(c.rooms_short) : "—"}}</div>
      <div class="tile-src ${{srcCls}}">${{srcLbl}}</div>`;
    el.onclick = () => {{
      selectedCountry = (selectedCountry === cn) ? null : cn;
      renderDashboard(false);
      updateChartHighlight();
    }};
    wrap.appendChild(el);
  }});
}}

function gulfBadgeHtml(card) {{
  if (card.gulf_status === "safe_direct") return `<span class="htag safe">🛡️прям</span>`;
  if (card.gulf_status === "safe_verified") return `<span class="htag safe">🛡️без ОАЭ</span>`;
  if (card.gulf_status === "gulf_risk") return `<span class="htag warn">⚠️Залив</span>`;
  return `<span class="htag warn">⚠️стык?</span>`;
}}

function renderHotels(run) {{
  const secBar = document.getElementById("secBar");
  const list = document.getElementById("hotelsList");
  const isLatest = selectedRunIdx === APP.runs.length - 1;
  if (!run) {{
    secBar.innerHTML = `<span>Нет данных</span>`;
    list.innerHTML = `<div class="empty-row">Запустите обновление цен во вкладке «Управление»</div>`;
    return;
  }}

  const modeLabel = selectedCountry
    ? `${{selectedCountry}}${{selectedCountry === "Египет" ? " (🛡️ только тур ТО)" : " · Топ-4"}}`
    : "Лучшие по 4 странам";
  if (!isLatest) {{
    secBar.className = "section-bar hist";
    secBar.innerHTML = `<span>📅 ${{esc(shortTs(run.timestamp_msk))}} · ${{esc(modeLabel)}}</span><button class="pill-btn" id="backLatestBtn" type="button">К последнему</button>`;
    document.getElementById("backLatestBtn").onclick = () => {{ selectedRunIdx = APP.runs.length - 1; renderDashboard(false); updateChartHighlight(); }};
  }} else {{
    secBar.className = "section-bar";
    secBar.innerHTML = `<span>${{esc(modeLabel)}}</span><button class="pill-btn ${{selectedCountry === null ? "active" : ""}}" id="allModeBtn" type="button">Все 4</button>`;
    document.getElementById("allModeBtn").onclick = () => {{
      if (selectedCountry !== null) {{ selectedCountry = null; renderDashboard(false); updateChartHighlight(); }}
    }};
  }}

  let items = [];
  if (selectedCountry) {{
    items = filterOffers(run, selectedCountry).slice(0, 4).map((c, idx) => ({{
      card: c, badge: "#" + (idx + 1), color: COLORS[selectedCountry]
    }}));
  }} else {{
    APP.countries.forEach((cn) => {{
      const c = bestOffer(run, cn);
      if (c) items.push({{ card: c, badge: SHORT_CN[cn], color: COLORS[cn] }});
    }});
  }}

  list.innerHTML = "";
  if (!items.length) {{
    list.innerHTML = `<div class="empty-row">Нет предложений под выбранные фильтры (попробуйте переключить режим «🏆 Лучшее» или снять фильтр)</div>`;
    return;
  }}

  items.forEach(({{ card, badge, color }}) => {{
    const row = document.createElement("div");
    row.className = "hrow";
    row.style.setProperty("--accent", color);
    const starsStr = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
    const ratStr = card.hotel_rating > 0 ? Number(card.hotel_rating).toFixed(1) : "";
    const beachWarn = card.has_shuttle ? " warn" : "";
    row.innerHTML = `
      <div class="hrow-body">
        <div class="hrow-l1">
          <span class="cbadge">${{esc(badge)}}</span>
          <span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span>
          <span class="hprice">${{fmtRub(card.total_price_rub)}}</span>
          <span class="hcity">${{esc(shortCity(card.departure_city))}}</span>
          <span class="hdates">${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н</span>
        </div>
        <div class="hrow-l2">
          <span class="hname">${{esc(card.hotel_name)}}</span>
          <span class="hstars">${{esc(starsStr)}} ${{esc(ratStr)}}</span>
          <span class="htag">${{esc(card.flight_badge)}}</span>
          ${{gulfBadgeHtml(card)}}
          <span class="htag${{beachWarn}}">${{esc(card.beach_badge)}}</span>
        </div>
      </div>
      <div class="hopen">↗</div>`;
    row.onclick = () => openModal(card, run.timestamp_msk);
    list.appendChild(row);
  }});
}}

function initChart() {{
  if (!APP.runs.length || typeof Chart === "undefined") return;
  if (chart) {{ chart.destroy(); chart = null; }}
  const ctx = document.getElementById("mainChart").getContext("2d");
  const labels = APP.runs.map((r) => shortTs(r.timestamp_msk));
  const ptR = APP.runs.length <= 14 ? 4 : 2.5;

  const datasets = APP.countries.map((cn) => ({{
    label: cn,
    data: APP.runs.map((r) => {{ const c = bestOffer(r, cn); return c ? c.total_price_rub : null; }}),
    borderColor: COLORS[cn],
    backgroundColor: COLORS[cn],
    borderWidth: selectedCountry && selectedCountry !== cn ? 1.1 : (selectedCountry === cn ? 3 : 2),
    tension: 0.25,
    spanGaps: true,
    yAxisID: "y",
    pointRadius: (c2) => (c2.dataIndex === selectedRunIdx ? ptR + 2 : ptR),
    pointHitRadius: 18,
    pointBorderColor: "#0b1120",
    pointBorderWidth: 1.4,
  }}));

  datasets.push({{
    label: "USD/RUB",
    data: APP.runs.map((r) => r.usd_rub || null),
    borderColor: "#f43f5e", backgroundColor: "#f43f5e",
    borderWidth: 1.4, borderDash: [4, 3], tension: 0.2, spanGaps: true, yAxisID: "y1",
    pointRadius: (c2) => (c2.dataIndex === selectedRunIdx ? 4 : 1.8), pointHitRadius: 16,
  }});

  chart = new Chart(ctx, {{
    type: "line",
    data: {{ labels, datasets }},
    options: {{
      responsive: true, maintainAspectRatio: false, animation: {{ duration: 150 }},
      interaction: {{ mode: "index", intersect: false }},
      onClick: (evt) => {{
        const pts = chart.getElementsAtEventForMode(evt, "index", {{ intersect: false }}, true);
        if (pts && pts.length) {{
          selectedRunIdx = pts[0].index;
          renderDashboard(false);
          updateChartHighlight();
        }}
      }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          backgroundColor: "rgba(15,23,42,0.95)", borderColor: "rgba(148,163,184,0.25)", borderWidth: 1,
          titleFont: {{ size: 10.5 }}, bodyFont: {{ size: 10.5 }}, padding: 6,
          callbacks: {{
            label: (c) => c.dataset.yAxisID === "y1"
              ? ` USD: ${{Number(c.parsed.y).toFixed(2)}} ₽`
              : ` ${{c.dataset.label}}: ${{fmtRub(c.parsed.y)}}`
          }}
        }}
      }},
      scales: {{
        x: {{ ticks: {{ color: "#94a3b8", font: {{ size: 8.5 }}, maxTicksLimit: 6, maxRotation: 0 }}, grid: {{ color: "rgba(148,163,184,0.08)" }} }},
        y: {{ position: "left", ticks: {{ color: "#94a3b8", font: {{ size: 8.5 }}, maxTicksLimit: 5, callback: (v) => Math.round(v/1000) + "т" }}, grid: {{ color: "rgba(148,163,184,0.1)" }} }},
        y1: {{ position: "right", grid: {{ drawOnChartArea: false }}, ticks: {{ color: "#fda4af", font: {{ size: 8.5 }}, maxTicksLimit: 4, callback: (v) => "$" + Number(v).toFixed(0) }} }}
      }}
    }}
  }});
}}

function updateChartHighlight() {{
  if (!chart) return;
  chart.data.datasets.forEach((ds) => {{
    if (ds.yAxisID === "y1") return;
    if (!selectedCountry) {{
      ds.borderWidth = 2; ds.borderColor = COLORS[ds.label]; ds.backgroundColor = COLORS[ds.label];
    }} else if (ds.label === selectedCountry) {{
      ds.borderWidth = 3; ds.borderColor = COLORS[ds.label]; ds.backgroundColor = COLORS[ds.label];
    }} else {{
      ds.borderWidth = 1.1; ds.borderColor = "rgba(148,163,184,0.22)"; ds.backgroundColor = "rgba(148,163,184,0.22)";
    }}
  }});
  chart.update("none");
}}

function renderDashboard(rebuildChart = true) {{
  const run = APP.runs[selectedRunIdx] || null;
  const prevRun = selectedRunIdx > 0 ? APP.runs[selectedRunIdx - 1] : null;
  renderHeader(run);
  renderCorr();
  renderTiles(run, prevRun);
  renderHotels(run);
  if (rebuildChart) initChart();
}}

// === ⭐ ЛЮБИМЫЕ (города вылета, курорты, авиакомпании) ===
const FAV_KEY = "tour_avia_v_favorites_v1";
let favCollapsed = false;

const FAV_PRESET_CITIES = ["Астана", "Алматы", "Челябинск", "Екатеринбург", "Москва", "Новосибирск", "Казань", "Уфа", "Омск", "Костанай"];
const FAV_PRESET_RESORTS = ["Дананг", "Пхукет", "Самуи", "Нячанг", "Фукуок", "Муйне", "Краби", "Хургада", "Шарм-эль-Шейх", "Северный Гоа"];
const FAV_PRESET_AIRLINES = ["Air Astana", "Cathay Pacific", "VietJet Air", "Аэрофлот", "SCAT", "Turkish Airlines", "Bangkok Airways", "AlMasria", "Икар"];

const AIRLINE_SYNONYMS = [
  ["air astana", "эйр астана", "астана", "kc"],
  ["cathay pacific", "cathay", "катай", "кэтэй", "cx"],
  ["vietjet", "vietjet air", "вьетджет", "vj"],
  ["аэрофлот", "aeroflot", "su"],
  ["scat", "scat airlines", "скат", "dv"],
  ["bangkok airways", "бангкок", "pg"],
  ["turkish airlines", "turkish", "туркиш", "tk"],
  ["pegasus", "пегасус", "pc"],
  ["almasria", "almasria universal", "альмасрия", "uj"],
  ["икар", "ikar", "eo"],
  ["s7", "s7 airlines", "сибирь"],
  ["uzbekistan", "uzbekistan airways", "узбекистан", "hy"],
  ["airasia", "air asia", "эйр азия", "fd", "ak", "xj"],
  ["vietnam airlines", "вьетнам", "vn"],
  ["air cairo", "эйр каир", "sm"],
];

const RESORT_SYNONYMS = [
  ["дананг", "danang", "da nang", "dad"],
  ["пхукет", "phuket", "hkt", "патонг", "карон", "ката"],
  ["самуи", "samui", "usm", "чавенг"],
  ["нячанг", "nha trang", "cxr", "камрань"],
  ["фукуок", "phu quoc", "pqc"],
  ["муйне", "фантьет", "mui ne", "phan thiet"],
  ["краби", "krabi", "kbv"],
  ["хургада", "hurghada", "hrg"],
  ["шарм-эль-шейх", "шарм", "sharm", "ssh"],
  ["северный гоа", "южный гоа", "гоа", "goa", "goi", "gox"],
];

const CITY_SYNONYMS = [
  ["астана", "нур-султан", "nqz", "tse"],
  ["алматы", "алма-ата", "ala"],
  ["москва", "мск", "mow", "svo", "dme", "vko"],
  ["екатеринбург", "екб", "svx"],
  ["челябинск", "чек", "cek"],
  ["новосибирск", "нск", "ovb"],
  ["казань", "kzn"],
  ["уфа", "ufa"],
  ["омск", "oms"],
  ["костанай", "ksn"],
  ["актобе", "akx"],
];

function getDefaultFavorites() {{
  const def = APP.default_favorites || {{}};
  return {{
    cities: Array.isArray(def.cities) ? def.cities.slice() : ["Астана"],
    resorts: Array.isArray(def.resorts) ? def.resorts.slice() : ["Дананг", "Самуи"],
    airlines: Array.isArray(def.airlines) ? def.airlines.slice() : ["Air Astana", "Cathay Pacific"],
  }};
}}

function loadFavorites() {{
  try {{
    const raw = localStorage.getItem(FAV_KEY);
    if (raw) {{
      const p = JSON.parse(raw);
      if (p && Array.isArray(p.cities) && Array.isArray(p.resorts) && Array.isArray(p.airlines)) return p;
    }}
  }} catch (_) {{}}
  return getDefaultFavorites();
}}

let favorites = loadFavorites();

function saveFavorites(toastMsg) {{
  try {{ localStorage.setItem(FAV_KEY, JSON.stringify(favorites)); }} catch (_) {{}}
  if (toastMsg) showToast(toastMsg);
}}

function expandTerms(query, synGroups) {{
  const q = String(query || "").trim().toLowerCase();
  if (!q) return [];
  const terms = new Set([q]);
  synGroups.forEach((grp) => {{
    if (grp.some((g) => g === q || (q.length >= 3 && g.includes(q)) || (g.length >= 3 && q.includes(g)))) {{
      grp.forEach((g) => terms.add(g));
    }}
  }});
  return Array.from(terms);
}}

function cardMatchesCity(card, favCity) {{
  const hay = `${{card.departure_city || ""}} ${{card.origin_iata || ""}}`.toLowerCase();
  return expandTerms(favCity, CITY_SYNONYMS).some((t) => hay.includes(t));
}}

function cardMatchesResort(card, favResort) {{
  const hay = `${{card.resort || ""}} ${{card.hotel_name || ""}} ${{card.arrival_airport || ""}}`.toLowerCase();
  return expandTerms(favResort, RESORT_SYNONYMS).some((t) => hay.includes(t));
}}

function cardMatchesAirline(card, favAirline) {{
  const terms = expandTerms(favAirline, AIRLINE_SYNONYMS);
  const segParts = [];
  const segs = card.segments || {{}};
  ["forward", "reverse"].forEach((dir) => {{
    (segs[dir] || []).forEach((s) => {{
      if (s.airline) segParts.push(s.airline);
      if (s.flight_no) segParts.push(s.flight_no);
    }});
  }});
  const hay = `${{card.airlines || ""}} ${{segParts.join(" ")}}`.toLowerCase();
  return terms.some((t) => {{
    if (t.length <= 2) {{
      // Код авиакомпании (KC, CX, SU...) проверяем по префиксу номера рейса
      return segParts.some((p) => String(p).toLowerCase().startsWith(t));
    }}
    return hay.includes(t);
  }});
}}

function getCardFavoriteTags(card) {{
  const tags = [];
  (favorites.cities || []).forEach((x) => {{ if (cardMatchesCity(card, x)) tags.push(x); }});
  (favorites.resorts || []).forEach((x) => {{ if (cardMatchesResort(card, x)) tags.push(x); }});
  (favorites.airlines || []).forEach((x) => {{ if (cardMatchesAirline(card, x)) tags.push(x); }});
  return tags;
}}

function cardMatchesAnyFavorite(card) {{
  return getCardFavoriteTags(card).length > 0;
}}

function renderFavPinBoard() {{
  const board = document.getElementById("favPinBoard");
  if (!board) return;
  const totalFavs = (favorites.cities || []).length + (favorites.resorts || []).length + (favorites.airlines || []).length;
  if (!totalFavs) {{
    board.innerHTML = "";
    return;
  }}

  const run = APP.runs[selectedRunIdx] || APP.runs[APP.runs.length - 1] || null;
  const runTs = run ? run.timestamp_msk : "";

  const wrap = document.createElement("div");
  wrap.className = "fav-board";

  const head = document.createElement("div");
  head.className = "fav-board-head";
  const allNames = [].concat(favorites.cities || [], favorites.resorts || [], favorites.airlines || []).slice(0, 4).join(" · ");
  head.innerHTML = `
    <span class="fav-board-title">⭐ Любимые (${{totalFavs}}): ${{esc(allNames)}}${{totalFavs > 4 ? "…" : ""}}</span>
    <div class="fav-board-acts">
      <button class="pill-btn" id="favEditJumpBtn" type="button">⚙️ Изменить</button>
      <button class="pill-btn" id="favCollapseBtn" type="button">${{favCollapsed ? "Развернуть" : "Свернуть"}}</button>
    </div>`;
  wrap.appendChild(head);

  if (!favCollapsed && run) {{
    const itemsDef = [];
    (favorites.cities || []).forEach((v) => itemsDef.push({{ kind: "city", icon: "✈️", label: `Вылет: ${{v}}`, emptyNoun: `вылета из «${{v}}»`, val: v, fn: cardMatchesCity }}));
    (favorites.resorts || []).forEach((v) => itemsDef.push({{ kind: "resort", icon: "🏝️", label: `Курорт: ${{v}}`, emptyNoun: `курорта «${{v}}»`, val: v, fn: cardMatchesResort }}));
    (favorites.airlines || []).forEach((v) => itemsDef.push({{ kind: "airline", icon: "🛫", label: `Авиа: ${{v}}`, emptyNoun: `авиакомпании «${{v}}»`, val: v, fn: cardMatchesAirline }}));

    itemsDef.forEach((def) => {{
      const curList = filterOffers(run, tblCountry).filter((c) => def.fn(c, def.val));
      const sec = document.createElement("div");
      sec.className = "fav-sec";
      const sHead = document.createElement("div");
      sHead.className = "fav-sec-head";
      sHead.innerHTML = `
        <span>${{def.icon}} ${{esc(def.label)}}</span>
        <span class="fav-cnt ${{curList.length ? "ok" : "none"}}">${{curList.length ? "найдено: " + curList.length : "нет в «" + esc(tblCountry) + "»"}}</span>`;
      sec.appendChild(sHead);

      if (curList.length) {{
        curList.slice(0, 3).forEach((card) => {{
          const hit = document.createElement("div");
          hit.className = "fav-hit";
          const gTag = card.gulf_status === "safe_direct" ? "🛡️прям" : (card.gulf_status === "safe_verified" ? "🛡️без ОАЭ" : (card.gulf_status === "gulf_risk" ? "⚠️Залив" : "⚠️стык?"));
          hit.innerHTML = `
            <div class="fav-hit-main">
              <div class="fav-hit-l1">
                <span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span>
                <b style="color:#fff">${{fmtRub(card.total_price_rub)}}</b>
                <span style="color:#cbd5e1">${{esc(shortCity(card.departure_city))}} · ${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н</span>
              </div>
              <div class="fav-hit-l2">${{esc(card.hotel_name)}} · ${{esc(card.resort)}} · ${{esc(card.flight_badge)}} ${{gTag}} · ${{esc(card.airlines)}}</div>
            </div>
            <span style="color:#fde68a;font-size:12px;">↗</span>`;
          hit.onclick = () => openModal(card, runTs);
          sec.appendChild(hit);
        }});
      }} else {{
        // Проверяем, есть ли в других странах этого же замера
        const otherHits = [];
        APP.countries.forEach((cn) => {{
          if (cn === tblCountry) return;
          const m = filterOffers(run, cn).filter((c) => def.fn(c, def.val));
          if (m.length) otherHits.push({{ cn, minP: m[0].total_price_rub, cnt: m.length }});
        }});
        // Проверяем, не скрыто ли фильтрами (например, GDS/PAC) в текущем или других замерах
        const rawCur = ((run.countries && run.countries[tblCountry]) || []).filter((c) => def.fn(c, def.val));
        const hiddenByFilter = rawCur.length > 0;

        const miss = document.createElement("div");
        miss.className = "fav-miss";
        if (otherHits.length) {{
          const txt = document.createElement("span");
          txt.textContent = `В «${{tblCountry}}» нет ${{def.emptyNoun}}, но есть в:`;
          miss.appendChild(txt);
          otherHits.forEach((oh) => {{
            const jb = document.createElement("button");
            jb.type = "button";
            jb.className = "fav-jump";
            jb.textContent = `→ ${{oh.cn}} от ${{fmtK(oh.minP)}}₽`;
            jb.onclick = () => {{ tblCountry = oh.cn; renderTableView(); }};
            miss.appendChild(jb);
          }});
        }} else if (hiddenByFilter) {{
          const txt = document.createElement("span");
          txt.textContent = `Скрыто активными фильтрами («🚫Без PAC» или «🛡️Без ОАЭ») — найдено ${{rawCur.length}} шт.`;
          miss.appendChild(txt);
        }} else {{
          const txt = document.createElement("span");
          txt.textContent = `В текущем замере (${{shortTs(runTs)}}) нет предложений для ${{def.emptyNoun}}.`;
          miss.appendChild(txt);
        }}
        sec.appendChild(miss);
      }}
      wrap.appendChild(sec);
    }});
  }}

  board.innerHTML = "";
  board.appendChild(wrap);
  const editBtn = document.getElementById("favEditJumpBtn");
  if (editBtn) editBtn.onclick = () => switchTab("settings");
  const colBtn = document.getElementById("favCollapseBtn");
  if (colBtn) colBtn.onclick = () => {{ favCollapsed = !favCollapsed; renderFavPinBoard(); }};
}}

// === ТАБЛИЦЫ (группировка по выгодным городам) ===
function renderTableTabs() {{
  const wrap = document.getElementById("tblCountryTabs");
  wrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "subtab" + (tblCountry === cn ? " active" : "");
    b.style.setProperty("--accent", COLORS[cn]);
    b.textContent = cn;
    b.onclick = () => {{ tblCountry = cn; renderTableView(); }};
    wrap.appendChild(b);
  }});
}}

function renderTableView() {{
  renderTableTabs();
  renderFavPinBoard();
  const q = (document.getElementById("tblSearch").value || "").trim().toLowerCase();
  const sortMode = document.getElementById("tblSort").value;
  const groupsMap = new Map();

  APP.runs.forEach((run, rIdx) => {{
    const offers = filterOffers(run, tblCountry);
    offers.forEach((card) => {{
      if (q) {{
        const hay = `${{card.hotel_name}} ${{card.resort}} ${{card.departure_city}} ${{card.tour_operator}} ${{card.airlines}} ${{card.source_label}}`.toLowerCase();
        if (!hay.includes(q)) return;
      }}
      const city = card.departure_city || "Вылет";
      const gKey = `${{rIdx}}||${{city}}`;
      const p = card.total_price_rub || 0;
      if (!groupsMap.has(gKey)) {{
        groupsMap.set(gKey, {{ rIdx, ts: run.timestamp_msk, city, minPrice: p, rows: [] }});
      }}
      const grp = groupsMap.get(gKey);
      if (p > 0 && (grp.minPrice === 0 || p < grp.minPrice)) grp.minPrice = p;
      grp.rows.push({{ ts: run.timestamp_msk, card }});
    }});
  }});

  const groups = Array.from(groupsMap.values());
  groups.forEach((g) => g.rows.sort((a, b) => (a.card.total_price_rub || 0) - (b.card.total_price_rub || 0)));
  if (sortMode === "price_asc") {{
    groups.sort((a, b) => (a.minPrice - b.minPrice) || (b.rIdx - a.rIdx));
  }} else {{
    groups.sort((a, b) => (b.rIdx - a.rIdx) || (a.minPrice - b.minPrice));
  }}

  const tbody = document.getElementById("tblBody");
  tbody.innerHTML = "";
  if (!groups.length) {{
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:var(--muted);padding:18px;">Нет предложений под выбранные фильтры</td></tr>`;
    return;
  }}

  const runCounters = {{}};
  groups.forEach((grp) => {{
    runCounters[grp.rIdx] = (runCounters[grp.rIdx] || 0) + 1;
    const isFavCity = (favorites.cities || []).some((fc) => cardMatchesCity({{ departure_city: grp.city }}, fc));
    const gTr = document.createElement("tr");
    gTr.className = "t-group" + (isFavCity ? " is-fav-grp" : "");
    gTr.innerHTML = `
      <td colspan="4">
        <div class="t-group-flex">
          <span class="t-group-title">${{runCounters[grp.rIdx]}}. ${{isFavCity ? "⭐ " : ""}}✈️ ${{esc(grp.city)}} · ${{esc(shortTs(grp.ts))}}</span>
          <span class="t-group-meta">от ${{fmtRub(grp.minPrice)}} · ${{grp.rows.length}} шт.</span>
        </div>
      </td>`;
    tbody.appendChild(gTr);

    grp.rows.forEach(({{ ts, card }}) => {{
      const tr = document.createElement("tr");
      const favTags = getCardFavoriteTags(card);
      const isFav = favTags.length > 0;
      if (isFav) tr.className = "is-fav";
      const favBadges = isFav
        ? favTags.slice(0, 2).map((t) => `<span class="fav-match-tag">⭐${{esc(t)}}</span>`).join("")
        : "";
      const stars = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
      const rat = card.hotel_rating > 0 ? Number(card.hotel_rating).toFixed(1) : "";
      const dist = card.beach_distance_m ? `${{card.beach_distance_m}}м` : "1л";
      const gTag = card.gulf_status === "safe_direct" ? "🛡️прям" : (card.gulf_status === "safe_verified" ? "🛡️ок" : (card.gulf_status === "gulf_risk" ? "⚠️Залив" : "⚠️стык?"));
      tr.innerHTML = `
        <td style="white-space:nowrap;">${{isFav ? '<span class="fav-star">⭐</span>' : ''}}${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н<span class="t-sub"><span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span> ${{esc(card.rooms_short)}}</span></td>
        <td class="t-price">${{fmtK(card.total_price_rub)}}₽<span class="t-sub">${{esc(card.meal_type)}}</span></td>
        <td><div class="t-hotel">${{esc(card.hotel_name)}}${{favBadges}}</div><span class="t-sub">${{esc(stars)}} ${{esc(rat)}} · ${{esc(card.resort)}} · 🏖️${{esc(dist)}}${{card.road_km ? " · 🚗" + card.road_km + "км" : ""}}</span></td>
        <td style="white-space:nowrap;font-size:10px;">${{esc(card.flight_badge)}} ${{gTag}}<span class="t-sub">${{esc((card.airlines || card.tour_operator || "").slice(0,15))}}</span></td>`;
      tr.onclick = () => openModal(card, ts);
      tbody.appendChild(tr);
    }});
  }});
}}
document.getElementById("tblSearch").addEventListener("input", renderTableView);
document.getElementById("tblSort").addEventListener("change", renderTableView);

// === УПРАВЛЕНИЕ И РЕДАКТОР ЛЮБИМЫХ ===
function renderFavCategoryEditor(key, chipsId, sugId, presets) {{
  const cur = favorites[key] || [];
  const cWrap = document.getElementById(chipsId);
  cWrap.innerHTML = "";
  if (!cur.length) {{
    cWrap.innerHTML = `<span class="hint">Не указано (нажмите на подсказку ниже или введите вручную)</span>`;
  }} else {{
    cur.forEach((val) => {{
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn fav-on";
      b.innerHTML = `⭐ ${{esc(val)}} <span style="opacity:.75">✕</span>`;
      b.onclick = () => {{
        favorites[key] = (favorites[key] || []).filter((x) => x !== val);
        saveFavorites(`Убрано из любимых: ${{val}}`);
        renderFavEditor();
      }};
      cWrap.appendChild(b);
    }});
  }}

  const sWrap = document.getElementById(sugId);
  sWrap.innerHTML = "";
  const curLow = new Set(cur.map((x) => x.toLowerCase()));
  presets.forEach((p) => {{
    if (curLow.has(p.toLowerCase())) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn sug";
    b.textContent = "+ " + p;
    b.onclick = () => addFavoriteItem(key, p);
    sWrap.appendChild(b);
  }});
}}

function addFavoriteItem(key, raw) {{
  const parts = String(raw || "").split(/[,;]+/).map((s) => s.trim()).filter(Boolean);
  if (!parts.length) return;
  favorites[key] = favorites[key] || [];
  const existingLow = new Set(favorites[key].map((x) => x.toLowerCase()));
  let added = 0;
  parts.forEach((val) => {{
    if (!existingLow.has(val.toLowerCase())) {{
      favorites[key].push(val);
      existingLow.add(val.toLowerCase());
      added += 1;
    }}
  }});
  if (added) {{
    saveFavorites("⭐ Любимые обновлены и закреплены в таблице");
    renderFavEditor();
  }}
}}

function renderFavEditor() {{
  renderFavCategoryEditor("cities", "favCitiesChips", "favCitiesSug", FAV_PRESET_CITIES);
  renderFavCategoryEditor("resorts", "favResortsChips", "favResortsSug", FAV_PRESET_RESORTS);
  renderFavCategoryEditor("airlines", "favAirlinesChips", "favAirlinesSug", FAV_PRESET_AIRLINES);
}}

[
  ["cities", "favCityInp", "favCityAddBtn"],
  ["resorts", "favResortInp", "favResortAddBtn"],
  ["airlines", "favAirlineInp", "favAirlineAddBtn"],
].forEach(([key, inpId, btnId]) => {{
  const inp = document.getElementById(inpId);
  const btn = document.getElementById(btnId);
  const submit = () => {{
    addFavoriteItem(key, inp.value);
    inp.value = "";
  }};
  btn.addEventListener("click", submit);
  inp.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); submit(); }} }});
}});

document.getElementById("resetFavBtn").addEventListener("click", () => {{
  favorites = getDefaultFavorites();
  saveFavorites("⭐ Восстановлены любимые по умолчанию");
  renderFavEditor();
}});

function renderSettingsView() {{
  renderFavEditor();
  const cWrap = document.getElementById("activeCitiesView");
  const cities = (APP.tv_settings && APP.tv_settings.departure_cities) || [];
  cWrap.innerHTML = cities.map((c) => `<span class="chip">${{esc(c)}}</span>`).join("");
  const d1 = (APP.tv_settings && APP.tv_settings.date_from) || "23.04.2027";
  const d2 = (APP.tv_settings && APP.tv_settings.date_to) || "27.04.2027";
  const n1 = (APP.tv_settings && APP.tv_settings.nights_from) || 10;
  const n2 = (APP.tv_settings && APP.tv_settings.nights_to) || 14;
  document.getElementById("datesSummary").textContent = `Окно вылета: ${{d1}} – ${{d2}} (${{n1}}–${{n2}} ночей) · Состав: 2 взр + 3 реб (7, 13, 15) · Пляж ≤ ${{(APP.tv_settings && APP.tv_settings.max_beach_m) || 1000}} м.`;
  document.getElementById("ghTokenInput").value = localStorage.getItem(TOKEN_KEY) || "";
}}

document.getElementById("clearTokenBtn").addEventListener("click", () => {{
  localStorage.removeItem(TOKEN_KEY);
  document.getElementById("ghTokenInput").value = "";
  showToast("Токен удалён с устройства");
}});

function setStatus(kind, msg) {{
  const el = document.getElementById("setStatus");
  el.className = "status-msg " + kind;
  el.textContent = msg;
}}

document.getElementById("runBothBtn").addEventListener("click", async () => {{
  const tok = document.getElementById("ghTokenInput").value.trim();
  if (!tok) {{
    setStatus("err", "Укажите GitHub Token, чтобы запустить обновление прямо с телефона.");
    return;
  }}
  localStorage.setItem(TOKEN_KEY, tok);
  const btn = document.getElementById("runBothBtn");
  btn.disabled = true;
  setStatus("info", "Запускаю оба сборщика (monitor.yml + aviasales.yml)…");
  try {{
    for (const wf of ["monitor.yml", "aviasales.yml"]) {{
      const res = await fetch(`https://api.github.com/repos/${{APP.repo}}/actions/workflows/${{wf}}/dispatches`, {{
        method: "POST",
        headers: {{ "Authorization": `Bearer ${{tok}}`, "Accept": "application/vnd.github+json", "Content-Type": "application/json" }},
        body: JSON.stringify({{ ref: "main" }})
      }});
      if (!res.ok) throw new Error(`${{wf}}: HTTP ${{res.status}}`);
    }}
    setStatus("ok", "Оба сборщика запущены! Сайт и «Тур+Авиа-В» обновятся автоматически (Авиасейлс ~3 мин, Tourvisor ~20–25 мин).");
  }} catch (e) {{
    setStatus("err", "Ошибка запуска: " + e.message);
  }} finally {{
    btn.disabled = false;
  }}
}});

// === МОДАЛЬНОЕ ОКНО ПОДРОБНОСТЕЙ ===
function openModal(card, runTs) {{
  const sheet = document.getElementById("sheet");
  const stars = card.hotel_stars ? card.hotel_stars + "★" : "";
  const rating = card.hotel_rating > 0 ? ` · рейтинг ${{Number(card.hotel_rating).toFixed(1)}}/${{card.rating_scale || 5}}` : "";

  let gulfBoxCls = "ok", gulfTitle = "🛡️ Безопасный перелёт (без Персидского залива)", gulfDesc = "";
  if (card.gulf_status === "safe_direct") {{
    gulfDesc = "Прямой перелёт без пересадок — риски закрытия транзитных аэропортов Персидского залива исключены.";
  }} else if (card.gulf_status === "safe_verified") {{
    gulfDesc = `Проверенные транзитные аэропорты: ${{(card.transit_ports || []).join(", ")}} (вне ОАЭ, Дохи, Бахрейна, Кувейта, Омана).`;
  }} else if (card.gulf_status === "gulf_risk") {{
    gulfBoxCls = "bad";
    gulfTitle = "⚠️ Внимание: пересадка в Персидском заливе";
    gulfDesc = `Обнаружен транзит/авиакомпания зоны риска: ${{(card.gulf_ports || []).join(", ")}}.`;
  }} else {{
    gulfBoxCls = "warn";
    gulfTitle = "⚠️ Стыковочный рейс (проверьте хаб на сайте)";
    gulfDesc = "Календарный кэш Aviasales не раскрывает город пересадки заранее — при переходе убедитесь, что пересадка идёт не через ОАЭ/Доху/Бахрейн/Кувейт.";
  }}

  let segHtml = "";
  const fwd = (card.segments && card.segments.forward) || [];
  const rev = (card.segments && card.segments.reverse) || [];
  if (fwd.length) {{
    segHtml += `<div style="margin-top:3px"><span class="box-label">Туда:</span>` + fwd.map((s) => {{
      const isApprox = s.dep_time === "уточнять";
      const arrPart = isApprox ? `${{esc(s.arr_port)}}` : `${{esc(s.arr_date)}} <b>${{esc(s.arr_time)}}</b> ${{esc(s.arr_port)}}`;
      const depPart = isApprox ? `${{esc(s.dep_date)}} ${{esc(s.dep_port)}}` : `${{esc(s.dep_date)}} <b>${{esc(s.dep_time)}}</b> ${{esc(s.dep_port)}}`;
      return `<div>${{depPart}} → ${{arrPart}} · ${{esc(s.airline)}} ${{esc(s.flight_no)}}</div>`;
    }}).join("") + `</div>`;
  }}
  if (rev.length) {{
    segHtml += `<div style="margin-top:3px"><span class="box-label">Обратно:</span>` + rev.map((s) => {{
      const isApprox = s.dep_time === "уточнять";
      const depPart = isApprox ? `${{esc(s.dep_date)}} ${{esc(s.dep_port)}}` : `${{esc(s.dep_date)}} <b>${{esc(s.dep_time)}}</b> ${{esc(s.dep_port)}}`;
      const arrPart = isApprox ? `${{esc(s.arr_port)}}` : `${{esc(s.arr_date)}} <b>${{esc(s.arr_time)}}</b> ${{esc(s.arr_port)}}`;
      return `<div>${{depPart}} → ${{arrPart}} · ${{esc(s.airline)}} ${{esc(s.flight_no)}}</div>`;
    }}).join("") + `</div>`;
  }}
  if (card.source === "diy_combo") {{
    segHtml += `<div style="margin-top:4px;font-size:10.5px;color:#94a3b8">ℹ️ Заезд в отель посчитан с +1 дня (под ночной вылет). Если выбран утренний рейс с прилётом вечером в день вылета — может понадобиться +1 ночь отеля (~2–3 тыс. ₽).</div>`;
  }}

  let actions = "";
  if (card.source === "diy_combo") {{
    if (card.aviasales_url) actions += `<a class="act-btn act-primary" href="${{esc(card.aviasales_url)}}" target="_blank" rel="noopener">✈️ Aviasales (5) ↗</a>`;
    if (card.trip_flights_url) actions += `<a class="act-btn act-primary" href="${{esc(card.trip_flights_url)}}" target="_blank" rel="noopener">✈️ Авиа Trip.com ↗</a>`;
    if (card.aviasales_url_bag) actions += `<a class="act-btn act-emerald" href="${{esc(card.aviasales_url_bag)}}" target="_blank" rel="noopener">🧳 2 с баг. ↗</a>`;
    if (card.aviasales_url_nobag) actions += `<a class="act-btn act-emerald" href="${{esc(card.aviasales_url_nobag)}}" target="_blank" rel="noopener">🎒 3 без баг. ↗</a>`;
    if (card.trip_url_room1) actions += `<a class="act-btn act-violet" href="${{esc(card.trip_url_room1)}}" target="_blank" rel="noopener">🏨 Отель №1 ↗</a>`;
    if (card.trip_url_room2) actions += `<a class="act-btn act-violet" href="${{esc(card.trip_url_room2)}}" target="_blank" rel="noopener">🏨 Отель №2 ↗</a>`;
  }} else {{
    const l1 = card.tour_url_room2 ? "📦 Тур (Номер 1)" : "📦 Открыть тур на Tourvisor";
    if (card.tour_url_room1) actions += `<a class="act-btn act-primary" href="${{esc(card.tour_url_room1)}}" target="_blank" rel="noopener">${{l1}} ↗</a>`;
    if (card.tour_url_room2) actions += `<a class="act-btn act-emerald" href="${{esc(card.tour_url_room2)}}" target="_blank" rel="noopener">📦 Номер 2 ↗</a>`;
  }}
  if (card.maps_url) actions += `<a class="act-btn act-map" href="${{esc(card.maps_url)}}" target="_blank" rel="noopener">📍 На карте</a>`;

  const priceSub = card.source === "diy_combo"
    ? `Авиа (5 чел + 2 баг.): <b>${{fmtRub(card.flight_price_rub)}}</b> · Отель (${{esc(card.rooms_config)}}): <b>${{fmtRub(card.hotel_price_rub)}}</b>`
    : `Оператор: <b>${{esc(card.tour_operator)}}</b> · ${{esc(card.rooms_config)}} · Питание: <b>${{esc(card.meal_type)}}</b>`;

  sheet.innerHTML = `
    <div class="sheet-head">
      <div>
        <div class="sheet-title">${{esc(card.hotel_name)}} ${{esc(stars)}}</div>
        <div class="sheet-sub"><span class="src-pill ${{card.source}}">${{esc(card.source_label)}}</span> · ${{esc(card.country)}}, ${{esc(card.resort)}}${{esc(rating)}}</div>
        ${{runTs ? `<div class="sheet-sub">Замер: ${{esc(shortTs(runTs))}} МСК</div>` : ""}}
      </div>
      <button class="close-btn" id="closeModalBtn" type="button">✕</button>
    </div>

    <div class="sheet-price">
      <div class="big">${{esc(card.price_breakdown || fmtRub(card.total_price_rub))}}</div>
      <div class="sub">${{priceSub}}</div>
      <div class="sub">Вылет: <b>${{esc(card.departure_city)}}</b> · ${{esc(shortDate(card.checkin_date))}}.2027 · <b>${{card.nights}} ноч.</b>${{card.road_km ? ` · 🚗 ${{card.road_km}} км до аэропорта` : ""}}</div>
    </div>

    <div class="sheet-box ${{gulfBoxCls}}">
      <div class="box-label">Безопасность маршрута</div>
      <div><b>${{gulfTitle}}</b></div>
      <div style="font-size:11.5px;color:#cbd5e1">${{esc(gulfDesc)}}</div>
    </div>

    <div class="sheet-box">
      <div class="box-label">Перелёт и багаж</div>
      <div><b>${{esc(card.flight_badge)}}</b> · ${{esc(card.airlines)}}</div>
      <div style="font-size:11.5px;color:#cbd5e1">Багаж: ${{esc(card.baggage)}}</div>
      ${{segHtml}}
    </div>

    <div class="sheet-box ${{card.has_shuttle ? "warn" : ""}}">
      <div class="box-label">Пляж (${{card.beach_distance_m ? card.beach_distance_m + " м" : "1-я линия"}})</div>
      <div><b>${{esc(card.beach_label || card.beach_badge)}}</b></div>
      ${{card.beach_quote ? `<div style="font-size:11px;color:#cbd5e1;font-style:italic">«${{esc(card.beach_quote)}}»</div>` : ""}}
    </div>

    <div class="sheet-actions">${{actions}}</div>`;

  document.getElementById("closeModalBtn").onclick = closeModal;
  document.getElementById("modalBg").classList.add("open");
}}
function closeModal() {{ document.getElementById("modalBg").classList.remove("open"); }}
document.getElementById("modalBg").addEventListener("click", (e) => {{ if (e.target.id === "modalBg") closeModal(); }});
document.addEventListener("keydown", (e) => {{ if (e.key === "Escape") closeModal(); }});

function renderAll() {{
  renderDashboard(true);
  if (activeTab === "tables") renderTableView();
  if (activeTab === "settings") renderSettingsView();
}}

renderAll();
</script>
</body>
</html>
"""


def main():
    tv_runs = load_json_runs(os.path.join(ROOT_DIR, "data", "history.json"))
    av_runs = load_json_runs(os.path.join(ROOT_DIR, "aviasales", "data", "history.json"))
    unified = build_unified_runs(tv_runs, av_runs)

    tv_settings = C.load_settings()
    av_settings = {}
    av_set_path = os.path.join(ROOT_DIR, "aviasales", "settings.json")
    if os.path.exists(av_set_path):
        try:
            with open(av_set_path, encoding="utf-8") as f:
                av_settings = json.load(f)
        except Exception:
            pass

    out_dir = os.path.join(ROOT_DIR, "docs", "combo")
    os.makedirs(out_dir, exist_ok=True)
    html_out = build_html(unified, tv_settings, av_settings)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)
    write_pwa_assets(out_dir)
    print(f"Собрано объединённое приложение «{APP_NAME}» (docs/combo/index.html + PWA, объединённых срезов: {len(unified)})")


if __name__ == "__main__":
    main()
