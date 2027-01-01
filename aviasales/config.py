"""Проверенные IATA-коды, курорты Trip.com, координаты пляжей и загрузка настроек «Авиасейлс-В»."""
import copy
import json
import os
from datetime import datetime

AVIASALES_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(AVIASALES_DIR)
SETTINGS_PATH = os.path.join(AVIASALES_DIR, "settings.json")
DATA_DIR = os.path.join(AVIASALES_DIR, "data")
DOCS_DIR = os.path.join(REPO_ROOT, "docs", "aviasales")

MAX_DEPARTURE_CITIES = 20

# Целевые страны в порядке отображения
COUNTRIES_ORDER = ["Вьетнам", "Таиланд", "Гоа"]

# Проверенные IATA-коды городов вылета (РФ, Казахстан, Беларусь и СНГ)
DEPARTURE_CITIES = {
    # Россия
    "Абакан": "ABA",
    "Архангельск": "ARH",
    "Астрахань": "ASF",
    "Барнаул": "BAX",
    "Благовещенск": "BQS",
    "Братск": "BTK",
    "Владивосток": "VVO",
    "Владикавказ": "OGZ",
    "Волгоград": "VOG",
    "Геленджик": "GDZ",
    "Горно-Алтайск": "RGK",
    "Грозный": "GRV",
    "Екатеринбург": "SVX",
    "Иваново": "IWA",
    "Ижевск": "IJK",
    "Иркутск": "IKT",
    "Казань": "KZN",
    "Калининград": "KGD",
    "Калуга": "KLF",
    "Кемерово": "KEJ",
    "Киров": "KVX",
    "Краснодар": "KRR",
    "Красноярск": "KJA",
    "Курган": "KRO",
    "Магнитогорск": "MQF",
    "Махачкала": "MCX",
    "Мин.Воды": "MRV",
    "Москва": "MOW",
    "Мурманск": "MMK",
    "Н.Новгород": "GOJ",
    "Наб.Челны": "NBC",
    "Нальчик": "NAL",
    "Нижневартовск": "NJC",
    "Нижнекамск": "NBC",
    "Новокузнецк": "NOZ",
    "Новосибирск": "OVB",
    "Новый Уренгой": "NUX",
    "Ноябрьск": "NOJ",
    "Омск": "OMS",
    "Оренбург": "REN",
    "Орск": "OSW",
    "П.Камчатский": "PKC",
    "Пенза": "PEZ",
    "Пермь": "PEE",
    "Петрозаводск": "PES",
    "Псков": "PKV",
    "С.Петербург": "LED",
    "Самара": "KUF",
    "Саранск": "SKX",
    "Саратов": "GSV",
    "Сочи": "AER",
    "Ставрополь": "STW",
    "Сургут": "SGC",
    "Сыктывкар": "SCW",
    "Томск": "TOF",
    "Тюмень": "TJM",
    "Улан-Удэ": "UUD",
    "Ульяновск": "ULV",
    "Уфа": "UFA",
    "Хабаровск": "KHV",
    "Ханты-Мансийск": "HMA",
    "Чебоксары": "CSY",
    "Челябинск": "CEK",
    "Череповец": "CEE",
    "Чита": "HTA",
    "Элиста": "ESL",
    "Ю.Сахалинск": "UUS",
    "Якутск": "YKS",
    "Ярославль": "IAR",
    # Казахстан
    "Актау": "SCO",
    "Актобе": "AKX",
    "Алматы": "ALA",
    "Астана": "NQZ",
    "Атырау": "GUW",
    "Караганды": "KGF",
    "Костанай": "KSN",
    "Кызылорда": "KZO",
    "Павлодар": "PWQ",
    "Петропавловск": "PPK",
    "Семей": "PLX",
    "Туркестан": "HSA",
    "Уральск": "URA",
    "Усть-Каменогорск": "UKK",
    "Шымкент": "CIT",
    # Беларусь и СНГ
    "Брест": "BQT",
    "Гомель": "GME",
    "Минск": "MSQ",
    "Баку": "GYD",
    "Бишкек": "FRU",
    "Бухара": "BHK",
    "Душанбе": "DYU",
    "Ереван": "EVN",
    "Кишинев": "RMO",
    "Ош": "OSS",
    "Самарканд": "SKD",
    "Ташкент": "TAS",
    "Тбилиси": "TBS",
    "Ургенч": "UGC",
    "Фергана": "FEG",
}

KZ_ORIGIN_IATAS = {
    "SCO", "AKX", "ALA", "NQZ", "GUW", "KGF", "KSN", "KZO",
    "PWQ", "PPK", "PLX", "HSA", "URA", "UKK", "CIT",
}

CITY_ALIASES = {
    "санкт-петербург": "С.Петербург",
    "спб": "С.Петербург",
    "питер": "С.Петербург",
    "нижний новгород": "Н.Новгород",
    "минеральные воды": "Мин.Воды",
    "набережные челны": "Наб.Челны",
    "петропавловск-камчатский": "П.Камчатский",
    "южно-сахалинск": "Ю.Сахалинск",
    "караганда": "Караганды",
    "нур-султан": "Астана",
    "екб": "Екатеринбург",
    "нск": "Новосибирск",
    "мск": "Москва",
    "svx": "Екатеринбург",
    "ufa": "Уфа",
    "cek": "Челябинск",
    "kzn": "Казань",
    "ovb": "Новосибирск",
    "oms": "Омск",
    "ksn": "Костанай",
    "akx": "Актобе",
    "nqz": "Астана",
    "tse": "Астана",
    "ala": "Алматы",
    "mow": "Москва",
    "led": "С.Петербург",
}

# Целевые аэропорты прилёта по странам (с точными координатами WGS84)
ARRIVAL_AIRPORTS = {
    "Вьетнам": {
        "PQC": {"name": "Фукуок", "lat": 10.1698, "lon": 103.9931},
        "SGN": {"name": "Хошимин", "lat": 10.8188, "lon": 106.6519},
        "CXR": {"name": "Камрань (Нячанг)", "lat": 11.9982, "lon": 109.2194},
        "DAD": {"name": "Дананг", "lat": 16.0439, "lon": 108.1994},
    },
    "Таиланд": {
        "HKT": {"name": "Пхукет", "lat": 8.1132, "lon": 98.3169},
        "USM": {"name": "Самуи", "lat": 9.5478, "lon": 100.0623},
    },
    "Гоа": {
        "GOI": {"name": "Гоа Даболим", "lat": 15.3808, "lon": 73.8314},
        "GOX": {"name": "Гоа Манохар (Мопа)", "lat": 15.7313, "lon": 73.8682},
    },
}

ALL_AIRPORT_META = {}
AIRPORT_TO_COUNTRY = {}
for _cn, _ap_map in ARRIVAL_AIRPORTS.items():
    for _code, _meta in _ap_map.items():
        ALL_AIRPORT_META[_code] = dict(_meta, country=_cn, iata=_code)
        AIRPORT_TO_COUNTRY[_code] = _cn

# Проверенные курорты на Trip.com (city_id проверены на живых ответах ru.trip.com)
# Для каждого курорта указаны: country, trip_city_id, центр курорта (lat, lon) и доступные аэропорты прилёта
RESORTS = {
    # Вьетнам
    "Фукуок": {
        "country": "Вьетнам",
        "trip_city_id": 5649,
        "lat": 10.2270,
        "lon": 103.9570,
        "airports": ["PQC"],
        "road_fallback": {"PQC": (12, 0.3)},
    },
    "Нячанг": {
        "country": "Вьетнам",
        "trip_city_id": 1777,
        "lat": 12.2388,
        "lon": 109.1967,
        "airports": ["CXR"],
        "road_fallback": {"CXR": (36, 0.7)},
    },
    "Камрань": {
        "country": "Вьетнам",
        "trip_city_id": 456279,
        "lat": 12.0600,
        "lon": 109.2050,
        "airports": ["CXR"],
        "road_fallback": {"CXR": (14, 0.3)},
    },
    "Муйне / Фантьет": {
        "country": "Вьетнам",
        "trip_city_id": 4134,
        "lat": 10.9465,
        "lon": 108.2030,
        "airports": ["SGN", "CXR"],
        "road_fallback": {"SGN": (198, 2.7), "CXR": (195, 3.3)},
    },
    "Вунгтау": {
        "country": "Вьетнам",
        "trip_city_id": 7529,
        "lat": 10.3460,
        "lon": 107.0843,
        "airports": ["SGN"],
        "road_fallback": {"SGN": (98, 1.9)},
    },
    "Дананг": {
        "country": "Вьетнам",
        "trip_city_id": 1356,
        "lat": 16.0544,
        "lon": 108.2460,
        "airports": ["DAD"],
        "road_fallback": {"DAD": (6, 0.2)},
    },
    "Хойан": {
        "country": "Вьетнам",
        "trip_city_id": 1775,
        "lat": 15.9020,
        "lon": 108.3520,
        "airports": ["DAD"],
        "road_fallback": {"DAD": (29, 0.6)},
    },
    # Таиланд
    "Пхукет": {
        "country": "Таиланд",
        "trip_city_id": 725,
        "lat": 7.8900,
        "lon": 98.2960,
        "airports": ["HKT"],
        "road_fallback": {"HKT": (35, 0.8)},
    },
    "Као Лак": {
        "country": "Таиланд",
        "trip_city_id": 79294,
        "lat": 8.6570,
        "lon": 98.2470,
        "airports": ["HKT"],
        "road_fallback": {"HKT": (78, 1.3)},
    },
    "Краби": {
        "country": "Таиланд",
        "trip_city_id": 1405,
        "lat": 8.0320,
        "lon": 98.8230,
        "airports": ["HKT"],
        "road_fallback": {"HKT": (165, 2.5)},
    },
    "Самуи": {
        "country": "Таиланд",
        "trip_city_id": 1229,
        "lat": 9.5300,
        "lon": 100.0620,
        "airports": ["USM"],
        "road_fallback": {"USM": (6, 0.2)},
    },
    # Гоа (Индия)
    "Северный Гоа": {
        "country": "Гоа",
        "trip_city_id": 536249,
        "lat": 15.5520,
        "lon": 73.7510,
        "airports": ["GOI", "GOX"],
        "road_fallback": {"GOI": (42, 1.1), "GOX": (31, 0.8)},
    },
    "Южный Гоа": {
        "country": "Гоа",
        "trip_city_id": 536418,
        "lat": 15.2780,
        "lon": 73.9130,
        "airports": ["GOI", "GOX"],
        "road_fallback": {"GOI": (26, 0.6), "GOX": (68, 1.6)},
    },
}

# Побережья и пляжные линии (WGS84) для расчёта реального расстояния отеля до моря (в метрах)
BEACH_POINTS_BY_RESORT = {
    "Фукуок": [
        (10.3350, 103.8540), (10.3120, 103.8600), (10.2810, 103.9240),
        (10.2540, 103.9430), (10.2200, 103.9560), (10.1940, 103.9630),
        (10.1650, 103.9720), (10.1320, 103.9820), (10.1050, 103.9910),
        (10.0560, 104.0110), (10.0350, 104.0320), (10.0250, 104.0060),
    ],
    "Нячанг": [
        (12.2880, 109.2055), (12.2750, 109.2030), (12.2620, 109.1995),
        (12.2490, 109.1972), (12.2380, 109.1972), (12.2260, 109.1988),
        (12.2120, 109.2045), (12.2010, 109.2110), (12.1920, 109.2170),
    ],
    "Камрань": [
        (12.1480, 109.1880), (12.1220, 109.1930), (12.0950, 109.1995),
        (12.0680, 109.2065), (12.0420, 109.2135), (12.0180, 109.2210),
        (11.9950, 109.2280),
    ],
    "Муйне / Фантьет": [
        (10.9535, 108.2885), (10.9510, 108.2680), (10.9520, 108.2480),
        (10.9530, 108.2260), (10.9510, 108.2040), (10.9475, 108.1830),
        (10.9390, 108.1610), (10.9290, 108.1380), (10.9230, 108.1110),
        (10.8920, 108.0760), (10.8550, 108.0460), (10.8220, 108.0180),
    ],
    "Вунгтау": [
        (10.3540, 107.0680), (10.3430, 107.0715), (10.3310, 107.0780),
        (10.3340, 107.0900), (10.3440, 107.0965), (10.3560, 107.1050),
        (10.3690, 107.1150),
    ],
    "Дананг": [
        (16.1020, 108.2450), (16.0850, 108.2475), (16.0700, 108.2465),
        (16.0580, 108.2470), (16.0460, 108.2495), (16.0310, 108.2540),
        (16.0150, 108.2600), (15.9950, 108.2690), (15.9720, 108.2820),
    ],
    "Хойан": [
        (15.9360, 108.3160), (15.9200, 108.3320), (15.9100, 108.3440),
        (15.9010, 108.3560), (15.8930, 108.3670), (15.8850, 108.3780),
    ],
    "Пхукет": [
        # Май Као, Най Янг, Найтон, Бангтао, Сурин, Камала, Патонг, Карон, Ката, Най Харн, Раваи, Панва
        (8.1650, 98.2940), (8.1280, 98.2990), (8.0910, 98.2980),
        (8.0570, 98.2780), (8.0190, 98.2910), (7.9970, 98.2910),
        (7.9750, 98.2780), (7.9560, 98.2820), (7.9320, 98.2770),
        (7.9040, 98.2960), (7.8930, 98.2945), (7.8820, 98.2910),
        (7.8520, 98.2940), (7.8380, 98.2960), (7.8210, 98.2980),
        (7.8100, 98.2990), (7.7980, 98.2990), (7.7770, 98.3050),
        (7.7740, 98.3270), (7.8040, 98.4070),
    ],
    "Као Лак": [
        (8.7380, 98.2340), (8.7120, 98.2380), (8.6850, 98.2410),
        (8.6620, 98.2440), (8.6410, 98.2465), (8.6180, 98.2440),
        (8.5950, 98.2450),
    ],
    "Краби": [
        (8.0530, 98.7550), (8.0440, 98.7850), (8.0370, 98.8100),
        (8.0320, 98.8220), (8.0270, 98.8280), (8.0120, 98.8380),
        (8.0060, 98.8420),
    ],
    "Самуи": [
        # Чавенг, Чонг Мон, Бопхут, Маенам, Бан По, Ламай, Липа Ной
        (9.5740, 100.0830), (9.5640, 100.0680), (9.5600, 100.0360),
        (9.5730, 99.9920), (9.5800, 99.9560), (9.5380, 100.0660),
        (9.5240, 100.0640), (9.5080, 100.0600), (9.4920, 100.0620),
        (9.4690, 100.0470), (9.4550, 100.0420), (9.4960, 99.9320),
    ],
    "Северный Гоа": [
        # Арамболь, Мандрем, Ашвем, Морджим, Вагатор, Анджуна, Бага, Калангут, Кандолим, Синкерим
        (15.6860, 73.7040), (15.6640, 73.7130), (15.6430, 73.7220),
        (15.6270, 73.7320), (15.5990, 73.7330), (15.5750, 73.7390),
        (15.5560, 73.7510), (15.5430, 73.7550), (15.5250, 73.7600),
        (15.5080, 73.7640), (15.4950, 73.7670), (15.4790, 73.7990),
    ],
    "Южный Гоа": [
        # Богмало, Маджорда, Беталбатим, Колва, Бенаулим, Варка, Кавелоссим, Мобор, Агонда, Палолем
        (15.3690, 73.8350), (15.3440, 73.8900), (15.3180, 73.9020),
        (15.2980, 73.9080), (15.2790, 73.9120), (15.2570, 73.9180),
        (15.2280, 73.9270), (15.1970, 73.9370), (15.1710, 73.9440),
        (15.1480, 73.9480), (15.0440, 73.9870), (15.0100, 74.0230),
    ],
}

# Эндпоинты
AVIASALES_PRICE_MATRIX_URL = "https://explore-api.aviasales.com/api/v1/price_matrix.json"
TRAVELPAYOUTS_V3_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
TRIP_LIST_URL = "https://ru.trip.com/hotels/list"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"
CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"

# Справочник авиакомпаний (IATA -> название)
AIRLINES_RU = {
    "SU": "Аэрофлот",
    "S7": "S7 Airlines",
    "U6": "Уральские авиалинии",
    "UT": "UTair",
    "N4": "Nordwind",
    "EO": "Ikar",
    "ZF": "Azur Air",
    "FV": "Россия",
    "KC": "Air Astana",
    "DV": "SCAT Airlines",
    "FZ": "flydubai",
    "G9": "Air Arabia",
    "EY": "Etihad Airways",
    "EK": "Emirates",
    "QR": "Qatar Airways",
    "TK": "Turkish Airlines",
    "HY": "Uzbekistan Airways",
    "CZ": "China Southern",
    "MU": "China Eastern",
    "CA": "Air China",
    "HU": "Hainan Airlines",
    "3U": "Sichuan Airlines",
    "VJ": "VietJet Air",
    "VN": "Vietnam Airlines",
    "TG": "Thai Airways",
    "PG": "Bangkok Airways",
    "6E": "IndiGo",
    "AI": "Air India",
    "WY": "Oman Air",
    "GF": "Gulf Air",
    "J9": "Jazeera Airways",
}

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

DEFAULT_SETTINGS = {
    "countries": ["Вьетнам", "Таиланд", "Гоа"],
    "departure_cities": [
        "Екатеринбург",
        "Уфа",
        "Челябинск",
        "Казань",
        "Новосибирск",
        "Омск",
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
    "child_fare_ratio": 0.90,
    "group_fare_markup_pct": 20,
    "min_baggage_pieces": 2,
    "baggage_price_rub": 6000,
    "prefer_single_ticket": True,
    "country_filters": {
        "Вьетнам": {
            "airports": ["PQC", "SGN", "CXR", "DAD"],
            "room_mode": "both",
            "meal": ["RO", "BB", "HB", "FB", "AI"],
            "min_stars": 0,
            "min_rating": 0,
            "allow_unrated": True,
        },
        "Таиланд": {
            "airports": ["HKT", "USM"],
            "room_mode": "both",
            "meal": ["RO", "BB", "HB", "FB", "AI"],
            "min_stars": 0,
            "min_rating": 0,
            "allow_unrated": True,
        },
        "Гоа": {
            "airports": ["GOI", "GOX"],
            "room_mode": "both",
            "meal": ["RO", "BB", "HB", "FB", "AI"],
            "min_stars": 0,
            "min_rating": 0,
            "allow_unrated": True,
        },
    },
    "max_airport_road_km": 400,
    "max_beach_m": 1000,
    "exclude_shuttle_beaches": False,
    "strict_arrival_airport": True,
    "max_stops": 2,
    "max_layover_hours": 8.0,
    "check_baggage": True,
    "top_n": 3,
    "top_cities_per_country": 5,
    "top_per_city": 3,
    "max_workers": 6,
    "request_delay_sec": 0.35,
}

HISTORY_COLUMNS = [
    "timestamp_msk",
    "country",
    "record_type",
    "rank",
    "departure_city",
    "origin_iata",
    "arrival_airport",
    "resort",
    "depart_date",
    "return_date",
    "checkin_date",
    "checkout_date",
    "nights",
    "rooms_config",
    "total_price_rub",
    "flight_price_rub",
    "hotel_price_rub",
    "usd_rub_rate",
    "kzt_rub_rate",
    "stops",
    "airlines",
    "baggage",
    "hotel_name",
    "hotel_stars",
    "hotel_rating",
    "is_new_hotel",
    "meal_type",
    "beach_distance_m",
    "has_shuttle",
    "road_km",
    "road_hours",
    "aviasales_url",
    "trip_url_room1",
    "trip_url_room2",
    "maps_url",
]


def resolve_city_name(raw_name):
    if not raw_name:
        return None
    s = str(raw_name).strip()
    if s in DEPARTURE_CITIES:
        return s
    low = s.lower()
    if low in CITY_ALIASES:
        return CITY_ALIASES[low]
    for name in DEPARTURE_CITIES:
        if name.lower() == low:
            return name
    return None


def parse_family_spec(spec):
    """Разбирает строку вида '2:7,13,15' -> (adults, [7, 13, 15])."""
    text = str(spec or "2:7,13,15").strip()
    if ":" in text:
        a_part, c_part = text.split(":", 1)
    else:
        a_part, c_part = text, ""
    try:
        adults = max(1, int(a_part.strip()))
    except ValueError:
        adults = 2
    ages = []
    for tok in c_part.replace(";", ",").split(","):
        tok = tok.strip()
        if tok.isdigit():
            ages.append(int(tok))
    return adults, ages


def avia_passenger_counts(settings):
    """Переводит состав семьи в авиапассажиров: взрослые (12+), дети (2–11), младенцы (<2)."""
    adults, ages = parse_family_spec(settings.get("family_1room", "2:7,13,15"))
    avia_adults = adults + sum(1 for a in ages if a >= 12)
    avia_children = sum(1 for a in ages if 2 <= a < 12)
    avia_infants = sum(1 for a in ages if a < 2)
    return {
        "adults_orig": adults,
        "children_ages": ages,
        "avia_adults": avia_adults,
        "avia_children": avia_children,
        "avia_infants": avia_infants,
        "total_pax": adults + len(ages),
    }


def parse_ddmmyyyy(s):
    return datetime.strptime(str(s).strip(), "%d.%m.%Y").date()


def load_settings(path=None):
    p = path or SETTINGS_PATH
    cfg = copy.deepcopy(DEFAULT_SETTINGS)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                for k, v in user_cfg.items():
                    if k == "country_filters" and isinstance(v, dict):
                        for cn, cf in v.items():
                            if isinstance(cf, dict):
                                base = cfg["country_filters"].setdefault(cn, {})
                                base.update(cf)
                    else:
                        cfg[k] = v
        except Exception as e:
            print(f"[config] Ошибка чтения {p}: {e}, используются значения по умолчанию")

    # Нормализация городов вылета (уникальные, проверенные, не более 20)
    raw_cities = cfg.get("departure_cities") or DEFAULT_SETTINGS["departure_cities"]
    norm_cities = []
    for item in raw_cities:
        canon = resolve_city_name(item)
        if canon and canon not in norm_cities:
            norm_cities.append(canon)
        if len(norm_cities) >= MAX_DEPARTURE_CITIES:
            break
    if not norm_cities:
        norm_cities = list(DEFAULT_SETTINGS["departure_cities"])
    cfg["departure_cities"] = norm_cities
    return cfg
