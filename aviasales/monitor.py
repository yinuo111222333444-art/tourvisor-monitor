"""Автономный сборщик «Авиасейлс-В»: авиарейсы Aviasales (RUB) + отели Trip.com (RUB) + OSRM.

Собирает и сохраняет по каждой стране (Вьетнам, Таиланд, Гоа) раздельно:
  - combo:   Топ-3 сборных путешествий (Авиа + Отель = Итого ₽) с синхронизацией дат (+1 день на ночной перелёт)
  - flights: Топ-3 авиарейсов отдельно (в RUB на всю семью)
  - hotels:  Топ-3 отелей отдельно (в RUB на всю семью: 1 номер или 2 номера)

Поддерживает работу полностью без API-ключей (публичный explore-api.aviasales.com + ru.trip.com + OSRM + ЦБ РФ),
а при наличии переменной окружения AVIASALES_TOKEN дополнительно обогащает рейсы данными Travelpayouts v3.
"""
import concurrent.futures
import csv
import json
import math
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus, urlencode
from zoneinfo import ZoneInfo

import requests

# Обеспечиваем импорт локальных модулей aviasales/ независимо от CWD
THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

import config as C

_OSRM_CACHE = {}
_OSRM_LOCK = threading.Lock()
_TRIP_CACHE = {}
_TRIP_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Вспомогательные утилиты (гео, даты, форматы, HTTP)
# ---------------------------------------------------------------------------

def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def estimate_beach_distance_m(resort, lat, lon, pos_desc="", hotel_name="", highlights=""):
    """Вычисляет расстояние от отеля до ближайшей береговой линии/пляжа (в метрах) и признак шаттла."""
    blob = f"{hotel_name} {pos_desc} {highlights}".lower()
    has_shuttle = any(
        kw in blob
        for kw in (
            "beach shuttle", "shuttle to beach", "shuttle to the beach",
            "шаттл до пляж", "трансфер на пляж", "трансфер до пляж",
            "автобус до пляж", "scheduled shuttle",
        )
    )
    across_road = any(
        kw in blob
        for kw in (
            "через дорогу", "across the road", "across from the beach",
            "подземный переход", "underpass", "tunnel to beach",
        )
    )
    is_beachfront = (not has_shuttle and not across_road) and any(
        kw in blob
        for kw in (
            "beachfront", "on the beach", "private beach", "первая линия",
            "на пляже", "собственный пляж", "прямой выход на пляж",
        )
    )

    pts = C.BEACH_POINTS_BY_RESORT.get(resort) or []
    dist_m = None
    if lat and lon and pts:
        try:
            fl, fn = float(lat), float(lon)
            min_km = min(haversine_km(fl, fn, bp[0], bp[1]) for bp in pts)
            # Небольшая поправка на кривизну берега (только если реально близко <= 260 м,
            # иначе не даём маркетинговому «beachfront» маскировать отели в 500–800 м от моря!)
            dist_m = int(round(min_km * 1000))
            if is_beachfront and 120 < dist_m <= 260:
                dist_m = 150
        except Exception:
            dist_m = None

    if dist_m is None:
        dist_m = 100 if is_beachfront else 800

    # Формируем понятную цитату / метку пляжа
    quote = ""
    if pos_desc:
        quote = pos_desc
    elif highlights:
        quote = highlights[:140]

    if across_road:
        label = f"Пляж через дорогу (~{dist_m} м)"
    elif (is_beachfront and dist_m <= 260) or dist_m <= 150:
        label = f"1-я линия (~{dist_m} м до пляжа)"
    elif dist_m <= 500:
        label = f"Пешком до пляжа (~{dist_m} м)"
    elif dist_m <= 1000:
        label = f"В пределах 1 км от моря (~{dist_m} м)"
    else:
        label = f"Удалён от моря (~{dist_m} м)"

    if has_shuttle:
        label += " · Шаттл"

    return dist_m, has_shuttle, label, quote


def get_road_distance(airport_iata, dest_lat, dest_lon, resort_name=None, session=None):
    """Рассчитывает дорожное расстояние и время на авто от аэропорта до отеля через OSRM (+ кэш и fallback)."""
    ap = C.ALL_AIRPORT_META.get(airport_iata)
    if not ap:
        return None, None, "fallback"
    ap_lat, ap_lon = ap["lat"], ap["lon"]

    # Кэшируем с точностью до ~1 км (2 знака после запятой), чтобы не перегружать OSRM
    try:
        dlat, dlon = float(dest_lat), float(dest_lon)
    except Exception:
        fb = (C.RESORTS.get(resort_name) or {}).get("road_fallback", {}).get(airport_iata)
        return (fb[0], fb[1], "matrix") if fb else (None, None, "none")

    key = (airport_iata, round(dlat, 2), round(dlon, 2))
    with _OSRM_LOCK:
        if key in _OSRM_CACHE:
            return _OSRM_CACHE[key]

    road_km, road_h, src = None, None, "osrm"
    try:
        url = f"{C.OSRM_ROUTE_URL}/{ap_lon:.5f},{ap_lat:.5f};{dlon:.5f},{dlat:.5f}"
        s = session or requests
        r = s.get(url, params={"overview": "false"}, headers=C.HTTP_HEADERS, timeout=8)
        if r.status_code == 200:
            data = r.json()
            if data.get("code") == "Ok" and data.get("routes"):
                rt = data["routes"][0]
                road_km = int(round(rt["distance"] / 1000.0))
                road_h = round(rt["duration"] / 3600.0, 1)
    except Exception:
        pass

    if road_km is None:
        # Fallback: проверенная матрица или геодезическое расстояние * 1.32
        fb = (C.RESORTS.get(resort_name) or {}).get("road_fallback", {}).get(airport_iata)
        if fb:
            road_km, road_h, src = int(fb[0]), float(fb[1]), "matrix"
        else:
            straight = haversine_km(ap_lat, ap_lon, dlat, dlon)
            road_km = max(2, int(round(straight * 1.32)))
            road_h = round(max(0.2, road_km / 52.0), 1)
            src = "geo"

    res = (road_km, road_h, src)
    with _OSRM_LOCK:
        _OSRM_CACHE[key] = res
    return res


def fetch_cbr_rates():
    """Загружает официальные курсы USD/RUB и KZT/RUB от ЦБ РФ."""
    usd, kzt = 90.0, 0.18
    try:
        r = requests.get(C.CBR_URL, headers=C.HTTP_HEADERS, timeout=15)
        r.raise_for_status()
        val = r.json().get("Valute") or {}
        if "USD" in val:
            usd = round(float(val["USD"]["Value"]) / float(val["USD"].get("Nominal", 1)), 2)
        if "KZT" in val:
            kzt = round(float(val["KZT"]["Value"]) / float(val["KZT"].get("Nominal", 1)), 4)
    except Exception as e:
        print(f"[CBR] Не удалось получить курсы: {e}, fallback USD={usd}, KZT={kzt}")
    return usd, kzt


def fmt_rub(val):
    if val is None:
        return "—"
    return f"{int(round(val)):,}".replace(",", " ") + " ₽"


def iso_to_ddmm(iso_str):
    d = date.fromisoformat(iso_str[:10])
    return d.strftime("%d%m")


def iso_to_ddmmyyyy(iso_str):
    d = date.fromisoformat(iso_str[:10])
    return d.strftime("%d.%m.%Y")


def _pax_code(a, ch=0, inf=0):
    if inf > 0:
        return f"{a}{ch}{inf}"
    if ch > 0:
        return f"{a}{ch}"
    return f"{a}"


def build_aviasales_url(origin_iata, dest_iata, depart_iso, return_iso, pax, with_baggage=False):
    """Строит рабочую ссылку поиска Aviasales.ru с точными датами и составом семьи."""
    d1 = iso_to_ddmm(depart_iso)
    d2 = iso_to_ddmm(return_iso)
    code = _pax_code(pax["avia_adults"], pax["avia_children"], pax["avia_infants"])
    qs = "?baggage=1" if with_baggage else ""
    return f"https://www.aviasales.ru/search/{origin_iata}{d1}{dest_iata}{d2}{code}{qs}"


def build_aviasales_split_urls(origin_iata, dest_iata, depart_iso, return_iso, pax, bag_pieces):
    """Строит пару ссылок Aviasales для покупки N билетов с багажом + остальных без багажа (экономия на багаже)."""
    total = pax["total_pax"]
    if bag_pieces <= 0 or bag_pieces >= total:
        return "", ""
    d1 = iso_to_ddmm(depart_iso)
    d2 = iso_to_ddmm(return_iso)
    bag_a = min(pax["avia_adults"], bag_pieces)
    bag_ch = max(0, min(pax["avia_children"], bag_pieces - bag_a))
    rem_a = pax["avia_adults"] - bag_a
    rem_ch = pax["avia_children"] - bag_ch
    rem_inf = pax["avia_infants"]
    if bag_a <= 0 or (rem_a <= 0 and (rem_ch > 0 or rem_inf > 0)):
        return "", ""
    url_bag = f"https://www.aviasales.ru/search/{origin_iata}{d1}{dest_iata}{d2}{_pax_code(bag_a, bag_ch, 0)}?baggage=1"
    url_nobag = f"https://www.aviasales.ru/search/{origin_iata}{d1}{dest_iata}{d2}{_pax_code(rem_a, rem_ch, rem_inf)}"
    return url_bag, url_nobag


def build_trip_hotel_url(hotel_id, city_id, checkin_iso, checkout_iso, adults, child_ages, rooms=1, with_breakfast=False):
    """Строит рабочую ссылку на отель Trip.com в RUB с точными датами и составом семьи."""
    params = {
        "hotelId": str(hotel_id),
        "cityId": str(city_id),
        "checkIn": checkin_iso,
        "checkOut": checkout_iso,
        "adult": str(adults),
        "children": str(len(child_ages)),
        "crn": str(rooms),
        "curr": "RUB",
        "locale": "ru-RU",
    }
    if child_ages:
        params["ages"] = ",".join(str(x) for x in child_ages)
    if with_breakfast:
        params["listFilters"] = "5~1*5*1"
    return f"https://ru.trip.com/hotels/detail/?{urlencode(params)}"


def build_maps_url(lat, lon, hotel_name="", resort=""):
    if lat and lon:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    return f"https://www.google.com/maps/search/?api=1&query={quote_plus(f'{hotel_name} {resort}'.strip())}"


# ---------------------------------------------------------------------------
# Направление 1: Авиарейсы (Aviasales в RUB)
# ---------------------------------------------------------------------------

def _calc_family_flight_price(price_1adult, pax, child_ratio, group_markup_pct=20, bag_pieces=2, bag_price_rub=6000):
    """Рассчитывает реалистичную стоимость перелёта туда-обратно на всю семью в RUB с учётом:
    - детских/подростковых тарифов (12+ как взрослый, 2–11 с коэффициентом child_ratio);
    - поправки на групповое бронирование (5 мест одновременно часто переходят в более высокий тарифный класс);
    - минимального количества мест багажа 23 кг (по умолчанию 2 чемодана на семью из 5 человек).
    """
    a_cnt = pax["avia_adults"]
    c_cnt = pax["avia_children"]
    i_cnt = pax["avia_infants"]
    base_raw = int(round(
        a_cnt * price_1adult
        + c_cnt * price_1adult * child_ratio
        + i_cnt * price_1adult * 0.15
    ))
    mult = 1.0 + max(0.0, float(group_markup_pct)) / 100.0
    base_5pax = int(round(base_raw * mult))
    bag_cnt = max(0, int(bag_pieces))
    bag_extra = bag_cnt * max(0, int(bag_price_rub))
    total = base_5pax + bag_extra

    parts = [f"кэш 1 взр. {fmt_rub(price_1adult)} × {pax['total_pax']} чел."]
    if group_markup_pct:
        parts.append(f"+{int(round(group_markup_pct))}% за {pax['total_pax']} мест")
    if bag_cnt > 0 and bag_extra > 0:
        parts.append(f"+ {bag_cnt} баг. ({fmt_rub(bag_extra)})")
    return total, base_5pax, bag_extra, " ".join(parts)


def _fetch_aviasales_pair(city_name, origin_iata, dest_iata, country, settings, pax, session):
    """Собирает авиарейсы Aviasales для пары (город вылета -> аэропорт прилёта):
    1) Единые билеты туда-обратно (one_way=false, direct=false и direct=true);
    2) Перекрёстный перебор всех дат в окне по one_way=true (туда + обратно) для дат, где нет кэша RT.
    """
    d_from = C.parse_ddmmyyyy(settings["date_from"])
    d_to = C.parse_ddmmyyyy(settings["date_to"])
    n_from = int(settings["nights_from"])
    n_to = int(settings["nights_to"])
    max_stops = int(settings.get("max_stops", 2))
    child_ratio = float(settings.get("child_fare_ratio", 0.90))
    group_markup_pct = float(settings.get("group_fare_markup_pct", 20))
    bag_pieces = int(settings.get("min_baggage_pieces", 2))
    bag_price_rub = int(settings.get("baggage_price_rub", 6000))
    prefer_single = bool(settings.get("prefer_single_ticket", True))
    delay = float(settings.get("request_delay_sec", 0.35))

    # Опциональное обогащение из Travelpayouts v3, если задан токен AVIASALES_TOKEN
    tp_token = os.environ.get("AVIASALES_TOKEN", "").strip()
    tp_map = {}
    if tp_token:
        try:
            r_tp = session.get(
                C.TRAVELPAYOUTS_V3_URL,
                params={
                    "origin": origin_iata,
                    "destination": dest_iata,
                    "departure_at": d_from.strftime("%Y-%m"),
                    "currency": "rub",
                    "one_way": "false",
                    "sorting": "price",
                    "limit": 100,
                    "token": tp_token,
                },
                headers=C.HTTP_HEADERS,
                timeout=15,
            )
            if r_tp.status_code == 200:
                for item in (r_tp.json().get("data") or []):
                    dep_s = str(item.get("departure_at") or "")[:10]
                    ret_s = str(item.get("return_at") or "")[:10]
                    if dep_s and ret_s:
                        tp_map[(dep_s, ret_s)] = item
        except Exception:
            pass

    # Собираем сырые кандидаты: ключ (dep_iso, ret_iso, is_verified_direct),
    # чтобы дешёвые стыковочные рейсы никогда не затирали реальные прямые (direct=true)!
    raw_candidates = {}

    def _register_candidate(dep_iso, ret_iso, price_1, stops_fwd, stops_rev, is_rt, is_verified_direct=False):
        try:
            dep_d = date.fromisoformat(dep_iso)
            ret_d = date.fromisoformat(ret_iso)
        except Exception:
            return
        if dep_d < d_from or dep_d > d_to:
            return
        trip_days = (ret_d - dep_d).days
        hotel_nights = trip_days - 1
        if not (n_from <= hotel_nights <= n_to):
            return
        stops_per_leg = max(stops_fwd, stops_rev)
        if stops_per_leg > max_stops:
            return

        key = (dep_iso, ret_iso, bool(is_verified_direct and stops_per_leg == 0))
        prev = raw_candidates.get(key)
        # Если уже есть единый RT билет этого типа на эти даты, не заменяем его составным one-way,
        # а среди одного типа выбираем более дешёвый или с меньшим числом пересадок
        if prev:
            if prev["is_rt"] and not is_rt:
                return
            if prev["is_rt"] == is_rt:
                if (price_1, stops_per_leg) >= (prev["price_1"], prev["stops_per_leg"]):
                    return
        raw_candidates[key] = {
            "dep_iso": dep_iso,
            "ret_iso": ret_iso,
            "dep_d": dep_d,
            "ret_d": ret_d,
            "trip_days": trip_days,
            "price_1": int(round(price_1)),
            "stops_fwd": stops_fwd,
            "stops_rev": stops_rev,
            "stops_per_leg": stops_per_leg,
            "total_transfers": stops_fwd + stops_rev,
            "is_rt": is_rt,
            "is_verified_direct": bool(is_verified_direct and stops_per_leg == 0),
        }

    # 1) Единые рейсы туда-обратно (one_way=false):
    # КРИТИЧНО: API Aviasales price_matrix при direct=false часто ошибочно отдаёт number_of_changes=0
    # для стыковочных билетов (например, Air Arabia через Шарджу за 44 т.₽ вместо прямого Air Astana за 67 т.₽).
    # Поэтому СНАЧАЛА запрашиваем strictly direct=true и сохраняем эталонную карту прямых цен verified_direct_rt!
    ret_min = d_from + timedelta(days=n_from + 1)
    ret_max = d_to + timedelta(days=n_to + 1)
    markets = ["ru", "kz"] if origin_iata in C.KZ_ORIGIN_IATAS else ["ru"]

    verified_direct_rt = {}
    for mkt in markets:
        for use_ret_window in (False, True):
            if delay > 0:
                time.sleep(delay * 0.2)
            params = {
                "origin": origin_iata,
                "destination": dest_iata,
                "depart_date_min": d_from.isoformat(),
                "depart_date_max": d_to.isoformat(),
                "one_way": "false",
                "currency": "rub",
                "market": mkt,
                "direct": "true",
            }
            if use_ret_window:
                params["return_date_min"] = ret_min.isoformat()
                params["return_date_max"] = ret_max.isoformat()
            try:
                r = session.get(
                    C.AVIASALES_PRICE_MATRIX_URL,
                    params=params,
                    headers=C.HTTP_HEADERS,
                    timeout=18,
                )
                if r.status_code != 200:
                    continue
                arr = r.json()
                if not isinstance(arr, list):
                    continue
            except Exception:
                continue

            for row in arr:
                dep_iso = str(row.get("depart_date") or "")[:10]
                ret_iso = str(row.get("return_date") or "")[:10]
                val = row.get("value")
                if not dep_iso or not ret_iso or not val:
                    continue
                fval = float(val)
                dk = (dep_iso, ret_iso)
                if dk not in verified_direct_rt or fval < verified_direct_rt[dk]:
                    verified_direct_rt[dk] = fval
                _register_candidate(dep_iso, ret_iso, fval, 0, 0, is_rt=True, is_verified_direct=True)

    # Теперь запрашиваем стыковочные/все рейсы (direct=false), если max_stops > 0.
    # Любая строка с number_of_changes==0 из direct=false, которая дешевле реального прямого (или прямого нет),
    # принудительно помечается как стыковочная (1 пересадка), чтобы не обманывать пользователя и фильтр ОАЭ!
    if max_stops > 0:
        for mkt in markets:
            for use_ret_window in (False, True):
                if delay > 0:
                    time.sleep(delay * 0.2)
                params = {
                    "origin": origin_iata,
                    "destination": dest_iata,
                    "depart_date_min": d_from.isoformat(),
                    "depart_date_max": d_to.isoformat(),
                    "one_way": "false",
                    "currency": "rub",
                    "market": mkt,
                    "direct": "false",
                }
                if use_ret_window:
                    params["return_date_min"] = ret_min.isoformat()
                    params["return_date_max"] = ret_max.isoformat()
                try:
                    r = session.get(
                        C.AVIASALES_PRICE_MATRIX_URL,
                        params=params,
                        headers=C.HTTP_HEADERS,
                        timeout=18,
                    )
                    if r.status_code != 200:
                        continue
                    arr = r.json()
                    if not isinstance(arr, list):
                        continue
                except Exception:
                    continue

                for row in arr:
                    dep_iso = str(row.get("depart_date") or "")[:10]
                    ret_iso = str(row.get("return_date") or "")[:10]
                    val = row.get("value")
                    if not dep_iso or not ret_iso or not val:
                        continue
                    fval = float(val)
                    raw_ch = int(row.get("number_of_changes") or 0)
                    dir_ref = verified_direct_rt.get((dep_iso, ret_iso))
                    if raw_ch == 0:
                        if dir_ref is not None and fval >= dir_ref * 0.96:
                            # Уже учтено как проверенный прямой рейс
                            continue
                        # Баг кэша Aviasales price_matrix: число пересадок пришло 0, но билет стыковочный!
                        s_fwd, s_rev = 1, 1
                    else:
                        s_fwd = raw_ch // 2 if raw_ch > 1 else 1
                        s_rev = raw_ch - s_fwd
                    _register_candidate(dep_iso, ret_iso, fval, s_fwd, s_rev, is_rt=True, is_verified_direct=False)

    # 2) Перекрёстный перебор дат через one_way=true (туда + обратно) — закрывает пробелы в кэше RT
    ow_out, ow_ret = [], []
    ow_dir_out, ow_dir_ret = {}, {}
    for mkt in markets:
        for is_d in (("true",) if max_stops == 0 else ("true", "false")):
            try:
                if delay > 0:
                    time.sleep(delay * 0.15)
                r_out = session.get(
                    C.AVIASALES_PRICE_MATRIX_URL,
                    params={
                        "origin": origin_iata,
                        "destination": dest_iata,
                        "depart_date_min": d_from.isoformat(),
                        "depart_date_max": d_to.isoformat(),
                        "one_way": "true",
                        "currency": "rub",
                        "market": mkt,
                        "direct": is_d,
                    },
                    headers=C.HTTP_HEADERS,
                    timeout=15,
                )
                if r_out.status_code == 200 and isinstance(r_out.json(), list):
                    for row in r_out.json():
                        row["_from_direct"] = (is_d == "true")
                        ow_out.append(row)
                        if is_d == "true" and row.get("depart_date") and row.get("value"):
                            d1 = str(row["depart_date"])[:10]
                            v1 = float(row["value"])
                            if d1 not in ow_dir_out or v1 < ow_dir_out[d1]:
                                ow_dir_out[d1] = v1
            except Exception:
                pass

    if ow_out:
        for mkt in markets:
            for is_d in (("true",) if max_stops == 0 else ("true", "false")):
                try:
                    r_ret = session.get(
                        C.AVIASALES_PRICE_MATRIX_URL,
                        params={
                            "origin": dest_iata,
                            "destination": origin_iata,
                            "depart_date_min": ret_min.isoformat(),
                            "depart_date_max": ret_max.isoformat(),
                            "one_way": "true",
                            "currency": "rub",
                            "market": mkt,
                            "direct": is_d,
                        },
                        headers=C.HTTP_HEADERS,
                        timeout=15,
                    )
                    if r_ret.status_code == 200 and isinstance(r_ret.json(), list):
                        for row in r_ret.json():
                            row["_from_direct"] = (is_d == "true")
                            ow_ret.append(row)
                            if is_d == "true" and row.get("depart_date") and row.get("value"):
                                d2 = str(row["depart_date"])[:10]
                                v2 = float(row["value"])
                                if d2 not in ow_dir_ret or v2 < ow_dir_ret[d2]:
                                    ow_dir_ret[d2] = v2
                except Exception:
                    pass

    for o in ow_out:
        d1 = str(o.get("depart_date") or "")[:10]
        v1 = o.get("value")
        if not d1 or not v1:
            continue
        fv1 = float(v1)
        s1 = 0 if o.get("_from_direct") else int(o.get("number_of_changes") or 0)
        if not o.get("_from_direct") and s1 == 0:
            if d1 not in ow_dir_out or fv1 < ow_dir_out[d1] * 0.96:
                s1 = 1
        if s1 > max_stops:
            continue
        for b in ow_ret:
            d2 = str(b.get("depart_date") or "")[:10]
            v2 = b.get("value")
            if not d2 or not v2:
                continue
            fv2 = float(v2)
            s2 = 0 if b.get("_from_direct") else int(b.get("number_of_changes") or 0)
            if not b.get("_from_direct") and s2 == 0:
                if d2 not in ow_dir_ret or fv2 < ow_dir_ret[d2] * 0.96:
                    s2 = 1
            if s2 > max_stops:
                continue
            is_vdir = bool(o.get("_from_direct") and b.get("_from_direct") and s1 == 0 and s2 == 0)
            _register_candidate(d1, d2, fv1 + fv2, s1, s2, is_rt=False, is_verified_direct=is_vdir)

    ap_name = C.ALL_AIRPORT_META[dest_iata]["name"]
    results = []
    for cand in raw_candidates.values():
        dep_iso = cand["dep_iso"]
        ret_iso = cand["ret_iso"]
        dep_d = cand["dep_d"]
        ret_d = cand["ret_d"]
        price_1 = cand["price_1"]
        stops_fwd = cand["stops_fwd"]
        stops_rev = cand["stops_rev"]
        stops_per_leg = cand["stops_per_leg"]
        raw_changes = cand["total_transfers"]
        is_rt = cand["is_rt"]
        is_vdir = cand["is_verified_direct"]

        # Калибровка групповой надбавки (5 мест):
        # На проверенных прямых регулярных рейсах (Air Astana / Аэрофлот) тарифный класс глубже
        # (по факту 5 мест почти равны 5× кэшу 1 взр.), а на стыковочных лоукостерах (Air Arabia и др.)
        # покупка 5 мест обычно поднимает цену на +25% и выше.
        eff_markup = 0.0 if is_vdir else max(group_markup_pct, 25.0)
        total_rub, base_5pax_rub, bag_extra_rub, pax_breakdown = _calc_family_flight_price(
            price_1, pax, child_ratio,
            group_markup_pct=eff_markup,
            bag_pieces=bag_pieces,
            bag_price_rub=bag_price_rub,
        )
        checkin_d = dep_d + timedelta(days=1)
        checkout_d = ret_d
        actual_hotel_nights = max(1, (checkout_d - checkin_d).days)

        # Обогащение из Travelpayouts v3 если доступно
        tp_hit = tp_map.get((dep_iso, ret_iso))
        airline_code = (tp_hit or {}).get("airline", "")
        airline_name = C.AIRLINES_RU.get(airline_code, airline_code) if airline_code else (
            ("Прямой тариф (Aviasales)" if is_vdir else "Единый стыковочный (Aviasales)")
            if is_rt else "Составной туда+обратно (Aviasales)"
        )
        flight_no = f"{airline_code}{(tp_hit or {}).get('flight_number', '')}".strip()
        dep_time = str((tp_hit or {}).get("departure_at") or "")[11:16] or "уточнять"
        ret_time = str((tp_hit or {}).get("return_at") or "")[11:16] or "уточнять"
        dur_to_h = round(((tp_hit or {}).get("duration_to") or 0) / 60.0, 1) if tp_hit else None
        dur_back_h = round(((tp_hit or {}).get("duration_back") or 0) / 60.0, 1) if tp_hit else None

        segments = {
            "forward": [
                {
                    "dep_date": iso_to_ddmmyyyy(dep_iso),
                    "dep_time": dep_time,
                    "dep_port": origin_iata,
                    "arr_date": iso_to_ddmmyyyy(checkin_d.isoformat()),
                    "arr_time": "+1 дн." if dep_time == "уточнять" else "",
                    "arr_port": dest_iata,
                    "airline": airline_name,
                    "flight_no": flight_no,
                    "stops": stops_fwd,
                    "duration_h": dur_to_h,
                }
            ],
            "reverse": [
                {
                    "dep_date": iso_to_ddmmyyyy(ret_iso),
                    "dep_time": ret_time,
                    "dep_port": dest_iata,
                    "arr_date": iso_to_ddmmyyyy(ret_iso),
                    "arr_time": "",
                    "arr_port": origin_iata,
                    "airline": airline_name,
                    "flight_no": "",
                    "stops": stops_rev,
                    "duration_h": dur_back_h,
                }
            ],
        }

        if bag_pieces > 0 and bag_pieces < pax["total_pax"]:
            rem_pax = pax["total_pax"] - bag_pieces
            baggage_text = (
                f"Включено в расчёт: {bag_pieces} багажа по 23 кг (+{fmt_rub(bag_extra_rub)}). "
                f"Для экономии можно купить {bag_pieces} бил. с багажом + {rem_pax} без багажа по кнопкам ниже."
            )
        elif bag_pieces >= pax["total_pax"]:
            baggage_text = f"Включено в расчёт: {bag_pieces} багажа по 23 кг (+{fmt_rub(bag_extra_rub)}) — на всех пассажиров."
        else:
            baggage_text = "Только ручная кладь (0 багажа в расчёте)"

        url_all = build_aviasales_url(
            origin_iata, dest_iata, dep_iso, ret_iso, pax,
            with_baggage=(bag_pieces >= pax["total_pax"]),
        )
        url_bag, url_nobag = build_aviasales_split_urls(
            origin_iata, dest_iata, dep_iso, ret_iso, pax, bag_pieces
        )

        results.append({
            "country": country,
            "departure_city": city_name,
            "origin_iata": origin_iata,
            "arrival_airport": dest_iata,
            "arrival_airport_name": ap_name,
            "depart_date": dep_iso,
            "return_date": ret_iso,
            "checkin_date": checkin_d.isoformat(),
            "checkout_date": checkout_d.isoformat(),
            "trip_days": cand["trip_days"],
            "nights": actual_hotel_nights,
            "price_1adult_rub": price_1,
            "base_5pax_rub": base_5pax_rub,
            "baggage_pieces": bag_pieces,
            "baggage_extra_rub": bag_extra_rub,
            "group_markup_pct": int(round(eff_markup)),
            "is_roundtrip_ticket": is_rt,
            "direct_verified": is_vdir,
            "flight_price_rub": total_rub,
            "total_price_rub": total_rub,
            "flight_breakdown": pax_breakdown,
            "price_breakdown": f"Авиа (~{pax['total_pax']} чел., {bag_pieces} баг.): {fmt_rub(total_rub)}",
            "stops": stops_per_leg,
            "total_transfers": raw_changes,
            "max_layover_hours": None,
            "airlines": airline_name,
            "baggage": baggage_text,
            "segments": segments,
            "aviasales_url": url_all,
            "aviasales_url_bag": url_bag,
            "aviasales_url_nobag": url_nobag,
            "source": "travelpayouts_v3" if tp_hit else ("aviasales_rt" if is_rt else "aviasales_ow_pair"),
        })

    # Сортировка: цена + небольшой приоритет единым билетам и меньшему числу пересадок
    if prefer_single:
        results.sort(key=lambda x: (
            x["flight_price_rub"] + (0 if x["is_roundtrip_ticket"] else 8000) + x["stops"] * 3000,
            x["flight_price_rub"],
        ))
    else:
        results.sort(key=lambda x: (x["flight_price_rub"], x["stops"]))
    return results


def collect_flights(settings):
    """Параллельно собирает авиарейсы Aviasales по всем городам вылета и целевым аэропортам."""
    pax = C.avia_passenger_counts(settings)
    cities = settings.get("departure_cities") or []
    countries = settings.get("countries") or C.COUNTRIES_ORDER
    cf_map = settings.get("country_filters") or {}

    tasks = []
    for cn in countries:
        allowed_aps = (cf_map.get(cn) or {}).get("airports") or list((C.ARRIVAL_AIRPORTS.get(cn) or {}).keys())
        # Строгий контроль целевых аэропортов страны (исключаем BKK и прочие)
        valid_aps = [a for a in allowed_aps if a in (C.ARRIVAL_AIRPORTS.get(cn) or {})]
        for city_name in cities:
            orig = C.DEPARTURE_CITIES.get(city_name)
            if not orig:
                continue
            for dest in valid_aps:
                tasks.append((city_name, orig, dest, cn))

    print(f"[Aviasales] Поиск рейсов: {len(tasks)} пар (городов: {len(cities)}, семья: {pax['total_pax']} чел. -> {pax['avia_adults']} взр + {pax['avia_children']} реб)")
    by_country = {cn: [] for cn in countries}
    import threading
    _tls = threading.local()

    def _run_pair(city, orig, dest, cn):
        sess = getattr(_tls, "session", None)
        if sess is None:
            sess = requests.Session()
            _tls.session = sess
        return _fetch_aviasales_pair(city, orig, dest, cn, settings, pax, sess)

    max_workers = max(2, min(10, int(settings.get("max_workers", 6))))

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [
            ex.submit(_run_pair, city, orig, dest, cn)
            for (city, orig, dest, cn) in tasks
        ]
        for fut in concurrent.futures.as_completed(futs):
            try:
                items = fut.result()
                for it in items:
                    by_country[it["country"]].append(it)
            except Exception as e:
                print(f"[Aviasales] Ошибка потока: {e}")

    prefer_single = bool(settings.get("prefer_single_ticket", True))
    for cn in countries:
        if prefer_single:
            by_country[cn].sort(key=lambda x: (
                x["flight_price_rub"] + (0 if x.get("is_roundtrip_ticket", True) else 8000) + x["stops"] * 3000,
                x["flight_price_rub"],
            ))
        else:
            by_country[cn].sort(key=lambda x: (x["flight_price_rub"], x["stops"]))
        print(f"  [Aviasales] {cn}: найдено {len(by_country[cn])} вариантов рейсов")
    return by_country


# ---------------------------------------------------------------------------
# Направление 2: Отели (Trip.com в RUB) + дорожное расстояние OSRM
# ---------------------------------------------------------------------------

def _extract_trip_init_list(html_text):
    """Извлекает JSON-объект initListData из RSC-потока страницы ru.trip.com/hotels/list."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html_text, re.S)
    if not chunks:
        return None
    parts = []
    for ch in chunks:
        try:
            parts.append(json.loads('"' + ch + '"'))
        except Exception:
            parts.append(ch)
    full = "".join(parts)
    idx = full.find('"initListData":')
    if idx == -1:
        return None
    start = full.find("{", idx)
    if start == -1:
        return None
    depth = 0
    in_str = False
    esc = False
    end = start
    for j in range(start, len(full)):
        c = full[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
    if end <= start:
        return None
    try:
        return json.loads(full[start:end])
    except Exception:
        return None


def _parse_total_rub_from_explanation(expl, per_night, nights, expected_rooms):
    """Извлекает итоговую сумму в RUB и количество номеров из строки priceExplanation Trip.com."""
    text = str(expl or "")
    # Ищем "Итого: 132 814 ₽" или "Итого: 132814 ₽"
    m = re.search(r"Итого:\s*([\d\s\u00a0\u202f]+)\s*₽", text)
    total_rub = None
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        if digits:
            total_rub = int(digits)

    # Проверяем, сколько номеров посчитал Trip.com ("1 номер", "2 номера", "3 номера", "1 единица размещения", "1 апартаменты")
    rooms_matched = None
    m_rm = re.search(r"(\d+)\s*(?:номер|единиц|апартамент|вилл|люкс|комнат)", text.lower())
    if m_rm:
        rooms_matched = int(m_rm.group(1))

    if total_rub is None and per_night:
        total_rub = int(round(float(per_night) * nights * (rooms_matched or expected_rooms)))

    return total_rub, (rooms_matched or expected_rooms)


def _fetch_trip_page(city_id, checkin_iso, checkout_iso, adults, child_ages, rooms, list_filters, session):
    """Загружает и парсит одну выдачу ru.trip.com/hotels/list с кэшированием в рамках запуска."""
    cache_key = (city_id, checkin_iso, checkout_iso, adults, tuple(child_ages), rooms, list_filters)
    with _TRIP_LOCK:
        if cache_key in _TRIP_CACHE:
            return _TRIP_CACHE[cache_key]

    ci = checkin_iso.replace("-", "/")
    co = checkout_iso.replace("-", "/")
    params = {
        "city": str(city_id),
        "checkin": ci,
        "checkout": co,
        "adult": str(adults),
        "children": str(len(child_ages)),
        "crn": str(rooms),
        "curr": "RUB",
    }
    if child_ages:
        params["ages"] = ",".join(str(x) for x in child_ages)
    if list_filters:
        params["listFilters"] = list_filters

    headers = {
        "User-Agent": C.HTTP_HEADERS["User-Agent"],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    }
    hotels = []
    try:
        r = session.get(C.TRIP_LIST_URL, params=params, headers=headers, timeout=22)
        if r.status_code == 200:
            data = _extract_trip_init_list(r.text)
            if data and isinstance(data.get("hotelList"), list):
                hotels = data["hotelList"]
    except Exception:
        pass

    with _TRIP_LOCK:
        _TRIP_CACHE[cache_key] = hotels
    return hotels


def _parse_trip_hotel_card(raw_item, resort_name, city_id, checkin_iso, checkout_iso, nights, expected_rooms, assumed_meal="RO"):
    """Преобразует сырую запись hotelList Trip.com в структурированный словарь отеля."""
    hi = raw_item.get("hotelInfo") or {}
    summary = hi.get("summary") or {}
    hotel_id = str(summary.get("hotelId") or summary.get("masterHotelId") or "")
    name = (hi.get("nameInfo") or {}).get("name") or (hi.get("nameInfo") or {}).get("enName") or ""
    if not hotel_id or not name:
        return None

    star_raw = (hi.get("hotelStar") or {}).get("star")
    try:
        stars = int(star_raw or 0)
    except Exception:
        stars = 0

    comment = hi.get("commentInfo") or {}
    score_raw = str(comment.get("commentScore") or "").replace(",", ".").strip()
    try:
        rating_10 = float(score_raw) if score_raw else 0.0
    except Exception:
        rating_10 = 0.0
    is_new = rating_10 <= 0.0
    reviews_text = str(comment.get("commenterNumber") or "")

    pos = hi.get("positionInfo") or {}
    pos_desc = str(pos.get("positionDesc") or "")
    coords = pos.get("mapCoordinate") or []
    lat, lon = None, None
    for mc in coords:
        if mc.get("gcoordType") == "WGS84" or mc.get("coordinateType") in (1, 2):
            lat = mc.get("latitude")
            lon = mc.get("longitude")
            break
    if not lat and coords:
        lat = coords[0].get("latitude")
        lon = coords[0].get("longitude")

    hl_mod = hi.get("highlightsModule") or {}
    hl_items = hl_mod.get("highlightsItemList") or []
    hl_text = " ".join(
        f"{x.get('title', '')} {x.get('desc', '')}" for x in hl_items if isinstance(x, dict)
    ).strip()

    # Выбираем цену из roomInfo (приоритет) или combineRoomInfo
    ri = raw_item.get("roomInfo") or []
    ci_rooms = (raw_item.get("combineRoomInfo") or {}).get("roomInfos") or []

    total_rub = None
    actual_rooms = expected_rooms
    room_name = ""
    raw_room_blob = ""

    if ri:
        r0 = ri[0]
        pi = r0.get("priceInfo") or {}
        per_night = pi.get("price")
        expl = pi.get("priceExplanation") or ""
        total_rub, actual_rooms = _parse_total_rub_from_explanation(expl, per_night, nights, expected_rooms)
        room_name = (r0.get("summary") or {}).get("physicsName") or (r0.get("summary") or {}).get("saleRoomName") or ""
        raw_room_blob = json.dumps(r0, ensure_ascii=False).lower()
    elif ci_rooms and expected_rooms >= 2:
        # combineRoomInfo обычно содержит сумму 2 комбинированных номеров
        sum_rub = 0
        names = []
        valid = True
        for cr in ci_rooms[:2]:
            pi = cr.get("priceInfo") or {}
            t_r, _ = _parse_total_rub_from_explanation(pi.get("priceExplanation") or "", pi.get("price"), nights, 1)
            if not t_r:
                valid = False
                break
            sum_rub += t_r
            rn = (cr.get("summary") or {}).get("physicsName") or ""
            if rn:
                names.append(rn)
        if valid and sum_rub > 0:
            total_rub = sum_rub
            actual_rooms = len(ci_rooms[:2])
            room_name = " + ".join(names)
            raw_room_blob = json.dumps(ci_rooms[:2], ensure_ascii=False).lower()

    if not total_rub or total_rub <= 0:
        return None

    # Определение питания
    meal_type = assumed_meal
    meal_blob = f"{room_name} {hl_text} {raw_room_blob}".lower()
    if any(k in meal_blob for k in ("всё включено", "все включено", "all inclusive", "all-inclusive")):
        meal_type = "AI"
    elif any(k in meal_blob for k in ("полный пансион", "full board")):
        meal_type = "FB"
    elif any(k in meal_blob for k in ("полупансион", "half board")):
        meal_type = "HB"
    elif assumed_meal == "BB" or any(k in meal_blob for k in ("завтрак включ", "breakfast included", "с завтраком")):
        meal_type = "BB"

    beach_m, has_shuttle, beach_label, beach_quote = estimate_beach_distance_m(
        resort_name, lat, lon, pos_desc=pos_desc, hotel_name=name, highlights=hl_text
    )

    return {
        "hotel_id": hotel_id,
        "hotel_name": name,
        "resort": resort_name,
        "trip_city_id": city_id,
        "hotel_stars": stars,
        "hotel_rating": round(rating_10, 1),
        "is_new_hotel": is_new,
        "reviews_text": reviews_text,
        "room_name": room_name,
        "meal_type": meal_type,
        "hotel_price_rub": int(total_rub),
        "rooms_actual": actual_rooms,
        "checkin_date": checkin_iso,
        "checkout_date": checkout_iso,
        "nights": nights,
        "lat": lat,
        "lon": lon,
        "beach_distance_m": beach_m,
        "has_shuttle": has_shuttle,
        "beach_label": beach_label,
        "beach_quote": beach_quote,
        "maps_url": build_maps_url(lat, lon, name, resort_name),
    }


def _passes_hotel_filters(hotel, country_filter, settings):
    """Проверяет отель по фильтрам страны и общим фильтрам пляжа/рейтинга/питания."""
    min_stars = int(country_filter.get("min_stars", 0) or 0)
    if min_stars > 0 and hotel["hotel_stars"] < min_stars:
        return False

    min_rating = float(country_filter.get("min_rating", 0) or 0)
    allow_unrated = bool(country_filter.get("allow_unrated", True))
    if hotel["is_new_hotel"]:
        if not allow_unrated and min_rating > 0:
            return False
    else:
        # Поддерживаем порог как в 5-балльной шкале (<=5), так и в 10-балльной Trip.com (>5)
        threshold_10 = min_rating * 2.0 if 0 < min_rating <= 5.0 else min_rating
        if threshold_10 > 0 and hotel["hotel_rating"] < threshold_10:
            return False

    allowed_meals = country_filter.get("meal") or ["RO", "BB", "HB", "FB", "AI"]
    if allowed_meals and hotel["meal_type"] not in allowed_meals:
        return False

    max_beach_m = int(settings.get("max_beach_m", 1000) or 1000)
    if max_beach_m > 0 and hotel["beach_distance_m"] > max_beach_m:
        return False

    if settings.get("exclude_shuttle_beaches", False) and hotel["has_shuttle"]:
        return False

    return True


def _collect_resort_hotels(resort_name, airport_iata, checkin_iso, checkout_iso, settings, country_filter, session):
    """Собирает отели Trip.com для одного курорта и заданных дат с учётом 1/2 номеров и расстояния от аэропорта."""
    rmeta = C.RESORTS[resort_name]
    city_id = rmeta["trip_city_id"]
    country = rmeta["country"]
    nights = max(1, (date.fromisoformat(checkout_iso) - date.fromisoformat(checkin_iso)).days)
    room_mode = country_filter.get("room_mode", "both")
    allowed_meals = country_filter.get("meal") or ["RO", "BB", "HB", "FB", "AI"]
    need_breakfast = "RO" not in allowed_meals
    max_road_km = float(settings.get("max_airport_road_km", 400) or 400)

    a1, ages1 = C.parse_family_spec(settings.get("family_1room", "2:7,13,15"))
    r1_a, r1_ages = C.parse_family_spec(settings.get("family_room1", "1:7,13"))
    r2_a, r2_ages = C.parse_family_spec(settings.get("family_room2", "1:15"))

    # Набор срезов Trip.com (дешёвые + семейные)
    slices = []
    if need_breakfast:
        slices.append(("17~3*17*3,5~1*5*1", "BB"))
        slices.append(("5~1*5*1", "BB"))
    else:
        slices.append(("17~3*17*3", "RO"))
        slices.append(("17~1*17*1", "RO"))
        if "BB" in allowed_meals:
            slices.append(("17~3*17*3,5~1*5*1", "BB"))

    candidates = []

    # --- Режим 1 номер (2 взр + 3 реб) ---
    if room_mode in ("1room", "both"):
        seen_1r = set()
        for lf, meal_tag in slices:
            raw_list = _fetch_trip_page(city_id, checkin_iso, checkout_iso, a1, ages1, 1, lf, session)
            for raw in raw_list:
                h = _parse_trip_hotel_card(raw, resort_name, city_id, checkin_iso, checkout_iso, nights, 1, meal_tag)
                if not h:
                    continue
                # Строго берём варианты, где действительно 1 номер/апартамент/вилла
                if h["rooms_actual"] != 1:
                    continue
                k = (h["hotel_id"], h["meal_type"])
                if k in seen_1r:
                    continue
                seen_1r.add(k)
                h["country"] = country
                h["arrival_airport"] = airport_iata
                h["rooms_config"] = "1 номер"
                h["trip_url_room1"] = build_trip_hotel_url(
                    h["hotel_id"], city_id, checkin_iso, checkout_iso, a1, ages1, rooms=1,
                    with_breakfast=(h["meal_type"] != "RO")
                )
                h["trip_url_room2"] = ""
                h["hotel_breakdown"] = f"1 номер ({a1} взр + {len(ages1)} реб): {fmt_rub(h['hotel_price_rub'])}"
                candidates.append(h)

    # --- Режим 2 номера ---
    if room_mode in ("2rooms", "both"):
        seen_2r = set()
        # Способ A: прямой запрос Trip.com crn=2 (2 номера на 5 чел.)
        for lf, meal_tag in slices[:2]:
            raw_list = _fetch_trip_page(city_id, checkin_iso, checkout_iso, a1, ages1, 2, lf, session)
            for raw in raw_list:
                h = _parse_trip_hotel_card(raw, resort_name, city_id, checkin_iso, checkout_iso, nights, 2, meal_tag)
                if not h or h["rooms_actual"] != 2:
                    continue
                k = (h["hotel_id"], h["meal_type"])
                if k in seen_2r:
                    continue
                seen_2r.add(k)
                h["country"] = country
                h["arrival_airport"] = airport_iata
                h["rooms_config"] = "2 номера"
                h["trip_url_room1"] = build_trip_hotel_url(
                    h["hotel_id"], city_id, checkin_iso, checkout_iso, r1_a, r1_ages, rooms=1,
                    with_breakfast=(h["meal_type"] != "RO")
                )
                h["trip_url_room2"] = build_trip_hotel_url(
                    h["hotel_id"], city_id, checkin_iso, checkout_iso, r2_a, r2_ages, rooms=1,
                    with_breakfast=(h["meal_type"] != "RO")
                )
                h["hotel_breakdown"] = f"2 номера (№1+№2): {fmt_rub(h['hotel_price_rub'])}"
                candidates.append(h)

        # Способ B: раздельный поиск Номер 1 (1+2: 7,13) и Номер 2 (1+1: 15) и склейка по hotel_id
        lf_main, meal_main = slices[0]
        raw_r1 = _fetch_trip_page(city_id, checkin_iso, checkout_iso, r1_a, r1_ages, 1, lf_main, session)
        raw_r2 = _fetch_trip_page(city_id, checkin_iso, checkout_iso, r2_a, r2_ages, 1, lf_main, session)
        map_r1 = {}
        for raw in raw_r1:
            h1 = _parse_trip_hotel_card(raw, resort_name, city_id, checkin_iso, checkout_iso, nights, 1, meal_main)
            if h1 and h1["rooms_actual"] == 1:
                prev = map_r1.get(h1["hotel_id"])
                if not prev or h1["hotel_price_rub"] < prev["hotel_price_rub"]:
                    map_r1[h1["hotel_id"]] = h1
        for raw in raw_r2:
            h2 = _parse_trip_hotel_card(raw, resort_name, city_id, checkin_iso, checkout_iso, nights, 1, meal_main)
            if not h2 or h2["rooms_actual"] != 1:
                continue
            h1 = map_r1.get(h2["hotel_id"])
            if not h1:
                continue
            total_2r = h1["hotel_price_rub"] + h2["hotel_price_rub"]
            k = (h1["hotel_id"], h1["meal_type"], "split")
            if k in seen_2r:
                continue
            seen_2r.add(k)
            merged = dict(h1)
            merged["country"] = country
            merged["arrival_airport"] = airport_iata
            merged["rooms_config"] = "2 номера"
            merged["hotel_price_rub"] = total_2r
            merged["trip_url_room1"] = build_trip_hotel_url(
                h1["hotel_id"], city_id, checkin_iso, checkout_iso, r1_a, r1_ages, rooms=1,
                with_breakfast=(h1["meal_type"] != "RO")
            )
            merged["trip_url_room2"] = build_trip_hotel_url(
                h1["hotel_id"], city_id, checkin_iso, checkout_iso, r2_a, r2_ages, rooms=1,
                with_breakfast=(h2["meal_type"] != "RO")
            )
            merged["hotel_breakdown"] = (
                f"№1 ({fmt_rub(h1['hotel_price_rub'])}) + №2 ({fmt_rub(h2['hotel_price_rub'])}) = {fmt_rub(total_2r)}"
            )
            candidates.append(merged)

    # Применяем фильтры отелей и рассчитываем дорожное расстояние OSRM для прошедших
    filtered = []
    for h in candidates:
        if not _passes_hotel_filters(h, country_filter, settings):
            continue
        road_km, road_h, road_src = get_road_distance(
            airport_iata, h.get("lat"), h.get("lon"), resort_name=resort_name, session=session
        )
        if road_km is not None and road_km > max_road_km:
            continue
        h["road_km"] = road_km
        h["road_hours"] = road_h
        h["road_source"] = road_src
        h["total_price_rub"] = h["hotel_price_rub"]
        h["price_breakdown"] = f"Отель ({h['rooms_config']}): {h['hotel_breakdown']}"
        filtered.append(h)

    # Оставляем лучшую цену на каждый hotel_id + rooms_config
    best_by_key = {}
    for h in filtered:
        bk = (h["hotel_id"], h["rooms_config"])
        if bk not in best_by_key or h["hotel_price_rub"] < best_by_key[bk]["hotel_price_rub"]:
            best_by_key[bk] = h

    out = sorted(best_by_key.values(), key=lambda x: x["hotel_price_rub"])
    return out


def collect_hotels_and_combos(settings, flights_by_country):
    """Собирает отели Trip.com (синхронизированные по датам с рейсами) и формирует группы:
    5 самых выгодных городов вылета × по 3 лучших варианта в каждом (combo и flights),
    а для hotels — до 5 курортов × по 3 лучших отеля.
    """
    countries = settings.get("countries") or C.COUNTRIES_ORDER
    cf_map = settings.get("country_filters") or {}
    max_road_km = float(settings.get("max_airport_road_km", 400) or 400)
    top_cities = max(1, int(settings.get("top_cities_per_country", 5) or 5))
    top_per_city = max(1, int(settings.get("top_per_city", settings.get("top_n", 3)) or 3))

    d_from = C.parse_ddmmyyyy(settings["date_from"])
    n_from = int(settings["nights_from"])
    n_to = int(settings["nights_to"])
    default_ci = (d_from + timedelta(days=1)).isoformat()
    default_co = (d_from + timedelta(days=1 + (n_from + n_to) // 2)).isoformat()

    # Формируем список задач на сбор отелей Trip.com:
    # для каждого активного аэропорта и каждого доступного курорта (<= max_road_km)
    # берём точные даты (checkin, checkout) от лучших рейсов в этот аэропорт (до 2 разных пар дат)
    hotel_tasks = []
    seen_task = set()

    for cn in countries:
        cf = cf_map.get(cn) or {}
        allowed_aps = cf.get("airports") or list((C.ARRIVAL_AIRPORTS.get(cn) or {}).keys())
        flights = flights_by_country.get(cn) or []

        # Подбираем лучшие даты по каждому аэропорту из реальных найденных рейсов
        dates_by_ap = {}
        for f in flights:
            ap = f["arrival_airport"]
            pair = (f["checkin_date"], f["checkout_date"])
            arr = dates_by_ap.setdefault(ap, [])
            if pair not in arr and len(arr) < 2:
                arr.append(pair)

        for resort_name, rmeta in C.RESORTS.items():
            if rmeta["country"] != cn:
                continue
            for ap in rmeta["airports"]:
                if ap not in allowed_aps:
                    continue
                # Быстрая предварительная проверка по road_fallback (с запасом 30 км, точная проверка — по координатам отеля!)
                fb_km = (rmeta.get("road_fallback") or {}).get(ap, (0, 0))[0]
                if fb_km > max_road_km + 30:
                    continue
                date_pairs = dates_by_ap.get(ap) or [(default_ci, default_co)]
                for ci, co in date_pairs:
                    tk = (resort_name, ap, ci, co)
                    if tk not in seen_task:
                        seen_task.add(tk)
                        hotel_tasks.append((cn, resort_name, ap, ci, co, cf))

    print(f"[Trip.com] Поиск отелей: {len(hotel_tasks)} курортных срезов (лимит дороги: {int(max_road_km)} км, пляж <= {settings.get('max_beach_m', 1000)} м)")
    hotels_by_country = {cn: [] for cn in countries}
    session = requests.Session()
    max_workers = max(2, min(6, int(settings.get("max_workers", 5))))

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {
            ex.submit(_collect_resort_hotels, res, ap, ci, co, settings, cf, session): (cn, res, ap, ci, co)
            for (cn, res, ap, ci, co, cf) in hotel_tasks
        }
        for fut in concurrent.futures.as_completed(futs):
            cn, res, ap, ci, co = futs[fut]
            try:
                items = fut.result()
                hotels_by_country[cn].extend(items)
            except Exception as e:
                print(f"  [Trip.com] Ошибка {res} ({ap} {ci}..{co}): {e}")

    a1, ages1 = C.parse_family_spec(settings.get("family_1room", "2:7,13,15"))
    r1_a, r1_ages = C.parse_family_spec(settings.get("family_room1", "1:7,13"))
    r2_a, r2_ages = C.parse_family_spec(settings.get("family_room2", "1:15"))

    # Собираем итоговую структуру по каждой стране: combo, flights, hotels
    countries_out = {}
    for cn in countries:
        all_flights = flights_by_country.get(cn) or []
        all_hotels = hotels_by_country.get(cn) or []
        print(f"  [Trip.com] {cn}: прошло фильтры {len(all_hotels)} отельных предложений")

        # Группируем все найденные рейсы по городу вылета (сохраняя приоритет единого билета)
        prefer_single = bool(settings.get("prefer_single_ticket", True))
        if prefer_single:
            ordered_flights = sorted(all_flights, key=lambda x: (
                x["flight_price_rub"] + (0 if x.get("is_roundtrip_ticket", True) else 8000) + x["stops"] * 3000,
                x["flight_price_rub"],
            ))
        else:
            ordered_flights = sorted(all_flights, key=lambda x: (x["flight_price_rub"], x["stops"]))
        flights_by_city = {}
        for f in ordered_flights:
            flights_by_city.setdefault(f["departure_city"], []).append(f)

        # 1) Авиа отдельно: 5 самых выгодных городов × по 3 лучших рейса в каждом
        city_flight_groups = []
        for city_name, c_flights in flights_by_city.items():
            picked = []
            seen_fl = set()
            for f in c_flights:
                fk = (f["origin_iata"], f["arrival_airport"], f["depart_date"], f["return_date"])
                if fk in seen_fl:
                    continue
                seen_fl.add(fk)
                picked.append(dict(f))
                if len(picked) >= top_per_city:
                    break
            if picked:
                city_flight_groups.append((picked[0]["flight_price_rub"], city_name, picked))
        city_flight_groups.sort(key=lambda x: x[0])

        top_flights = []
        for c_idx, (_, _, picked) in enumerate(city_flight_groups[:top_cities], start=1):
            for r_idx, f_copy in enumerate(picked, start=1):
                f_copy["city_rank"] = c_idx
                f_copy["rank_in_city"] = r_idx
                f_copy["rank"] = len(top_flights) + 1
                f_copy["record_type"] = "flight"
                top_flights.append(f_copy)

        # 2) Отели отдельно: до 5 самых выгодных курортов × по 3 лучших отеля в каждом
        hotels_by_resort = {}
        for h in sorted(all_hotels, key=lambda x: x["hotel_price_rub"]):
            hotels_by_resort.setdefault(h["resort"], []).append(h)

        resort_hotel_groups = []
        for res_name, r_hotels in hotels_by_resort.items():
            picked_h = []
            seen_ht = set()
            for h in r_hotels:
                if h["hotel_id"] in seen_ht:
                    continue
                seen_ht.add(h["hotel_id"])
                picked_h.append(dict(h))
                if len(picked_h) >= top_per_city:
                    break
            if picked_h:
                resort_hotel_groups.append((picked_h[0]["hotel_price_rub"], res_name, picked_h))
        resort_hotel_groups.sort(key=lambda x: x[0])

        top_hotels = []
        for g_idx, (_, _, picked_h) in enumerate(resort_hotel_groups[:top_cities], start=1):
            for r_idx, h_copy in enumerate(picked_h, start=1):
                h_copy["city_rank"] = g_idx
                h_copy["rank_in_city"] = r_idx
                h_copy["rank"] = len(top_hotels) + 1
                h_copy["record_type"] = "hotel"
                top_hotels.append(h_copy)

        # 3) Сборка Сборных вариантов (Авиа + Отель): 5 самых выгодных городов × по 3 лучших комбо в каждом
        hotels_exact = {}
        hotels_by_ap = {}
        for h in all_hotels:
            hotels_exact.setdefault((h["arrival_airport"], h["checkin_date"], h["checkout_date"]), []).append(h)
            hotels_by_ap.setdefault(h["arrival_airport"], []).append(h)

        city_combo_groups = []
        for city_name, c_flights in flights_by_city.items():
            city_pool = []
            # Берём до 10 лучших рейсов этого города + до 4 проверенных прямых (чтобы реальные прямые рейсы всегда попадали в подборку!)
            city_fl_sample = list(c_flights[:10])
            seen_fl_s = {(f["arrival_airport"], f["depart_date"], f["return_date"], f["stops"]) for f in city_fl_sample}
            for f in c_flights:
                if f.get("direct_verified"):
                    fk = (f["arrival_airport"], f["depart_date"], f["return_date"], f["stops"])
                    if fk not in seen_fl_s:
                        seen_fl_s.add(fk)
                        city_fl_sample.append(f)
                        if len(city_fl_sample) >= 14:
                            break
            for f in city_fl_sample:
                ap = f["arrival_airport"]
                exact_list = hotels_exact.get((ap, f["checkin_date"], f["checkout_date"])) or []
                matched_hotels = exact_list[:15]
                dates_exact = True

                if not matched_hotels:
                    fallback_list = hotels_by_ap.get(ap) or []
                    matched_hotels = sorted(fallback_list, key=lambda x: x["hotel_price_rub"])[:8]
                    dates_exact = False

                for h in matched_hotels:
                    h_price = h["hotel_price_rub"]
                    if not dates_exact and h["nights"] > 0 and h["nights"] != f["nights"]:
                        h_price = int(round(h["hotel_price_rub"] * (f["nights"] / h["nights"])))
                    total = f["flight_price_rub"] + h_price

                    wb = h["meal_type"] != "RO"
                    if h["rooms_config"] == "2 номера":
                        u1 = build_trip_hotel_url(h["hotel_id"], h["trip_city_id"], f["checkin_date"], f["checkout_date"], r1_a, r1_ages, 1, wb)
                        u2 = build_trip_hotel_url(h["hotel_id"], h["trip_city_id"], f["checkin_date"], f["checkout_date"], r2_a, r2_ages, 1, wb)
                    else:
                        u1 = build_trip_hotel_url(h["hotel_id"], h["trip_city_id"], f["checkin_date"], f["checkout_date"], a1, ages1, 1, wb)
                        u2 = ""

                    city_pool.append({
                        "record_type": "combo",
                        "country": cn,
                        "departure_city": f["departure_city"],
                        "origin_iata": f["origin_iata"],
                        "arrival_airport": ap,
                        "arrival_airport_name": f["arrival_airport_name"],
                        "resort": h["resort"],
                        "depart_date": f["depart_date"],
                        "return_date": f["return_date"],
                        "checkin_date": f["checkin_date"],
                        "checkout_date": f["checkout_date"],
                        "nights": f["nights"],
                        "rooms_config": h["rooms_config"],
                        "total_price_rub": total,
                        "flight_price_rub": f["flight_price_rub"],
                        "hotel_price_rub": h_price,
                        "price_1adult_rub": f["price_1adult_rub"],
                        "base_5pax_rub": f.get("base_5pax_rub"),
                        "baggage_pieces": f.get("baggage_pieces", 2),
                        "baggage_extra_rub": f.get("baggage_extra_rub", 0),
                        "group_markup_pct": f.get("group_markup_pct", 20),
                        "is_roundtrip_ticket": f.get("is_roundtrip_ticket", True),
                        "direct_verified": bool(f.get("direct_verified")),
                        "price_breakdown": f"Авиа {fmt_rub(f['flight_price_rub'])} + Отель {fmt_rub(h_price)} = {fmt_rub(total)}",
                        "flight_breakdown": f["flight_breakdown"],
                        "hotel_breakdown": h["hotel_breakdown"],
                        "dates_exact": dates_exact,
                        "stops": f["stops"],
                        "total_transfers": f["total_transfers"],
                        "airlines": f["airlines"],
                        "baggage": f["baggage"],
                        "segments": f["segments"],
                        "hotel_id": h["hotel_id"],
                        "hotel_name": h["hotel_name"],
                        "hotel_stars": h["hotel_stars"],
                        "hotel_rating": h["hotel_rating"],
                        "is_new_hotel": h["is_new_hotel"],
                        "reviews_text": h["reviews_text"],
                        "room_name": h["room_name"],
                        "meal_type": h["meal_type"],
                        "beach_distance_m": h["beach_distance_m"],
                        "has_shuttle": h["has_shuttle"],
                        "beach_label": h["beach_label"],
                        "beach_quote": h["beach_quote"],
                        "road_km": h["road_km"],
                        "road_hours": h["road_hours"],
                        "road_source": h["road_source"],
                        "aviasales_url": f["aviasales_url"],
                        "aviasales_url_bag": f.get("aviasales_url_bag", ""),
                        "aviasales_url_nobag": f.get("aviasales_url_nobag", ""),
                        "trip_url_room1": u1,
                        "trip_url_room2": u2,
                        "maps_url": h["maps_url"],
                    })

            if not city_pool:
                continue

            city_pool.sort(key=lambda x: (x["total_price_rub"], not x["dates_exact"], x["stops"]))
            picked_cb = []
            seen_cb = set()
            for c in city_pool:
                if c["hotel_id"] in seen_cb:
                    continue
                seen_cb.add(c["hotel_id"])
                picked_cb.append(c)
                if len(picked_cb) >= top_per_city:
                    break
            if len(picked_cb) < top_per_city:
                seen_cb2 = {(c["hotel_id"], c["depart_date"]) for c in picked_cb}
                for c in city_pool:
                    ck2 = (c["hotel_id"], c["depart_date"])
                    if ck2 in seen_cb2:
                        continue
                    seen_cb2.add(ck2)
                    picked_cb.append(c)
                    if len(picked_cb) >= top_per_city:
                        break
            # Если среди топ-3 города нет ни одного проверенного прямого рейса, добавляем лучший прямой вариант!
            if not any(c.get("direct_verified") for c in picked_cb):
                best_dir_cb = next((c for c in city_pool if c.get("direct_verified")), None)
                if best_dir_cb:
                    picked_cb.append(best_dir_cb)
            if picked_cb:
                city_combo_groups.append((picked_cb[0]["total_price_rub"], city_name, picked_cb))

        city_combo_groups.sort(key=lambda x: x[0])
        top_combos = []
        for c_idx, (_, _, picked_cb) in enumerate(city_combo_groups[:top_cities], start=1):
            for r_idx, c in enumerate(picked_cb, start=1):
                c["city_rank"] = c_idx
                c["rank_in_city"] = r_idx
                c["rank"] = len(top_combos) + 1
                top_combos.append(c)

        countries_out[cn] = {
            "combo": top_combos,
            "flights": top_flights,
            "hotels": top_hotels,
        }

    return countries_out


# ---------------------------------------------------------------------------
# Сохранение истории (JSON + CSV) и запуск сборки PWA
# ---------------------------------------------------------------------------

def save_history(run_record):
    os.makedirs(C.DATA_DIR, exist_ok=True)
    json_path = os.path.join(C.DATA_DIR, "history.json")
    csv_path = os.path.join(C.DATA_DIR, "history.csv")

    db = {"runs": []}
    if os.path.exists(json_path):
        try:
            with open(json_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("runs"), list):
                db = loaded
        except Exception:
            pass

    db["runs"].append(run_record)
    # Храним до 90 последних замеров: ~300 КБ на замер, при 360 файл превысил бы
    # лимит GitHub в 100 МБ и push данных начал бы падать.
    if len(db["runs"]) > 90:
        db["runs"] = db["runs"][-90:]

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

    file_exists = os.path.exists(csv_path) and os.path.getsize(csv_path) > 0
    with open(csv_path, "a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=C.HISTORY_COLUMNS)
        if not file_exists:
            writer.writeheader()
        ts = run_record["timestamp_msk"]
        usd = run_record.get("usd_rub")
        kzt = run_record.get("kzt_rub")
        for cn, bucket in (run_record.get("countries") or {}).items():
            for rtype in ("combo", "flights", "hotels"):
                for item in (bucket.get(rtype) or []):
                    writer.writerow({
                        "timestamp_msk": ts,
                        "country": cn,
                        "record_type": rtype,
                        "rank": item.get("rank"),
                        "departure_city": item.get("departure_city", ""),
                        "origin_iata": item.get("origin_iata", ""),
                        "arrival_airport": item.get("arrival_airport", ""),
                        "resort": item.get("resort", ""),
                        "depart_date": item.get("depart_date", ""),
                        "return_date": item.get("return_date", ""),
                        "checkin_date": item.get("checkin_date", ""),
                        "checkout_date": item.get("checkout_date", ""),
                        "nights": item.get("nights", ""),
                        "rooms_config": item.get("rooms_config", ""),
                        "total_price_rub": item.get("total_price_rub", ""),
                        "flight_price_rub": item.get("flight_price_rub", ""),
                        "hotel_price_rub": item.get("hotel_price_rub", ""),
                        "usd_rub_rate": usd,
                        "kzt_rub_rate": kzt,
                        "stops": item.get("stops", ""),
                        "airlines": item.get("airlines", ""),
                        "baggage": item.get("baggage", ""),
                        "hotel_name": item.get("hotel_name", ""),
                        "hotel_stars": item.get("hotel_stars", ""),
                        "hotel_rating": item.get("hotel_rating", ""),
                        "is_new_hotel": item.get("is_new_hotel", ""),
                        "meal_type": item.get("meal_type", ""),
                        "beach_distance_m": item.get("beach_distance_m", ""),
                        "has_shuttle": item.get("has_shuttle", ""),
                        "road_km": item.get("road_km", ""),
                        "road_hours": item.get("road_hours", ""),
                        "aviasales_url": item.get("aviasales_url", ""),
                        "trip_url_room1": item.get("trip_url_room1", ""),
                        "trip_url_room2": item.get("trip_url_room2", ""),
                        "maps_url": item.get("maps_url", ""),
                    })

    print(f"[History] Сохранено в {json_path} (всего замеров: {len(db['runs'])}) и {csv_path}")


def main():
    t0 = time.time()
    settings = C.load_settings()

    # Поддержка быстрого локального теста через AVIASALES_TEST_CITIES=Екатеринбург,Казань
    test_cities = os.environ.get("AVIASALES_TEST_CITIES", "").strip()
    if test_cities:
        settings["departure_cities"] = [
            C.resolve_city_name(x) for x in test_cities.split(",") if C.resolve_city_name(x)
        ]
        print(f"[TEST MODE] Ограничение городов вылета: {settings['departure_cities']}")

    now_msk = datetime.now(ZoneInfo("Europe/Moscow"))
    ts_msk = now_msk.strftime("%Y-%m-%d %H:%M")

    print(f"=== Старт мониторинга «Авиасейлс-В» ({ts_msk} МСК) ===")
    usd_rub, kzt_rub = fetch_cbr_rates()
    print(f"[CBR] USD/RUB = {usd_rub}, KZT/RUB = {kzt_rub}")

    flights_by_country = collect_flights(settings)
    countries_out = collect_hotels_and_combos(settings, flights_by_country)

    run_record = {
        "timestamp_msk": ts_msk,
        "usd_rub": usd_rub,
        "kzt_rub": kzt_rub,
        "settings_snapshot": {
            "date_from": settings["date_from"],
            "date_to": settings["date_to"],
            "nights_from": settings["nights_from"],
            "nights_to": settings["nights_to"],
            "family_1room": settings.get("family_1room", ""),
            "max_airport_road_km": settings["max_airport_road_km"],
            "max_beach_m": settings["max_beach_m"],
            "departure_cities_count": len(settings["departure_cities"]),
        },
        "countries": countries_out,
    }

    save_history(run_record)

    # Сводка в лог
    print("\n=== Итоги замера «Авиасейлс-В» ===")
    for cn in (settings.get("countries") or C.COUNTRIES_ORDER):
        b = countries_out.get(cn) or {}
        c0 = (b.get("combo") or [None])[0]
        f0 = (b.get("flights") or [None])[0]
        h0 = (b.get("hotels") or [None])[0]
        print(
            f"  {cn:8s} | Комбо: {fmt_rub(c0['total_price_rub']) if c0 else '—':>12s} "
            f"| Авиа: {fmt_rub(f0['flight_price_rub']) if f0 else '—':>12s} "
            f"| Отель: {fmt_rub(h0['hotel_price_rub']) if h0 else '—':>12s}"
        )

    # Пересборка PWA-сайта
    try:
        import build_site
        build_site.main()
    except Exception as e:
        print(f"[build_site] Ошибка генерации сайта: {e}")

    # Пересборка объединённого приложения «Тур+Авиа-В» (в отдельном процессе, чтобы не конфликтовал config.py)
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    combo_builder = os.path.join(repo_root, "combo", "build_combo.py")
    if os.path.exists(combo_builder):
        try:
            import subprocess
            subprocess.run([sys.executable, combo_builder], check=False)
        except Exception as e:
            print(f"[build_combo] Ошибка генерации объединённого сайта: {e}")

    print(f"=== Завершено за {round(time.time() - t0, 1)} сек ===")


if __name__ == "__main__":
    main()
