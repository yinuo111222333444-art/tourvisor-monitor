"""Общие константы, настройки по умолчанию и работа с Google Sheets."""
import json
import os
from datetime import datetime

COUNTRIES = {"Египет": 1, "Таиланд": 2, "Вьетнам": 16}
CITIES = {"Екатеринбург": 3, "Уфа": 4, "Челябинск": 6, "Казань": 10,
          "Астана": 59, "Алматы": 60, "Костанай": 68, "Актобе": 73}
MEAL_CODES = {"BB": 3, "AI": 7, "UAI": 9}          # серверные коды meal
MEAL_BY_OURID = {3: "BB", 7: "AI", 9: "UAI"}       # ourid из справочника выдачи (Soft AI -> 7)

# key, value, описание
DEFAULT_SETTINGS = [
    ("countries", "Египет,Вьетнам,Таиланд", "Страны (через запятую): Египет, Таиланд, Вьетнам"),
    ("meal_Египет", "AI,UAI", "Допустимое питание для Египта (Soft AI считается как AI). Сервер: meal=7"),
    ("meal_Вьетнам", "BB,AI,UAI", "Допустимое питание для Вьетнама"),
    ("meal_Таиланд", "BB,AI,UAI", "Допустимое питание для Таиланда"),
    ("departure_cities", "Екатеринбург,Уфа,Челябинск,Казань,Костанай,Актобе,Астана,Алматы", "Города вылета"),
    ("date_from", "23.04.2027", "Вылет с (ДД.ММ.ГГГГ)"),
    ("date_to", "27.04.2027", "Вылет по (ДД.ММ.ГГГГ)"),
    ("nights_from", "10", "Ночей от"),
    ("nights_to", "14", "Ночей до"),
    ("room_mode", "both", "both | 1_room | 2_rooms"),
    ("family_1room", "2:15,13,7", "Состав для 1 номера: взрослых:возрасты детей"),
    ("family_room1", "1:15", "2 номера: состав номера 1"),
    ("family_room2", "1:13,7", "2 номера: состав номера 2"),
    ("max_beach_m", "1000", "Макс. расстояние до моря, м"),
    ("max_stops", "2", "Макс. пересадок"),
    ("max_layover_hours", "8", "Макс. ожидание на стыковке, ч (между рейсами)"),
    ("soft_flight_filter", "TRUE", "TRUE: если данных о перелёте нет — не отбрасывать, писать н/д"),
    ("top_n", "3", "Сколько вариантов хранить на связку страна+город"),
    ("max_workers", "7", "Параллельных поисков"),
    ("request_delay_sec", "0.6", "Пауза между стартами запросов, сек"),
    ("flight_checks_per_combo", "15", "Макс. проверок перелёта на связку"),
]

HISTORY_COLUMNS = ["timestamp_msk", "country", "departure_city", "rank", "rooms_config",
                   "total_price_rub", "price_breakdown", "price_orig", "currency", "usd_rub_rate",
                   "hotel_name", "hotel_stars", "beach_distance_m", "meal_type", "checkin_date",
                   "nights", "stops", "max_layover_hours", "tour_operator",
                   "tour_url_room1", "tour_url_room2", "kzt_rub_rate"]


def defaults_dict():
    return {k: v for k, v, _ in DEFAULT_SETTINGS}


def parse_comp(s):
    """'2:15,13,7' -> (2, [15,13,7])"""
    a, _, ages = str(s).partition(":")
    return int(a.strip()), [int(x) for x in ages.replace(";", ",").split(",") if x.strip()]


def parse_date(s):
    s = str(s).strip()
    for f in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    raise ValueError(f"Не разобрал дату: {s}")


def split_list(s):
    return [x.strip() for x in str(s).replace(";", ",").split(",") if x.strip()]


def load_settings(path=None):
    """Читает settings.json и приводит к плоскому словарю строк (формат, которого ждёт monitor.py)."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
    with open(path, encoding="utf-8") as f:
        j = json.load(f)
    st = defaults_dict()
    for k, v in j.items():
        if k == "meal":
            for cn, ml in v.items():
                st[f"meal_{cn}"] = ",".join(ml)
        elif isinstance(v, bool):
            st[k] = "TRUE" if v else "FALSE"
        elif isinstance(v, list):
            st[k] = ",".join(str(x) for x in v)
        else:
            st[k] = str(v)
    return st
