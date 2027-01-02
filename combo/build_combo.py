"""Генератор единого мобильного PWA-приложения «Тур+Авиа-В» (docs/combo/index.html).

Объединяет на одном экране (100dvh без скролла):
  1) Готовые пакетные туры из Tourvisor (data/history.json) — с отделением классических ТО от GDS-сборщиков (PAC Group);
  2) Самостоятельные сборки Авиасейлс + Trip.com (aviasales/data/history.json) с учётом 5 мест и 2 багажей;
  3) Жёсткое правило для Египта: ТОЛЬКО пакетные туры от классических туроператоров с гарантиями ТО;
  4) Фильтр защиты от пересадок в странах Персидского залива (ОАЭ, Доха/Катар, Бахрейн, Кувейт, Оман, Саудовская Аравия и др.).
"""
import importlib.util
import json
import math
import os
import re
import struct
import sys
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

COMBO_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(COMBO_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
if COMBO_DIR not in sys.path:
    sys.path.insert(0, COMBO_DIR)

import config as C
import shared_config as SC
import marine_weather as MW
import climate_transfer as CT


def _load_module_by_path(mod_name, path):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_OSM_BEACH = _load_module_by_path("av_osm_beach", os.path.join(ROOT_DIR, "aviasales", "osm_beach.py"))
_AV_CONFIG = _load_module_by_path("av_config_mod", os.path.join(ROOT_DIR, "aviasales", "config.py"))
_BEACH_POINTS_BY_RESORT = getattr(_AV_CONFIG, "BEACH_POINTS_BY_RESORT", {}) if _AV_CONFIG else {}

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


import shared_config as SC


def _known_direct_carrier(item):
    if not item.get("direct_verified") or int(item.get("stops") or 0) != 0:
        return ""
    key = ((item.get("origin_iata") or "").upper(), (item.get("arrival_airport") or "").upper())
    name = SC.KNOWN_DIRECT_CARRIERS.get(key)
    return f"{name} (прямой)" if name else ""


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
        "airlines": _known_direct_carrier(item) or item.get("airlines") or "Aviasales",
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
        "is_roundtrip_ticket": bool(item.get("is_roundtrip_ticket", True)),
        "direct_verified": bool(item.get("direct_verified", False)),
    }


_COORD_RE = re.compile(r"query=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
_UNDERPASS_RE = re.compile(r"подземн\w*\s+переход|тоннел|туннел|underpass|tunnel", re.I)
_ACROSS_ROAD_RE = re.compile(r"через\s+дорог|через\s+дор\.|across\s+the\s+road|across\s+from\s+the\s+beach", re.I)
_LINE2_TXT_RE = re.compile(r"2-?я\s*л|3-?я\s*л|вторая\s+лин|третья\s+лин", re.I)
_RESORT_GREEN_RE = re.compile(
    r"resort|villa|residenc|retreat|garden|park|laguna|lagoon|beach\s+club|aqua|palm|bay|cove|"
    r"резорт|вилла|резиденц|парк|сад|зелен|аквапарк|бухт",
    re.I,
)
_URBAN_TOWER_RE = re.compile(
    r"city\s+hotel|downtown|guest\s*house|hostel|mansion|центр\s+нячанг|нячанг\s*-\s*центр|tower|центральн",
    re.I,
)
_FAMILY_VILLA_RE = re.compile(
    r"villa|residenc|2\s*bed|3\s*bed|two\s+bed|three\s+bed|family|suite|duplex|apartment|"
    r"вилла|резиденц|семейн|апартамент|двухкомнат|трехкомнат",
    re.I,
)


def extract_coords(raw_card, norm_card):
    lat = raw_card.get("lat")
    lng = raw_card.get("lng") if raw_card.get("lng") is not None else raw_card.get("lon")
    try:
        if lat not in (None, "") and lng not in (None, ""):
            return float(lat), float(lng)
    except (TypeError, ValueError):
        pass
    m = _COORD_RE.search(str(norm_card.get("maps_url") or ""))
    if m:
        try:
            return float(m.group(1)), float(m.group(2))
        except ValueError:
            pass
    return None, None


def _dates_overlap(checkin_iso, nights, start_mmdd, end_mmdd):
    """Проверяет, пересекается ли проживание [checkin, checkin+nights] с окном (M1,D1)..(M2,D2)."""
    if not checkin_iso:
        return False
    try:
        d0 = datetime.strptime(str(checkin_iso)[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    d1 = d0 + timedelta(days=max(1, int(nights or 1)))
    yr = d0.year
    w0 = datetime(yr, start_mmdd[0], start_mmdd[1]).date()
    w1 = datetime(yr, end_mmdd[0], end_mmdd[1]).date()
    return d0 <= w1 and d1 >= w0


def detect_microzone(country, resort, hotel_name, beach_quote, lat, lng):
    """Определяет конкретную прибрежную микролокацию (бухту/пляж) по координатам и тексту."""
    blob = f"{resort} {hotel_name} {beach_quote}".lower()
    if country == "Вьетнам":
        if "камран" in blob or "cam ranh" in blob or "бай дай" in blob or "bai dai" in blob or (lat and 11.96 <= lat <= 12.165 and lng and lng >= 109.15):
            return {"id": "camranh_baidai", "name": "Камрань · Бай Дай", "pref": True, "sea_adj": 10, "teen_adj": 6, "crowd": "low"}
        if "нон ныок" in blob or "non nuoc" in blob or (lat and 15.93 <= lat <= 16.048 and lng and 108.23 <= lng <= 108.30):
            return {"id": "danang_south", "name": "Дананг · Юг (Нон Ныок)", "pref": True, "sea_adj": 10, "teen_adj": 8, "crowd": "low"}
        if "дананг" in blob or "danang" in blob or "da nang" in blob or (lat and 16.048 < lat <= 16.14 and lng and 108.15 <= lng <= 108.32):
            return {"id": "danang_mykhe", "name": "Дананг · Ми Кхе", "pref": True, "sea_adj": 6, "teen_adj": 8, "crowd": "medium"}
        if "хойан" in blob or "хой ан" in blob or "hoi an" in blob:
            return {"id": "hoian", "name": "Хойан · Ан Банг", "pref": True, "sea_adj": 6, "teen_adj": 7, "crowd": "low"}
        if "фукуок" in blob or "phu quoc" in blob:
            return {"id": "phuquoc", "name": "Фукуок", "pref": False, "sea_adj": 6, "teen_adj": 7, "crowd": "medium"}
        if "муйне" in blob or "фантьет" in blob or "mui ne" in blob:
            return {"id": "muine", "name": "Муйне / Фантьет", "pref": False, "sea_adj": -4, "teen_adj": 4, "crowd": "low"}
        if "нячанг" in blob or "nha trang" in blob:
            if (lat and lat >= 12.265) or "север" in blob or "north" in blob or "хон чонг" in blob:
                return {"id": "nhatrang_north", "name": "Нячанг · Север", "pref": False, "sea_adj": -10, "teen_adj": 4, "crowd": "high"}
            return {"id": "nhatrang_center", "name": "Нячанг · Центр", "pref": False, "sea_adj": -6, "teen_adj": 6, "crowd": "high"}
    elif country == "Таиланд":
        if "самуи" in blob or "samui" in blob or (lat and 9.40 <= lat <= 9.60 and lng and 99.90 <= lng <= 100.12):
            if any(k in blob for k in ("чонг мон", "choeng mon", "бопхут", "bophut", "маенам", "maenam", "банг рак", "bang rak")) or (lat and lat >= 9.535):
                return {"id": "samui_north", "name": "Самуи · Север (Чонг Мон / Бопхут)", "pref": True, "sea_adj": 12, "teen_adj": 5, "crowd": "low"}
            return {"id": "samui_other", "name": "о. Самуи", "pref": True, "sea_adj": 8, "teen_adj": 5, "crowd": "low"}
        if "краби" in blob or "krabi" in blob or "ao nang" in blob or "ао нанг" in blob:
            return {"id": "krabi", "name": "Краби · Ао Нанг", "pref": False, "sea_adj": 0, "teen_adj": 5, "crowd": "medium"}
        if "као лак" in blob or "khao lak" in blob:
            return {"id": "khaolak", "name": "Као Лак", "pref": False, "sea_adj": -6, "teen_adj": 2, "crowd": "low"}
        if "патонг" in blob or "patong" in blob:
            return {"id": "phuket_patong", "name": "Пхукет · Патонг", "pref": False, "sea_adj": -12, "teen_adj": 4, "crowd": "high"}
        if any(k in blob for k in ("май кхао", "mai khao", "лагуна", "laguna", "банг тао", "bang tao", "лаян", "layan", "най янг", "nai yang", "най тон", "nai thon")) or (lat and 7.985 <= lat <= 8.20 and lng and 98.25 <= lng <= 98.36):
            return {"id": "phuket_north", "name": "Пхукет · Север (Лаян / Лагуна / Май Кхао)", "pref": True, "sea_adj": 4, "teen_adj": 7, "crowd": "low"}
        if "пхукет" in blob or "phuket" in blob or any(k in blob for k in ("ката", "карон", "камала", "сурин", "kata", "karon", "kamala")):
            return {"id": "phuket_west", "name": f"Пхукет · {resort.split(',')[-1].strip() if ',' in resort else 'Запад'}", "pref": False, "sea_adj": -4, "teen_adj": 7, "crowd": "medium"}
    elif country == "Египет":
        if any(k in blob for k in ("набк", "nabq")):
            return {"id": "sharm_nabq", "name": "Шарм · Набк (ветреная зона)", "pref": False, "sea_adj": -8, "teen_adj": 7, "crowd": "medium"}
        if any(k in blob for k in ("наама", "naama", "шаркс", "sharks", "хадаба", "hadaba", "рас ум", "ras um", "корал", "coral")):
            return {"id": "sharm_calm", "name": "Шарм · Безветренная бухта", "pref": True, "sea_adj": 10, "teen_adj": 7, "crowd": "medium"}
        if any(k in blob for k in ("макади", "makadi", "сахл", "sahl", "сома", "soma", "эль гуна", "el gouna")):
            return {"id": "hurgada_bays", "name": "Хургада · Курортная бухта", "pref": True, "sea_adj": 10, "teen_adj": 7, "crowd": "low"}
        return {"id": "egypt_resort", "name": resort or "Красное море", "pref": False, "sea_adj": 4, "teen_adj": 7, "crowd": "medium"}
    elif country == "Гоа":
        if "юг" in blob or "южн" in blob or "south" in blob or (lat and lat < 15.38):
            return {"id": "goa_south", "name": "Южный Гоа (спокойные пляжи)", "pref": True, "sea_adj": 6, "teen_adj": 3, "crowd": "low"}
        return {"id": "goa_north", "name": "Северный Гоа", "pref": False, "sea_adj": -2, "teen_adj": 4, "crowd": "medium"}
    return {"id": "other", "name": resort or country, "pref": False, "sea_adj": 0, "teen_adj": 4, "crowd": "medium"}


def _match_beach_points(resort):
    if not resort or not _BEACH_POINTS_BY_RESORT:
        return []
    pts = _BEACH_POINTS_BY_RESORT.get(resort)
    if pts:
        return pts
    rl = resort.lower()
    for rk, rpts in _BEACH_POINTS_BY_RESORT.items():
        if rk.lower() in rl or rl in rk.lower():
            return rpts
    return []


def enrich_family_meta(card, raw_card, marine_db=None, osm_ctx=None, climate_db=None, family_profile=None):
    """Обогащает карточку честной микролокацией, типом пляжа (включая проверку дороги через OSM Overpass),
    5-летней статистикой погоды/моря (Open-Meteo), оценкой трансфера, TCO (RO vs BB) и под-оценками
    для Семейного рейтинга (0–100). Ничего не отсекает."""
    lat, lng = extract_coords(raw_card, card)
    cn = card.get("country") or ""
    resort = card.get("resort") or ""
    hotel = card.get("hotel_name") or ""
    room_name = card.get("room_name") or ""
    b_badge = card.get("beach_badge") or ""
    b_label = card.get("beach_label") or ""
    b_quote = card.get("beach_quote") or ""
    b_blob = f"{b_badge} {b_label} {b_quote}"
    b_m = int(card.get("beach_distance_m") or 0)

    # 1. Честный тип доступа к пляжу
    b_acc = raw_card.get("beach_access_type") or ""
    if not b_acc:
        if card.get("has_shuttle") or "шаттл" in b_blob.lower() or "автобус" in b_blob.lower():
            b_acc = "shuttle"
        elif _UNDERPASS_RE.search(b_blob):
            b_acc = "underpass"
        elif _ACROSS_ROAD_RE.search(b_blob):
            b_acc = "across_road"
        elif raw_card.get("beach_status") == "line2" or _LINE2_TXT_RE.search(b_blob):
            b_acc = "line2"
        elif b_m <= 150:
            b_acc = "direct_sand"
        elif b_m <= 500:
            b_acc = "walk"
        else:
            b_acc = "distant"

    # 1b. Проверка дороги между отелем и пляжем по OpenStreetMap Overpass (с кэшем)
    osm_road = ""
    osm_beach_ok = False
    if _OSM_BEACH and osm_ctx is not None and lat is not None and lng is not None and b_acc in ("direct_sand", "walk"):
        bpts = _match_beach_points(resort)
        if bpts:
            allow_net = osm_ctx["net_calls"] < osm_ctx["max_net"]
            key = f"{float(lat):.4f},{float(lng):.4f}"
            had_key = key in osm_ctx["cache"]
            oinfo = _OSM_BEACH.check_road_between_hotel_and_beach(
                lat, lng, bpts, cache=osm_ctx["cache"], allow_network=allow_net, session=osm_ctx.get("session")
            )
            if not had_key and key in osm_ctx["cache"]:
                osm_ctx["net_calls"] += 1
                osm_ctx["dirty"] = True
            if oinfo.get("checked"):
                if oinfo.get("road_between"):
                    b_acc = "across_road"
                    osm_road = oinfo.get("road_name") or oinfo.get("highway") or "автодорога"
                elif b_acc == "direct_sand":
                    osm_beach_ok = True

    # 2. Микролокация + 5-летняя статистика погоды/моря (Модуль А) и трансфер (Модуль Б)
    mz = detect_microzone(cn, resort, hotel, b_quote, lat, lng)
    h_blob_full = f"{hotel} {room_name} {b_quote} {resort}"
    cz_id = CT.resolve_climate_zone_id(cn, resort, mz["id"], hotel, b_quote)
    cz_meta = CT.CLIMATE_ZONES.get(cz_id) if cz_id else None
    cz_stats = (climate_db or {}).get("zones", {}).get(cz_id) if cz_id else None
    ws_res = CT.score_weather_and_sea(cz_stats, cz_meta, family_profile, hotel_blob=h_blob_full) if cz_stats else None
    tr_res = CT.score_transfer(
        card.get("arrival_airport"), cz_id, cz_meta, lat, lng,
        card.get("road_km"), card.get("road_hours"), card.get("source"),
        family_profile, hotel_blob=h_blob_full,
    ) if cz_meta else None

    m_raw = MW.match_marine_zone(cn, resort, mz["id"], marine_db) if marine_db else None
    marine_compact = None
    if m_raw:
        marine_compact = {
            "w": m_raw.get("w_avg"),
            "p": m_raw.get("w_peak"),
            "t": m_raw.get("sst"),
            "s": m_raw.get("st"),
        }

    # 3. Сезонность, праздники и алерты погоды/трансфера
    checkin = card.get("checkin_date") or ""
    nights = int(card.get("nights") or 10)
    alerts = []

    if ws_res and ws_res.get("alerts"):
        alerts.extend(ws_res["alerts"])
    else:
        phuket_may_waves = (
            cn == "Таиланд"
            and mz["id"] in ("phuket_north", "phuket_west", "phuket_patong", "khaolak")
            and _dates_overlap(checkin, nights, (4, 29), (10, 20))
        )
        if phuket_may_waves:
            alerts.append({"k": "warn", "t": "🌊 С ~1 мая на Пхукете начинается смена муссона: возможны волны и течения (внимание с 7-леткой)"})

    if tr_res and tr_res.get("alerts"):
        alerts.extend(tr_res["alerts"])

    vn_cn_holidays = (
        cn in ("Вьетнам", "Таиланд")
        and _dates_overlap(checkin, nights, (4, 30), (5, 5))
    )
    if vn_cn_holidays:
        if cn == "Вьетнам":
            alerts.append({"k": "info", "t": "🏮 Даты захватывают праздники Вьетнама (30.04–03.05) и КНР (01–05.05): выше загрузка и цены"})
        else:
            alerts.append({"k": "info", "t": "🏮 Даты захватывают «Золотую неделю» КНР (01–05.05): возможен наплыв групп"})

    if b_acc == "shuttle":
        alerts.append({"k": "warn", "t": "🚌 Шаттл / автобус до пляжа — не прямой выход к морю"})
    elif b_acc == "underpass":
        alerts.append({"k": "warn", "t": "🚇 Выход на пляж через подземный переход / тоннель"})
    elif b_acc == "across_road":
        if osm_road:
            alerts.append({"k": "warn", "t": f"🛣️ OSM-карта: между отелем и пляжем проходит дорога ({osm_road})"})
        else:
            alerts.append({"k": "warn", "t": "🛣️ Пляж через дорогу (проезжая часть между отелем и морем)"})
    elif b_acc == "distant" and b_m > 500:
        alerts.append({"k": "info", "t": f"🚶 До моря ~{b_m} м пешком"})

    # 4. Оценка пляжа, погоды и моря (0..100)
    if b_acc == "direct_sand":
        s_beach_acc = 94 if b_m <= 80 else 88
    elif b_acc == "walk":
        s_beach_acc = 76 if b_m <= 300 else 66
    elif b_acc == "across_road":
        s_beach_acc = 50 if b_m <= 200 else 42
    elif b_acc == "underpass":
        s_beach_acc = 44
    elif b_acc == "line2":
        s_beach_acc = 48
    elif b_acc == "distant":
        s_beach_acc = 46 if b_m <= 800 else 36
    else:  # shuttle
        s_beach_acc = 24

    if ws_res:
        ws_100 = ws_res["sc"] * 10.0
        # 45% — честный доступ к пляжу (1-я линия / дорога / шаттл), 55% — реальная 5-летняя погода и море
        s_beach = 0.45 * s_beach_acc + 0.55 * ws_100 + (mz["sea_adj"] * 0.4)
        # Жёсткий защитный потолок: хороший пляж не может замаскировать сезон дождей/муссонные волны
        if ws_res.get("haz") or ws_res["sc"] < 4.5:
            s_beach = min(s_beach, ws_100 + 10.0)
    else:
        s_beach = s_beach_acc + mz["sea_adj"]
    s_beach = max(12, min(100, int(round(s_beach))))

    # 5. Реальный класс, территория и тишина (0..100)
    stars = int(card.get("hotel_stars") or 0)
    rat_raw = float(card.get("hotel_rating") or 0)
    scale = int(card.get("rating_scale") or 5)
    rat5 = (rat_raw / 2.0) if (scale == 10 and rat_raw > 0) else rat_raw

    h_blob = f"{hotel} {room_name} {b_quote} {resort}"
    is_resort_green = bool(_RESORT_GREEN_RE.search(h_blob))
    is_urban = bool(_URBAN_TOWER_RE.search(h_blob))

    if stars >= 5:
        if rat5 >= 4.5:
            q_tier, s_qual = "5_luxury", 90
        elif rat5 >= 4.25 or rat5 == 0:
            q_tier, s_qual = "5_luxury", 82
        else:
            q_tier, s_qual = "5_mass", 62
            alerts.append({"k": "warn", "t": f"⚠️ Номинальные 5★: рейтинг {rat5:.1f}/5 ниже уровня люкс"})
    elif stars == 4:
        if rat5 >= 4.4:
            q_tier, s_qual = "4_top", 82
        elif rat5 >= 4.0 or rat5 == 0:
            q_tier, s_qual = "4_top", 73
        else:
            q_tier, s_qual = "standard", 58
    elif stars == 3:
        q_tier = "standard"
        s_qual = 64 if rat5 >= 4.3 else (56 if rat5 == 0 else 50)
    else:
        q_tier = "standard"
        s_qual = 54 if rat5 >= 4.3 else 40

    if is_resort_green:
        s_qual += 7
    if is_urban:
        s_qual -= 8
    if mz["crowd"] == "low":
        s_qual += 5
    elif mz["crowd"] == "high":
        s_qual -= 7
    if vn_cn_holidays and mz["crowd"] != "low":
        s_qual -= 5
    s_qual = max(15, min(100, int(round(s_qual))))

    # 6. TCO (полная стоимость с учётом завтраков на 5 чел. для RO)
    tot = int(card.get("total_price_rub") or 0)
    meal = (card.get("meal_type") or "").upper()
    tco_extra = 0
    if meal == "RO" and tot > 0:
        per_pax_day = 1100 if stars >= 5 else (850 if stars == 4 else 650)
        tco_extra = int(round((per_pax_day * 5 * max(1, nights)) / 1000.0)) * 1000
        alerts.append({"k": "info", "t": f"🍳 Питание RO (без завтраков): реальный бюджет +~{tco_extra // 1000} т.₽ на завтраки для 5 чел."})
    tco_rub = tot + tco_extra

    # 7. Удобство для семьи (2 взр + 7, 13, 15 лет), досуг и перелёт (0..100)
    s_fam = 68
    is_2rooms = ("2" in str(card.get("rooms_config") or "")) or (card.get("rooms_short") == "2н")
    is_villa_fam = bool(_FAMILY_VILLA_RE.search(f"{room_name} {hotel}"))
    if is_villa_fam:
        s_fam += 12
    elif not is_2rooms:
        s_fam += 8
    else:
        s_fam += 1
        alerts.append({"k": "info", "t": "🚪 Размещение в 2 номерах: при брони уточните смежные двери (connecting rooms)"})

    if meal in ("UAI", "AI"):
        s_fam += 9
    elif meal in ("FB", "HB"):
        s_fam += 6
    elif meal == "BB":
        s_fam += 3
    elif meal == "RO":
        s_fam -= 5

    stops = card.get("stops")
    if stops == 0:
        s_fam += 10
    elif stops == 1:
        s_fam += 2
    elif stops is not None and stops >= 2:
        s_fam -= 10

    if card.get("gulf_status") == "gulf_risk":
        s_fam -= 18

    road_km = card.get("road_km")
    if road_km is not None:
        if road_km <= 25:
            s_fam += 4
        elif road_km >= 140:
            s_fam -= 8

    # Проверка аномально дорогого перелёта (классика монопольного Самуи USM)
    fl_p = card.get("flight_price_rub") or 0
    if card.get("source") == "diy_combo" and tot > 0 and fl_p > 0:
        fl_share = int(round(100.0 * fl_p / tot))
        if fl_share >= 68:
            alerts.append({"k": "info", "t": f"✈️ Перелёт съедает {fl_share}% бюджета ({fl_p // 1000} т.₽ на 5 чел.)"})

    s_fam += mz["teen_adj"]
    if tr_res:
        # 68% — состав/перелёт/инфраструктура, 32% — реальное удобство трансфера (пробки, минивэн, лодка)
        s_fam = 0.68 * s_fam + 0.32 * (tr_res["sc"] * 10.0)
    s_fam = max(15, min(100, int(round(s_fam))))

    card["mz"] = mz["name"]
    card["mz_id"] = mz["id"]
    card["mz_pref"] = bool(mz["pref"])
    card["b_acc"] = b_acc
    if osm_road:
        card["osm_road"] = osm_road
    if osm_beach_ok:
        card["osm_beach_ok"] = True
    if marine_compact:
        card["marine"] = marine_compact
    if ws_res:
        card["ws"] = {
            "sc": ws_res["sc"],
            "rain": ws_res["rain"],
            "sea": ws_res["sea"],
            "wind": ws_res["wind"],
            "comf": ws_res["comf"],
            "rp": ws_res["rp"],
            "rmm": ws_res["rmm"],
            "w": ws_res["w"],
            "t": ws_res["t"],
            "hc": ws_res["hc"],
            "haz": ws_res["haz"],
            "tag": ws_res["tag"],
        }
    if tr_res:
        card["tr"] = {
            "sc": tr_res["sc"],
            "min": tr_res["min"],
            "km": tr_res["km"],
            "ap": tr_res["ap"],
            "boat": tr_res["boat"],
            "ferry": tr_res["ferry"],
            "rem": tr_res["rem"],
            "veh": tr_res["veh"],
            "cost": tr_res["cost"],
            "tag": tr_res["tag"],
        }
    card["q_tier"] = q_tier
    card["is_green"] = is_resort_green
    card["tco_rub"] = tco_rub
    card["tco_extra"] = tco_extra
    card["s_beach"] = s_beach
    card["s_qual"] = s_qual
    card["s_fam"] = s_fam
    card["alerts"] = alerts
    return card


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


def collect_tv_offers(tv_run, cn, marine_db=None, osm_ctx=None, climate_db=None, family_profile=None):
    """Извлекает дедуплицированные предложения из одного замера Tourvisor."""
    seen = set()
    out = []
    raw_list = []
    if tv_run:
        tbl = (tv_run.get("table_offers") or {}).get(cn) or []
        top = (tv_run.get("countries") or {}).get(cn) or []
        raw_list = list(top) + list(tbl)
    for c in raw_list:
        card = enrich_family_meta(
            normalize_tourvisor_card(c, cn), c,
            marine_db=marine_db, osm_ctx=osm_ctx, climate_db=climate_db, family_profile=family_profile,
        )
        # Египет: СТРОГО только классические туроператоры с гарантиями (без GDS-сборщиков)
        if cn == "Египет" and card["source"] != "tour_classic":
            continue
        k = (card["source"], card["departure_city"], card["hotel_name"], card["checkin_date"], card["nights"], card["total_price_rub"])
        if k in seen:
            continue
        seen.add(k)
        out.append(card)
    return out


def collect_av_offers(av_run, cn, marine_db=None, osm_ctx=None, climate_db=None, family_profile=None):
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
        card = enrich_family_meta(
            normalize_aviasales_combo(item, cn), item,
            marine_db=marine_db, osm_ctx=osm_ctx, climate_db=climate_db, family_profile=family_profile,
        )
        k = (card["departure_city"], card["hotel_name"], card["checkin_date"], card["nights"], card["total_price_rub"])
        if k in seen:
            continue
        seen.add(k)
        out.append(card)
    return out


def build_unified_runs(tv_runs, av_runs, marine_db=None, osm_ctx=None, climate_db=None, family_profile=None):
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

    for cl_idx, cl in enumerate(clusters):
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

        # Сетевые запросы к OSM Overpass делаем только на свежем срезе (для старых — только из кэша)
        is_latest_cl = (cl_idx == len(clusters) - 1)
        cur_osm = osm_ctx if (osm_ctx is not None and is_latest_cl) else (
            {"cache": osm_ctx["cache"], "net_calls": 0, "max_net": 0, "dirty": False} if osm_ctx is not None else None
        )

        countries_map = {}
        for cn in COUNTRIES_ORDER:
            offers = (
                collect_tv_offers(tv_use, cn, marine_db=marine_db, osm_ctx=cur_osm, climate_db=climate_db, family_profile=family_profile)
                + collect_av_offers(av_use, cn, marine_db=marine_db, osm_ctx=cur_osm, climate_db=climate_db, family_profile=family_profile)
            )
            offers.sort(key=lambda x: x["total_price_rub"])
            # Ограничиваем объём JSON на один исторический срез: до 30 предложений на страну,
            # до 3 лучших на (источник, город) + гарантированный доп. слот под прямой рейс (stops==0),
            # чтобы не выбрасывать прямой Air Astana / Аэрофлот, специально сохранённый в aviasales/monitor.py.
            kept = []
            by_src_city = {}
            has_direct_sc = set()
            for o in offers:
                sk = (o["source"], o["departure_city"])
                cnt = by_src_city.get(sk, 0)
                is_dir = (o.get("stops") == 0)
                if cnt >= 3:
                    if not (is_dir and sk not in has_direct_sc):
                        continue
                by_src_city[sk] = cnt + 1
                if is_dir:
                    has_direct_sc.add(sk)
                kept.append(o)
                if len(kept) >= 30:
                    break
            countries_map[cn] = kept

        snap = (av_use or {}).get("settings_snapshot") or {}
        d_f = str(snap.get("date_from") or "")[:5]
        d_t = str(snap.get("date_to") or "")[:5]
        n_f = snap.get("nights_from")
        n_t = snap.get("nights_to")
        fam_s = snap.get("family_1room") or ""
        cfg_parts = []
        if d_f and d_t:
            cfg_parts.append(f"{d_f}–{d_t}")
        if n_f and n_t:
            cfg_parts.append(f"{n_f}–{n_t}н")
        if fam_s:
            cfg_parts.append(fam_s)

        unified.append({
            "timestamp_msk": fmt_ts(dt),
            "tv_ts": (tv_use or {}).get("timestamp_msk") or "",
            "av_ts": (av_use or {}).get("timestamp_msk") or "",
            "usd_rub": usd,
            "kzt_rub": kzt,
            "cfg_sig": " · ".join(cfg_parts),
            "countries": countries_map,
        })

    # Храним последние 120 срезов: данные вынесены в отдельный data.json (кэшируется PWA),
    # поэтому можно комфортно хранить 24 полных среза (~8 дней), а у более старых — топ-6 на страну.
    unified = unified[-120:]
    full_tail = 24
    for r in unified[:-full_tail]:
        r["countries"] = {cn: (lst or [])[:6] for cn, lst in (r.get("countries") or {}).items()}
    return unified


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

    sw_js = """const CACHE_NAME = 'tour-avia-v-cache-v2';
const ASSETS = ['./', './index.html', './data.json', './chart.umd.min.js', './manifest.json', './icon-192.png', './icon-512.png'];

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
    raw_fav = tv_settings.get("favorites") if isinstance(tv_settings, dict) else None
    default_favorites = {
        "cities": list((raw_fav or {}).get("cities") or ["Астана"]),
        "resorts": list((raw_fav or {}).get("resorts") or ["Дананг", "Самуи"]),
        "airlines": list((raw_fav or {}).get("airlines") or ["Air Astana", "Cathay Pacific"]),
        "direct_only": bool((raw_fav or {}).get("direct_only", True)),
        "single_airline": bool((raw_fav or {}).get("single_airline", True)),
    }
    av_cities_map = getattr(_AV_CONFIG, "DEPARTURE_CITIES", {}) if _AV_CONFIG else {}
    tv_set = set(C.CITIES.keys())
    av_set = set(av_cities_map.keys())
    city_catalog = {
        "common": sorted(tv_set & av_set),
        "tv_only": sorted(tv_set - av_set),
        "av_only": sorted(av_set - tv_set),
        "popular": [
            "Екатеринбург", "Челябинск", "Уфа", "Казань", "Москва",
            "Новосибирск", "Омск", "Тюмень", "Пермь", "Самара", "С.Петербург",
            "Астана", "Алматы", "Костанай", "Актобе", "Шымкент",
        ],
    }
    payload = {
        "app_name": APP_NAME,
        "built_msk": built_msk,
        "repo": repo_slug(),
        "countries": COUNTRIES_ORDER,
        "gulf_ports_list": sorted(C.PERSIAN_GULF_TRANSIT_AIRPORTS),
        "default_favorites": default_favorites,
        "city_catalog": city_catalog,
        "tv_settings": tv_settings,
        "av_settings": av_settings,
        "runs": runs,
    }
    data_ver = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%Y%m%d%H%M")
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    html = f"""<!doctype html>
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
.cfg-grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
.cfg-fld {{ display: flex; flex-direction: column; gap: 3px; min-width: 0; }}
.cfg-fld label {{ font-size: 10px; font-weight: 700; color: var(--muted); }}
.cfg-fld .inp, .cfg-fld select {{ width: 100%; padding: 6px 7px; font-size: 11.5px; border-radius: 7px; border: 1px solid var(--border); background: var(--surface-2); color: var(--text); }}
.cfg-sync-bar {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }}
.cfg-sync-pill {{ font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 6px; background: rgba(56,189,248,0.14); color: #bae6fd; border: 1px solid rgba(56,189,248,0.32); }}
.cfg-sync-pill.ok {{ background: rgba(34,197,94,0.16); color: #86efac; border-color: rgba(34,197,94,0.38); }}
.cfg-sync-pill.warn {{ background: rgba(245,158,11,0.16); color: #fde68a; border-color: rgba(245,158,11,0.4); }}
.cfg-cn-list {{ display: flex; flex-direction: column; gap: 7px; }}
.cfg-cn-card {{ background: rgba(11,17,32,0.58); border: 1px solid var(--border); border-radius: 9px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }}
.cfg-cn-card.off {{ opacity: 0.55; }}
.cfg-cn-head {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; }}
.cfg-cn-chk {{ display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 800; color: #f8fafc; cursor: pointer; }}
.cfg-cn-chk input {{ width: 15px; height: 15px; accent-color: #10b981; }}
.cfg-cn-tag {{ font-size: 9.5px; font-weight: 700; padding: 1px 6px; border-radius: 5px; background: rgba(245,158,11,0.16); color: #fde68a; }}
.cfg-meal-row {{ display: flex; flex-wrap: wrap; gap: 4px; }}
.cfg-meal-btn {{ border: 1px solid var(--border); background: var(--surface-2); color: var(--muted); border-radius: 6px; padding: 3px 7px; font-size: 10px; font-weight: 700; cursor: pointer; }}
.cfg-meal-btn.on {{ background: rgba(16,185,129,0.2); border-color: rgba(16,185,129,0.55); color: #a7f3d0; }}
.cfg-warn {{ font-size: 10.5px; color: #fde68a; background: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.3); border-radius: 7px; padding: 5px 8px; display: none; }}
.cfg-warn.show {{ display: block; }}
.cfg-city-sugs {{ display: flex; flex-wrap: wrap; gap: 4px; max-height: 92px; overflow-y: auto; }}
.btn-save {{
  border: 1px solid rgba(16,185,129,0.5); background: rgba(16,185,129,0.18); color: #a7f3d0;
  border-radius: 9px; padding: 9px; font-size: 12px; font-weight: 800; cursor: pointer; width: 100%;
}}
.btn-save:disabled {{ opacity: 0.55; cursor: default; }}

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
/* Семейный рейтинг (0–100), предупреждения и диагностика */
.fscore {{
  display: inline-flex; align-items: center; gap: 1px; font-size: 9.5px; font-weight: 800;
  padding: 1px 4.5px; border-radius: 5px; line-height: 1.25; white-space: nowrap; flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}}
.fscore.hi {{ background: rgba(16, 185, 129, 0.22); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.42); }}
.fscore.mid {{ background: rgba(245, 158, 11, 0.2); color: #fde68a; border: 1px solid rgba(245, 158, 11, 0.4); }}
.fscore.low {{ background: rgba(148, 163, 184, 0.16); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.28); }}
.mz-tag {{
  display: inline-block; font-size: 9px; font-weight: 700; padding: 0.5px 4px; border-radius: 4px;
  background: rgba(56, 189, 248, 0.13); color: #bae6fd; margin-left: 3px;
}}
.mz-tag.pref {{ background: rgba(16, 185, 129, 0.18); color: #6ee7b7; }}
.score-box {{
  background: linear-gradient(180deg, rgba(16,185,129,0.08), rgba(15,23,42,0.5));
  border: 1px solid rgba(16,185,129,0.35); border-radius: 10px; padding: 8px 10px;
  display: flex; flex-direction: column; gap: 5px;
}}
.score-head {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; }}
.score-big {{ font-size: 16px; font-weight: 800; color: #6ee7b7; }}
.score-big.mid {{ color: #fde68a; }}
.score-big.low {{ color: #cbd5e1; }}
.score-bars {{ display: grid; grid-template-columns: 1fr 1fr; gap: 5px 10px; }}
.sbar-row {{ display: flex; flex-direction: column; gap: 2px; font-size: 10.5px; color: #cbd5e1; }}
.sbar-top {{ display: flex; justify-content: space-between; font-weight: 700; }}
.sbar-track {{ height: 5px; border-radius: 4px; background: rgba(148,163,184,0.18); overflow: hidden; }}
.sbar-fill {{ height: 100%; border-radius: 4px; background: #10b981; }}
.sbar-fill.mid {{ background: #f59e0b; }}
.sbar-fill.low {{ background: #64748b; }}
.alert-list {{ display: flex; flex-direction: column; gap: 4px; margin-top: 2px; }}
.alert-pill {{
  font-size: 11px; line-height: 1.3; padding: 5px 7px; border-radius: 7px;
  border: 1px solid rgba(56,189,248,0.28); background: rgba(56,189,248,0.08); color: #e2e8f0;
}}
.alert-pill.warn {{
  border-color: rgba(251,146,60,0.45); background: rgba(251,146,60,0.1); color: #fed7aa;
}}
.diag-box {{
  margin: 7px; padding: 9px 10px; border-radius: 10px;
  background: linear-gradient(180deg, rgba(56,189,248,0.12), rgba(15,23,42,0.8));
  border: 1px solid rgba(56,189,248,0.38); display: flex; flex-direction: column; gap: 6px;
  font-size: 11.5px; color: #e2e8f0;
}}
.diag-acts {{ display: flex; flex-wrap: wrap; gap: 5px; }}
.preset-row {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; }}
.slider-row {{
  display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 4px 8px; font-size: 11px; color: #e2e8f0;
}}
.slider-row input[type=range] {{ grid-column: 1 / -1; width: 100%; accent-color: #10b981; margin: 0; }}
.soft-flt-row {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
.soft-flt-row .inp {{ flex: 1 1 130px; padding: 6px 8px; font-size: 11.5px; }}
.soft-chk {{ display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: #e2e8f0; cursor: pointer; }}
.soft-chk input {{ width: 16px; height: 16px; accent-color: #10b981; }}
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
          <option value="score_desc">🎯 Рейтинг</option>
          <option value="price_asc">Дешевле</option>
        </select>
      </div>
      <div class="tbl-scroll">
        <div id="favPinBoard"></div>
        <div id="smartDiagBox"></div>
        <table class="hist-table">
          <thead>
            <tr>
              <th>Даты · Тип</th>
              <th>Цена · 🎯</th>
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

        <div class="fav-field">
          <div class="fav-lbl">🎯 Любимые параметры перелёта</div>
          <div class="chips" id="favFlightFlags">
            <button class="chip-btn" id="favDirectBtn" type="button">⭐ Прямые рейсы (без пересадок)</button>
            <button class="chip-btn" id="favSingleAlBtn" type="button">🎫 Одной авиакомпанией (единый билет)</button>
          </div>
          <div class="hint">Включённые параметры закрепляются вверху «Таблиц» в блоке ⭐ Любимые и подсвечиваются в строках.</div>
        </div>
      </div>

      <div class="set-card" style="border-color:rgba(16,185,129,0.38);">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <div class="set-title" style="color:#6ee7b7;">🎯 Рейтинг по пожеланиям семьи (0–100)</div>
          <button class="pill-btn" id="resetScoreBtn" type="button">Сбросить</button>
        </div>
        <div class="hint">Ничего не скрывает и не удорожает выдачу — просто оценивает каждый отель под вашу семью (2 взр + дети 7, 13 и 15 лет): честная 1-я линия, спокойные бухты, реальный класс, цена с учётом завтраков (TCO) и удобство перелёта.</div>
        <div class="preset-row">
          <button class="pill-btn" data-spreset="balance" type="button">⚖️ Баланс</button>
          <button class="pill-btn" data-spreset="quality" type="button">💎 Качество</button>
          <button class="pill-btn" data-spreset="value" type="button">💰 Выгода</button>
        </div>
        <div class="slider-row">
          <span>🏖️ Пляж, 1-я линия и спокойное море</span><b id="wBeachVal">30%</b>
          <input id="wBeach" type="range" min="0" max="60" step="5" value="30">
        </div>
        <div class="slider-row">
          <span>💎 Класс отеля, зелёная территория, тишина</span><b id="wQualVal">25%</b>
          <input id="wQual" type="range" min="0" max="60" step="5" value="25">
        </div>
        <div class="slider-row">
          <span>💰 Цена и TCO (учёт завтраков на 5 чел.)</span><b id="wPriceVal">25%</b>
          <input id="wPrice" type="range" min="0" max="60" step="5" value="25">
        </div>
        <div class="slider-row">
          <span>👨‍👩‍👧‍👦 Семья (7·13·15 лет), номера и перелёт</span><b id="wFamVal">20%</b>
          <input id="wFam" type="range" min="0" max="60" step="5" value="20">
        </div>
        <div class="fav-field">
          <div class="fav-lbl">🔎 Необязательные мягкие фильтры таблицы (по умолчанию выкл.)</div>
          <div class="soft-flt-row">
            <input class="inp" id="softBudgetInp" type="number" min="0" step="10000" placeholder="Потолок бюджета ₽ (пусто = без лимита)">
            <select class="tbl-select" id="softBudgetScope">
              <option value="total">Весь тур / сборка</option>
              <option value="hotel">Только отель</option>
            </select>
          </div>
          <label class="soft-chk">
            <input type="checkbox" id="softFirstLineChk">
            <span>🏖️ Скрыть шаттл / через дорогу / подземный переход (строго 1-я линия)</span>
          </label>
          <div class="hint">Если с мягким фильтром окажется 0 отелей — вместо пустого экрана покажется реальный порог цены и кнопки быстрого компромисса.</div>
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

      <div class="set-card" style="border-color:rgba(56,189,248,0.42);">
        <div class="cfg-sync-bar">
          <div class="set-title" style="color:#7dd3fc;">🎛️ Единый центр настроек (Туры + Авиа)</div>
          <button class="pill-btn" id="cfgSyncGhBtn" type="button">🔄 Из GitHub</button>
        </div>
        <div class="cfg-sync-bar">
          <span class="cfg-sync-pill" id="cfgSyncBadge">📦 Из последнего сбора</span>
          <span class="hint" id="cfgCitiesMeta">Городов: 0 / 20</span>
        </div>
        <div class="hint">Изменения синхронно сохраняются в <b>settings.json</b> (Турвизор) и <b>aviasales/settings.json</b> (Авиасейлс) прямо с телефона — заходить на GitHub не нужно.</div>

        <div class="fav-field">
          <div class="fav-lbl">✈️ Города вылета (Россия + Казахстан)</div>
          <div class="chips" id="cfgCitiesChips"></div>
          <div class="cfg-warn" id="cfgCitiesWarn"></div>
          <div class="fav-add-row">
            <input class="inp" id="cfgCitySearch" type="text" placeholder="Поиск города для добавления (например: Тюмень, Самара, Шымкент)…">
          </div>
          <div class="cfg-city-sugs" id="cfgCitySugs"></div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">📅 Окно вылета и длительность</div>
          <div class="cfg-grid2">
            <div class="cfg-fld">
              <label for="cfgDateFrom">Вылет с</label>
              <input class="inp" id="cfgDateFrom" type="date">
            </div>
            <div class="cfg-fld">
              <label for="cfgDateTo">Вылет по</label>
              <input class="inp" id="cfgDateTo" type="date">
            </div>
            <div class="cfg-fld">
              <label for="cfgNightsFrom">Ночей от</label>
              <input class="inp" id="cfgNightsFrom" type="number" min="1" max="30">
            </div>
            <div class="cfg-fld">
              <label for="cfgNightsTo">Ночей до</label>
              <input class="inp" id="cfgNightsTo" type="number" min="1" max="30">
            </div>
          </div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">👨‍👩‍👧‍👦 Состав семьи и возраст детей</div>
          <div class="cfg-grid2">
            <div class="cfg-fld">
              <label for="cfgAdults">Взрослых (1–6)</label>
              <input class="inp" id="cfgAdults" type="number" min="1" max="6">
            </div>
            <div class="cfg-fld">
              <label for="cfgChildAges">Возраст детей (через запятую)</label>
              <input class="inp" id="cfgChildAges" type="text" placeholder="7, 13, 15 (пусто = без детей)">
            </div>
          </div>
          <div class="hint" id="cfgFamilyPreview"></div>
          <label class="soft-chk">
            <input type="checkbox" id="cfgManualRoomsChk">
            <span>Указать разбивку на 2 номера вручную</span>
          </label>
          <div class="cfg-grid2" id="cfgManualRoomsBox" style="display:none;">
            <div class="cfg-fld">
              <label for="cfgRoom1Inp">Номер 1 (взр:дети)</label>
              <input class="inp" id="cfgRoom1Inp" type="text" placeholder="1:7,13">
            </div>
            <div class="cfg-fld">
              <label for="cfgRoom2Inp">Номер 2 (взр:дети)</label>
              <input class="inp" id="cfgRoom2Inp" type="text" placeholder="1:15">
            </div>
          </div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">🏖️ Общие фильтры пляжа и перелёта</div>
          <div class="cfg-grid2">
            <div class="cfg-fld">
              <label for="cfgMaxBeach">Пляж не дальше</label>
              <select id="cfgMaxBeach">
                <option value="300">до 300 м</option>
                <option value="500">до 500 м</option>
                <option value="1000">до 1000 м</option>
                <option value="1500">до 1500 м</option>
                <option value="3000">до 3000 м</option>
              </select>
            </div>
            <div class="cfg-fld">
              <label for="cfgMaxStops">Пересадок (макс.)</label>
              <select id="cfgMaxStops">
                <option value="0">0 — только прямые</option>
                <option value="1">до 1 пересадки</option>
                <option value="2">до 2 пересадок</option>
              </select>
            </div>
            <div class="cfg-fld">
              <label for="cfgMaxLayover">Макс. стыковка</label>
              <select id="cfgMaxLayover">
                <option value="4">до 4 часов</option>
                <option value="6">до 6 часов</option>
                <option value="8">до 8 часов</option>
                <option value="12">до 12 часов</option>
              </select>
            </div>
            <div class="cfg-fld">
              <label for="cfgMaxRoadKm">До аэропорта (Авиа+Отель)</label>
              <select id="cfgMaxRoadKm">
                <option value="100">до 100 км</option>
                <option value="200">до 200 км</option>
                <option value="400">до 400 км</option>
              </select>
            </div>
          </div>
          <label class="soft-chk">
            <input type="checkbox" id="cfgNoShuttle">
            <span>🚫 Исключать отели с шаттлом до пляжа при сборе</span>
          </label>
          <label class="soft-chk">
            <input type="checkbox" id="cfgNoGulf">
            <span>🛡️ Запретить пересадки в Персидском заливе (ОАЭ/Доха/Бахрейн…)</span>
          </label>
          <label class="soft-chk">
            <input type="checkbox" id="cfgNoGds">
            <span>🚫 Исключать PAC Group и GDS-сборщиков в Tourvisor</span>
          </label>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">🌍 Фильтры по странам (звёзды, рейтинг, питание, номера)</div>
          <div class="cfg-cn-list" id="cfgCountriesList"></div>
        </div>

        <div class="fav-field">
          <div class="fav-lbl">🔑 GitHub Token и сохранение</div>
          <div style="display:flex;gap:5px;">
            <input class="inp" id="ghTokenInput" type="password" placeholder="Вставьте GitHub Token (хранится только на этом телефоне)">
            <button class="pill-btn" id="clearTokenBtn" type="button">Очистить</button>
          </div>
          <div id="setStatus" class="status-msg"></div>
          <div class="btn-row">
            <button class="btn-main" id="saveAndRunBtn" type="button">🚀 Сохранить настройки и запустить сбор</button>
            <button class="btn-save" id="saveOnlyBtn" type="button">💾 Сохранить в GitHub (на плановый сбор)</button>
            <button class="btn-sec" id="runBothBtn" type="button">🔄 Запустить сбор без смены настроек</button>
          </div>
        </div>
      </div>

      <div class="set-card">
        <div class="set-title">Приложение и отдельные разделы</div>
        <div class="btn-row">
          <button class="btn-sec" id="installPwaCardBtn" type="button">📲 Установить «{APP_NAME}» на экран (PWA)</button>
          <a class="btn-sec" href="./combo-v.apk" download="Tour-Avia-V.apk">📦 Скачать APK «{APP_NAME}» для Android (на почту / другой телефон)</a>
          <a class="btn-sec" href="../">📦 Открыть отдельно «Турвизор-В» (Туры) ↗</a>
          <a class="btn-sec" href="../aviasales/">✈️ Открыть отдельно «Авиасейлс-В» (Авиа + Отели) ↗</a>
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

<script src="./chart.umd.min.js"></script>
<script>
const DATA_VER = "{data_ver}";
let APP = {{
  app_name: "{APP_NAME}",
  built_msk: "{built_msk}",
  repo: "{repo_slug()}",
  countries: ["Египет", "Таиланд", "Вьетнам", "Гоа"],
  gulf_ports_list: [],
  default_favorites: {{ cities: ["Астана"], resorts: ["Дананг", "Самуи"], airlines: ["Air Astana", "Cathay Pacific"], direct_only: true, single_airline: true }},
  tv_settings: {{}},
  av_settings: {{}},
  runs: []
}};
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
let selectedRunIdx = 0;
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

// === СЕМЕЙНЫЙ РЕЙТИНГ (0–100) И МЯГКИЕ ФИЛЬТРЫ ===
const SCORE_CFG_KEY = "tour_avia_v_score_cfg_v1";
const SCORE_PRESETS = {{
  balance: {{ wBeach: 30, wQual: 25, wPrice: 25, wFam: 20 }},
  quality: {{ wBeach: 35, wQual: 35, wPrice: 10, wFam: 20 }},
  value:   {{ wBeach: 20, wQual: 15, wPrice: 50, wFam: 15 }},
}};
function defaultScoreCfg() {{
  return {{ wBeach: 30, wQual: 25, wPrice: 25, wFam: 20, budgetMax: 0, budgetScope: "total", strictFirstLine: false }};
}}
function loadScoreCfg() {{
  try {{
    const raw = localStorage.getItem(SCORE_CFG_KEY);
    if (raw) {{
      const p = JSON.parse(raw);
      if (p && typeof p === "object") return Object.assign(defaultScoreCfg(), p);
    }}
  }} catch (_) {{}}
  return defaultScoreCfg();
}}
let scoreCfg = loadScoreCfg();
function saveScoreCfg(msg) {{
  try {{ localStorage.setItem(SCORE_CFG_KEY, JSON.stringify(scoreCfg)); }} catch (_) {{}}
  if (msg) showToast(msg);
}}

function minTcoForOffers(offers) {{
  let minT = 0;
  for (const o of (offers || [])) {{
    const t = o.tco_rub || o.total_price_rub || 0;
    if (t > 0 && (minT === 0 || t < minT)) minT = t;
  }}
  return minT || 300000;
}}

function calcFamilyScore(card, minTco) {{
  const sBeach = Number(card.s_beach != null ? card.s_beach : 65);
  const sQual = Number(card.s_qual != null ? card.s_qual : 65);
  const sFam = Number(card.s_fam != null ? card.s_fam : 65);
  const tco = Number(card.tco_rub || card.total_price_rub || 0);
  const base = Math.max(1, Number(minTco || tco || 300000));
  let sPrice = 75;
  if (tco > 0) {{
    const ratio = tco / base;
    if (ratio <= 1.0) sPrice = 98;
    else if (ratio <= 1.15) sPrice = Math.round(98 - (ratio - 1.0) * 60);
    else if (ratio <= 1.6) sPrice = Math.round(89 - (ratio - 1.15) * 62);
    else sPrice = Math.max(20, Math.round(61 - (ratio - 1.6) * 35));
  }}
  const wb = Number(scoreCfg.wBeach || 0);
  const wq = Number(scoreCfg.wQual || 0);
  const wp = Number(scoreCfg.wPrice || 0);
  const wf = Number(scoreCfg.wFam || 0);
  const wSum = (wb + wq + wp + wf) || 100;
  let total = Math.max(1, Math.min(100, Math.round(
    (sBeach * wb + sQual * wq + sPrice * wp + sFam * wf) / wSum
  )));
  // Жёсткий защитный потолок: высокий рейтинг отеля не может «перебить» сезон дождей и опасные волны
  if (card.ws && (card.ws.haz === "monsoon_waves" || card.ws.sc < 4.0)) {{
    total = Math.min(total, 58);
  }} else if (card.ws && card.ws.sc < 5.0) {{
    total = Math.min(total, 68);
  }}
  const cls = total >= 78 ? "hi" : (total >= 62 ? "mid" : "low");
  return {{ total, sBeach, sQual, sPrice, sFam, cls }};
}}

function scoreBadgeHtml(sc) {{
  return `<span class="fscore ${{sc.cls}}" title="Семейный рейтинг по вашим пожеланиям: ${{sc.total}}/100">🎯${{sc.total}}</span>`;
}}

function wsTrBadgesHtml(card, compact) {{
  let out = "";
  if (card.ws && card.ws.sc != null) {{
    const s = Number(card.ws.sc);
    const cls = s >= 7.0 ? "safe" : (s >= 5.0 ? "" : "warn");
    const ico = s < 5.0 ? "🌧️" : (s < 7.0 ? "⛅" : "☀️");
    const tip = `Погода/море (5 лет): ${{s.toFixed(1)}}/10 — ${{card.ws.tag || ""}}`;
    out += `<span class="htag ${{cls}}" title="${{esc(tip)}}">${{ico}}${{s.toFixed(1)}}${{!compact && card.ws.sc < 5.0 ? " дожди" : ""}}</span>`;
  }}
  if (card.tr && card.tr.sc != null) {{
    const t = Number(card.tr.sc);
    const cls = t >= 7.0 ? "safe" : (t >= 4.5 ? "" : "warn");
    const ico = card.tr.boat ? "🚤" : (card.tr.ferry ? "⛴️" : "🚐");
    const tip = `Трансфер: ${{t.toFixed(1)}}/10 — ${{card.tr.tag || ""}}`;
    out += `<span class="htag ${{cls}}" title="${{esc(tip)}}">${{ico}}${{t.toFixed(1)}}</span>`;
  }}
  return out;
}}

function isStrictFirstLine(card) {{
  const acc = card.b_acc || "";
  if (acc === "direct_sand") return true;
  if (acc === "shuttle" || acc === "across_road" || acc === "underpass" || acc === "line2" || acc === "distant") return false;
  return !card.has_shuttle && (card.beach_distance_m || 0) <= 150;
}}

function passesSoftFilters(card) {{
  if (scoreCfg.strictFirstLine && !isStrictFirstLine(card)) return false;
  const lim = Number(scoreCfg.budgetMax || 0);
  if (lim > 0) {{
    if (scoreCfg.budgetScope === "hotel") {{
      const hp = card.hotel_price_rub;
      const cmp = (hp != null && hp > 0) ? hp : (card.total_price_rub || 0);
      if (cmp > lim) return false;
    }} else {{
      if ((card.total_price_rub || 0) > lim) return false;
    }}
  }}
  return true;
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
  const latestRun = APP.runs[APP.runs.length - 1] || null;
  const diffCfg = !isLatest && run.cfg_sig && latestRun && latestRun.cfg_sig && run.cfg_sig !== latestRun.cfg_sig
    ? ` <span style="color:#fde68a;font-weight:700">(${{esc(run.cfg_sig)}})</span>` : "";
  if (!isLatest) {{
    secBar.className = "section-bar hist";
    secBar.innerHTML = `<span>📅 ${{esc(shortTs(run.timestamp_msk))}} · ${{esc(modeLabel)}}${{diffCfg}}</span><button class="pill-btn" id="backLatestBtn" type="button">К последнему</button>`;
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

  const minTcoByCn = {{}};
  APP.countries.forEach((cn) => {{ minTcoByCn[cn] = minTcoForOffers(filterOffers(run, cn)); }});

  items.forEach(({{ card, badge, color }}) => {{
    const row = document.createElement("div");
    row.className = "hrow";
    row.style.setProperty("--accent", color);
    const starsStr = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
    const ratStr = card.hotel_rating > 0 ? Number(card.hotel_rating).toFixed(1) : "";
    const beachWarn = (card.has_shuttle || card.b_acc === "across_road" || card.b_acc === "underpass") ? " warn" : "";
    const minTco = minTcoByCn[card.country] || card.tco_rub || card.total_price_rub;
    const sc = calcFamilyScore(card, minTco);
    row.innerHTML = `
      <div class="hrow-body">
        <div class="hrow-l1">
          <span class="cbadge">${{esc(badge)}}</span>
          <span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span>
          <span class="hprice">${{fmtRub(card.total_price_rub)}}</span>
          ${{scoreBadgeHtml(sc)}}
          <span class="hcity">${{esc(shortCity(card.departure_city))}}</span>
          <span class="hdates">${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н</span>
        </div>
        <div class="hrow-l2">
          <span class="hname">${{esc(card.hotel_name)}}</span>
          <span class="hstars">${{esc(starsStr)}} ${{esc(ratStr)}}</span>
          ${{wsTrBadgesHtml(card, true)}}
          <span class="htag">${{esc(card.flight_badge)}}</span>
          ${{gulfBadgeHtml(card)}}
          <span class="htag${{beachWarn}}">${{esc(card.beach_badge)}}</span>
        </div>
      </div>
      <div class="hopen">↗</div>`;
    row.onclick = () => openModal(card, run.timestamp_msk, minTco);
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
    direct_only: typeof def.direct_only === "boolean" ? def.direct_only : true,
    single_airline: typeof def.single_airline === "boolean" ? def.single_airline : true,
  }};
}}

function loadFavorites() {{
  const def = getDefaultFavorites();
  try {{
    const raw = localStorage.getItem(FAV_KEY);
    if (raw) {{
      const p = JSON.parse(raw);
      if (p && Array.isArray(p.cities) && Array.isArray(p.resorts) && Array.isArray(p.airlines)) {{
        if (typeof p.direct_only !== "boolean") p.direct_only = def.direct_only;
        if (typeof p.single_airline !== "boolean") p.single_airline = def.single_airline;
        return p;
      }}
    }}
  }} catch (_) {{}}
  return def;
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

function cardIsDirect(card) {{
  return card.stops === 0;
}}

function cardIsSingleAirline(card) {{
  if (card.source === "diy_combo") {{
    const alLow = String(card.airlines || "").toLowerCase();
    if (card.is_roundtrip_ticket === false || alLow.includes("составной")) return false;
    return card.stops === 0 || alLow.includes("единый") || alLow.includes("прямой");
  }}
  const segs = card.segments || {{}};
  const alSet = new Set();
  ["forward", "reverse"].forEach((dir) => {{
    (segs[dir] || []).forEach((s) => {{
      const name = String(s.airline || "").trim().toLowerCase();
      if (name && name !== "уточнять" && name !== "aviasales") alSet.add(name);
    }});
  }});
  if (alSet.size > 0) return alSet.size === 1;
  const raw = String(card.airlines || "").trim();
  if (!raw || raw.toLowerCase() === "aviasales") return false;
  const parts = raw.split(/[+/,;]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);
  return new Set(parts).size === 1;
}}

function getCardFavoriteTags(card) {{
  const tags = [];
  (favorites.cities || []).forEach((x) => {{ if (cardMatchesCity(card, x)) tags.push(x); }});
  (favorites.resorts || []).forEach((x) => {{ if (cardMatchesResort(card, x)) tags.push(x); }});
  (favorites.airlines || []).forEach((x) => {{ if (cardMatchesAirline(card, x)) tags.push(x); }});
  if (favorites.direct_only && cardIsDirect(card)) tags.push("прямой");
  const hasOtherFavs = (favorites.cities || []).length + (favorites.resorts || []).length + (favorites.airlines || []).length + (favorites.direct_only ? 1 : 0) > 0;
  if (favorites.single_airline && !hasOtherFavs && cardIsSingleAirline(card)) tags.push("1 а/к");
  return tags;
}}

function cardMatchesAnyFavorite(card) {{
  return getCardFavoriteTags(card).length > 0;
}}

function renderFavPinBoard() {{
  const board = document.getElementById("favPinBoard");
  if (!board) return;
  const flagNames = [];
  if (favorites.direct_only) flagNames.push("Прямые");
  if (favorites.single_airline) flagNames.push("1 а/к");
  const totalFavs = (favorites.cities || []).length + (favorites.resorts || []).length + (favorites.airlines || []).length + flagNames.length;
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
  const allNames = [].concat(favorites.cities || [], favorites.resorts || [], favorites.airlines || [], flagNames).slice(0, 4).join(" · ");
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
    if (favorites.direct_only) itemsDef.push({{ kind: "direct", icon: "🎯", label: "Перелёт: Прямые рейсы", emptyNoun: "прямых рейсов", val: true, fn: (c) => cardIsDirect(c) }});
    if (favorites.single_airline) itemsDef.push({{ kind: "single_al", icon: "🎫", label: "Перелёт: Одной авиакомпанией", emptyNoun: "рейсов одной авиакомпанией", val: true, fn: (c) => cardIsSingleAirline(c) }});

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
        const favMinTco = minTcoForOffers(filterOffers(run, tblCountry));
        curList.slice(0, 3).forEach((card) => {{
          const hit = document.createElement("div");
          hit.className = "fav-hit";
          const sc = calcFamilyScore(card, favMinTco);
          const gTag = card.gulf_status === "safe_direct" ? "🛡️прям" : (card.gulf_status === "safe_verified" ? "🛡️без ОАЭ" : (card.gulf_status === "gulf_risk" ? "⚠️Залив" : "⚠️стык?"));
          hit.innerHTML = `
            <div class="fav-hit-main">
              <div class="fav-hit-l1">
                <span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span>
                <b style="color:#fff">${{fmtRub(card.total_price_rub)}}</b>
                ${{scoreBadgeHtml(sc)}}
                <span style="color:#cbd5e1">${{esc(shortCity(card.departure_city))}} · ${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н</span>
              </div>
              <div class="fav-hit-l2">${{esc(card.hotel_name)}} · ${{esc(card.mz || card.resort)}} · ${{esc(card.flight_badge)}} ${{gTag}} · ${{esc(card.airlines)}}</div>
            </div>
            <span style="color:#fde68a;font-size:12px;">↗</span>`;
          hit.onclick = () => openModal(card, runTs, favMinTco);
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
  const diagEl = document.getElementById("smartDiagBox");
  diagEl.innerHTML = "";
  const q = (document.getElementById("tblSearch").value || "").trim().toLowerCase();
  const sortMode = document.getElementById("tblSort").value;
  const groupsMap = new Map();
  let rawMatchedCount = 0;
  let softMinPrice = 0;
  let softMinHotel = 0;
  let firstLineCount = 0;

  APP.runs.forEach((run, rIdx) => {{
    const offers = filterOffers(run, tblCountry);
    const minTco = minTcoForOffers(offers);
    offers.forEach((card) => {{
      if (q) {{
        const hay = `${{card.hotel_name}} ${{card.resort}} ${{card.mz || ""}} ${{card.departure_city}} ${{card.tour_operator}} ${{card.airlines}} ${{card.source_label}}`.toLowerCase();
        if (!hay.includes(q)) return;
      }}
      rawMatchedCount += 1;
      const p = card.total_price_rub || 0;
      if (p > 0 && (softMinPrice === 0 || p < softMinPrice)) softMinPrice = p;
      const hp = card.hotel_price_rub || 0;
      if (hp > 0 && (softMinHotel === 0 || hp < softMinHotel)) softMinHotel = hp;
      if (isStrictFirstLine(card)) firstLineCount += 1;

      if (!passesSoftFilters(card)) return;

      const sc = calcFamilyScore(card, minTco);
      const city = card.departure_city || "Вылет";
      const gKey = sortMode === "score_desc" ? `score||${{rIdx}}` : `${{rIdx}}||${{city}}`;
      if (!groupsMap.has(gKey)) {{
        groupsMap.set(gKey, {{
          rIdx, ts: run.timestamp_msk,
          city: sortMode === "score_desc" ? `🎯 Топ по рейтингу семьи` : city,
          isScoreGrp: sortMode === "score_desc",
          minPrice: p, maxScore: sc.total, rows: []
        }});
      }}
      const grp = groupsMap.get(gKey);
      if (p > 0 && (grp.minPrice === 0 || p < grp.minPrice)) grp.minPrice = p;
      if (sc.total > grp.maxScore) grp.maxScore = sc.total;
      grp.rows.push({{ ts: run.timestamp_msk, card, sc, minTco }});
    }});
  }});

  const hasSoftActive = Boolean(scoreCfg.strictFirstLine || Number(scoreCfg.budgetMax || 0) > 0);
  if (hasSoftActive && rawMatchedCount > 0) {{
    const shownCount = Array.from(groupsMap.values()).reduce((s, g) => s + g.rows.length, 0);
    if (shownCount === 0) {{
      const lim = Number(scoreCfg.budgetMax || 0);
      const scopeLbl = scoreCfg.budgetScope === "hotel" ? "отель" : "весь тур";
      const realMin = (scoreCfg.budgetScope === "hotel" && softMinHotel > 0) ? softMinHotel : softMinPrice;
      const box = document.createElement("div");
      box.className = "diag-box";
      box.innerHTML = `
        <div><b>💡 Умная диагностика фильтров («${{esc(tblCountry)}}»):</b> по строгим ограничениям найдено <b>0</b> из ${{rawMatchedCount}} предложений.</div>
        <div style="font-size:11px;color:#cbd5e1">
          ${{lim > 0 ? `• Ваш лимит на ${{scopeLbl}}: <b>${{fmtRub(lim)}}</b> — реальный минимум сейчас: <b>${{fmtRub(realMin)}}</b>.<br>` : ""}}
          ${{scoreCfg.strictFirstLine ? `• Строго 1-я линия (без дороги/шаттла): найдено <b>${{firstLineCount}}</b> шт.` : ""}}
        </div>
        <div class="diag-acts">
          ${{lim > 0 ? `<button class="pill-btn active" id="diagClearBudget" type="button">Снять лимит бюджета (от ${{fmtK(realMin)}}₽)</button>` : ""}}
          ${{scoreCfg.strictFirstLine ? `<button class="pill-btn active" id="diagAllowLine2" type="button">Разрешить 2-ю линию / пешком</button>` : ""}}
          <button class="pill-btn" id="diagResetAll" type="button">Сбросить мягкие фильтры</button>
        </div>`;
      diagEl.appendChild(box);
      const b1 = document.getElementById("diagClearBudget");
      if (b1) b1.onclick = () => {{ scoreCfg.budgetMax = 0; saveScoreCfg("Лимит бюджета снят"); renderTableView(); }};
      const b2 = document.getElementById("diagAllowLine2");
      if (b2) b2.onclick = () => {{ scoreCfg.strictFirstLine = false; saveScoreCfg("Показаны все линии пляжа"); renderTableView(); }};
      const b3 = document.getElementById("diagResetAll");
      if (b3) b3.onclick = () => {{ scoreCfg.budgetMax = 0; scoreCfg.strictFirstLine = false; saveScoreCfg("Мягкие фильтры сброшены"); renderTableView(); }};
    }}
  }}

  const groups = Array.from(groupsMap.values());
  if (sortMode === "score_desc") {{
    groups.forEach((g) => g.rows.sort((a, b) => (b.sc.total - a.sc.total) || ((a.card.total_price_rub || 0) - (b.card.total_price_rub || 0))));
    groups.sort((a, b) => b.rIdx - a.rIdx);
  }} else if (sortMode === "price_asc") {{
    groups.forEach((g) => g.rows.sort((a, b) => (a.card.total_price_rub || 0) - (b.card.total_price_rub || 0)));
    groups.sort((a, b) => (a.minPrice - b.minPrice) || (b.rIdx - a.rIdx));
  }} else {{
    groups.forEach((g) => g.rows.sort((a, b) => (a.card.total_price_rub || 0) - (b.card.total_price_rub || 0)));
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
    const isFavCity = !grp.isScoreGrp && (favorites.cities || []).some((fc) => cardMatchesCity({{ departure_city: grp.city }}, fc));
    const gTr = document.createElement("tr");
    gTr.className = "t-group" + (isFavCity ? " is-fav-grp" : "");
    const titleStr = grp.isScoreGrp
      ? `🎯 Лучшие по рейтингу семьи · ${{esc(shortTs(grp.ts))}}`
      : `${{runCounters[grp.rIdx]}}. ${{isFavCity ? "⭐ " : ""}}✈️ ${{esc(grp.city)}} · ${{esc(shortTs(grp.ts))}}`;
    const metaStr = grp.isScoreGrp
      ? `макс 🎯${{grp.maxScore}} · от ${{fmtRub(grp.minPrice)}} · ${{grp.rows.length}} шт.`
      : `от ${{fmtRub(grp.minPrice)}} · макс 🎯${{grp.maxScore}} · ${{grp.rows.length}} шт.`;
    gTr.innerHTML = `
      <td colspan="4">
        <div class="t-group-flex">
          <span class="t-group-title">${{titleStr}}</span>
          <span class="t-group-meta">${{metaStr}}</span>
        </div>
      </td>`;
    tbody.appendChild(gTr);

    grp.rows.forEach(({{ ts, card, sc, minTco }}) => {{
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
      const bMark = card.b_acc === "shuttle" ? "🚌" : (card.b_acc === "across_road" ? "🛣️" : (card.b_acc === "underpass" ? "🚇" : "🏖️"));
      const mzHtml = card.mz ? `<span class="mz-tag${{card.mz_pref ? " pref" : ""}}">${{esc(card.mz)}}</span>` : "";
      const cityNote = grp.isScoreGrp ? ` · ✈️${{esc(shortCity(card.departure_city))}}` : "";
      const gTag = card.gulf_status === "safe_direct" ? "🛡️прям" : (card.gulf_status === "safe_verified" ? "🛡️ок" : (card.gulf_status === "gulf_risk" ? "⚠️Залив" : "⚠️стык?"));
      const oneAlTag = (favorites.single_airline && cardIsSingleAirline(card)) ? " 🎫1а/к" : "";
      const trChip = card.ws || card.tr ? ` ${{wsTrBadgesHtml(card, true)}}` : "";
      tr.innerHTML = `
        <td style="white-space:nowrap;">${{isFav ? '<span class="fav-star">⭐</span>' : ''}}${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н<span class="t-sub"><span class="src-pill ${{card.source}}">${{esc(card.source_short)}}</span> ${{esc(card.rooms_short)}}</span></td>
        <td class="t-price">${{fmtK(card.total_price_rub)}}₽<span class="t-sub">${{scoreBadgeHtml(sc)}} ${{esc(card.meal_type)}}</span></td>
        <td><div class="t-hotel">${{esc(card.hotel_name)}}${{favBadges}}${{mzHtml}}</div><span class="t-sub">${{esc(stars)}} ${{esc(rat)}}${{cityNote}} · ${{bMark}}${{esc(dist)}}${{trChip}}${{card.tco_extra ? " · 🍳RO" : ""}}</span></td>
        <td style="white-space:nowrap;font-size:10px;">${{esc(card.flight_badge)}} ${{gTag}}<span class="t-sub">${{esc((card.airlines || card.tour_operator || "").slice(0,13))}}${{oneAlTag}}</span></td>`;
      tr.onclick = () => openModal(card, ts, minTco);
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
  const dBtn = document.getElementById("favDirectBtn");
  const sBtn = document.getElementById("favSingleAlBtn");
  if (dBtn) {{
    dBtn.className = "chip-btn " + (favorites.direct_only ? "fav-on" : "sug");
    dBtn.textContent = (favorites.direct_only ? "⭐ " : "+ ") + "Прямые рейсы (без пересадок)";
  }}
  if (sBtn) {{
    sBtn.className = "chip-btn " + (favorites.single_airline ? "fav-on" : "sug");
    sBtn.textContent = (favorites.single_airline ? "⭐ " : "+ ") + "Одной авиакомпанией (единый билет)";
  }}
}}

document.getElementById("favDirectBtn").addEventListener("click", () => {{
  favorites.direct_only = !favorites.direct_only;
  saveFavorites(favorites.direct_only ? "⭐ Прямые рейсы добавлены в любимые" : "Прямые рейсы убраны из любимых");
  renderFavEditor();
}});
document.getElementById("favSingleAlBtn").addEventListener("click", () => {{
  favorites.single_airline = !favorites.single_airline;
  saveFavorites(favorites.single_airline ? "⭐ Рейсы одной авиакомпанией добавлены в любимые" : "Рейсы одной авиакомпанией убраны из любимых");
  renderFavEditor();
}});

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

function renderScoreEditor() {{
  const map = [
    ["wBeach", "wBeachVal"],
    ["wQual", "wQualVal"],
    ["wPrice", "wPriceVal"],
    ["wFam", "wFamVal"],
  ];
  const sum = (Number(scoreCfg.wBeach || 0) + Number(scoreCfg.wQual || 0) + Number(scoreCfg.wPrice || 0) + Number(scoreCfg.wFam || 0)) || 100;
  map.forEach(([id, lbl]) => {{
    const el = document.getElementById(id);
    if (el) el.value = scoreCfg[id];
    const vEl = document.getElementById(lbl);
    if (vEl) vEl.textContent = Math.round((Number(scoreCfg[id] || 0) * 100) / sum) + "%";
  }});
  const bInp = document.getElementById("softBudgetInp");
  if (bInp) bInp.value = scoreCfg.budgetMax > 0 ? String(scoreCfg.budgetMax) : "";
  const bSc = document.getElementById("softBudgetScope");
  if (bSc) bSc.value = scoreCfg.budgetScope || "total";
  const fChk = document.getElementById("softFirstLineChk");
  if (fChk) fChk.checked = Boolean(scoreCfg.strictFirstLine);

  document.querySelectorAll("[data-spreset]").forEach((btn) => {{
    const pr = SCORE_PRESETS[btn.dataset.spreset];
    const match = pr && pr.wBeach === Number(scoreCfg.wBeach) && pr.wQual === Number(scoreCfg.wQual)
      && pr.wPrice === Number(scoreCfg.wPrice) && pr.wFam === Number(scoreCfg.wFam);
    btn.classList.toggle("active", Boolean(match));
  }});
}}

["wBeach", "wQual", "wPrice", "wFam"].forEach((id) => {{
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => {{
    scoreCfg[id] = Number(el.value || 0);
    saveScoreCfg();
    renderScoreEditor();
    renderDashboard(false);
  }});
}});
document.querySelectorAll("[data-spreset]").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    const pr = SCORE_PRESETS[btn.dataset.spreset];
    if (!pr) return;
    Object.assign(scoreCfg, pr);
    saveScoreCfg("🎯 Профиль рейтинга обновлён");
    renderScoreEditor();
    renderDashboard(false);
  }});
}});
document.getElementById("softBudgetInp").addEventListener("change", (e) => {{
  const v = Math.max(0, parseInt(e.target.value || "0", 10) || 0);
  scoreCfg.budgetMax = v;
  saveScoreCfg(v > 0 ? `Мягкий потолок бюджета: ${{fmtRub(v)}}` : "Лимит бюджета отключён");
}});
document.getElementById("softBudgetScope").addEventListener("change", (e) => {{
  scoreCfg.budgetScope = e.target.value || "total";
  saveScoreCfg("Область лимита обновлена");
}});
document.getElementById("softFirstLineChk").addEventListener("change", (e) => {{
  scoreCfg.strictFirstLine = Boolean(e.target.checked);
  saveScoreCfg(scoreCfg.strictFirstLine ? "Включена строгая 1-я линия в таблице" : "Показаны все линии пляжа");
}});
document.getElementById("resetScoreBtn").addEventListener("click", () => {{
  scoreCfg = defaultScoreCfg();
  saveScoreCfg("🎯 Сброшены веса и мягкие фильтры");
  renderScoreEditor();
  renderDashboard(false);
}});

// === ЕДИНЫЙ ЦЕНТР НАСТРОЕК (СИНХРОНИЗАЦИЯ settings.json + aviasales/settings.json) ===
const ALL_MEALS = ["RO", "BB", "HB", "FB", "AI", "UAI"];
const AV_MEALS = ["RO", "BB", "HB", "FB", "AI"];
let cfgDraft = null;
let cfgSyncState = "local"; // local | synced | pending
let cfgAutoSyncedOnce = false;

function b64EncodeUtf8(str) {{
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}}
function b64DecodeUtf8(b64) {{
  const bin = atob(String(b64 || "").replace(/\\s+/g, ""));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}}
function ruToIso(ru) {{
  const m = String(ru || "").trim().match(/^(\\d{{2}})\\.(\\d{{2}})\\.(\\d{{4}})$/);
  return m ? `${{m[3]}}-${{m[2]}}-${{m[1]}}` : "";
}}
function isoToRu(iso) {{
  const m = String(iso || "").trim().match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}})$/);
  return m ? `${{m[3]}}.${{m[2]}}.${{m[1]}}` : "";
}}
function parseFamilyStr(str) {{
  const s = String(str || "2:7,13,15").trim();
  const parts = s.split(":");
  const adults = Math.max(1, Math.min(6, parseInt(parts[0], 10) || 2));
  const ages = (parts[1] || "")
    .split(/[^0-9]+/)
    .map((x) => parseInt(x, 10))
    .filter((n) => !Number.isNaN(n) && n >= 0 && n <= 17);
  return {{ adults, ages }};
}}
function formatFamilyStr(adults, ages) {{
  return `${{adults}}:${{(ages || []).join(",")}}`;
}}
function autoSplitRooms(adults, ages) {{
  const sorted = (ages || []).slice().sort((a, b) => a - b);
  if (adults <= 1) {{
    return {{ room1: formatFamilyStr(adults, sorted), room2: "" }};
  }}
  const a1 = Math.ceil(adults / 2);
  const a2 = adults - a1;
  const k1 = Math.ceil(sorted.length / 2);
  return {{
    room1: formatFamilyStr(a1, sorted.slice(0, k1)),
    room2: formatFamilyStr(a2, sorted.slice(k1)),
  }};
}}
function buildDraftFromSettings(tvS, avS) {{
  const tv = tvS || {{}};
  const av = avS || {{}};
  const fam = parseFamilyStr(tv.family_1room || av.family_1room || "2:7,13,15");
  const autoR = autoSplitRooms(fam.adults, fam.ages);
  const curR1 = tv.family_room1 || av.family_room1 || autoR.room1;
  const curR2 = tv.family_room2 != null ? tv.family_room2 : (av.family_room2 != null ? av.family_room2 : autoR.room2);
  const isManual = (curR1 !== autoR.room1 || curR2 !== autoR.room2);
  const enabledSet = new Set(Array.isArray(tv.countries) && tv.countries.length ? tv.countries : APP.countries);
  const tvCf = tv.country_filters || {{}};
  const avCf = av.country_filters || {{}};
  const countries = {{}};
  APP.countries.forEach((cn) => {{
    const tcf = tvCf[cn] || {{}};
    const acf = avCf[cn] || {{}};
    const mealsRaw = Array.isArray(tcf.meal) && tcf.meal.length ? tcf.meal : (Array.isArray(acf.meal) && acf.meal.length ? acf.meal : (cn === "Египет" ? ["AI", "UAI"] : ["BB", "HB", "FB", "AI", "UAI"]));
    countries[cn] = {{
      enabled: enabledSet.has(cn),
      room_mode: tcf.room_mode || acf.room_mode || "both",
      min_stars: Number(tcf.min_stars != null ? tcf.min_stars : (acf.min_stars || 0)),
      min_rating: Number(tcf.min_rating != null ? tcf.min_rating : (acf.min_rating || 0)),
      meal: mealsRaw.slice(),
    }};
  }});
  return {{
    departure_cities: Array.isArray(tv.departure_cities) ? tv.departure_cities.slice() : [],
    date_from_iso: ruToIso(tv.date_from || av.date_from || "23.04.2027"),
    date_to_iso: ruToIso(tv.date_to || av.date_to || "27.04.2027"),
    nights_from: Number(tv.nights_from || av.nights_from || 10),
    nights_to: Number(tv.nights_to || av.nights_to || 14),
    adults: fam.adults,
    child_ages_str: fam.ages.join(", "),
    manual_rooms: isManual,
    room1: curR1,
    room2: curR2,
    max_beach_m: Number(tv.max_beach_m || av.max_beach_m || 1000),
    max_stops: Number(tv.max_stops != null ? tv.max_stops : (av.max_stops != null ? av.max_stops : 2)),
    max_layover_hours: Number(tv.max_layover_hours || av.max_layover_hours || 8),
    max_airport_road_km: Number(av.max_airport_road_km || 400),
    exclude_shuttle_beaches: Boolean(tv.exclude_shuttle_beaches || av.exclude_shuttle_beaches),
    exclude_persian_gulf_transit: tv.exclude_persian_gulf_transit !== false,
    exclude_gds_packagers: tv.exclude_gds_packagers !== false,
    countries,
  }};
}}

function setSyncBadge(kind, text) {{
  const el = document.getElementById("cfgSyncBadge");
  if (!el) return;
  el.className = "cfg-sync-pill" + (kind ? " " + kind : "");
  el.textContent = text;
}}

function renderCfgCities() {{
  if (!cfgDraft) return;
  const wrap = document.getElementById("cfgCitiesChips");
  const sugs = document.getElementById("cfgCitySugs");
  const meta = document.getElementById("cfgCitiesMeta");
  const warn = document.getElementById("cfgCitiesWarn");
  const q = (document.getElementById("cfgCitySearch").value || "").trim().toLowerCase();
  const sel = cfgDraft.departure_cities || [];
  const selSet = new Set(sel);

  wrap.innerHTML = "";
  if (!sel.length) {{
    wrap.innerHTML = `<span class="hint" style="color:#fca5a5;">Не выбран ни один город — добавьте ниже</span>`;
  }} else {{
    sel.forEach((c) => {{
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn fav-on";
      b.innerHTML = `${{esc(c)}} <span style="opacity:.75">✕</span>`;
      b.onclick = () => {{
        cfgDraft.departure_cities = cfgDraft.departure_cities.filter((x) => x !== c);
        renderCfgCities();
      }};
      wrap.appendChild(b);
    }});
  }}

  const estMin = Math.max(4, sel.length * 2);
  meta.textContent = `Городов: ${{sel.length}} / 20 · сбор ~${{estMin}} мин`;
  if (sel.length > 14) {{
    warn.textContent = `⚠️ Выбрано ${{sel.length}} городов — полный прогон Tourvisor займёт ~${{estMin}}–${{estMin + 8}} мин. Для быстрого сбора лучше до 14 городов.`;
    warn.className = "cfg-warn show";
  }} else {{
    warn.className = "cfg-warn";
  }}

  const cat = APP.city_catalog || {{}};
  const allCommon = Array.isArray(cat.common) ? cat.common : [];
  const popular = Array.isArray(cat.popular) ? cat.popular : [];
  const pool = q
    ? allCommon.filter((c) => !selSet.has(c) && c.toLowerCase().includes(q)).slice(0, 18)
    : popular.filter((c) => !selSet.has(c)).concat(allCommon.filter((c) => !selSet.has(c) && !popular.includes(c))).slice(0, 14);

  sugs.innerHTML = "";
  if (!pool.length) {{
    sugs.innerHTML = `<span class="hint">${{q ? "Город не найден в общем справочнике РФ/КЗ" : "Все популярные города уже выбраны"}}</span>`;
  }} else {{
    pool.forEach((c) => {{
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn sug";
      b.textContent = "+ " + c;
      b.onclick = () => {{
        if (cfgDraft.departure_cities.length >= 20) {{
          showToast("Максимум 20 городов вылета");
          return;
        }}
        if (!cfgDraft.departure_cities.includes(c)) {{
          cfgDraft.departure_cities.push(c);
          document.getElementById("cfgCitySearch").value = "";
          renderCfgCities();
        }}
      }};
      sugs.appendChild(b);
    }});
  }}
}}

function renderCfgFamilyPreview() {{
  if (!cfgDraft) return;
  const adults = Math.max(1, Math.min(6, parseInt(cfgDraft.adults, 10) || 2));
  const ages = String(cfgDraft.child_ages_str || "")
    .split(/[^0-9]+/)
    .map((x) => parseInt(x, 10))
    .filter((n) => !Number.isNaN(n) && n >= 0 && n <= 17);
  const f1 = formatFamilyStr(adults, ages);
  const split = autoSplitRooms(adults, ages);
  const r1 = cfgDraft.manual_rooms ? (cfgDraft.room1 || split.room1) : split.room1;
  const r2 = cfgDraft.manual_rooms ? (cfgDraft.room2 || "") : split.room2;
  const kidsTxt = ages.length ? `${{ages.length}} реб. (${{ages.join(", ")}} лет)` : "без детей";
  const r2Txt = r2 ? `2 номера: [${{r1}}] + [${{r2}}]` : "только 1 номер";
  document.getElementById("cfgFamilyPreview").textContent = `Итого: ${{adults}} взр. + ${{kidsTxt}} · 1 номер: [${{f1}}] · ${{r2Txt}}`;
  document.getElementById("cfgManualRoomsBox").style.display = cfgDraft.manual_rooms ? "grid" : "none";
  if (!cfgDraft.manual_rooms) {{
    document.getElementById("cfgRoom1Inp").value = split.room1;
    document.getElementById("cfgRoom2Inp").value = split.room2;
  }}
}}

function renderCfgCountries() {{
  if (!cfgDraft) return;
  const wrap = document.getElementById("cfgCountriesList");
  wrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const cf = cfgDraft.countries[cn];
    const card = document.createElement("div");
    card.className = "cfg-cn-card" + (cf.enabled ? "" : " off");
    const tag = cn === "Египет" ? `<span class="cfg-cn-tag">🛡️ только туроператоры</span>` : `<span class="cfg-cn-tag" style="background:rgba(16,185,129,0.16);color:#6ee7b7">Туры + Авиа</span>`;
    card.innerHTML = `
      <div class="cfg-cn-head">
        <label class="cfg-cn-chk"><input type="checkbox" data-cn-en="${{esc(cn)}}" ${{cf.enabled ? "checked" : ""}}><span>${{esc(cn)}}</span></label>
        ${{tag}}
      </div>
      <div class="cfg-grid2">
        <div class="cfg-fld">
          <label>Номера</label>
          <select data-cn-rm="${{esc(cn)}}">
            <option value="both" ${{cf.room_mode === "both" ? "selected" : ""}}>1 и 2 номера</option>
            <option value="1room" ${{cf.room_mode === "1room" ? "selected" : ""}}>Только 1 номер</option>
            <option value="2rooms" ${{cf.room_mode === "2rooms" ? "selected" : ""}}>Только 2 номера</option>
          </select>
        </div>
        <div class="cfg-fld">
          <label>Звёзды</label>
          <select data-cn-st="${{esc(cn)}}">
            <option value="0" ${{cf.min_stars === 0 ? "selected" : ""}}>Любые</option>
            <option value="3" ${{cf.min_stars === 3 ? "selected" : ""}}>от 3★</option>
            <option value="4" ${{cf.min_stars === 4 ? "selected" : ""}}>от 4★</option>
            <option value="5" ${{cf.min_stars === 5 ? "selected" : ""}}>только 5★</option>
          </select>
        </div>
        <div class="cfg-fld">
          <label>Мин. рейтинг</label>
          <select data-cn-rt="${{esc(cn)}}">
            <option value="0" ${{cf.min_rating === 0 ? "selected" : ""}}>Любой</option>
            <option value="3.5" ${{cf.min_rating === 3.5 ? "selected" : ""}}>≥ 3.5 / 7.0</option>
            <option value="4" ${{cf.min_rating === 4 ? "selected" : ""}}>≥ 4.0 / 8.0</option>
            <option value="4.3" ${{cf.min_rating === 4.3 ? "selected" : ""}}>≥ 4.3 / 8.6</option>
            <option value="4.5" ${{cf.min_rating === 4.5 ? "selected" : ""}}>≥ 4.5 / 9.0</option>
          </select>
        </div>
        <div class="cfg-fld">
          <label>Питание</label>
          <div class="cfg-meal-row" data-cn-meals="${{esc(cn)}}"></div>
        </div>
      </div>`;
    const mWrap = card.querySelector(`[data-cn-meals="${{cn}}"]`);
    ALL_MEALS.forEach((ml) => {{
      const mb = document.createElement("button");
      mb.type = "button";
      const on = (cf.meal || []).includes(ml);
      mb.className = "cfg-meal-btn" + (on ? " on" : "");
      mb.textContent = ml;
      mb.onclick = () => {{
        const cur = cf.meal || [];
        if (cur.includes(ml)) {{
          if (cur.length <= 1) {{ showToast("Оставьте хотя бы 1 тип питания"); return; }}
          cf.meal = cur.filter((x) => x !== ml);
        }} else {{
          cf.meal = cur.concat([ml]);
        }}
        renderCfgCountries();
      }};
      mWrap.appendChild(mb);
    }});
    card.querySelector(`[data-cn-en="${{cn}}"]`).addEventListener("change", (e) => {{ cf.enabled = e.target.checked; renderCfgCountries(); }});
    card.querySelector(`[data-cn-rm="${{cn}}"]`).addEventListener("change", (e) => {{ cf.room_mode = e.target.value; }});
    card.querySelector(`[data-cn-st="${{cn}}"]`).addEventListener("change", (e) => {{ cf.min_stars = parseInt(e.target.value, 10) || 0; }});
    card.querySelector(`[data-cn-rt="${{cn}}"]`).addEventListener("change", (e) => {{ cf.min_rating = parseFloat(e.target.value) || 0; }});
    wrap.appendChild(card);
  }});
}}

function renderUnifiedEditor() {{
  if (!cfgDraft) cfgDraft = buildDraftFromSettings(APP.tv_settings, APP.av_settings);
  renderCfgCities();
  document.getElementById("cfgDateFrom").value = cfgDraft.date_from_iso || "";
  document.getElementById("cfgDateTo").value = cfgDraft.date_to_iso || "";
  document.getElementById("cfgNightsFrom").value = cfgDraft.nights_from;
  document.getElementById("cfgNightsTo").value = cfgDraft.nights_to;
  document.getElementById("cfgAdults").value = cfgDraft.adults;
  document.getElementById("cfgChildAges").value = cfgDraft.child_ages_str;
  document.getElementById("cfgManualRoomsChk").checked = Boolean(cfgDraft.manual_rooms);
  document.getElementById("cfgRoom1Inp").value = cfgDraft.room1 || "";
  document.getElementById("cfgRoom2Inp").value = cfgDraft.room2 || "";
  renderCfgFamilyPreview();

  const setSel = (id, val) => {{
    const el = document.getElementById(id);
    if (!el) return;
    const s = String(val);
    if (Array.from(el.options).some((o) => o.value === s)) el.value = s;
  }};
  setSel("cfgMaxBeach", cfgDraft.max_beach_m);
  setSel("cfgMaxStops", cfgDraft.max_stops);
  setSel("cfgMaxLayover", cfgDraft.max_layover_hours);
  setSel("cfgMaxRoadKm", cfgDraft.max_airport_road_km);
  document.getElementById("cfgNoShuttle").checked = Boolean(cfgDraft.exclude_shuttle_beaches);
  document.getElementById("cfgNoGulf").checked = Boolean(cfgDraft.exclude_persian_gulf_transit);
  document.getElementById("cfgNoGds").checked = Boolean(cfgDraft.exclude_gds_packagers);
  renderCfgCountries();
}}

async function syncLiveSettingsFromGitHub(silent) {{
  const tok = (document.getElementById("ghTokenInput").value || localStorage.getItem(TOKEN_KEY) || "").trim();
  if (!tok) {{
    if (!silent) setStatus("err", "Сначала вставьте GitHub Token, чтобы загрузить живые настройки из GitHub.");
    return;
  }}
  setSyncBadge("", "⏳ Загрузка из GitHub…");
  const headers = {{ "Authorization": `Bearer ${{tok}}`, "Accept": "application/vnd.github+json" }};
  try {{
    const [rTv, rAv] = await Promise.all([
      fetch(`https://api.github.com/repos/${{APP.repo}}/contents/settings.json?ref=main`, {{ headers, cache: "no-store" }}),
      fetch(`https://api.github.com/repos/${{APP.repo}}/contents/aviasales/settings.json?ref=main`, {{ headers, cache: "no-store" }}),
    ]);
    if (!rTv.ok || !rAv.ok) throw new Error(`HTTP ${{rTv.status}}/${{rAv.status}}`);
    const jTv = JSON.parse(b64DecodeUtf8((await rTv.json()).content));
    const jAv = JSON.parse(b64DecodeUtf8((await rAv.json()).content));
    APP.tv_settings = jTv;
    APP.av_settings = jAv;
    cfgDraft = buildDraftFromSettings(jTv, jAv);
    cfgSyncState = "synced";
    renderUnifiedEditor();
    setSyncBadge("ok", "☁️ Живые настройки из GitHub");
    if (!silent) showToast("☁️ Настройки синхронизированы с GitHub");
  }} catch (e) {{
    setSyncBadge("warn", "📦 Из последнего сбора");
    if (!silent) setStatus("err", "Не удалось прочитать настройки из GitHub: " + e.message);
  }}
}}

function validateDraft() {{
  if (!cfgDraft) return "Форма не инициализирована.";
  if (!cfgDraft.departure_cities || !cfgDraft.departure_cities.length) return "Выберите хотя бы 1 город вылета.";
  if (cfgDraft.departure_cities.length > 20) return "Слишком много городов вылета (максимум 20).";
  const enabledCns = APP.countries.filter((cn) => cfgDraft.countries[cn] && cfgDraft.countries[cn].enabled);
  if (!enabledCns.length) return "Включите хотя бы 1 страну для мониторинга.";
  if (!cfgDraft.date_from_iso || !cfgDraft.date_to_iso) return "Укажите даты вылета «с» и «по».";
  const todayIso = new Date().toISOString().slice(0, 10);
  if (cfgDraft.date_from_iso < todayIso) return "Дата вылета «с» не может быть в прошлом.";
  if (cfgDraft.date_to_iso < cfgDraft.date_from_iso) return "Дата «вылет по» должна быть не раньше «вылет с».";
  const diffDays = Math.round((new Date(cfgDraft.date_to_iso) - new Date(cfgDraft.date_from_iso)) / 86400000);
  if (diffDays > 30) return "Окно вылета слишком широкое (максимум 30 дней).";
  const nf = parseInt(cfgDraft.nights_from, 10);
  const nt = parseInt(cfgDraft.nights_to, 10);
  if (!nf || !nt || nf < 1 || nt > 30 || nf > nt) return "Проверьте количество ночей (от 1 до 30, «от» ≤ «до»).";
  const ad = parseInt(cfgDraft.adults, 10);
  if (!ad || ad < 1 || ad > 6) return "Укажите от 1 до 6 взрослых.";
  const rawAges = String(cfgDraft.child_ages_str || "").trim();
  const ages = rawAges ? rawAges.split(/[^0-9]+/).filter(Boolean).map((x) => parseInt(x, 10)) : [];
  if (ages.some((a) => Number.isNaN(a) || a < 0 || a > 17)) return "Возраст каждого ребёнка должен быть от 0 до 17 лет.";
  if (ad + ages.length > 9) return "Суммарный состав семьи не должен превышать 9 человек.";
  if (cfgDraft.manual_rooms) {{
    const rx = /^\\d+:(\\d+(,\\d+)*)?$/;
    if (!rx.test((cfgDraft.room1 || "").trim())) return "Неверный формат Номера 1 (пример: 1:7,13).";
    if ((cfgDraft.room2 || "").trim() && !rx.test((cfgDraft.room2 || "").trim())) return "Неверный формат Номера 2 (пример: 1:15).";
  }}
  for (const cn of enabledCns) {{
    if (!(cfgDraft.countries[cn].meal || []).length) return `Выберите хотя бы 1 тип питания для страны «${{cn}}».`;
  }}
  return null;
}}

async function updateGithubJsonFile(path, tok, mutator, commitMsg) {{
  const url = `https://api.github.com/repos/${{APP.repo}}/contents/${{path}}`;
  const headers = {{
    "Authorization": `Bearer ${{tok}}`,
    "Accept": "application/vnd.github+json",
    "Content-Type": "application/json",
  }};
  for (let attempt = 1; attempt <= 2; attempt++) {{
    const gRes = await fetch(`${{url}}?ref=main`, {{ headers, cache: "no-store" }});
    if (!gRes.ok) throw new Error(`${{path}} GET: HTTP ${{gRes.status}}`);
    const gJson = await gRes.json();
    const curObj = JSON.parse(b64DecodeUtf8(gJson.content));
    const nextObj = mutator(curObj);
    const bodyStr = JSON.stringify(nextObj, null, 2) + "\\n";
    const pRes = await fetch(url, {{
      method: "PUT",
      headers,
      body: JSON.stringify({{ message: commitMsg, content: b64EncodeUtf8(bodyStr), sha: gJson.sha, branch: "main" }}),
    }});
    if (pRes.status === 409 && attempt === 1) {{
      await new Promise((r) => setTimeout(r, 2000));
      continue;
    }}
    if (!pRes.ok) throw new Error(`${{path}} PUT: HTTP ${{pRes.status}}`);
    return nextObj;
  }}
}}

async function triggerBothWorkflows(tok) {{
  for (const wf of ["aviasales.yml", "monitor.yml"]) {{
    const res = await fetch(`https://api.github.com/repos/${{APP.repo}}/actions/workflows/${{wf}}/dispatches`, {{
      method: "POST",
      headers: {{ "Authorization": `Bearer ${{tok}}`, "Accept": "application/vnd.github+json", "Content-Type": "application/json" }},
      body: JSON.stringify({{ ref: "main" }}),
    }});
    if (!res.ok) throw new Error(`${{wf}}: HTTP ${{res.status}}`);
  }}
}}

async function saveUnifiedSettings(triggerRuns) {{
  const tok = document.getElementById("ghTokenInput").value.trim();
  if (!tok) {{
    setStatus("err", "Укажите GitHub Token, чтобы сохранить настройки с телефона.");
    return;
  }}
  localStorage.setItem(TOKEN_KEY, tok);
  const err = validateDraft();
  if (err) {{
    setStatus("err", "Проверьте настройки: " + err);
    return;
  }}

  const adults = parseInt(cfgDraft.adults, 10);
  const ages = String(cfgDraft.child_ages_str || "").trim()
    ? String(cfgDraft.child_ages_str).split(/[^0-9]+/).filter(Boolean).map((x) => parseInt(x, 10))
    : [];
  const f1 = formatFamilyStr(adults, ages);
  const autoSplit = autoSplitRooms(adults, ages);
  const r1 = cfgDraft.manual_rooms ? cfgDraft.room1.trim() : autoSplit.room1;
  const r2 = cfgDraft.manual_rooms ? cfgDraft.room2.trim() : autoSplit.room2;
  const dFromRu = isoToRu(cfgDraft.date_from_iso);
  const dToRu = isoToRu(cfgDraft.date_to_iso);
  const nFrom = parseInt(cfgDraft.nights_from, 10);
  const nTo = parseInt(cfgDraft.nights_to, 10);
  const enabledAll = APP.countries.filter((cn) => cfgDraft.countries[cn] && cfgDraft.countries[cn].enabled);
  const enabledAv = enabledAll.filter((cn) => cn !== "Египет");
  const cat = APP.city_catalog || {{}};
  const tvAllowed = new Set([].concat(cat.common || [], cat.tv_only || []));
  const avAllowed = new Set([].concat(cat.common || [], cat.av_only || []));
  const citiesTv = tvAllowed.size ? cfgDraft.departure_cities.filter((c) => tvAllowed.has(c)) : cfgDraft.departure_cities.slice();
  const citiesAv = avAllowed.size ? cfgDraft.departure_cities.filter((c) => avAllowed.has(c)) : cfgDraft.departure_cities.slice();

  const bSave = document.getElementById("saveOnlyBtn");
  const bSaveRun = document.getElementById("saveAndRunBtn");
  const bRun = document.getElementById("runBothBtn");
  bSave.disabled = bSaveRun.disabled = bRun.disabled = true;
  setStatus("info", "Сохраняю настройки в settings.json и aviasales/settings.json…");

  try {{
    const nextTv = await updateGithubJsonFile("settings.json", tok, (cur) => {{
      const out = Object.assign({{}}, cur);
      out.countries = enabledAll;
      out.departure_cities = citiesTv.length ? citiesTv : cfgDraft.departure_cities.slice();
      out.date_from = dFromRu;
      out.date_to = dToRu;
      out.nights_from = nFrom;
      out.nights_to = nTo;
      out.family_1room = f1;
      out.family_room1 = r1;
      out.family_room2 = r2;
      out.max_beach_m = parseInt(cfgDraft.max_beach_m, 10) || 1000;
      out.exclude_shuttle_beaches = Boolean(cfgDraft.exclude_shuttle_beaches);
      out.exclude_persian_gulf_transit = Boolean(cfgDraft.exclude_persian_gulf_transit);
      out.exclude_gds_packagers = Boolean(cfgDraft.exclude_gds_packagers);
      out.max_stops = parseInt(cfgDraft.max_stops, 10);
      out.max_layover_hours = parseInt(cfgDraft.max_layover_hours, 10) || 8;
      out.favorites = {{
        cities: (favorites.cities || []).slice(),
        resorts: (favorites.resorts || []).slice(),
        airlines: (favorites.airlines || []).slice(),
        direct_only: Boolean(favorites.direct_only),
        single_airline: Boolean(favorites.single_airline),
      }};
      out.country_filters = Object.assign({{}}, cur.country_filters || {{}});
      APP.countries.forEach((cn) => {{
        const src = cfgDraft.countries[cn];
        out.country_filters[cn] = Object.assign({{}}, out.country_filters[cn] || {{}}, {{
          room_mode: src.room_mode,
          meal: src.meal.slice(),
          min_stars: src.min_stars,
          min_rating: src.min_rating,
        }});
      }});
      return out;
    }}, "Тур+Авиа-В: обновление настроек Tourvisor с телефона");

    const nextAv = await updateGithubJsonFile("aviasales/settings.json", tok, (cur) => {{
      const out = Object.assign({{}}, cur);
      out.countries = enabledAv;
      out.departure_cities = citiesAv.length ? citiesAv : cfgDraft.departure_cities.slice();
      out.date_from = dFromRu;
      out.date_to = dToRu;
      out.nights_from = nFrom;
      out.nights_to = nTo;
      out.family_1room = f1;
      out.family_room1 = r1;
      out.family_room2 = r2;
      out.max_beach_m = parseInt(cfgDraft.max_beach_m, 10) || 1000;
      out.max_airport_road_km = parseInt(cfgDraft.max_airport_road_km, 10) || 400;
      out.exclude_shuttle_beaches = Boolean(cfgDraft.exclude_shuttle_beaches);
      out.exclude_persian_gulf_transit = Boolean(cfgDraft.exclude_persian_gulf_transit);
      out.max_stops = parseInt(cfgDraft.max_stops, 10);
      out.max_layover_hours = parseInt(cfgDraft.max_layover_hours, 10) || 8;
      out.country_filters = Object.assign({{}}, cur.country_filters || {{}});
      ["Вьетнам", "Таиланд", "Гоа"].forEach((cn) => {{
        const src = cfgDraft.countries[cn];
        let avMeals = src.meal.filter((m) => AV_MEALS.includes(m));
        if (!avMeals.length && src.meal.includes("UAI")) avMeals = ["AI"];
        if (!avMeals.length) avMeals = ["RO", "BB", "HB", "FB", "AI"];
        out.country_filters[cn] = Object.assign({{}}, out.country_filters[cn] || {{}}, {{
          room_mode: src.room_mode,
          meal: avMeals,
          min_stars: src.min_stars,
          min_rating: src.min_rating,
        }});
      }});
      return out;
    }}, "Тур+Авиа-В: обновление настроек Aviasales с телефона");

    APP.tv_settings = nextTv;
    APP.av_settings = nextAv;
    cfgDraft = buildDraftFromSettings(nextTv, nextAv);
    renderUnifiedEditor();

    if (triggerRuns) {{
      setStatus("info", "Настройки сохранены! Запускаю сборщики (Aviasales + Tourvisor)…");
      await triggerBothWorkflows(tok);
      setSyncBadge("ok", "☁️ Сохранено + сбор запущен");
      setStatus("ok", "Настройки сохранены в оба файла и оба сборщика запущены! Авиасейлс обновится через ~3 мин, Tourvisor через ~20–25 мин.");
    }} else {{
      setSyncBadge("warn", "⏳ Сохранено в GitHub (ждёт планового сбора)");
      setStatus("ok", "Настройки сохранены в GitHub (settings.json + aviasales/settings.json). Они применятся автоматически при следующем плановом сборе!");
    }}
  }} catch (e) {{
    setStatus("err", "Ошибка сохранения: " + e.message);
  }} finally {{
    bSave.disabled = bSaveRun.disabled = bRun.disabled = false;
  }}
}}

function renderSettingsView() {{
  renderFavEditor();
  renderScoreEditor();
  const tok = localStorage.getItem(TOKEN_KEY) || "";
  document.getElementById("ghTokenInput").value = tok;
  renderUnifiedEditor();
  if (tok && !cfgAutoSyncedOnce) {{
    cfgAutoSyncedOnce = true;
    syncLiveSettingsFromGitHub(true);
  }}
}}

document.getElementById("cfgSyncGhBtn").addEventListener("click", () => syncLiveSettingsFromGitHub(false));
document.getElementById("cfgCitySearch").addEventListener("input", renderCfgCities);
document.getElementById("cfgDateFrom").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.date_from_iso = e.target.value; }});
document.getElementById("cfgDateTo").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.date_to_iso = e.target.value; }});
document.getElementById("cfgNightsFrom").addEventListener("input", (e) => {{ if (cfgDraft) cfgDraft.nights_from = parseInt(e.target.value, 10) || 1; }});
document.getElementById("cfgNightsTo").addEventListener("input", (e) => {{ if (cfgDraft) cfgDraft.nights_to = parseInt(e.target.value, 10) || 1; }});
document.getElementById("cfgAdults").addEventListener("input", (e) => {{ if (cfgDraft) {{ cfgDraft.adults = parseInt(e.target.value, 10) || 1; renderCfgFamilyPreview(); }} }});
document.getElementById("cfgChildAges").addEventListener("input", (e) => {{ if (cfgDraft) {{ cfgDraft.child_ages_str = e.target.value; renderCfgFamilyPreview(); }} }});
document.getElementById("cfgManualRoomsChk").addEventListener("change", (e) => {{ if (cfgDraft) {{ cfgDraft.manual_rooms = e.target.checked; renderCfgFamilyPreview(); }} }});
document.getElementById("cfgRoom1Inp").addEventListener("input", (e) => {{ if (cfgDraft) {{ cfgDraft.room1 = e.target.value; renderCfgFamilyPreview(); }} }});
document.getElementById("cfgRoom2Inp").addEventListener("input", (e) => {{ if (cfgDraft) {{ cfgDraft.room2 = e.target.value; renderCfgFamilyPreview(); }} }});
document.getElementById("cfgMaxBeach").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.max_beach_m = parseInt(e.target.value, 10) || 1000; }});
document.getElementById("cfgMaxStops").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.max_stops = parseInt(e.target.value, 10); }});
document.getElementById("cfgMaxLayover").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.max_layover_hours = parseInt(e.target.value, 10) || 8; }});
document.getElementById("cfgMaxRoadKm").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.max_airport_road_km = parseInt(e.target.value, 10) || 400; }});
document.getElementById("cfgNoShuttle").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.exclude_shuttle_beaches = e.target.checked; }});
document.getElementById("cfgNoGulf").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.exclude_persian_gulf_transit = e.target.checked; }});
document.getElementById("cfgNoGds").addEventListener("change", (e) => {{ if (cfgDraft) cfgDraft.exclude_gds_packagers = e.target.checked; }});

document.getElementById("ghTokenInput").addEventListener("change", (e) => {{
  const t = (e.target.value || "").trim();
  if (t) {{ localStorage.setItem(TOKEN_KEY, t); showToast("🔑 Токен сохранён в памяти телефона"); }}
}});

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

document.getElementById("saveOnlyBtn").addEventListener("click", () => saveUnifiedSettings(false));
document.getElementById("saveAndRunBtn").addEventListener("click", () => saveUnifiedSettings(true));

document.getElementById("runBothBtn").addEventListener("click", async () => {{
  const tok = document.getElementById("ghTokenInput").value.trim();
  if (!tok) {{
    setStatus("err", "Укажите GitHub Token, чтобы запустить обновление прямо с телефона.");
    return;
  }}
  localStorage.setItem(TOKEN_KEY, tok);
  const btn = document.getElementById("runBothBtn");
  btn.disabled = true;
  setStatus("info", "Запускаю оба сборщика (aviasales.yml + monitor.yml)…");
  try {{
    await triggerBothWorkflows(tok);
    setStatus("ok", "Оба сборщика запущены! Сайт и «Тур+Авиа-В» обновятся автоматически (Авиасейлс ~3 мин, Tourvisor ~20–25 мин).");
  }} catch (e) {{
    setStatus("err", "Ошибка запуска: " + e.message);
  }} finally {{
    btn.disabled = false;
  }}
}});

// === МОДАЛЬНОЕ ОКНО ПОДРОБНОСТЕЙ ===
function openModal(card, runTs, minTco) {{
  const sheet = document.getElementById("sheet");
  const stars = card.hotel_stars ? card.hotel_stars + "★" : "";
  const rating = card.hotel_rating > 0 ? ` · рейтинг ${{Number(card.hotel_rating).toFixed(1)}}/${{card.rating_scale || 5}}` : "";
  const sc = calcFamilyScore(card, minTco || card.tco_rub || card.total_price_rub);
  const sbar = (lbl, val) => {{
    const bc = val >= 78 ? "" : (val >= 60 ? " mid" : " low");
    return `<div class="sbar-row"><div class="sbar-top"><span>${{lbl}}</span><span>${{val}}</span></div><div class="sbar-track"><div class="sbar-fill${{bc}}" style="width:${{Math.max(6, Math.min(100, val))}}%"></div></div></div>`;
  }};
  const alertsHtml = (card.alerts && card.alerts.length)
    ? `<div class="alert-list">${{card.alerts.map((a) => `<div class="alert-pill ${{a.k === "warn" ? "warn" : ""}}">${{esc(a.t)}}</div>`).join("")}}</div>`
    : "";
  const mzLine = card.mz
    ? `<div style="font-size:11px;color:#cbd5e1">📍 Зона: <b>${{esc(card.mz)}}</b>${{card.mz_pref ? ` <span class="mz-tag pref">⭐ приоритетная бухта</span>` : ""}}</div>`
    : "";
  const tcoLine = card.tco_extra > 0
    ? `<div class="sub" style="color:#fde68a">🍳 С учётом завтраков на 5 чел. (TCO): <b>~${{fmtRub(card.tco_rub)}}</b> (+${{fmtRub(card.tco_extra)}})</div>`
    : "";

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
    ? `Авиа (5 чел + 2 баг.): <b>~${{fmtRub(card.flight_price_rub)}}</b> · Отель (${{esc(card.rooms_config)}}): <b>${{fmtRub(card.hotel_price_rub)}}</b>`
    : `Оператор: <b>${{esc(card.tour_operator)}}</b> · ${{esc(card.rooms_config)}} · Питание: <b>${{esc(card.meal_type)}}</b>`;
  let liveToNote = "";
  if (card.source === "diy_combo" && card.stops === 0) {{
    const curRun = APP.runs[selectedRunIdx] || APP.runs[APP.runs.length - 1];
    const alBase = String(card.airlines || "").replace(/\\s*\\(.*?\\)/g, "").trim();
    if (curRun && alBase && alBase.toLowerCase() !== "прямой тариф") {{
      const toHits = filterOffers(curRun, card.country).filter((o) => o.source !== "diy_combo" && cardMatchesAirline(o, alBase));
      if (toHits.length) {{
        liveToNote = `<div class="sub" style="color:#6ee7b7;font-size:11px;margin-top:3px">📦 Живой 5-местный пакет ТО на ${{esc(alBase)}} в этом замере: от <b>${{fmtRub(toHits[0].total_price_rub)}}</b> (${{toHits[0].nights}}н, ${{esc(toHits[0].meal_type)}}) — удобно сравнить с ценой сборки.</div>`;
      }}
    }}
  }}
  const aviaHint = card.source === "diy_combo"
    ? `<div class="sub" style="color:#94a3b8;font-size:11px;margin-top:3px">💡 Цена авиа — расчёт на 5 мест по кэшу 1 взр. (±5–8%); прямой рейс часто дешевле на Trip.com, а стыковочный — при покупке 3+2 на Aviasales.</div>${{liveToNote}}`
    : "";
  const fullCheckin = (card.checkin_date || "").match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
  const checkinLbl = fullCheckin ? `${{fullCheckin[3]}}.${{fullCheckin[2]}}.${{fullCheckin[1]}}` : shortDate(card.checkin_date);

  let marineLine = "";
  if (card.marine && card.marine.w != null) {{
    const m = card.marine;
    const mSt = m.s === "calm" ? "спокойное (комфортно для 7 лет)" : (m.s === "rough" ? "волны / зыбь" : "умеренная волна");
    const mCol = m.s === "calm" ? "#6ee7b7" : (m.s === "rough" ? "#fca5a5" : "#fde68a");
    marineLine = `<div style="font-size:11px;color:${{mCol}};margin-top:4px">🌊 Море 25.04–05.05 (Open-Meteo): волна ср. <b>${{m.w}} м</b> (пик ${{m.p}} м)${{m.t != null ? `, вода ~<b>${{m.t}}°C</b>` : ""}} — ${{mSt}}</div>`;
  }}
  let osmLine = "";
  if (card.osm_road) {{
    osmLine = `<div style="font-size:11px;color:#fca5a5;margin-top:3px">🛣️ OSM-карта: между отелем и пляжем проходит дорога (${{esc(card.osm_road)}})</div>`;
  }} else if (card.osm_beach_ok) {{
    osmLine = `<div style="font-size:11px;color:#6ee7b7;margin-top:3px">✅ OSM-карта: проезжей дороги между отелем и пляжем не обнаружено</div>`;
  }}

  let wsTrBox = "";
  if (card.ws || card.tr) {{
    const ws = card.ws;
    const tr = card.tr;
    const wsCls = ws && ws.sc < 5.0 ? "warn" : "";
    let wsHtml = "";
    if (ws) {{
      const col = ws.sc >= 7.0 ? "#6ee7b7" : (ws.sc >= 5.0 ? "#fde68a" : "#fca5a5");
      wsHtml = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span>🌦️ <b>Погода и море (5 лет Open-Meteo)</b></span>
          <b style="color:${{col}}">${{Number(ws.sc).toFixed(1)}} / 10</b>
        </div>
        <div style="font-size:11px;color:#cbd5e1;margin-top:2px;">
          Дожди: <b>${{ws.rp != null ? ws.rp + "%" : "—"}}</b> (${{ws.rmm}} мм/д, балл ${{ws.rain}}) · Море: <b>${{ws.sea}}/10</b> (волна ${{ws.w != null ? ws.w + " м" : "—"}}) · Вода <b>${{ws.t != null ? ws.t + "°C" : "—"}}</b> · Жара ~<b>${{ws.hc != null ? Math.round(ws.hc) + "°C" : "—"}}</b>
        </div>`;
    }}
    let trHtml = "";
    if (tr) {{
      const tCol = tr.sc >= 7.0 ? "#6ee7b7" : (tr.sc >= 4.5 ? "#fde68a" : "#fca5a5");
      const costPart = tr.cost > 0 ? ` · инд. трансфер туда-обр. ~<b>${{fmtRub(tr.cost)}}</b>` : " · трансфер включён в тур ТО";
      const apPart = tr.ap ? `из <b>${{esc(tr.ap)}}</b>${{tr.km ? " (" + tr.km + " км)" : ""}}` : "";
      trHtml = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;${{wsHtml ? "margin-top:7px;padding-top:7px;border-top:1px solid rgba(148,163,184,0.16);" : ""}}">
          <span>${{tr.boat ? "🚤" : "🚐"}} <b>Трансфер до отеля</b></span>
          <b style="color:${{tCol}}">${{Number(tr.sc).toFixed(1)}} / 10</b>
        </div>
        <div style="font-size:11px;color:#cbd5e1;margin-top:2px;">
          ${{apPart}} · <b>${{esc(tr.tag)}}</b>${{costPart}}
        </div>`;
    }}
    wsTrBox = `<div class="sheet-box ${{wsCls}}">${{wsHtml}}${{trHtml}}</div>`;
  }}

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
      ${{aviaHint}}
      ${{tcoLine}}
      <div class="sub">Вылет: <b>${{esc(card.departure_city)}}</b> · ${{esc(checkinLbl)}} · <b>${{card.nights}} ноч.</b>${{card.road_km ? ` · 🚗 ${{card.road_km}} км до аэропорта` : ""}}</div>
    </div>

    <div class="score-box">
      <div class="score-head">
        <span class="box-label" style="color:#a7f3d0">🎯 Рейтинг по пожеланиям семьи</span>
        <span class="score-big ${{sc.cls === "hi" ? "" : sc.cls}}">${{sc.total}} / 100</span>
      </div>
      ${{mzLine}}
      <div class="score-bars">
        ${{sbar("🏖️ Пляж, погода и море", sc.sBeach)}}
        ${{sbar("💎 Класс и тишина", sc.sQual)}}
        ${{sbar("💰 Цена / TCO", sc.sPrice)}}
        ${{sbar("👨‍👩‍👧‍👦 Семья, рейс, трансфер", sc.sFam)}}
      </div>
      ${{alertsHtml}}
    </div>

    ${{wsTrBox}}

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

    <div class="sheet-box ${{(card.has_shuttle || card.b_acc === "across_road" || card.b_acc === "underpass") ? "warn" : ""}}">
      <div class="box-label">Пляж (${{card.beach_distance_m ? card.beach_distance_m + " м" : "1-я линия"}})</div>
      <div><b>${{esc(card.beach_label || card.beach_badge)}}</b></div>
      ${{osmLine}}
      ${{marineLine}}
      ${{card.beach_quote ? `<div style="font-size:11px;color:#cbd5e1;font-style:italic;margin-top:3px">«${{esc(card.beach_quote)}}»</div>` : ""}}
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

async function bootApp() {{
  const hList = document.getElementById("hotelsList");
  if (hList) hList.innerHTML = `<div style="padding:18px;text-align:center;color:var(--muted);">⏳ Загрузка свежих цен…</div>`;
  try {{
    const resp = await fetch("./data.json", {{ cache: "no-cache" }});
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    APP = await resp.json();
    selectedRunIdx = Math.max(0, (APP.runs || []).length - 1);
    favorites = loadFavorites();
    renderAll();
  }} catch (err) {{
    if (hList) hList.innerHTML = `<div style="padding:18px;text-align:center;color:#fca5a5;">Не удалось загрузить data.json (${{esc(err.message)}}). Проверьте соединение и обновите страницу.</div>`;
  }}
}}

bootApp();
</script>
</body>
</html>
"""
    return html, data_json


def main():
    tv_settings = C.load_settings()
    av_settings = {}
    av_set_path = os.path.join(ROOT_DIR, "aviasales", "settings.json")
    if os.path.exists(av_set_path):
        try:
            with open(av_set_path, encoding="utf-8") as f:
                av_settings = json.load(f)
        except Exception:
            pass

    tv_runs = load_json_runs(os.path.join(ROOT_DIR, "data", "history.json"))
    av_runs = load_json_runs(os.path.join(ROOT_DIR, "aviasales", "data", "history.json"))

    marine_db = MW.load_marine_data(refresh_if_stale=True)
    climate_db = CT.load_climate_db(
        tv_settings.get("date_from"),
        tv_settings.get("date_to"),
        tv_settings.get("nights_from", 10),
        tv_settings.get("nights_to", 14),
        refresh_if_stale=True,
    )
    family_profile = CT.parse_family_profile(tv_settings.get("family_1room", "2:7,13,15"))

    osm_ctx = None
    if _OSM_BEACH:
        osm_ctx = {
            "cache": _OSM_BEACH.load_cache(),
            "net_calls": 0,
            "max_net": 12,
            "dirty": False,
        }

    unified = build_unified_runs(
        tv_runs, av_runs,
        marine_db=marine_db, osm_ctx=osm_ctx, climate_db=climate_db, family_profile=family_profile,
    )
    if _OSM_BEACH and osm_ctx and osm_ctx.get("dirty"):
        _OSM_BEACH.save_cache(osm_ctx["cache"])

    out_dir = os.path.join(ROOT_DIR, "docs", "combo")
    os.makedirs(out_dir, exist_ok=True)
    html_out, data_json = build_html(unified, tv_settings, av_settings)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)
    with open(os.path.join(out_dir, "data.json"), "w", encoding="utf-8") as f:
        f.write(data_json)
    write_pwa_assets(out_dir)
    print(
        f"Собрано объединённое приложение «{APP_NAME}» "
        f"(docs/combo/index.html + data.json + PWA, срезов: {len(unified)}, "
        f"Open-Meteo климат 5л ({climate_db.get('win_label')}): {len(climate_db.get('zones') or {})}, "
        f"OSM кэш: {len(osm_ctx['cache']) if osm_ctx else 0})"
    )


if __name__ == "__main__":
    main()
