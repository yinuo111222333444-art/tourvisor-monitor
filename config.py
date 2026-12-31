"""Проверенные через живой API Tourvisor (listdev.php) константы, ID и загрузка настроек."""
import json
import os
from datetime import datetime

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

# Проверенные ID стран (https://tourvisor.ru/xml/listdev.php?type=country&format=json)
COUNTRIES = {
    "Египет": 1,
    "Таиланд": 2,
    "Вьетнам": 16,
}

# Проверенные ID городов вылета (listdev.php?type=departure)
CITIES = {
    "Екатеринбург": 3,
    "Уфа": 4,
    "Челябинск": 6,
    "Казань": 10,
    "Астана": 59,
    "Алматы": 60,
    "Костанай": 68,
    "Актобе": 73,
}

KZ_CITIES = {"Астана", "Алматы", "Костанай", "Актобе"}

# Проверенные ID курортов по странам (listdev.php?type=region)
REGIONS_BY_COUNTRY = {
    "Египет": {
        "Хургада": 5,
        "Шарм-эль-Шейх": 6,
        "Дахаб": 10,
        "Марса Алам": 11,
        "Нувейба": 12,
        "Сафага": 13,
        "Таба": 14,
        "Эль Гуна": 15,
    },
    "Таиланд": {
        "Паттайя": 7,
        "Пхукет": 8,
        "Самуи": 9,
        "Краби": 60,
        "Ко Чанг": 61,
        "Бангкок": 62,
        "Хуа Хин": 63,
        "Районг": 89,
        "Као Лак": 90,
        "Чианг Май": 519,
    },
    "Вьетнам": {
        "Нячанг": 87,
        "Фантьет": 88,
        "Дананг": 103,
        "Фукуок": 104,
        "Хой Ан": 105,
        "Вунг Тау": 134,
        "Пхан Ранг": 244,
        "Хошимин": 245,
        "Ханой": 269,
        "Камрань": 700,
        "Далат": 701,
    },
}

# Профильные IATA-аэропорты прилёта по ID курорта Tourvisor
# Защищает от туров вида «отель на Пхукете, а прилёт в Бангкок (BKK) или Самуи (USM)»
ALLOWED_AIRPORTS_BY_REGION = {
    # Египет
    5: {"HRG"},                 # Хургада
    6: {"SSH"},                 # Шарм-эль-Шейх
    10: {"SSH"},                # Дахаб
    11: {"RMF", "HRG"},         # Марса Алам
    12: {"SSH"},                # Нувейба
    13: {"HRG"},                # Сафага
    14: {"SSH", "TCP"},         # Таба
    15: {"HRG"},                # Эль Гуна
    # Таиланд
    7: {"BKK", "DMK", "UTP"},   # Паттайя
    8: {"HKT"},                 # Пхукет — строго HKT
    9: {"USM"},                 # Самуи — строго USM
    60: {"KBV", "HKT"},         # Краби
    61: {"BKK", "DMK", "UTP", "TDX"},  # Ко Чанг
    62: {"BKK", "DMK"},         # Бангкок
    63: {"BKK", "DMK"},         # Хуа Хин
    89: {"BKK", "DMK", "UTP"},  # Районг
    90: {"HKT", "KBV"},         # Као Лак
    # Вьетнам
    87: {"CXR"},                # Нячанг — строго Камрань (CXR)
    700: {"CXR"},               # Камрань — строго CXR
    244: {"CXR"},               # Пхан Ранг
    103: {"DAD"},               # Дананг — строго DAD
    105: {"DAD"},               # Хой Ан
    104: {"PQC"},               # Фукуок — строго PQC
    88: {"SGN", "CXR"},         # Фантьет
    134: {"SGN"},               # Вунг Тау
    245: {"SGN"},               # Хошимин
    269: {"HAN"},               # Ханой
}

# Питание Tourvisor (listdev.php?type=meal): ourid -> код
MEAL_CODES = {
    "RO": 2,
    "BB": 3,
    "HB": 4,
    "FB": 5,
    "AI": 7,
    "UAI": 9,
}
MEAL_BY_OURID = {v: k for k, v in MEAL_CODES.items()}

# Публичные эндпоинты Tourvisor и ЦБ РФ
TV_SEARCH_URL = "https://tourvisor.ru/xml/modsearch.php"
TV_RESULT_URL = "https://search3.tourvisor.ru/modresult.php"
TV_ACT_URL = "https://tourvisor.ru/xml/modact.php"
TV_LIST_URL = "https://tourvisor.ru/xml/listdev.php"
CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://tourvisor.ru/search.php",
    "Origin": "https://tourvisor.ru",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}

DEFAULT_SETTINGS = {
    "countries": ["Египет", "Таиланд", "Вьетнам"],
    "departure_cities": [
        "Екатеринбург",
        "Уфа",
        "Челябинск",
        "Казань",
        "Костанай",
        "Актобе",
        "Астана",
        "Алматы",
    ],
    "date_from": "23.04.2027",
    "date_to": "27.04.2027",
    "nights_from": 10,
    "nights_to": 14,
    "family_1room": "2:7,13,15",
    "family_room1": "1:7,13",
    "family_room2": "1:15",
    "country_filters": {
        "Египет": {
            "room_mode": "both",
            "meal": ["AI", "UAI"],
            "min_stars": 4,
            "min_rating": 4.0,
            "allow_unrated": True,
            "regions": [],
        },
        "Таиланд": {
            "room_mode": "both",
            "meal": ["BB", "HB", "FB", "AI", "UAI"],
            "min_stars": 0,
            "min_rating": 0,
            "allow_unrated": True,
            "regions": ["Пхукет", "Самуи"],
        },
        "Вьетнам": {
            "room_mode": "both",
            "meal": ["BB", "HB", "FB", "AI", "UAI"],
            "min_stars": 0,
            "min_rating": 0,
            "allow_unrated": True,
            "regions": [],
        },
    },
    "max_beach_m": 1000,
    "exclude_shuttle_beaches": False,
    "strict_resort_airport": True,
    "max_stops": 2,
    "max_layover_hours": 8.0,
    "soft_flight_filter": True,
    "top_n": 3,
    "finalists_per_country": 25,
    "flight_poll_timeout_sec": 65,
    "flight_poll_interval_sec": 4,
    "max_workers": 5,
    "request_delay_sec": 0.6,
}

HISTORY_COLUMNS = [
    "timestamp_msk",
    "country",
    "rank",
    "departure_city",
    "rooms_config",
    "total_price_rub",
    "price_breakdown",
    "price_orig",
    "currency",
    "usd_rub_rate",
    "kzt_rub_rate",
    "hotel_id",
    "hotel_name",
    "hotel_stars",
    "hotel_rating",
    "resort",
    "beach_distance_m",
    "beach_status",
    "beach_badge",
    "beach_quote",
    "meal_type",
    "checkin_date",
    "nights",
    "stops",
    "max_layover_hours",
    "airlines",
    "flight_summary",
    "baggage",
    "tour_operator",
    "lat",
    "lng",
    "maps_url",
    "tour_url_room1",
    "tour_url_room2",
]


def parse_comp(spec):
    """Разбирает строку состава туристов: '2:7,13,15' -> (2, [7, 13, 15])."""
    adults_s, _, ages_s = str(spec).partition(":")
    adults = int(adults_s.strip())
    ages = [int(x.strip()) for x in ages_s.replace(";", ",").split(",") if x.strip()]
    return adults, ages


def parse_date(val):
    """Разбирает дату из популярных форматов."""
    s = str(val).strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(f"Не удалось разобрать дату: {val}")


def load_settings(path=None):
    """Загружает settings.json с аккуратным слиянием со значениями по умолчанию."""
    path = path or os.path.join(ROOT_DIR, "settings.json")
    cfg = json.loads(json.dumps(DEFAULT_SETTINGS))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            user_cfg = json.load(f)
        for k, v in user_cfg.items():
            if k == "country_filters" and isinstance(v, dict):
                for cn, cf in v.items():
                    base = dict(cfg["country_filters"].get(cn, {}))
                    base.update(cf)
                    cfg["country_filters"][cn] = base
            else:
                cfg[k] = v
    return cfg


def resolve_region_ids(country_name, region_names):
    """Преобразует названия курортов (или числовые ID) в список ID Tourvisor."""
    if not region_names:
        return []
    reg_map = REGIONS_BY_COUNTRY.get(country_name, {})
    lower_map = {k.lower(): v for k, v in reg_map.items()}
    out = []
    for item in region_names:
        if isinstance(item, int):
            out.append(item)
            continue
        s = str(item).strip()
        if s.isdigit():
            out.append(int(s))
        elif s.lower() in lower_map:
            out.append(lower_map[s.lower()])
        else:
            raise ValueError(f"Неизвестный курорт '{item}' для страны '{country_name}'")
    return out
