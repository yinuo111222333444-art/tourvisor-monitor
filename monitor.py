"""Автономный мониторинг цен на туры через API Tourvisor (tourvisor.ru).

Сбор по 8 городам вылета (РФ + Казахстан с конвертацией KZT -> RUB по курсу ЦБ РФ),
строгие фильтры по странам, полноценный polling перелётов для финалистов,
проверка реального пляжа/шаттла по полной карточке отеля, сохранение в
data/history.json и data/history.csv, генерация мобильного дашборда docs/.
"""
import argparse
import csv
import html
import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import requests

import config as C


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


class Net:
    """HTTP-клиент с пулом потоков, паузами между стартами, ретраями и backoff при 429/403/401.
    Разделяет лимитер стартов modsearch.php (tourvisor.ru) и опроса результатов (search3.tourvisor.ru),
    чтобы временный 401 cooldown на modsearch.php не тормозил уже запущенные поиски.
    HTTPS_PROXY / HTTP_PROXY подхватываются библиотекой requests автоматически."""

    def __init__(self, workers=6, delay=0.6, search_delay=2.2):
        self.limit = max(1, int(workers))
        self.delay = max(0.1, float(delay))
        self.search_delay = max(self.delay, float(search_delay))
        self.active = 0
        self.next_ts = 0.0
        self.next_search_ts = 0.0
        self.cond = threading.Condition()
        self.lock = threading.Lock()
        self.search_lock = threading.Lock()
        self.local = threading.local()
        self.blocks = 0

    def _session(self):
        if not hasattr(self.local, "session"):
            s = requests.Session()
            s.headers.update(C.HTTP_HEADERS)
            self.local.session = s
        return self.local.session

    def _reset_session(self):
        if hasattr(self.local, "session"):
            try:
                self.local.session.close()
            except Exception:
                pass
            del self.local.session

    def _throttle(self, status_code, is_search=False):
        with self.lock:
            self.blocks += 1
        if is_search and status_code == 401:
            # Tourvisor включает ~30-45с окно cooldown на modsearch.php — ставим общую паузу только на новые поиски
            with self.search_lock:
                self.search_delay = min(self.search_delay * 1.3, 5.5)
                cooldown_until = time.time() + 35.0
                if cooldown_until > self.next_search_ts:
                    self.next_search_ts = cooldown_until
            log(f"!! HTTP 401 (modsearch): общая пауза 35с на старт поисков, шаг={self.search_delay:.1f}с")
            return
        with self.cond:
            self.limit = max(2, self.limit // 2)
            self.cond.notify_all()
        with self.lock:
            self.delay = min(self.delay * 1.5, 3.0)
        log(f"!! HTTP {status_code}: замедляемся (потоков={self.limit}, пауза={self.delay:.1f}с)")

    def get_json(self, url, params=None, tries=5, timeout=30, is_search=False):
        last_err = None
        for attempt in range(tries):
            code = 0
            resp = None
            if is_search:
                with self.search_lock:
                    now = time.time()
                    slot = max(now, self.next_search_ts)
                    self.next_search_ts = slot + self.search_delay
                wait_s = slot - now
                if wait_s > 0:
                    time.sleep(wait_s)

            with self.cond:
                while self.active >= self.limit:
                    self.cond.wait()
                self.active += 1
            try:
                with self.lock:
                    now = time.time()
                    slot = max(now, self.next_ts)
                    self.next_ts = slot + self.delay
                wait_s = slot - now
                if wait_s > 0:
                    time.sleep(wait_s)
                resp = self._session().get(url, params=params, timeout=timeout)
                code = resp.status_code
            except requests.RequestException as exc:
                last_err = exc
            finally:
                with self.cond:
                    self.active -= 1
                    self.cond.notify_all()

            if code == 200 and resp is not None:
                try:
                    return resp.json()
                except ValueError as exc:
                    last_err = exc
            elif code in (401, 429, 403):
                self._reset_session()
                self._throttle(code, is_search=is_search)
                last_err = RuntimeError(f"HTTP {code}")
                if not (is_search and code == 401):
                    time.sleep(min(30.0, 2 ** attempt + random.uniform(0.5, 1.5)))
                continue
            elif code:
                last_err = RuntimeError(f"HTTP {code}")

            backoff = min(25.0, (2 ** attempt) + random.uniform(0.3, 1.0))
            time.sleep(backoff)
        raise RuntimeError(f"GET не удался ({url}): {last_err}")


def fetch_cbr_rates(net):
    """Загружает актуальные курсы ЦБ РФ (USD, EUR, KZT и остальные валюты)."""
    try:
        data = net.get_json(C.CBR_URL, tries=4, timeout=20)
        val = data["Valute"]
        out = {"RUB": 1.0}
        for code, info in val.items():
            try:
                rate = float(info["Value"]) / float(info["Nominal"])
                out[code.upper()] = round(rate, 4 if rate >= 1 else 6)
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        return out
    except Exception as exc:
        log("Предупреждение: курсы ЦБ недоступны:", exc)
        return {"RUB": 1.0}


def to_rub(price, currency, rates):
    """Конвертирует цену в рубли по курсу ЦБ РФ без повторной конвертации RUB."""
    cur = (currency or "RUB").upper().strip()
    if cur in ("RUB", "RUR"):
        return round(float(price))
    if cur not in rates:
        raise ValueError(f"Нет курса ЦБ для валюты {cur}")
    return round(float(price) * float(rates[cur]))


def fmt_int(n):
    return f"{int(round(n)):,}".replace(",", " ")


def clean_html(raw):
    """Преобразует HTML-описание Tourvisor (<UL><LI>...) в читаемый текст."""
    if not raw:
        return ""
    txt = str(raw)
    txt = re.sub(r"</\s*li\s*>", "; ", txt, flags=re.I)
    txt = re.sub(r"<\s*br\s*/?>", "; ", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s*;\s*(?:;\s*)+", "; ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" ;,.")
    return txt


def run_search(net, dep_id, cnt_id, adults, ages, meal_code, d1, d2, n1, n2,
               min_stars=0, region_ids=None):
    """Выполняет поиск туров в Tourvisor и дожидается завершения выдачи."""
    params = {
        "departure": dep_id,
        "country": cnt_id,
        "datefrom": d1,
        "dateto": d2,
        "nightsfrom": n1,
        "nightsto": n2,
        "adults": adults,
        "child": len(ages),
        "meal": meal_code,
        "format": "json",
        "pricetype": 0,
        "currency": 0,
    }
    for idx, age in enumerate(ages, 1):
        params[f"childage{idx}"] = age
    if min_stars and int(min_stars) > 0:
        params["stars"] = int(min_stars)
    if region_ids:
        params["regions"] = ",".join(str(r) for r in region_ids)

    start_resp = net.get_json(C.TV_SEARCH_URL, params=params, tries=4, is_search=True)
    res = start_resp.get("result") or {}
    rid = res.get("requestid")
    if not rid:
        raise RuntimeError(f"modsearch не вернул requestid: {str(start_resp)[:200]}")
    currency = (res.get("currency") or "RUB").upper()

    data = {}
    for _ in range(36):
        time.sleep(2.5)
        poll = net.get_json(
            C.TV_RESULT_URL,
            params={
                "requestid": rid,
                "lastblock": 0,
                "referrer": "tourvisor.ru",
                "format": "json",
            },
        )
        data = poll.get("data") or {}
        if (data.get("status") or {}).get("finished"):
            break

    dec = data.get("decode") or {}
    hotels_dec = dec.get("hotels") or {}
    meals_dec = dec.get("meal") or {}
    ops = {int(o["id"]): o["name"] for o in (data.get("operators") or [])}

    tours = []
    for block in data.get("block") or []:
        for h in block.get("hotel") or []:
            hid = int(h["id"])
            hi = hotels_dec.get(str(hid)) or {}
            try:
                stars = int(hi.get("stars") or 0)
            except (TypeError, ValueError):
                stars = 0
            try:
                rating = float(str(hi.get("rating") or 0).replace(",", "."))
            except (TypeError, ValueError):
                rating = 0.0
            try:
                reg_id = int(hi.get("regioncode") or 0)
            except (TypeError, ValueError):
                reg_id = 0
            sea_raw = hi.get("seadistance")
            try:
                sea_m = int(sea_raw) if sea_raw not in (None, "") else None
            except (TypeError, ValueError):
                sea_m = None
            lat = hi.get("lat")
            lng = hi.get("lng")
            region_name = (hi.get("region") or "").strip()
            subregion_name = (hi.get("subregion") or "").strip()
            short_desc = clean_html(hi.get("desc") or "")

            for t in h.get("tour") or []:
                m_info = meals_dec.get(str(t.get("ml"))) or {}
                ourid = int(m_info.get("ourid") or t.get("mf") or 0)
                meal_code_str = C.MEAL_BY_OURID.get(ourid)
                meal_name = (m_info.get("name") or "").lower()
                tours.append({
                    "hotel_id": hid,
                    "hotel": (hi.get("name") or "").strip(),
                    "stars": stars,
                    "rating": rating,
                    "region_id": reg_id,
                    "region": region_name,
                    "subregion": subregion_name,
                    "sea": sea_m,
                    "desc": short_desc,
                    "lat": float(lat) if lat not in (None, "", 0, "0") else None,
                    "lng": float(lng) if lng not in (None, "", 0, "0") else None,
                    "meal": meal_code_str,
                    "soft": "soft" in meal_name,
                    "dt": t["dt"],
                    "nt": int(t["nt"]),
                    "op": ops.get(int(t["op"]), str(t["op"])),
                    "price": float(t["pr"]),
                    "cur": currency,
                    "tid": str(t["id"]),
                    "regular": int(t.get("reg") or 0),
                })
    return tours


def build_tv_url(dep_id, cnt_id, dt_iso, nights, comp, hotel_id, date_pad_days=1):
    """Формирует рабочую ссылку на tourvisor.ru/search.php с GDS/регулярными рейсами,
    всеми возрастами детей и допуском ±1 день для ночных перелётов в Азию."""
    adults, ages = comp
    dt_obj = datetime.strptime(dt_iso, "%Y-%m-%d")
    d_from = (dt_obj - timedelta(days=date_pad_days)).strftime("%d.%m.%Y")
    d_to = (dt_obj + timedelta(days=date_pad_days)).strftime("%d.%m.%Y")
    url = (
        f"https://tourvisor.ru/search.php?ts_dosearch=1"
        f"&s_flyfrom={dep_id}&s_country={cnt_id}"
        f"&s_j_date_from={d_from}&s_j_date_to={d_to}"
        f"&s_nights_from={nights}&s_nights_to={nights}"
        f"&s_adults={adults}&s_child={len(ages)}"
        f"&x_hotel_codes={hotel_id}"
        f"&s_regular=2&s_directflight=0"
    )
    for idx, age in enumerate(ages, 1):
        url += f"&child_age_{idx}={age}"
    return url


def build_maps_url(lat, lng, hotel_name, resort, country):
    if lat is not None and lng is not None:
        return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lng:.6f}"
    q = quote_plus(f"{hotel_name} {resort} {country}".strip())
    return f"https://www.google.com/maps/search/?api=1&query={q}"


# Маркеры удалённого пляжа / шаттла / автобуса
SHUTTLE_STRONG_RE = re.compile(
    r"(?:шаттл|shuttle|автобус\s+(?:до|на|к)\s+пляж|трансфер\s+(?:на|до|к)\s+пляж"
    r"|подвоз|возят\s+(?:на|до|к)\s+пляж|бесплатн\w*\s+автобус)",
    re.I,
)
SHUTTLE_BEACH_RE = re.compile(
    r"(?:автобус|шаттл|shuttle|трансфер|подвоз|возят|\d+\s*мин\w*\s+езды|на\s+автобусе|курсирует)",
    re.I,
)
KM_FROM_BEACH_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*км\s*(?:от|до)\s*(?:пляж|мор|отел)",
    re.I,
)
KM_IN_BEACH_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*км", re.I)
M_IN_BEACH_RE = re.compile(
    r"(?:в\s+|до\s+пляжа\s+|до\s+моря\s+|расстояние[^0-9]{0,20})(\d[\d\s]{1,5})\s*м(?:\b|[\s.,;)])"
    r"|(\d[\d\s]{1,5})\s*м\s*(?:от|до)\s*(?:пляж|мор|отел)",
    re.I,
)
LINE2_RE = re.compile(
    r"(?:2-?я\s+(?:береговая\s+)?линия|3-?я\s+(?:береговая\s+)?линия|"
    r"вторая\s+линия|третья\s+линия|через\s+дорогу|across\s+the\s+road|"
    r"подземн\w*\s+переход|тоннел\w*|туннел\w*|underpass)",
    re.I,
)


def _extract_quote(texts, match_re=None, max_len=150):
    """Извлекает короткую цитату из описания пляжа/отеля (приоритет — фраза с маркером)."""
    for txt in texts:
        if not txt:
            continue
        parts = [p.strip() for p in re.split(r"[;.\n]+", txt) if p.strip()]
        if match_re:
            for p in parts:
                if match_re.search(p):
                    return p[:max_len] + ("…" if len(p) > max_len else "")
    for txt in texts:
        if txt:
            return txt[:max_len] + ("…" if len(txt) > max_len else "")
    return ""


def _parse_beach_meters_from_text(beach_clean, all_text):
    """Извлекает реальное расстояние до пляжа в метрах из текста (км и м), игнорируя площадь м² и длину пирса."""
    max_m = 0
    for rx, src in ((KM_IN_BEACH_RE, beach_clean), (KM_FROM_BEACH_RE, all_text)):
        for m in rx.finditer(src):
            ctx = src[max(0, m.start() - 30):min(len(src), m.end() + 25)].lower()
            if "аэропорт" in ctx or "центр" in ctx or "город" in ctx:
                continue
            val = int(round(float(m.group(1).replace(",", ".")) * 1000))
            if 100 <= val <= 50000 and val > max_m:
                max_m = val

    for src in (beach_clean, all_text):
        for m in M_IN_BEACH_RE.finditer(src):
            raw_num = (m.group(1) or m.group(2) or "").replace(" ", "")
            if not raw_num.isdigit():
                continue
            ctx = src[max(0, m.start() - 35):min(len(src), m.end() + 25)].lower()
            if any(skip in ctx for skip in ("м²", "м2", "кв.", "пирс", "понтон", "длин", "ширин", "протяж", "аэропорт", "бассейн")):
                continue
            val = int(raw_num)
            if 10 <= val <= 20000 and val > max_m:
                max_m = val
    return max_m


def analyze_beach(sea_m, beach_text, hotel_desc, placement_text, short_desc, max_beach_m=1000):
    """Анализирует реальный пляж по полной карточке отеля и ставит явные метки."""
    beach_clean = clean_html(beach_text)
    desc_clean = clean_html(hotel_desc)
    place_clean = clean_html(placement_text)
    short_clean = clean_html(short_desc)
    all_text = " ; ".join(x for x in (beach_clean, short_clean, desc_clean, place_clean) if x)

    has_bus = bool(
        re.search(r"автобус", beach_clean, re.I)
        or re.search(r"автобус\s+(?:до|на|к)\s+пляж|пляж.{0,40}автобус", all_text, re.I)
    )
    has_shuttle_kw = bool(
        SHUTTLE_BEACH_RE.search(beach_clean)
        or SHUTTLE_STRONG_RE.search(all_text)
    )

    text_m = _parse_beach_meters_from_text(beach_clean, all_text)
    eff_m = max(int(sea_m or 0), text_m)

    limit_m = int(max_beach_m or 1000)
    too_far = limit_m > 0 and eff_m > limit_m
    line2_match = LINE2_RE.search(beach_clean) or LINE2_RE.search(short_clean) or LINE2_RE.search(desc_clean)

    if has_bus or has_shuttle_kw or too_far:
        if has_bus:
            badge = "⚠️ Автобус"
            label = f"⚠️ Автобус до пляжа ({eff_m} м)" if eff_m else "⚠️ Автобус до пляжа"
            q_re = re.compile(r"автобус|шаттл|shuttle|трансфер|км|езды", re.I)
            acc_type = "shuttle"
        elif has_shuttle_kw:
            badge = "🚌 Шаттл"
            label = f"🚌 Шаттл до пляжа ({eff_m} м)" if eff_m else "🚌 Шаттл до пляжа"
            q_re = SHUTTLE_BEACH_RE
            acc_type = "shuttle"
        else:
            km_str = f"{eff_m / 1000:.1f}км".replace(".0", "")
            badge = f"⚠️ {km_str}"
            label = f"⚠️ Удалённый пляж ({km_str})"
            q_re = re.compile(r"км|м\b|пляж|мор", re.I)
            acc_type = "distant"
        quote = _extract_quote([beach_clean, short_clean, desc_clean, place_clean], q_re)
        return {
            "beach_status": "shuttle",
            "beach_access_type": acc_type,
            "has_shuttle": True,
            "beach_badge": badge,
            "beach_label": label,
            "beach_quote": quote,
            "beach_distance_m": eff_m,
        }

    if line2_match:
        kw = line2_match.group(0).lower()
        if any(w in kw for w in ("подзем", "тоннел", "туннел", "underpass")):
            tag = "подз.пер."
            acc_type = "underpass"
        elif "дорог" in kw or "road" in kw:
            tag = "через дор."
            acc_type = "across_road"
        elif "3" in kw or "трет" in kw:
            tag = "3-я л."
            acc_type = "line2"
        else:
            tag = "2-я л."
            acc_type = "line2"
        dist_s = f"{eff_m}м" if eff_m else ""
        badge = f"🏖️ {dist_s}·{tag}" if dist_s else f"🏖️ {tag}"
        quote = _extract_quote([beach_clean, short_clean, desc_clean], LINE2_RE)
        return {
            "beach_status": "line2",
            "beach_access_type": acc_type,
            "has_shuttle": False,
            "beach_badge": badge,
            "beach_label": f"Пляж: {dist_s} ({tag})" if dist_s else f"Пляж ({tag})",
            "beach_quote": quote,
            "beach_distance_m": eff_m,
        }

    dist_s = f"{eff_m}м" if eff_m else "1-я л."
    acc_type = "direct_sand" if (eff_m == 0 or eff_m <= 150) else "walk"
    quote = _extract_quote([beach_clean, short_clean])
    return {
        "beach_status": "ok",
        "beach_access_type": acc_type,
        "has_shuttle": False,
        "beach_badge": f"🏖️ {dist_s}",
        "beach_label": f"Пляж в {eff_m} м" if eff_m else "Первая линия / пляжный отель",
        "beach_quote": quote,
        "beach_distance_m": eff_m,
    }


def fetch_hotel_card(net, tour_id, hotel_cache, hotel_cache_lock):
    """Запрашивает полную карточку отеля и базовые метаданные тура через modact.php."""
    resp = net.get_json(C.TV_ACT_URL, params={"tourid": tour_id, "format": "json"}, tries=4, timeout=30)
    data = resp.get("data") or {}
    hotel = data.get("hotel") or {}
    tour = data.get("tour") or {}
    result = data.get("result") or {}
    hid = str(hotel.get("hotelcode") or "")
    if hid:
        with hotel_cache_lock:
            hotel_cache[hid] = hotel
    return hotel, tour, result


def _parse_utc_dt(point):
    """Парсит дату/время сегмента Tourvisor с учётом часового пояса аэропорта."""
    tm = (point.get("time") or "00:00").split()[0]
    dt_str = f"{point.get('date', '')} {tm}".strip()
    dt_val = datetime.strptime(dt_str, "%d.%m.%Y %H:%M")
    tz = ((point.get("port") or {}).get("timeZone") or "+00:00").strip()
    m = re.match(r"^([+-])(\d{1,2}):(\d{2})$", tz)
    if m:
        sign, hh, mm = m.group(1), int(m.group(2)), int(m.group(3))
        off = timedelta(hours=hh, minutes=mm)
        return dt_val - off if sign == "+" else dt_val + off
    return dt_val


def _format_baggage(segs):
    """Извлекает понятную сводку по багажу из сегментов перелёта и флаг baggage_included."""
    bag_weights = []
    carry_weights = []
    explicit_no_bag = False
    for seg in segs:
        inc = seg.get("isBaggageIncluded")
        w = seg.get("maxWeightBaggageKg") or seg.get("baggage")
        if isinstance(w, (int, float)) and w > 0:
            bag_weights.append(int(round(w)))
        elif isinstance(w, str) and re.search(r"\d", w):
            m = re.search(r"(\d+)", w)
            if m:
                bag_weights.append(int(m.group(1)))
        elif inc is False:
            explicit_no_bag = True

        cw = seg.get("maxWeightCabinBaggageKg") or seg.get("carryOn")
        if isinstance(cw, (int, float)) and cw > 0:
            carry_weights.append(int(round(cw)))
        elif isinstance(cw, str) and re.search(r"\d", cw):
            m = re.search(r"(\d+)", cw)
            if m:
                carry_weights.append(int(m.group(1)))

    if bag_weights:
        base = f"Багаж {min(bag_weights)} кг"
        if carry_weights:
            base += f" + руч. {min(carry_weights)} кг"
        return base, True
    if explicit_no_bag:
        if carry_weights:
            return f"Без багажа (руч. {min(carry_weights)} кг)", False
        return "Без багажа", False
    if carry_weights:
        return f"Руч. {min(carry_weights)} кг (багаж уточнять)", None
    return "Уточнять у оператора", None


def _extract_charge_value(charge_obj, pax_count=1):
    """Извлекает доплату (fuelCharge / regularCharge / additional) с учётом perPerson."""
    if isinstance(charge_obj, dict):
        raw = charge_obj.get("value")
        if raw in (None, "", 0, "0"):
            return 0.0
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return 0.0
        if val <= 0:
            return 0.0
        if charge_obj.get("perPerson"):
            return val * max(1, int(pax_count))
        return val
    if isinstance(charge_obj, (int, float)) and charge_obj > 0:
        return float(charge_obj)
    return 0.0


def _parse_flight_set(fset, pax_count=5, fallback_cleanprice=None):
    """Разбирает комплект рейсов (defaultSet / элемент extraSet) вместе с актуализированной ценой."""
    if not isinstance(fset, dict):
        return None
    if fset.get("isDummy"):
        return None
    fwd = fset.get("forward") or []
    rev = fset.get("reverse") or []
    if not fwd and not rev:
        return None

    all_segs = list(fwd) + list(rev)
    airlines = []
    for seg in all_segs:
        comp = seg.get("company") or {}
        name = (comp.get("name") or comp.get("id") or "").strip()
        if name and name not in airlines:
            airlines.append(name)

    stops_list = []
    layovers = []
    parsed_dirs = {}

    for key, segs in (("forward", fwd), ("reverse", rev)):
        if not segs:
            parsed_dirs[key] = []
            continue
        stops_list.append(max(0, len(segs) - 1))
        leg_lays = []
        for a, b in zip(segs, segs[1:]):
            try:
                hrs = (_parse_utc_dt(b["departure"]) - _parse_utc_dt(a["arrival"])).total_seconds() / 3600.0
                leg_lays.append(max(0.0, hrs))
            except Exception:
                pass
        layovers.append(max(leg_lays) if leg_lays else 0.0)

        leg_list = []
        for seg in segs:
            dep = seg.get("departure") or {}
            arr = seg.get("arrival") or {}
            dp = dep.get("port") or {}
            ap = arr.get("port") or {}
            comp = seg.get("company") or {}
            leg_list.append({
                "dep_date": (dep.get("date") or "")[:5],
                "dep_time": (dep.get("time") or "").split()[0],
                "dep_port": dp.get("id") or "",
                "dep_city": (dp.get("name") or "").split(",")[0],
                "arr_date": (arr.get("date") or "")[:5],
                "arr_time": (arr.get("time") or "").split()[0],
                "arr_port": ap.get("id") or "",
                "arr_city": (ap.get("name") or "").split(",")[0],
                "airline": (comp.get("name") or comp.get("id") or "").strip(),
                "flight_no": (seg.get("number") or "").strip(),
            })
        parsed_dirs[key] = leg_list

    if not stops_list:
        return None

    max_stops = max(stops_list)
    max_lay = round(max(layovers) if layovers else 0.0, 1)

    def dir_summary(legs):
        if not legs:
            return ""
        first, last = legs[0], legs[-1]
        ports = [first["dep_port"]] + [l["arr_port"] for l in legs]
        route = "→".join(p for p in ports if p)
        return f"{first['dep_date']} {first['dep_time']} {route} {last['arr_time']}"

    fwd_sum = dir_summary(parsed_dirs["forward"])
    rev_sum = dir_summary(parsed_dirs["reverse"])
    short_badge = "✈️прям" if max_stops == 0 else f"✈️{max_stops}п·{max_lay:g}ч"

    # Извлекаем актуализированную цену комплекта рейсов + проверяем обязательные сборы
    actual_price = None
    actual_currency = None
    has_orig_currency = False
    pr_obj = fset.get("price")
    if isinstance(pr_obj, dict) and pr_obj.get("value") not in (None, "", 0, "0"):
        try:
            actual_price = float(pr_obj["value"])
            actual_currency = (pr_obj.get("currency") or pr_obj.get("origCurrency") or "RUB").upper()
            has_orig_currency = bool(pr_obj.get("origCurrency"))
        except (TypeError, ValueError):
            actual_price = None
    elif isinstance(pr_obj, (int, float)) and pr_obj > 0:
        actual_price = float(pr_obj)
        actual_currency = "RUB"

    if actual_price is None and fallback_cleanprice:
        actual_price = fallback_cleanprice[0]
        actual_currency = fallback_cleanprice[1]

    # Если топливный/регулярный сбор указан отдельно от cleanprice (не включён в price), добавляем его без двойного счёта
    surcharge = (
        _extract_charge_value(fset.get("fuelCharge"), pax_count)
        + _extract_charge_value(fset.get("regularCharge"), pax_count)
        + _extract_charge_value(fset.get("additional"), pax_count)
    )
    if actual_price is not None and surcharge > 0 and fallback_cleanprice:
        clean_val, clean_cur = fallback_cleanprice
        if clean_cur == actual_currency and abs(actual_price - clean_val) < 1.0:
            actual_price = clean_val + surcharge

    arr_port = (parsed_dirs["forward"][-1]["arr_port"] if parsed_dirs["forward"] else "").upper()
    rev_dep_port = (parsed_dirs["reverse"][0]["dep_port"] if parsed_dirs["reverse"] else "").upper()
    bag_text, bag_inc = _format_baggage(all_segs)
    transit_ports, gulf_ports = _detect_gulf_transit(parsed_dirs, airlines)

    return {
        "stops": max_stops,
        "max_layover_hours": max_lay,
        "airlines": ", ".join(airlines) if airlines else "уточнять",
        "baggage": bag_text,
        "baggage_included": bag_inc,
        "forward_summary": fwd_sum,
        "reverse_summary": rev_sum,
        "flight_summary": f"Туда: {fwd_sum}" + (f" | Обратно: {rev_sum}" if rev_sum else ""),
        "flight_badge": short_badge,
        "segments": parsed_dirs,
        "arr_port": arr_port,
        "rev_dep_port": rev_dep_port,
        "transit_ports": transit_ports,
        "gulf_ports": gulf_ports,
        "has_gulf_transit": bool(gulf_ports),
        "actual_price": actual_price,
        "actual_currency": actual_currency,
        "has_orig_currency": has_orig_currency,
        "flightkey": fset.get("flightkey") or "",
        "is_default": bool(fset.get("isDefault")),
    }


def _detect_gulf_transit(parsed_dirs, airlines):
    """Определяет все промежуточные транзитные аэропорты и проверяет пересадку в Персидском заливе
    (ОАЭ, Доха/Катар, Бахрейн, Кувейт, Оман, Саудовская Аравия и прилегающие хабы)."""
    transit_ports = []
    gulf_hits = []
    for key in ("forward", "reverse"):
        legs = parsed_dirs.get(key) or []
        if len(legs) > 1:
            for leg in legs[:-1]:
                p = (leg.get("arr_port") or "").upper().strip()
                if p and p not in transit_ports:
                    transit_ports.append(p)
            for leg in legs[1:]:
                p = (leg.get("dep_port") or "").upper().strip()
                if p and p not in transit_ports:
                    transit_ports.append(p)
        for leg in legs:
            fn = (leg.get("flight_no") or "").upper().strip()
            code2 = fn[:2]
            if code2 in C.PERSIAN_GULF_AIRLINE_CODES and code2 not in gulf_hits:
                gulf_hits.append(code2)

    for p in transit_ports:
        if p in C.PERSIAN_GULF_TRANSIT_AIRPORTS and p not in gulf_hits:
            gulf_hits.append(p)

    # Проверяем также названия авиакомпаний Персидского залива при наличии пересадок
    if transit_ports:
        al_low = " ".join(airlines or []).lower()
        for mk in C.PERSIAN_GULF_AIRLINE_MARKERS:
            if mk in al_low:
                tag = mk.upper()
                if not gulf_hits:
                    gulf_hits.append(tag)
                break

    return transit_ports, gulf_hits


def _is_gds_packager(op_name, reg_val):
    """Отличает чистых GDS-сборщиков (PAC Group, Турплатформа и др.) от классических туроператоров
    с пакетными чартерами/блоками и гарантиями ТО."""
    op_low = (op_name or "").strip().lower()
    if any(g in op_low for g in C.GDS_PACKAGER_OPERATORS):
        return True
    # Чартеры (reg=0) и блоки (reg=2) всегда считаем пакетными турами ТО
    if int(reg_val or 0) != 1:
        return False
    # Для регулярных рейсов (reg=1) оставляем только классических туроператоров
    return not any(cl in op_low for cl in C.CLASSIC_TOUR_OPERATORS)


def _select_best_flight(fl_container, max_stops, max_layover, preferred_key="",
                        fallback_cleanprice=None, allowed_airports=None, pax_count=5,
                        exclude_gulf=True):
    """Выбирает оптимальный комплект рейсов из defaultSet и extraSet с учётом:
    1) профильного аэропорта курорта (например, HKT для Пхукета, без BKK/USM),
    2) защиты от пересадок в странах Персидского залива (ОАЭ, Доха, Бахрейн, Кувейт, Оман и др.),
    3) лимитов пересадок и стыковки,
    4) актуальной цены после загрузки рейсов."""
    if not isinstance(fl_container, dict):
        return None, None
    raw_sets = []
    ds = fl_container.get("defaultSet")
    if isinstance(ds, dict):
        raw_sets.append(ds)
    ex = fl_container.get("extraSet")
    if isinstance(ex, list):
        raw_sets.extend(x for x in ex if isinstance(x, dict))

    parsed_all = []
    for rs in raw_sets:
        p = _parse_flight_set(rs, pax_count=pax_count, fallback_cleanprice=fallback_cleanprice)
        if p:
            parsed_all.append(p)

    if not parsed_all:
        return None, None

    def airport_ok(p):
        if not allowed_airports:
            return True
        ap = p.get("arr_port") or ""
        rp = p.get("rev_dep_port") or ""
        if ap and ap not in allowed_airports:
            return False
        if rp and rp not in allowed_airports:
            return False
        return bool(ap or rp)

    airport_matched = [p for p in parsed_all if airport_ok(p)]
    if not airport_matched:
        ports_found = sorted({p["arr_port"] for p in parsed_all if p.get("arr_port")})
        return None, {**parsed_all[0], "reject_reason": "airport", "ports_found": ports_found}

    if exclude_gulf:
        safe_matched = [p for p in airport_matched if not p.get("has_gulf_transit")]
        if not safe_matched:
            g_found = sorted({g for p in airport_matched for g in (p.get("gulf_ports") or [])})
            return None, {**airport_matched[0], "reject_reason": "gulf_transit", "gulf_found": g_found}
        airport_matched = safe_matched

    valid = [p for p in airport_matched if p["stops"] <= max_stops and p["max_layover_hours"] <= max_layover]
    if valid:
        # Если задан preferred_key (для 2-го номера в связке), предпочитаем тот же рейс
        if preferred_key:
            for p in valid:
                if p.get("flightkey") == preferred_key:
                    return p, None
        # Берём самый дешёвый подходящий комплект (при равенстве — defaultSet / меньше пересадок)
        valid.sort(key=lambda p: (
            p["actual_price"] if p["actual_price"] is not None else float("inf"),
            0 if p["is_default"] else 1,
            p["stops"],
            p["max_layover_hours"],
        ))
        return valid[0], None

    # Ни один комплект с правильным аэропортом и безопасным транзитом не прошёл лимит пересадок/стыковки
    best_bad = min(airport_matched, key=lambda p: (p["stops"], p["max_layover_hours"]))
    return None, {**best_bad, "reject_reason": "layover"}


def fetch_single_tour_flights(net, tid, max_stops, max_layover, preferred_key="",
                              timeout_sec=65, interval_sec=4, allowed_airports=None,
                              is_gds=False, pax_count=5, fallback_det0_ok=False,
                              exclude_gulf=True):
    """Полноценный polling modact.php?detailed=1 для одного tourid.
    ВАЖНО: никогда не доверяет кэш-цене из detailed=0 (там для GDS/PAC Group
    возвращается старая цена поиска без актуального авиатарифа!). Всегда дожидается
    живой актуализации detailed=1 с actsuccess=True."""
    def extract_clean(res_obj):
        cp = (res_obj or {}).get("cleanprice")
        if isinstance(cp, dict) and cp.get("value"):
            try:
                return float(cp["value"]), (cp.get("currency") or "RUB").upper()
            except (TypeError, ValueError):
                return None
        return None

    deadline = time.time() + max(14, int(timeout_sec))
    interval = max(3, int(interval_sec))
    attempt = 0
    while True:
        attempt += 1
        try:
            resp = net.get_json(
                C.TV_ACT_URL,
                params={"tourid": tid, "detailed": 1, "format": "json"},
                tries=3,
                timeout=35,
            )
            data = resp.get("data") or {}
            res = data.get("result") or {}
            act_ok = bool(res.get("actsuccess"))
            fl_c = res.get("flights") or (data.get("tour") or {}).get("flights") or {}
            best, bad = _select_best_flight(
                fl_c, max_stops, max_layover, preferred_key,
                extract_clean(res), allowed_airports=allowed_airports,
                pax_count=pax_count, exclude_gulf=exclude_gulf,
            )
            if bad is not None and best is None:
                if act_ok or attempt >= 3:
                    return None, bad
            if best is not None and best.get("actual_price"):
                if is_gds:
                    # Для GDS/регулярных (reg=1: PAC Group, Интурист, Online Express) строго ждём actsuccess=True
                    # и живого ответа detailed=1 (origCurrency), чтобы исключить старую кэш-цену поиска
                    if act_ok and (best.get("has_orig_currency") or attempt >= 2):
                        return best, None
                else:
                    # Для чартеров/блоков: сразу принимаем при actsuccess=True, либо после 3 попыток,
                    # если detailed=0 уже подтвердил фиксированную чартерную цену и сегменты реальны
                    if act_ok:
                        return best, None
                    if attempt >= 3 and fallback_det0_ok:
                        return best, None
            err = data.get("error") or resp.get("error")
            if err and attempt >= 3:
                break
        except Exception:
            pass

        if time.time() + interval > deadline:
            break
        time.sleep(interval)
    return None, None


def build_country_candidates(country_name, country_id, cities, city_id_map, cache, cfg, rates):
    """Собирает, фильтрует и объединяет кандидатов (1 номер / 2 номера) по всем городам страны."""
    cf = cfg["country_filters"].get(country_name, {})
    room_mode = cf.get("room_mode", "both")
    allowed_meals = set(cf.get("meal", ["BB", "HB", "FB", "AI", "UAI"]))
    min_stars = int(cf.get("min_stars", 0) or 0)
    min_rating = float(cf.get("min_rating", 0) or 0.0)
    allow_unrated = bool(cf.get("allow_unrated", True))
    region_ids = set(C.resolve_region_ids(country_name, cf.get("regions") or []))
    max_beach_m = int(cfg.get("max_beach_m", 1000) or 0)
    exclude_gds_packagers = bool(cfg.get("exclude_gds_packagers", True))
    # Для Египта всегда отключаем чистых GDS-сборщиков — только классические ТО с гарантиями
    strict_classic_only = exclude_gds_packagers or (country_name == "Египет")

    c1 = C.parse_comp(cfg["family_1room"])
    r1 = C.parse_comp(cfg["family_room1"])
    r2 = C.parse_comp(cfg["family_room2"])
    meal_srv = min(C.MEAL_CODES[m] for m in allowed_meals)

    def passes_hotel_filters(x):
        if strict_classic_only and _is_gds_packager(x.get("op"), x.get("regular")):
            return False
        if x["meal"] not in allowed_meals:
            return False
        if min_stars > 0 and x["stars"] < min_stars:
            return False
        if min_rating > 0:
            if x["rating"] <= 0:
                if not allow_unrated:
                    return False
            elif x["rating"] <= min_rating:
                return False
        if region_ids:
            if x["region_id"] not in region_ids:
                return False
            # Дополнительная страховка от Паттайи и чужих регионов
            if country_name == "Таиланд":
                reg_low = f"{x['region']} {x['subregion']}".lower()
                if "паттай" in reg_low or "pattaya" in reg_low:
                    return False
        if max_beach_m > 0:
            if x["sea"] is None or x["sea"] <= 0 or x["sea"] > max_beach_m:
                return False
        return True

    def pair_key(x):
        return (x["hotel_id"], x["dt"], x["nt"], x["meal"], x["op"], x["cur"])

    candidates = []
    for city in cities:
        dep_id = city_id_map[city]
        if room_mode in ("both", "1_room"):
            k1 = (dep_id, country_id, c1[0], tuple(c1[1]), meal_srv, min_stars, tuple(sorted(region_ids)))
            for x in cache.get(k1, []):
                if not passes_hotel_filters(x):
                    continue
                rub = to_rub(x["price"], x["cur"], rates)
                candidates.append({
                    **x,
                    "country": country_name,
                    "country_id": country_id,
                    "departure_city": city,
                    "dep_id": dep_id,
                    "rooms_config": "1 номер",
                    "rooms_short": "1н",
                    "parts_orig": [x["price"]],
                    "parts_rub": [rub],
                    "price_orig": round(x["price"]),
                    "total_price_rub": rub,
                    "search_price_rub": rub,
                    "price_breakdown": f"{fmt_int(rub)} ₽",
                    "tids": [x["tid"]],
                    "tour_url_room1": build_tv_url(dep_id, country_id, x["dt"], x["nt"], c1, x["hotel_id"]),
                    "tour_url_room2": "",
                })

        if room_mode in ("both", "2_rooms"):
            kr1 = (dep_id, country_id, r1[0], tuple(r1[1]), meal_srv, min_stars, tuple(sorted(region_ids)))
            kr2 = (dep_id, country_id, r2[0], tuple(r2[1]), meal_srv, min_stars, tuple(sorted(region_ids)))
            idx_r1 = {}
            for x in cache.get(kr1, []):
                if not passes_hotel_filters(x):
                    continue
                pk = pair_key(x)
                if pk not in idx_r1 or x["price"] < idx_r1[pk]["price"]:
                    idx_r1[pk] = x

            best_pair = {}
            for y in cache.get(kr2, []):
                if not passes_hotel_filters(y):
                    continue
                pk = pair_key(y)
                x = idx_r1.get(pk)
                if not x:
                    continue
                tot_orig = x["price"] + y["price"]
                if pk not in best_pair or tot_orig < best_pair[pk]["price_orig"]:
                    rub1 = to_rub(x["price"], x["cur"], rates)
                    rub2 = to_rub(y["price"], y["cur"], rates)
                    tot_rub = rub1 + rub2
                    if x["cur"] != "RUB":
                        br = f"{fmt_int(tot_rub)} ₽ ({fmt_int(rub1)} + {fmt_int(rub2)} ₽ / {fmt_int(tot_orig)} {x['cur']})"
                    else:
                        br = f"{fmt_int(tot_rub)} ₽ ({fmt_int(rub1)} + {fmt_int(rub2)})"
                    best_pair[pk] = {
                        **x,
                        "country": country_name,
                        "country_id": country_id,
                        "departure_city": city,
                        "dep_id": dep_id,
                        "rooms_config": "2 номера",
                        "rooms_short": "2н",
                        "parts_orig": [x["price"], y["price"]],
                        "parts_rub": [rub1, rub2],
                        "price_orig": round(tot_orig),
                        "total_price_rub": tot_rub,
                        "search_price_rub": tot_rub,
                        "price_breakdown": br,
                        "tids": [x["tid"], y["tid"]],
                        "tour_url_room1": build_tv_url(dep_id, country_id, x["dt"], x["nt"], r1, x["hotel_id"]),
                        "tour_url_room2": build_tv_url(dep_id, country_id, y["dt"], y["nt"], r2, y["hotel_id"]),
                    }
            candidates.extend(best_pair.values())

    candidates.sort(key=lambda c: c["total_price_rub"])
    # Оставляем самый дешёвый вариант на каждую связку (отель, город, оператор, дата, ночи, формат номеров)
    deduped = []
    seen_keys = set()
    for c in candidates:
        dk = (c["hotel_id"], c["dep_id"], c["op"], c["dt"], c["nt"], c["rooms_config"])
        if dk in seen_keys:
            continue
        seen_keys.add(dk)
        deduped.append(c)
    return deduped


def enrich_country_finalists(net, country_name, unique_candidates, cfg, rates, hotel_cache, hotel_cache_lock):
    """Для топ-финалистов страны:
    1) загружает полную карточку отеля и строго проверяет реальное расстояние до пляжа (<= max_beach_m) и шаттл;
    2) всегда дожидается живой загрузки рейсов modact.php?detailed=1 (без кэш-цены detailed=0!)
       и берёт АКТУАЛИЗИРОВАННУЮ цену для каждого номера (1 или 2);
    3) набирает пул лучших отелей (топ-3 для графика) + добирает проверенные предложения из других
       выгодных городов вылета (до 5 городов) для удобной группировки во вкладке «Таблицы»."""
    top_n = int(cfg.get("top_n", 3))
    pool_target = top_n + 2  # берём 5 актуализированных отелей, затем сортируем и оставляем топ-3
    max_fin = max(pool_target, int(cfg.get("finalists_per_country", 25)))
    max_beach_m = int(cfg.get("max_beach_m", 1000) or 0)
    exclude_shuttle = bool(cfg.get("exclude_shuttle_beaches", False))
    strict_airport = bool(cfg.get("strict_resort_airport", True))
    exclude_gulf = bool(cfg.get("exclude_persian_gulf_transit", True))
    max_stops = int(cfg.get("max_stops", 2))
    max_layover = float(cfg.get("max_layover_hours", 8.0))
    soft_flight = bool(cfg.get("soft_flight_filter", False))
    poll_timeout = int(cfg.get("flight_poll_timeout_sec", 65))
    poll_interval = int(cfg.get("flight_poll_interval_sec", 4))

    c1_ad, c1_ages = C.parse_comp(cfg["family_1room"])
    r1_ad, r1_ages = C.parse_comp(cfg["family_room1"])
    r2_ad, r2_ages = C.parse_comp(cfg["family_room2"])
    pax_1room = c1_ad + len(c1_ages)
    pax_r1 = r1_ad + len(r1_ages)
    pax_r2 = r2_ad + len(r2_ages)

    accepted = []
    accepted_keys = set()  # (city, hotel_id)
    accepted_hotels_phase1 = set()
    rejected_profiles = set()
    checked = 0
    skipped_by_profile = 0

    def _evaluate_candidate(c, tag_label):
        nonlocal checked, skipped_by_profile
        f_profile = (c["dep_id"], c["region_id"], c["op"], c["dt"], c["nt"])
        if f_profile in rejected_profiles:
            skipped_by_profile += 1
            return None

        checked += 1
        log(f"[{country_name}] {tag_label} #{checked}: {c['hotel']} ({c['departure_city']}, {c['rooms_config']}, поиск {fmt_int(c['total_price_rub'])} ₽, {c['op']})...")

        # 1. Полная карточка отеля (реальное расстояние до пляжа, шаттл, координаты)
        hotel_card = {}
        tour_meta = {}
        init_res = {}
        try:
            hotel_card, tour_meta, init_res = fetch_hotel_card(net, c["tids"][0], hotel_cache, hotel_cache_lock)
        except Exception as exc:
            log(f"  ⚠️ Не удалось загрузить карточку отеля {c['hotel_id']}: {exc}")

        detail = hotel_card.get("detail") or {}
        lat = c["lat"]
        lng = c["lng"]
        try:
            if hotel_card.get("coord1") not in (None, "", 0, "0"):
                lat = float(hotel_card["coord1"])
            if hotel_card.get("coord2") not in (None, "", 0, "0"):
                lng = float(hotel_card["coord2"])
        except (TypeError, ValueError):
            pass

        sea_m = hotel_card.get("seadistance")
        if sea_m in (None, ""):
            sea_m = c["sea"]
        else:
            try:
                sea_m = int(sea_m)
            except (TypeError, ValueError):
                sea_m = c["sea"]

        beach_info = analyze_beach(
            sea_m,
            detail.get("beach") or "",
            hotel_card.get("hoteldescription") or "",
            detail.get("placement") or "",
            c["desc"],
            max_beach_m=max_beach_m,
        )
        # СТРОГИЙ фильтр по реальному расстоянию до моря/пляжа
        if max_beach_m > 0 and beach_info["beach_distance_m"] > max_beach_m:
            log(f"  ✖ Исключён (до моря {beach_info['beach_distance_m']} м > лимита {max_beach_m} м): {beach_info['beach_quote'][:80]}")
            return None
        if exclude_shuttle and beach_info["has_shuttle"]:
            log(f"  ✖ Исключён (шаттл/автобус): {beach_info['beach_badge']} — {beach_info['beach_quote'][:80]}")
            return None

        # 2. Живая дозагрузка рейсов modact.php?detailed=1 (НИКОГДА не берём кэш-цену из detailed=0!)
        reg_val = int(tour_meta.get("regular") or c["regular"] or 0)
        is_gds_tour = (reg_val == 1)      # GDS динамические авиабилеты
        is_reg_tour = (reg_val >= 1)      # регулярный или блок-регулярный
        allowed_airports = C.ALLOWED_AIRPORTS_BY_REGION.get(c["region_id"]) if strict_airport else None
        p1_pax = pax_1room if len(c["tids"]) == 1 else pax_r1

        fl1, bad1 = fetch_single_tour_flights(
            net, c["tids"][0], max_stops, max_layover,
            timeout_sec=poll_timeout, interval_sec=poll_interval,
            allowed_airports=allowed_airports,
            is_gds=is_gds_tour,
            pax_count=p1_pax,
            fallback_det0_ok=bool(init_res.get("actsuccess")),
            exclude_gulf=exclude_gulf,
        )
        if bad1 is not None and fl1 is None:
            rejected_profiles.add(f_profile)
            rr = bad1.get("reject_reason")
            if rr == "airport":
                got_ports = ",".join(bad1.get("ports_found") or [bad1.get("arr_port") or "?"])
                need_ports = "/".join(sorted(allowed_airports or []))
                log(f"  ✖ Исключён (чужой аэропорт прилёта {got_ports} для курорта {c['region']}, нужен {need_ports}; профиль закэширован)")
            elif rr == "gulf_transit":
                g_ports = ",".join(bad1.get("gulf_found") or ["Перс.залив"])
                log(f"  ✖ Исключён (пересадка в Персидском заливе: {g_ports}; профиль закэширован)")
            else:
                log(f"  ✖ Отфильтрован по перелёту: пересадок={bad1['stops']}, стыковка={bad1['max_layover_hours']}ч (профиль рейса закэширован)")
            return None

        actual_parts_rub = list(c["parts_rub"])
        actual_parts_orig = list(c["parts_orig"])
        actual_cur = c["cur"]
        act_rooms = 0
        fl = fl1

        if fl1 is not None and fl1.get("actual_price"):
            p1_cur = fl1.get("actual_currency") or actual_cur
            actual_parts_orig[0] = fl1["actual_price"]
            actual_parts_rub[0] = to_rub(fl1["actual_price"], p1_cur, rates)
            actual_cur = p1_cur
            act_rooms += 1

        if fl1 is None and (not soft_flight or is_reg_tour):
            rejected_profiles.add(f_profile)
            log("  ✖ Пропущен: рейсы detailed=1 не загрузились, цена не подтверждена (профиль закэширован)")
            return None

        # Для 2-номерной связки обязательно актуализируем также Номер 2 через detailed=1
        if len(c["tids"]) == 2:
            pref_key = fl1.get("flightkey", "") if fl1 else ""
            fl2, bad2 = fetch_single_tour_flights(
                net, c["tids"][1], max_stops, max_layover,
                preferred_key=pref_key,
                timeout_sec=max(35, poll_timeout // 2),
                interval_sec=poll_interval,
                allowed_airports=allowed_airports,
                is_gds=is_gds_tour,
                pax_count=pax_r2,
                exclude_gulf=exclude_gulf,
            )
            if bad2 is not None and fl2 is None:
                rejected_profiles.add(f_profile)
                rr2 = bad2.get("reject_reason")
                if rr2 == "airport":
                    got_ports = ",".join(bad2.get("ports_found") or [bad2.get("arr_port") or "?"])
                    need_ports = "/".join(sorted(allowed_airports or []))
                    log(f"  ✖ Исключён (чужой аэропорт прилёта №2: {got_ports} для {c['region']}, нужен {need_ports})")
                elif rr2 == "gulf_transit":
                    g_ports = ",".join(bad2.get("gulf_found") or ["Перс.залив"])
                    log(f"  ✖ Исключён (пересадка №2 в Персидском заливе: {g_ports})")
                else:
                    log(f"  ✖ Отфильтрован по перелёту (№2): пересадок={bad2['stops']}, стыковка={bad2['max_layover_hours']}ч")
                return None
            if fl is None and fl2 is not None:
                fl = fl2
            if fl2 is not None and fl2.get("actual_price"):
                p2_cur = fl2.get("actual_currency") or actual_cur
                actual_parts_orig[1] = fl2["actual_price"]
                actual_parts_rub[1] = to_rub(fl2["actual_price"], p2_cur, rates)
                act_rooms += 1

        price_actualized = (act_rooms == len(c["tids"]))

        if fl is None or (not price_actualized and (not soft_flight or is_reg_tour)):
            rejected_profiles.add(f_profile)
            log(f"  ✖ Пропущен: рейсы/цена detailed=1 не актуализированы полностью ({act_rooms}/{len(c['tids'])} ном.)")
            return None

        tot_rub = int(round(sum(actual_parts_rub)))
        tot_orig = int(round(sum(actual_parts_orig)))
        if len(actual_parts_rub) == 2:
            if actual_cur != "RUB":
                br = f"{fmt_int(tot_rub)} ₽ ({fmt_int(actual_parts_rub[0])} + {fmt_int(actual_parts_rub[1])} ₽ / {fmt_int(tot_orig)} {actual_cur})"
            else:
                br = f"{fmt_int(tot_rub)} ₽ ({fmt_int(actual_parts_rub[0])} + {fmt_int(actual_parts_rub[1])})"
        else:
            br = f"{fmt_int(tot_rub)} ₽"

        resort = c["region"]
        if c["subregion"] and c["subregion"].lower() != resort.lower():
            resort = f"{resort}, {c['subregion']}" if resort else c["subregion"]

        meal_display = c["meal"] + (" (Soft)" if c["soft"] else "")
        maps_url = build_maps_url(lat, lng, c["hotel"], resort, country_name)
        op_tier = "gds" if _is_gds_packager(c["op"], reg_val) else "classic"

        card = {
            "rank": 0,
            "country": country_name,
            "departure_city": c["departure_city"],
            "rooms_config": c["rooms_config"],
            "rooms_short": c["rooms_short"],
            "total_price_rub": tot_rub,
            "search_price_rub": int(round(c["search_price_rub"])),
            "price_actualized": price_actualized,
            "price_breakdown": br,
            "parts_rub": [int(round(p)) for p in actual_parts_rub],
            "price_orig": tot_orig,
            "currency": actual_cur,
            "hotel_id": c["hotel_id"],
            "hotel_name": c["hotel"],
            "hotel_stars": c["stars"],
            "hotel_rating": round(c["rating"], 1) if c["rating"] else 0.0,
            "resort": resort,
            "region": c["region"],
            "subregion": c["subregion"],
            "room_name": (tour_meta.get("room") or "").strip(),
            "meal_type": meal_display,
            "checkin_date": c["dt"],
            "nights": c["nt"],
            "tour_operator": c["op"],
            "operator_tier": op_tier,
            "is_regular": is_reg_tour,
            "beach_distance_m": beach_info["beach_distance_m"],
            "beach_status": beach_info["beach_status"],
            "has_shuttle": beach_info["has_shuttle"],
            "beach_badge": beach_info["beach_badge"],
            "beach_label": beach_info["beach_label"],
            "beach_quote": beach_info["beach_quote"],
            "stops": fl["stops"],
            "max_layover_hours": fl["max_layover_hours"],
            "airlines": fl["airlines"],
            "baggage": fl["baggage"],
            "baggage_included": fl.get("baggage_included"),
            "transit_ports": fl.get("transit_ports") or [],
            "gulf_ports": fl.get("gulf_ports") or [],
            "has_gulf_transit": bool(fl.get("has_gulf_transit")),
            "flight_badge": fl["flight_badge"],
            "flight_summary": fl["flight_summary"],
            "forward_summary": fl["forward_summary"],
            "reverse_summary": fl["reverse_summary"],
            "segments": fl["segments"],
            "lat": round(lat, 6) if lat is not None else None,
            "lng": round(lng, 6) if lng is not None else None,
            "maps_url": maps_url,
            "tour_url_room1": c["tour_url_room1"],
            "tour_url_room2": c["tour_url_room2"],
        }
        diff_note = ""
        if price_actualized and tot_rub != card["search_price_rub"]:
            diff = tot_rub - card["search_price_rub"]
            diff_note = f" [акт. {'+' if diff > 0 else ''}{fmt_int(diff)} ₽ от поиска]"
        rat_disp = f"{card['hotel_rating']}" if card["hotel_rating"] > 0 else "новый"
        log(
            f"  ✓ Кандидат: {fmt_int(tot_rub)} ₽{diff_note} | {card['hotel_name']} "
            f"{card['hotel_stars']}★ ({rat_disp}) | {card['flight_badge']} ({card['airlines']}) | "
            f"{card['beach_badge']} ({card['beach_distance_m']}м)"
        )
        return card

    # Фаза 1: отбираем pool_target (5) лучших общих финалистов по всей стране
    for c in unique_candidates:
        if checked >= max_fin or len(accepted) >= pool_target:
            break
        if c["hotel_id"] in accepted_hotels_phase1:
            continue
        card = _evaluate_candidate(c, "Финалист")
        if card:
            accepted_hotels_phase1.add(c["hotel_id"])
            accepted_keys.add((card["departure_city"], card["hotel_id"]))
            accepted.append(card)

    # Фаза 2: добираем по 1 проверенному туру из любимых городов (приоритет!) и других выгодных городов вылета
    fav_cfg = cfg.get("favorites") or {}
    fav_cities = {str(x).strip().lower() for x in (fav_cfg.get("cities") or []) if str(x).strip()}
    max_table_cities = max(5, 5 + len(fav_cities))
    phase2_deadline = time.time() + 300  # макс. 5 мин на добор доп. городов на страну
    present_cities = {card["departure_city"] for card in accepted}
    other_cities_order = []
    for c in unique_candidates:
        city_name = c["departure_city"]
        if city_name not in present_cities and city_name not in other_cities_order:
            other_cities_order.append(city_name)
    # Сначала проверяем любимые города вылета (например, Астану), затем остальные по цене
    other_cities_order.sort(key=lambda cn: (0 if cn.lower() in fav_cities else 1))
    for city_name in other_cities_order:
        if len(present_cities) >= max_table_cities or time.time() >= phase2_deadline:
            break
        city_tries = 0
        for c in unique_candidates:
            if time.time() >= phase2_deadline:
                break
            if c["departure_city"] != city_name:
                continue
            if (city_name, c["hotel_id"]) in accepted_keys:
                continue
            if city_tries >= 2:
                break
            city_tries += 1
            card = _evaluate_candidate(c, f"Город {city_name}")
            if card:
                accepted_keys.add((city_name, card["hotel_id"]))
                accepted.append(card)
                present_cities.add(city_name)
                break

    # Пересортировываем по ИТОГОВОЙ АКТУАЛИЗИРОВАННОЙ цене
    accepted.sort(key=lambda x: x["total_price_rub"])
    # В топ-3 для графика/плиток берём уникальные отели с минимальной актуализированной ценой
    chosen = []
    seen_top_hotels = set()
    for card in accepted:
        if card["hotel_id"] in seen_top_hotels:
            continue
        seen_top_hotels.add(card["hotel_id"])
        chosen.append(card)
        if len(chosen) >= top_n:
            break
    for idx, card in enumerate(chosen, 1):
        card["rank"] = idx

    # Для вкладки Таблицы: группируем до 5 выгодных городов + обязательно любимые города (до 3 вариантов в городе)
    by_city = {}
    for card in accepted:
        by_city.setdefault(card["departure_city"], []).append(card)
    city_order = sorted(by_city.keys(), key=lambda cn: by_city[cn][0]["total_price_rub"])
    top_cities_kept = city_order[:5]
    for cn in city_order[5:]:
        if cn.lower() in fav_cities and cn not in top_cities_kept:
            top_cities_kept.append(cn)
    table_offers = []
    for cn in top_cities_kept:
        for idx, card in enumerate(by_city[cn][:3], 1):
            c_copy = dict(card)
            c_copy["rank"] = idx
            table_offers.append(c_copy)

    if skipped_by_profile:
        log(f"[{country_name}] Пропущено по кэшу плохих стыковок: {skipped_by_profile} кандидатов")
    return chosen, table_offers


def save_history_json(path, run_record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = {"version": 2, "runs": []}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict) and existing.get("version") == 2 and isinstance(existing.get("runs"), list):
                db = existing
        except Exception:
            pass
    db["runs"].append(run_record)
    # Ограничиваем рост файла (раньше история росла бесконечно)
    if len(db["runs"]) > 240:
        db["runs"] = db["runs"][-240:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    log(f"Сохранено в {path} (всего замеров: {len(db['runs'])})")


def save_history_csv(path, run_record):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ts = run_record["timestamp_msk"]
    usd = run_record.get("usd_rub") or ""
    kzt = run_record.get("kzt_rub") or ""

    rows = []
    for country_name, cards in run_record["countries"].items():
        if not cards:
            rows.append([
                ts, country_name, 0, "", "", 0, "", 0, "RUB", usd, kzt,
                "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "",
            ])
            continue
        for card in cards:
            stops_val = "н/д" if card["stops"] is None else card["stops"]
            lay_val = "н/д" if card["max_layover_hours"] is None else card["max_layover_hours"]
            rows.append([
                ts, country_name, card["rank"], card["departure_city"], card["rooms_config"],
                card["total_price_rub"], card["price_breakdown"], card["price_orig"], card["currency"],
                usd, kzt,
                card["hotel_id"], card["hotel_name"], card["hotel_stars"], card["hotel_rating"], card["resort"],
                card["beach_distance_m"], card["beach_status"], card["beach_badge"], card["beach_quote"],
                card["meal_type"], card["checkin_date"], card["nights"],
                stops_val, lay_val, card["airlines"], card["flight_summary"], card["baggage"],
                card["tour_operator"],
                "" if card["lat"] is None else card["lat"],
                "" if card["lng"] is None else card["lng"],
                card["maps_url"], card["tour_url_room1"], card["tour_url_room2"],
            ])

    # Если старый history.csv имеет другую структуру колонок — аккуратно перезаписываем
    same_schema = False
    if os.path.exists(path) and os.path.getsize(path) > 0:
        try:
            with open(path, encoding="utf-8", newline="") as f:
                header = next(csv.reader(f), [])
            same_schema = (header == C.HISTORY_COLUMNS)
        except Exception:
            same_schema = False

    mode = "a" if same_schema else "w"
    if not same_schema and os.path.exists(path):
        log("Обнаружен старый формат data/history.csv — перезаписываем чистой таблицей под новые фильтры.")
    with open(path, mode, encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if not same_schema:
            w.writerow(C.HISTORY_COLUMNS)
        w.writerows(rows)
    log(f"Записано строк: {len(rows)} -> {path} (режим: {'append' if same_schema else 'fresh'})")


def resolve_departure_cities(net, raw_cities):
    """Разрешает до MAX_DEPARTURE_CITIES (20) городов вылета через config.CITIES
    и при необходимости подгружает живой справочник Tourvisor listdev.php?type=departure."""
    live_map = None
    resolved_names = []
    city_id_map = {}
    for raw in raw_cities:
        if len(resolved_names) >= C.MAX_DEPARTURE_CITIES:
            log(f"Предупреждение: достигнут лимит {C.MAX_DEPARTURE_CITIES} городов вылета, лишние пропущены.")
            break
        try:
            canon, cid = C.resolve_city_id(raw, live_map)
        except ValueError:
            if live_map is None:
                live_map = {}
                try:
                    resp = net.get_json(C.TV_LIST_URL, params={"type": "departure", "format": "json"}, tries=3, timeout=20)
                    for item in ((resp.get("lists") or {}).get("departures") or {}).get("departure") or []:
                        if item.get("name") and item.get("id") and int(item["id"]) != 99:
                            live_map[str(item["name"]).strip()] = int(item["id"])
                except Exception as exc:
                    log("Не удалось подгрузить живой список городов Tourvisor:", exc)
            try:
                canon, cid = C.resolve_city_id(raw, live_map)
            except ValueError as exc:
                log(f"Предупреждение: {exc} — город пропущен")
                continue
        if canon not in city_id_map:
            city_id_map[canon] = cid
            resolved_names.append(canon)
    return resolved_names, city_id_map


def main():
    ap = argparse.ArgumentParser(description="Мониторинг цен на туры Tourvisor")
    ap.add_argument("--dry-run", action="store_true", help="Не писать history.json/csv и не пересобирать сайт")
    ap.add_argument("--no-build", action="store_true", help="Не вызывать build_site.py после сбора")
    ap.add_argument("--countries", help="Список стран через запятую (переопределение settings.json)")
    ap.add_argument("--cities", help="Список городов через запятую (переопределение settings.json)")
    args = ap.parse_args()

    cfg = C.load_settings()
    countries = [x.strip() for x in args.countries.split(",") if x.strip()] if args.countries else cfg["countries"]
    raw_cities = [x.strip() for x in args.cities.split(",") if x.strip()] if args.cities else cfg["departure_cities"]

    net = Net(workers=cfg.get("max_workers", 6), delay=cfg.get("request_delay_sec", 0.6))
    rates = fetch_cbr_rates(net)
    log("Курсы ЦБ РФ:", {k: rates[k] for k in ("RUB", "USD", "EUR", "KZT") if k in rates})

    cities, city_id_map = resolve_departure_cities(net, raw_cities)
    if not cities:
        raise RuntimeError("Не задано ни одного корректного города вылета")
    log(f"Активные города вылета ({len(cities)}/{C.MAX_DEPARTURE_CITIES}): {', '.join(cities)}")

    ts_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%Y-%m-%d %H:%M:%S")
    d1 = C.parse_date(cfg["date_from"]).strftime("%d.%m.%Y")
    d2 = C.parse_date(cfg["date_to"]).strftime("%d.%m.%Y")
    n1, n2 = int(cfg["nights_from"]), int(cfg["nights_to"])

    c1 = C.parse_comp(cfg["family_1room"])
    r1 = C.parse_comp(cfg["family_room1"])
    r2 = C.parse_comp(cfg["family_room2"])

    # Формируем набор уникальных поисковых задач
    jobs = set()
    for cn in countries:
        cnt_id = C.COUNTRIES[cn]
        cf = cfg["country_filters"].get(cn, {})
        room_mode = cf.get("room_mode", "both")
        allowed_meals = cf.get("meal", ["BB", "HB", "FB", "AI", "UAI"])
        meal_srv = min(C.MEAL_CODES[m] for m in allowed_meals)
        min_stars = int(cf.get("min_stars", 0) or 0)
        reg_ids = tuple(sorted(C.resolve_region_ids(cn, cf.get("regions") or [])))

        comps = []
        if room_mode in ("both", "1_room"):
            comps.append(c1)
        if room_mode in ("both", "2_rooms"):
            comps.extend([r1, r2])

        for city in cities:
            dep_id = city_id_map[city]
            for ad, ages in comps:
                jobs.add((dep_id, cnt_id, ad, tuple(ages), meal_srv, min_stars, reg_ids))

    log(f"Запуск {len(jobs)} поисковых запросов ({len(countries)} стран × {len(cities)} городов)...")
    t0 = time.time()
    cache = {}
    cache_lock = threading.Lock()

    def run_job(job):
        dep_id, cnt_id, ad, ages, meal_srv, min_stars, reg_ids = job
        try:
            tours = run_search(
                net, dep_id, cnt_id, ad, list(ages), meal_srv, d1, d2, n1, n2,
                min_stars=min_stars, region_ids=list(reg_ids) if reg_ids else None,
            )
        except Exception as exc:
            log(f"Ошибка поиска {job}: {exc}")
            tours = []
        with cache_lock:
            cache[job] = tours

    with ThreadPoolExecutor(max_workers=int(cfg.get("max_workers", 6))) as pool:
        list(pool.map(run_job, sorted(jobs)))
    log(f"Поиски завершены за {time.time() - t0:.1f} с")

    # Отбираем кандидатов по странам и дозагружаем перелёты + пляж для финалистов
    hotel_cache = {}
    hotel_cache_lock = threading.Lock()
    country_results = {}
    table_results = {}

    def process_country(cn):
        cnt_id = C.COUNTRIES[cn]
        unique_cands = build_country_candidates(cn, cnt_id, cities, city_id_map, cache, cfg, rates)
        log(f"[{cn}] Найдено вариантов после первичных фильтров: {len(unique_cands)}")
        cards, tbl_offers = enrich_country_finalists(net, cn, unique_cands, cfg, rates, hotel_cache, hotel_cache_lock)
        return cn, cards, tbl_offers

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(countries)))) as pool:
        for cn, cards, tbl_offers in pool.map(process_country, countries):
            country_results[cn] = cards
            table_results[cn] = tbl_offers

    run_record = {
        "timestamp_msk": ts_msk,
        "usd_rub": rates.get("USD"),
        "kzt_rub": rates.get("KZT"),
        "countries": {cn: country_results.get(cn, []) for cn in countries},
        "table_offers": {cn: table_results.get(cn, []) for cn in countries},
    }

    if args.dry_run:
        print(json.dumps(run_record, ensure_ascii=False, indent=2))
    else:
        data_dir = os.path.join(C.ROOT_DIR, "data")
        save_history_json(os.path.join(data_dir, "history.json"), run_record)
        save_history_csv(os.path.join(data_dir, "history.csv"), run_record)
        if not args.no_build:
            import build_site
            build_site.main()
            combo_builder = os.path.join(C.ROOT_DIR, "combo", "build_combo.py")
            if os.path.exists(combo_builder):
                try:
                    import importlib.util
                    spec = importlib.util.spec_from_file_location("build_combo", combo_builder)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    mod.main()
                except Exception as exc:
                    log("Предупреждение: не удалось пересобрать объединённое приложение combo:", exc)

    log(f"Полный цикл завершён за {time.time() - t0:.1f} с (429/403 блокировок: {net.blocks})")


if __name__ == "__main__":
    main()
