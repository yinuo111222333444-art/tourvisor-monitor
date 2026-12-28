"""Мониторинг цен tourvisor.ru: один процесс, пул потоков, запись в data/history.csv и генерация сайта."""
import argparse
import csv
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

import config as C

SEARCH_URL = "https://tourvisor.ru/xml/modsearch.php"
RESULT_URL = "https://search3.tourvisor.ru/modresult.php"
ACT_URL = "https://tourvisor.ru/xml/modact.php"
CBR_URL = "https://www.cbr-xml-daily.ru/daily_json.js"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131",
           "Referer": "https://tourvisor.ru/search.php", "Origin": "https://tourvisor.ru"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Net:
    """HTTP с ограничением параллельности, паузами, ретраями и авто-снижением при 429/403.
    HTTPS_PROXY / HTTP_PROXY подхватываются библиотекой requests автоматически."""

    def __init__(self, workers, delay):
        self.limit, self.delay = workers, delay
        self.active, self.next = 0, 0.0
        self.cond, self.lock, self.local = threading.Condition(), threading.Lock(), threading.local()
        self.blocks = 0

    def _session(self):
        if not hasattr(self.local, "s"):
            s = requests.Session()
            s.headers.update(HEADERS)
            self.local.s = s
        return self.local.s

    def _throttle(self):
        with self.cond:
            self.limit = max(1, self.limit // 2)
            self.cond.notify_all()
        with self.lock:
            self.delay = min(self.delay * 2, 10)
            self.blocks += 1
        log(f"!! 429/403: параллельность={self.limit}, пауза={self.delay:.1f}с")

    def get(self, url, params=None, tries=6):
        for i in range(tries):
            code, r = 0, None
            with self.cond:
                while self.active >= self.limit:
                    self.cond.wait()
                self.active += 1
            try:
                with self.lock:
                    now = time.time()
                    t = max(now, self.next)
                    self.next = t + self.delay
                time.sleep(max(0, t - now))
                r = self._session().get(url, params=params, timeout=30)
                code = r.status_code
            except requests.RequestException:
                pass
            finally:
                with self.cond:
                    self.active -= 1
                    self.cond.notify_all()
            if code == 200:
                try:
                    return r.json()
                except ValueError:
                    pass
            if code in (429, 403):
                self._throttle()
            time.sleep(min(60, 2 ** i + random.random()))
        raise RuntimeError(f"GET не удался: {url}")


def fetch_rates(net):
    try:
        v = net.get(CBR_URL)["Valute"]
        return {"RUB": 1.0, "USD": v["USD"]["Value"], "EUR": v["EUR"]["Value"],
                "KZT": v["KZT"]["Value"] / v["KZT"]["Nominal"]}
    except Exception as e:
        log("Курсы ЦБ недоступны:", e)
        return {"RUB": 1.0}


def to_rub(price, cur, rates):
    cur = (cur or "RUB").upper()
    if cur == "RUB":
        return float(price)  # Tourvisor уже отдаёт RUB — повторной конвертации нет
    if cur not in rates:
        raise ValueError(f"Нет курса для {cur}")
    return round(float(price) * rates[cur])


def run_search(net, dep, cnt, adults, ages, meal, d1, d2, n1, n2):
    p = dict(departure=dep, country=cnt, datefrom=d1, dateto=d2, nightsfrom=n1, nightsto=n2,
             adults=adults, child=len(ages), meal=meal, format="json", pricetype=0, currency=0)
    for i, a in enumerate(ages):
        p[f"childage{i + 1}"] = a
    res = net.get(SEARCH_URL, p).get("result") or {}
    rid = res.get("requestid")
    if not rid:
        raise RuntimeError("нет requestid")
    cur = res.get("currency") or "RUB"
    d = {}
    for _ in range(30):
        time.sleep(4)
        d = net.get(RESULT_URL, dict(requestid=rid, lastblock=0, referrer="tourvisor.ru", format="json"))["data"]
        if (d.get("status") or {}).get("finished"):
            break
    dec = d.get("decode", {})
    ops = {int(o["id"]): o["name"] for o in d.get("operators", [])}
    out = []
    for b in d.get("block", []):
        for h in b["hotel"]:
            hi = dec.get("hotels", {}).get(str(h["id"]), {})
            for t in h["tour"]:
                m = dec.get("meal", {}).get(str(t.get("ml")), {})
                ourid = int(m.get("ourid", t.get("mf", 0)) or 0)
                out.append(dict(hotel_id=h["id"], hotel=hi.get("name"), stars=hi.get("stars"),
                                sea=hi.get("seadistance") or 0, meal=C.MEAL_BY_OURID.get(ourid),
                                soft="soft" in (m.get("name") or "").lower(),
                                dt=t["dt"], nt=t["nt"], op=ops.get(t["op"], str(t["op"])),
                                price=t["pr"], cur=cur, tid=t["id"]))
    return out


def tv_url(dep, cnt, dt, nt, comp, hotel_id):
    """Формат ссылки взят из собственных share-ссылок Tourvisor (modact -> share)."""
    adults, ages = comp
    y, m, d = dt.split("-")
    ds = f"{d}.{m}.{y}"
    u = (f"https://tourvisor.ru/search.php?ts_dosearch=1&s_flyfrom={dep}&s_country={cnt}"
         f"&s_j_date_from={ds}&s_j_date_to={ds}&s_nights_from={nt}&s_nights_to={nt}"
         f"&s_adults={adults}&s_child={len(ages)}&x_hotel_codes={hotel_id}")
    for i, a in enumerate(ages):
        u += f"&child_age_{i + 1}={a}"
    return u


def parse_flights(net, tid):
    fl = {}
    for attempt in range(4):  # первый вызов modact запускает актуализацию, данные приходят позже
        try:
            d = net.get(ACT_URL, dict(tourid=tid, format="json"))["data"]
            fl = ((d.get("result") or {}).get("flights") or {}).get("defaultSet") or {}
        except Exception:
            fl = {}
        if fl:
            break
        time.sleep(3)
    if not fl:
        return None
    stops_l, lay_l = [], []

    def ts(x):
        tm = x["time"].split()[0]
        tz = x["port"].get("timeZone", "+00:00")
        v = datetime.strptime(x["date"] + " " + tm, "%d.%m.%Y %H:%M")
        hh, mm = tz[1:].split(":")
        off = timedelta(hours=int(hh), minutes=int(mm))
        return v - off if tz[0] == "+" else v + off

    for k in ("forward", "reverse"):
        segs = fl.get(k) or []
        if not segs:
            continue
        stops_l.append(len(segs) - 1)
        lay = [(ts(b["departure"]) - ts(a["arrival"])).total_seconds() / 3600 for a, b in zip(segs, segs[1:])]
        lay_l.append(max(lay) if lay else 0)
    if not stops_l:
        return None
    return {"stops": max(stops_l), "layover": round(max(lay_l), 1)}


def build_candidates(cnt, dep, mode, cache, allowed, st, rates):
    max_sea = int(st["max_beach_m"])
    c1 = C.parse_comp(st["family_1room"])
    r1, r2 = C.parse_comp(st["family_room1"]), C.parse_comp(st["family_room2"])
    meal_srv = min(C.MEAL_CODES[m] for m in allowed)

    def ok(x):
        return x["meal"] in allowed and x["sea"] and x["sea"] <= max_sea

    def key(a, b):
        return (b["hotel_id"], b["dt"], b["nt"], b["meal"], b["op"])

    out = []
    if mode in ("both", "1_room"):
        for x in cache[(dep, cnt, c1[0], tuple(c1[1]), meal_srv)]:
            if ok(x):
                out.append(dict(x, mode="1 номер", parts=[x["price"]], rub=to_rub(x["price"], x["cur"], rates),
                                orig=x["price"], tid_flight=[x["tid"]],
                                u1=tv_url(dep, cnt, x["dt"], x["nt"], c1, x["hotel_id"]), u2=""))
    if mode in ("both", "2_rooms"):
        idx = {}
        for x in cache[(dep, cnt, r1[0], tuple(r1[1]), meal_srv)]:
            if ok(x):
                k = key(None, x)
                if k not in idx or x["price"] < idx[k]["price"]:
                    idx[k] = x
        best = {}
        for y in cache[(dep, cnt, r2[0], tuple(r2[1]), meal_srv)]:
            if not ok(y):
                continue
            k = key(None, y)
            x = idx.get(k)
            if not x or x["cur"] != y["cur"]:
                continue
            tot = x["price"] + y["price"]
            if k not in best or tot < best[k]["orig"]:
                best[k] = dict(y, mode="2 номера", parts=[x["price"], y["price"]], orig=tot,
                               rub=to_rub(x["price"], x["cur"], rates) + to_rub(y["price"], y["cur"], rates),
                               tid_flight=[x["tid"], y["tid"]],
                               u1=tv_url(dep, cnt, x["dt"], x["nt"], r1, x["hotel_id"]),
                               u2=tv_url(dep, cnt, y["dt"], y["nt"], r2, y["hotel_id"]))
        out += list(best.values())
    out.sort(key=lambda c: c["rub"])
    return out


def fmt(n):
    return f"{int(round(n)):,}".replace(",", " ")


def breakdown(c):
    if len(c["parts"]) == 2:
        return f"{fmt(c['rub'])} ₽ ({fmt(c['parts'][0])} + {fmt(c['parts'][1])})"
    return f"{fmt(c['rub'])} ₽"


def process_combo(net, cname, cnt, city, dep, cache, st, rates, ts, allowed, flight_cache):
    top_n, max_stops = int(st["top_n"]), int(st["max_stops"])
    max_lay, soft = float(st["max_layover_hours"]), st["soft_flight_filter"].upper() == "TRUE"
    limit = int(st["flight_checks_per_combo"])
    cands = build_candidates(cnt, dep, st["room_mode"], cache, allowed, st, rates)
    seen, chosen, checks = set(), [], 0
    for c in cands:
        if c["hotel_id"] in seen:
            continue
        if checks >= limit:
            break
        fid = tuple(c["tid_flight"])
        if fid not in flight_cache:
            f = None
            for t in fid:  # у 2 номеров перелёт общий: пробуем оба тура
                f = parse_flights(net, t)
                if f:
                    break
            flight_cache[fid] = f
            checks += 1
        f = flight_cache[fid]
        if f is None:
            if not soft:
                continue
            c["stops"], c["lay"] = "н/д", "н/д"
        else:
            if f["stops"] > max_stops or f["layover"] > max_lay:
                continue
            c["stops"], c["lay"] = f["stops"], f["layover"]
        seen.add(c["hotel_id"])
        chosen.append(c)
        if len(chosen) >= top_n:
            break
    usd, kzt = rates.get("USD", ""), rates.get("KZT", "")
    rows = []
    for i, c in enumerate(chosen, 1):
        rows.append([ts, cname, city, i, c["mode"], c["rub"], breakdown(c), c["orig"], c["cur"], usd,
                     c["hotel"], c["stars"], c["sea"], c["meal"] + (" (Soft)" if c["soft"] else ""),
                     c["dt"], c["nt"], c["stops"], c["lay"], c["op"], c["u1"], c["u2"], kzt])
    if not rows:
        rows.append([ts, cname, city, 0, "", 0, "", 0, "RUB", usd, "", "", "", "", "", "", "", "", "", "", "", kzt])
    log(f"{cname}/{city}: кандидатов {len(cands)}, в топе {len(chosen)}")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="без записи в data/history.csv, вывод в консоль")
    ap.add_argument("--countries")
    ap.add_argument("--cities")
    a = ap.parse_args()

    st = C.load_settings()
    countries = C.split_list(a.countries or st["countries"])
    cities = C.split_list(a.cities or st["departure_cities"])
    net = Net(int(st["max_workers"]), float(st["request_delay_sec"]))
    rates = fetch_rates(net)
    log("Курсы ЦБ:", {k: round(v, 4) for k, v in rates.items()})
    ts = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%Y-%m-%d %H:%M:%S")

    d1, d2 = C.parse_date(st["date_from"]).strftime("%d.%m.%Y"), C.parse_date(st["date_to"]).strftime("%d.%m.%Y")
    n1, n2 = int(st["nights_from"]), int(st["nights_to"])
    mode = st["room_mode"]
    comps = []
    if mode in ("both", "1_room"):
        comps.append(C.parse_comp(st["family_1room"]))
    if mode in ("both", "2_rooms"):
        comps += [C.parse_comp(st["family_room1"]), C.parse_comp(st["family_room2"])]

    allowed_by = {}
    jobs = set()
    for cn in countries:
        allowed_by[cn] = C.split_list(st.get(f"meal_{cn}", "BB,AI,UAI"))
        meal_srv = min(C.MEAL_CODES[m] for m in allowed_by[cn])
        for city in cities:
            for ad, ages in comps:
                jobs.add((C.CITIES[city], C.COUNTRIES[cn], ad, tuple(ages), meal_srv))
    log(f"Уникальных поисков: {len(jobs)}")

    cache = {}
    t0 = time.time()

    def do(j):
        dep, cnt, ad, ages, meal = j
        try:
            cache[j] = run_search(net, dep, cnt, ad, list(ages), meal, d1, d2, n1, n2)
        except Exception as e:
            log("Ошибка поиска", j, e)
            cache[j] = []

    with ThreadPoolExecutor(int(st["max_workers"])) as ex:
        list(ex.map(do, sorted(jobs)))
    log(f"Поиски завершены за {time.time() - t0:.0f} с")

    flight_cache = {}
    combos = [(cn, city) for cn in countries for city in cities]
    with ThreadPoolExecutor(int(st["max_workers"])) as ex:
        res = list(ex.map(lambda x: process_combo(net, x[0], C.COUNTRIES[x[0]], x[1], C.CITIES[x[1]], cache, st,
                                                  rates, ts, allowed_by[x[0]], flight_cache), combos))
    rows = [r for rr in res for r in rr]

    if a.dry_run:
        for r in rows:
            print(" | ".join(str(x) for x in r))
    else:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "history.csv")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new_file = not os.path.exists(path) or os.path.getsize(path) == 0
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(C.HISTORY_COLUMNS)
            w.writerows(rows)
        log(f"Записано строк: {len(rows)} -> data/history.csv")
        import build_site
        build_site.main()
    log(f"Готово за {time.time() - t0:.0f} с, блокировок: {net.blocks}")


if __name__ == "__main__":
    main()
