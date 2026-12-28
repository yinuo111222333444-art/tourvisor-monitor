"""Генерирует docs/index.html из data/history.csv (адаптивная страница, Chart.js)."""
import csv
import html
import json
import math
import os
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
LOGIN = ""  # логин GitHub; можно также задать через GITHUB_REPOSITORY (owner/repo) в Actions
REPO = "tourvisor-monitor"
COUNTRIES = ["Египет", "Таиланд", "Вьетнам"]


def edit_url():
    gr = os.environ.get("GITHUB_REPOSITORY")
    if gr:
        return f"https://github.com/{gr}/edit/main/settings.json"
    return f"https://github.com/{LOGIN or 'YOUR_LOGIN'}/{REPO}/edit/main/settings.json"


def num(x, default=0.0):
    try:
        return float(str(x).replace("\xa0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return default


def pearson(a, b):
    n = len(a)
    if n < 2:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    db = math.sqrt(sum((y - mb) ** 2 for y in b))
    if da == 0 or db == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (da * db)


def esc(x):
    return html.escape(str(x))


def fmt(n):
    return f"{int(round(n)):,}".replace(",", " ")


def build(history_path, out_path):
    rows = []
    if os.path.exists(history_path):
        with open(history_path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
    for r in rows:
        r["_total"] = num(r.get("total_price_rub"))
        r["_usd"] = num(r.get("usd_rub_rate"), None) if r.get("usd_rub_rate") else None
        r["_kzt"] = num(r.get("kzt_rub_rate"), None) if r.get("kzt_rub_rate") else None

    now = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y %H:%M")
    head = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Туры Tourvisor — мониторинг цен</title>
<style>
body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f4f6fa;color:#1c2330}}
header{{background:#1f3b73;color:#fff;padding:14px 16px}} header h1{{margin:0 0 6px;font-size:20px}}
header .meta{{font-size:14px;opacity:.95}} header a.btn{{display:inline-block;margin-top:8px;background:#fff;color:#1f3b73;
padding:7px 12px;border-radius:8px;text-decoration:none;font-weight:600;font-size:14px}}
main{{padding:12px;max-width:1100px;margin:auto}} .tabs{{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}}
.tabs button{{border:0;padding:9px 14px;border-radius:8px;background:#dde4f2;font-size:15px;cursor:pointer}}
.tabs button.on{{background:#1f3b73;color:#fff}} .pane{{display:none}} .pane.on{{display:block}}
.card{{background:#fff;border-radius:10px;padding:12px;margin-bottom:10px;box-shadow:0 1px 3px #0001}}
.card .p{{font-size:20px;font-weight:700}} .card .sub{{color:#5a6577;font-size:13px}} .row{{margin-top:4px;font-size:14px}}
a.go{{display:inline-block;margin:6px 6px 0 0;background:#1f3b73;color:#fff;padding:7px 12px;border-radius:8px;text-decoration:none;font-size:14px}}
.badge{{display:inline-block;background:#e8f0ff;color:#1f3b73;border-radius:6px;padding:1px 7px;font-size:12px;margin-right:4px}}
.empty{{padding:30px;text-align:center;color:#5a6577}} canvas{{max-height:320px}}
@media(min-width:760px){{.grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}.card{{margin:0}}}}
</style></head><body>"""

    if not any(r["_total"] > 0 for r in rows):
        body = (f'<header><h1>Туры Tourvisor</h1><div class="meta">Страница собрана: {now} МСК</div>'
                f'<a class="btn" href="{esc(edit_url())}">Изменить настройки</a></header>'
                '<main><div class="card empty">Ожидание первого сбора данных…<br>'
                'Первый запуск: Actions → monitor → Run workflow.</div></main></body></html>')
        _write(out_path, head + body)
        return

    last_ts = max(r["timestamp_msk"] for r in rows)
    last = [r for r in rows if r["timestamp_msk"] == last_ts]
    usd = next((r["_usd"] for r in last if r["_usd"]), None)
    kzt = next((r["_kzt"] for r in last if r["_kzt"]), None)
    countries = [c for c in COUNTRIES if any(r["country"] == c for r in rows)]
    countries += sorted({r["country"] for r in rows} - set(countries))

    tabs, panes, charts = [], [], {}
    for i, cn in enumerate(countries):
        tabs.append(f'<button class="{"on" if i == 0 else ""}" data-t="{i}">{esc(cn)}</button>')
        top = sorted([r for r in last if r["country"] == cn and r["_total"] > 0], key=lambda r: r["_total"])[:3]
        cards = []
        for k, r in enumerate(top, 1):
            links = f'<a class="go" href="{esc(r["tour_url_room1"])}" target="_blank">Номер 1</a>'
            if r.get("tour_url_room2"):
                links += f'<a class="go" href="{esc(r["tour_url_room2"])}" target="_blank">Номер 2</a>'
            else:
                links = f'<a class="go" href="{esc(r["tour_url_room1"])}" target="_blank">Открыть тур</a>'
            cards.append(
                f'<div class="card"><div class="sub">#{k} · {esc(r["departure_city"])} · '
                f'<span class="badge">{esc(r["rooms_config"])}</span></div>'
                f'<div class="p">{esc(r["price_breakdown"])}</div>'
                f'<div class="row"><b>{esc(r["hotel_name"])}</b> {esc(r["hotel_stars"])}★ · до моря {esc(r["beach_distance_m"])} м · {esc(r["meal_type"])}</div>'
                f'<div class="row">Вылет {esc(r["checkin_date"])} · {esc(r["nights"])} ноч.</div>'
                f'<div class="row">Перелёт: пересадок {esc(r["stops"])}, стыковка {esc(r["max_layover_hours"])} ч</div>'
                f'<div class="row">Оператор: <b>{esc(r["tour_operator"])}</b></div>{links}</div>')
        if not cards:
            cards.append('<div class="card empty">В последнем замере вариантов не найдено</div>')
        # график
        by_ts = {}
        for r in rows:
            if r["country"] == cn and r["_total"] > 0:
                d = by_ts.setdefault(r["timestamp_msk"], {"p": r["_total"], "u": r["_usd"]})
                d["p"] = min(d["p"], r["_total"])
                d["u"] = d["u"] or r["_usd"]
        ts = sorted(by_ts)
        prices = [by_ts[t]["p"] for t in ts]
        usds = [by_ts[t]["u"] for t in ts]
        pairs = [(p, u) for p, u in zip(prices, usds) if u]
        r_ = pearson([p for p, _ in pairs], [u for _, u in pairs]) if len(pairs) >= 2 else None
        charts[i] = {"labels": ts, "price": prices, "usd": usds, "name": cn}
        corr = (f"Корреляция Пирсона цена ↔ USD/RUB: <b>{r_:.2f}</b> (замеров: {len(pairs)})" if r_ is not None
                else "Корреляция Пирсона: нужно минимум 2 замера")
        panes.append(f'<div class="pane {"on" if i == 0 else ""}" id="p{i}"><div class="grid">{"".join(cards)}</div>'
                     f'<div class="card" style="margin-top:10px"><canvas id="c{i}"></canvas>'
                     f'<div class="sub" style="margin-top:6px">{corr}</div></div></div>')

    rates = f'USD/RUB: <b>{usd:.2f}</b>' if usd else 'USD/RUB: н/д'
    rates += f' · KZT/RUB: <b>{kzt:.4f}</b>' if kzt else ''
    body = (f'<header><h1>Туры Tourvisor</h1><div class="meta">Замер: {esc(last_ts)} МСК · {rates}</div>'
            f'<a class="btn" href="{esc(edit_url())}">Изменить настройки</a></header>'
            f'<main><div class="tabs">{"".join(tabs)}</div>{"".join(panes)}</main>')
    js = f"""<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script><script>
const D={json.dumps(charts, ensure_ascii=False)};
Object.keys(D).forEach(i=>{{const d=D[i];new Chart(document.getElementById('c'+i),{{type:'line',
data:{{labels:d.labels,datasets:[{{label:'Мин. цена, ₽',data:d.price,borderColor:'#1f3b73',yAxisID:'y',tension:.2}},
{{label:'USD/RUB',data:d.usd,borderColor:'#d33',borderDash:[5,4],yAxisID:'y1',tension:.2}}]}},
options:{{responsive:true,interaction:{{mode:'index',intersect:false}},plugins:{{title:{{display:true,text:d.name}}}},
scales:{{x:{{title:{{display:true,text:'Дата замера'}}}},y:{{position:'left',title:{{display:true,text:'Мин. цена, ₽'}}}},
y1:{{position:'right',grid:{{drawOnChartArea:false}},title:{{display:true,text:'USD/RUB'}}}}}}}}}});}});
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{{document.querySelectorAll('.tabs button,.pane').forEach(e=>e.classList.remove('on'));
b.classList.add('on');document.getElementById('p'+b.dataset.t).classList.add('on');}});
</script></body></html>"""
    _write(out_path, head + body + js)


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def main():
    build(os.path.join(ROOT, "data", "history.csv"), os.path.join(ROOT, "docs", "index.html"))
    print("docs/index.html обновлён")


if __name__ == "__main__":
    main()
