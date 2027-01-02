"""Генератор мобильного PWA-приложения «Турвизор-В» (docs/index.html + manifest + sw + PNG-иконки).

Включает 3 вкладки с нижней навигацией:
1. Графики — одноэкранный обзор (100dvh без скролла): 3 плитки стран, график цен и USD/RUB, топ-3 отелей.
2. Таблицы — история выгодных отелей по каждой стране с поиском и сортировкой.
3. Настройки — визуальный редактор фильтров (1/2 номера, расстояние до моря, звёзды, рейтинг + новые без рейтинга,
   питание, курорты, города, даты) с сохранением в GitHub и запуском сбора прямо со смартфона.

Использует строго стандартную библиотеку Python (включая zlib/struct для PNG-иконок).
"""
import json
import math
import os
import struct
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

import config as C

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = "yinuo111222333444-art/tourvisor-monitor"
COUNTRIES_ORDER = ["Египет", "Таиланд", "Вьетнам"]
APP_NAME = "Турвизор-В"


def repo_slug():
    return os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO


def settings_edit_url():
    return f"https://github.com/{repo_slug()}/edit/main/settings.json"


def pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (dx * dy), 2)


def _png_chunk(chunk_type, data):
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_pwa_icon(size, out_path):
    """Генерирует чёткую PNG-иконку приложения «Турвизор-В» средствами zlib/struct."""
    rows = []
    cx, cy = size * 0.5, size * 0.39
    sun_r = size * 0.21
    glow_r = size * 0.35
    wave1_y = size * 0.64
    wave2_y = size * 0.77

    for y in range(size):
        row = bytearray([0])
        ny = y / size
        bg_r = int(11 + (30 - 11) * ny)
        bg_g = int(17 + (64 - 17) * ny)
        bg_b = int(32 + (175 - 32) * ny)

        for x in range(size):
            r, g, b, a = bg_r, bg_g, bg_b, 255
            dist = math.hypot(x - cx, y - cy)

            if dist < glow_r:
                t = max(0.0, 1.0 - dist / glow_r)
                t2 = t * t * 0.48
                r = min(255, int(r + (251 - r) * t2))
                g = min(255, int(g + (191 - g) * t2))
                b = min(255, int(b + (36 - b) * t2))

            if dist <= sun_r:
                edge = min(1.0, max(0.0, (sun_r - dist) * 1.4))
                sr, sg, sb = 251, int(198 - 22 * ny), 36
                r = int(r * (1 - edge) + sr * edge)
                g = int(g * (1 - edge) + sg * edge)
                b = int(b * (1 - edge) + sb * edge)

            w1 = wave1_y + math.sin((x / size) * math.tau * 1.5) * (size * 0.032)
            if y >= w1:
                blend = min(1.0, (y - w1) * 0.9)
                r = int(r * (1 - blend) + 14 * blend)
                g = int(g * (1 - blend) + 165 * blend)
                b = int(b * (1 - blend) + 233 * blend)

            w2 = wave2_y + math.cos((x / size) * math.tau * 1.5 + 0.8) * (size * 0.028)
            if y >= w2:
                blend = min(1.0, (y - w2) * 0.9)
                r = int(r * (1 - blend) + 3 * blend)
                g = int(g * (1 - blend) + 105 * blend)
                b = int(b * (1 - blend) + 161 * blend)

            row.extend((r, g, b, a))
        rows.append(bytes(row))

    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=9))
        + _png_chunk(b"IEND", b"")
    )
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(png)


def write_pwa_assets(docs_dir):
    manifest = {
        "name": APP_NAME,
        "short_name": APP_NAME,
        "description": "Мониторинг цен на туры: графики, таблицы по странам и настройки",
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
    with open(os.path.join(docs_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    sw_js = """const CACHE_NAME = 'tourvisor-v-app-v3';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

// Network-First: при каждом открытии загружаются свежие цены и настройки
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    fetch(event.request, { cache: 'no-store' })
      .then((response) => {
        if (response && response.ok && response.type === 'basic') {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        }
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});
"""
    with open(os.path.join(docs_dir, "sw.js"), "w", encoding="utf-8") as f:
        f.write(sw_js)

    generate_pwa_icon(192, os.path.join(docs_dir, "icon-192.png"))
    generate_pwa_icon(512, os.path.join(docs_dir, "icon-512.png"))


def load_history(history_json_path):
    if not os.path.exists(history_json_path):
        return []
    try:
        with open(history_json_path, encoding="utf-8") as f:
            db = json.load(f)
        if isinstance(db, dict) and isinstance(db.get("runs"), list):
            return db["runs"]
    except Exception:
        pass
    return []


def compute_correlations(runs, countries):
    out = {}
    for cn in countries:
        xs, ys = [], []
        for run in runs:
            usd = run.get("usd_rub")
            cards = (run.get("countries") or {}).get(cn) or []
            if usd and cards and cards[0].get("total_price_rub"):
                xs.append(float(cards[0]["total_price_rub"]))
                ys.append(float(usd))
        out[cn] = pearson(xs, ys)
    return out


def build_html(runs, current_settings):
    built_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m %H:%M")
    countries = list(COUNTRIES_ORDER)
    for r in runs:
        for cn in (r.get("countries") or {}):
            if cn not in countries:
                countries.append(cn)
    corrs = compute_correlations(runs, countries)

    payload = {
        "app_name": APP_NAME,
        "built_msk": built_msk,
        "repo": repo_slug(),
        "edit_url": settings_edit_url(),
        "countries": countries,
        "all_cities": list(C.CITIES.keys()),
        "max_cities": C.MAX_DEPARTURE_CITIES,
        "city_aliases": C.CITY_ALIASES,
        "regions_by_country": {k: list(v.keys()) for k, v in C.REGIONS_BY_COUNTRY.items()},
        "all_meals": ["BB", "HB", "FB", "AI", "UAI"],
        "correlations": corrs,
        "settings": current_settings,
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
<title>{APP_NAME}</title>
<link rel="manifest" href="manifest.json">
<link rel="icon" type="image/png" href="icon-192.png">
<link rel="apple-touch-icon" href="icon-192.png">
<style>
:root {{
  --bg: #0b1120;
  --surface: #131c31;
  --surface-2: #1b2742;
  --border: rgba(148, 163, 184, 0.16);
  --text: #f1f5f9;
  --muted: #94a3b8;
  --eg: #f59e0b;
  --th: #10b981;
  --vn: #38bdf8;
  --usd: #f43f5e;
  --good: #22c55e;
  --bad: #ef4444;
  --warn: #fb923c;
  --primary: #2563eb;
}}
* {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
html, body {{
  margin: 0;
  padding: 0;
  width: 100%;
  height: 100dvh;
  overflow: hidden;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  font-size: 13px;
  line-height: 1.25;
}}
.app {{
  height: 100dvh;
  max-width: 680px;
  margin: 0 auto;
  padding: env(safe-area-inset-top, 4px) 8px 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
  overflow: hidden;
}}

/* Верхняя полоса */
.topbar {{
  flex: 0 0 auto;
  height: 34px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 0 8px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
}}
.topbar-left {{
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
}}
.brand {{
  font-weight: 800;
  font-size: 12.5px;
  color: #38bdf8;
  letter-spacing: -0.02em;
}}
.ts-pill {{
  font-weight: 600;
  font-size: 11px;
  color: var(--text);
}}
.rates {{
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}}
.rates b {{ color: #e2e8f0; font-weight: 600; }}
.icon-btn {{
  width: 26px;
  height: 26px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  font-size: 13px;
  cursor: pointer;
  padding: 0;
  flex-shrink: 0;
}}
.icon-btn.pwa-ready {{
  border-color: rgba(56, 189, 248, 0.65);
  background: rgba(56, 189, 248, 0.18);
}}

/* Контейнер вкладок */
.views {{
  flex: 1 1 0;
  min-height: 0;
  position: relative;
  overflow: hidden;
}}
.view {{
  position: absolute;
  inset: 0;
  display: none;
  flex-direction: column;
  gap: 5px;
  overflow: hidden;
}}
.view.active {{ display: flex; }}
.view.scroll-view {{
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  padding-bottom: 10px;
}}

/* === ВКЛАДКА 1: ГРАФИКИ (100dvh без скролла) === */
.tiles {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(0, 1fr));
  gap: 4px;
}}
.tile {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 2.5px solid var(--accent, var(--border));
  border-radius: 10px;
  padding: 5px 6px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 1.5px;
  min-width: 0;
  transition: transform .1s ease, background .15s ease;
}}
.tile:active {{ transform: scale(0.98); }}
.tile.active {{
  background: var(--surface-2);
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent) inset;
}}
.tile.dim {{ opacity: 0.5; }}
.tile-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 2px;
}}
.tile-name {{
  font-size: 10.5px;
  font-weight: 700;
  color: var(--accent);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-delta {{
  font-size: 9.5px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.tile-delta.down {{ color: var(--good); }}
.tile-delta.up {{ color: var(--bad); }}
.tile-delta.flat {{ color: var(--muted); }}
.tile-price {{
  font-size: 15px;
  font-weight: 800;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.tile-meta {{
  font-size: 9.5px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-badges {{
  display: flex;
  align-items: center;
  gap: 3px;
  font-size: 9.5px;
  color: #cbd5e1;
  white-space: nowrap;
  overflow: hidden;
}}
.tile-badges .shuttle {{ color: var(--warn); font-weight: 700; }}

.chart-card {{
  flex: 1.02 1 0;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 4px 7px 3px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow: hidden;
}}
.chart-bar {{
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  font-size: 9.5px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
}}
.legend {{
  display: flex;
  align-items: center;
  gap: 6px;
}}
.leg-item {{
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: #cbd5e1;
  font-weight: 600;
}}
.dot {{ width: 6.5px; height: 6.5px; border-radius: 50%; display: inline-block; }}
.dot.dash {{ width: 9px; height: 0; border-radius: 0; border-top: 2px dashed var(--usd); }}
.corr {{ font-variant-numeric: tabular-nums; overflow: hidden; text-overflow: ellipsis; }}
.corr b {{ color: #e2e8f0; }}
.chart-wrap {{ flex: 1 1 0; min-height: 0; position: relative; width: 100%; }}
.chart-wrap canvas {{ display: block; width: 100% !important; height: 100% !important; }}

.hotels-wrap {{
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow: hidden;
}}
.section-bar {{
  flex: 0 0 auto;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 0 4px;
  font-size: 10.5px;
  color: var(--muted);
}}
.section-bar.hist {{
  background: rgba(245, 158, 11, 0.14);
  border: 1px solid rgba(245, 158, 11, 0.35);
  border-radius: 7px;
  padding: 0 6px;
  color: #fde68a;
}}
.sec-left {{
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.pill-btn {{
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  border-radius: 6px;
  padding: 1px 7px;
  font-size: 10px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
}}
.pill-btn.active {{
  background: rgba(56, 189, 248, 0.18);
  border-color: rgba(56, 189, 248, 0.5);
  color: #bae6fd;
}}
.hotels-list {{
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  overflow: hidden;
}}
.hrow {{
  flex: 1 1 0;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent, var(--border));
  border-radius: 9px;
  padding: 4px 7px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  cursor: pointer;
  overflow: hidden;
}}
.hrow:active {{ background: var(--surface-2); }}
.hrow-body {{
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
}}
.hrow-l1, .hrow-l2 {{
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
}}
.cbadge {{
  font-size: 9.5px;
  font-weight: 800;
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(255,255,255,0.08);
  color: var(--accent);
  flex-shrink: 0;
}}
.hprice {{
  font-size: 13.5px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  flex-shrink: 0;
}}
.hcity {{
  font-size: 10.5px;
  color: #cbd5e1;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.hdates {{
  font-size: 10px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}}
.rmpill {{
  font-size: 9.5px;
  font-weight: 700;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--surface-2);
  color: #cbd5e1;
  flex-shrink: 0;
}}
.hname {{
  font-size: 11px;
  font-weight: 600;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1 1 auto;
  min-width: 40px;
}}
.hstars {{ font-size: 10px; color: #fbbf24; font-weight: 700; flex-shrink: 0; }}
.hnew {{ font-size: 9.5px; color: #38bdf8; font-weight: 700; flex-shrink: 0; }}
.hmeal {{ font-size: 9.5px; font-weight: 700; color: #93c5fd; flex-shrink: 0; }}
.htag {{ font-size: 9.5px; color: #cbd5e1; flex-shrink: 0; }}
.htag.warn {{ color: var(--warn); font-weight: 700; }}
.hopen {{
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--muted);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;
}}
.empty-row {{
  flex: 1 1 0;
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--muted);
  font-size: 12px;
  text-align: center;
  padding: 10px;
}}

/* === ВКЛАДКА 2: ТАБЛИЦЫ ПО СТРАНАМ === */
.subtabs {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(0, 1fr));
  gap: 4px;
}}
.subtab {{
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  border-radius: 9px;
  padding: 7px 4px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  text-align: center;
}}
.subtab.active {{
  background: var(--surface-2);
  color: var(--accent, var(--text));
  border-color: var(--accent, var(--primary));
}}
.tbl-controls {{
  flex: 0 0 auto;
  display: flex;
  gap: 5px;
}}
.tbl-input {{
  flex: 1 1 auto;
  min-width: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--text);
  padding: 6px 9px;
  font-size: 12px;
  outline: none;
}}
.tbl-select {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--text);
  padding: 6px 7px;
  font-size: 11.5px;
  outline: none;
}}
.tbl-scroll {{
  flex: 1 1 0;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
}}
.hist-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}}
.hist-table th {{
  position: sticky;
  top: 0;
  background: var(--surface-2);
  color: var(--muted);
  font-size: 10px;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  text-align: left;
  padding: 7px 6px;
  border-bottom: 1px solid var(--border);
  z-index: 2;
}}
.hist-table td {{
  padding: 7px 6px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.1);
  vertical-align: middle;
}}
.hist-table tr.t-group td {{
  background: rgba(56, 189, 248, 0.08);
  border-top: 1px solid rgba(56, 189, 248, 0.22);
  border-bottom: 1px solid rgba(56, 189, 248, 0.18);
  padding: 5px 7px;
  cursor: default;
}}
.t-group-flex {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}}
.t-group-title {{ font-size: 11px; font-weight: 800; color: #7dd3fc; }}
.t-group-meta {{ font-size: 10px; color: var(--muted); font-variant-numeric: tabular-nums; }}
.hist-table tr {{ cursor: pointer; }}
.hist-table tbody tr:active {{ background: rgba(56, 189, 248, 0.12); }}
.t-date {{ font-variant-numeric: tabular-nums; color: var(--muted); font-size: 10.5px; white-space: nowrap; }}
.t-price {{ font-weight: 800; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.t-sub {{ display: block; font-size: 10px; color: var(--muted); font-weight: 400; margin-top: 1px; }}
.t-hotel {{ font-weight: 600; color: #e2e8f0; max-width: 155px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

/* === ВКЛАДКА 3: НАСТРОЙКИ === */
.set-card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 11px;
  padding: 10px 11px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.set-title {{
  font-size: 11.5px;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #93c5fd;
}}
.field {{
  display: flex;
  flex-direction: column;
  gap: 4px;
}}
.field-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.field label {{
  font-size: 11.5px;
  color: #cbd5e1;
  font-weight: 600;
}}
.chips {{
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}}
.chip {{
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
  border-radius: 8px;
  padding: 5px 9px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}}
.chip.on {{
  background: rgba(37, 99, 235, 0.28);
  border-color: #38bdf8;
  color: #f8fafc;
}}
.inp {{
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--text);
  padding: 6px 8px;
  font-size: 12.5px;
  width: 100%;
  outline: none;
}}
.inp:focus {{ border-color: #38bdf8; }}
.grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }}
.grid-3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 6px; }}
.toggle {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 0;
  cursor: pointer;
}}
.toggle span {{ font-size: 12px; color: #e2e8f0; }}
.toggle input {{
  width: 18px;
  height: 18px;
  accent-color: #38bdf8;
  flex-shrink: 0;
}}
.btn-row {{
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
}}
.btn-main {{
  border: 0;
  border-radius: 10px;
  padding: 11px 12px;
  font-size: 13px;
  font-weight: 800;
  color: #fff;
  background: linear-gradient(135deg, #2563eb, #0284c7);
  cursor: pointer;
  text-align: center;
}}
.btn-main:disabled {{ opacity: 0.55; cursor: wait; }}
.btn-sec {{
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 9px 10px;
  font-size: 12px;
  font-weight: 700;
  color: #e2e8f0;
  background: var(--surface-2);
  cursor: pointer;
  text-align: center;
  text-decoration: none;
}}
.hint {{
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.35;
}}
.status-msg {{
  font-size: 11.5px;
  padding: 7px 9px;
  border-radius: 8px;
  display: none;
}}
.status-msg.ok {{ display: block; background: rgba(34, 197, 94, 0.16); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.35); }}
.status-msg.err {{ display: block; background: rgba(239, 68, 68, 0.16); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.35); }}
.status-msg.info {{ display: block; background: rgba(56, 189, 248, 0.16); color: #bae6fd; border: 1px solid rgba(56, 189, 248, 0.35); }}

/* Нижняя панель навигации */
.bottom-nav {{
  flex: 0 0 auto;
  height: calc(48px + env(safe-area-inset-bottom, 0px));
  padding-bottom: env(safe-area-inset-bottom, 0px);
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: var(--surface);
  border-top: 1px solid var(--border);
  border-radius: 12px 12px 0 0;
  margin: 0 -8px;
}}
.nav-btn {{
  border: 0;
  background: transparent;
  color: var(--muted);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  cursor: pointer;
  font-size: 10.5px;
  font-weight: 700;
  padding: 4px 0;
}}
.nav-btn .ico {{ font-size: 16px; line-height: 1.1; }}
.nav-btn.active {{ color: #38bdf8; }}

/* Модальное окно / Bottom-sheet подробностей тура */
.modal-bg {{
  position: fixed;
  inset: 0;
  background: rgba(2, 6, 23, 0.72);
  backdrop-filter: blur(4px);
  display: none;
  align-items: flex-end;
  justify-content: center;
  z-index: 100;
  padding: 8px;
}}
.modal-bg.open {{ display: flex; }}
.sheet {{
  width: 100%;
  max-width: 560px;
  max-height: 88dvh;
  overflow-y: auto;
  background: #111a2e;
  border: 1px solid rgba(148, 163, 184, 0.25);
  border-radius: 16px;
  padding: 14px 14px calc(14px + env(safe-area-inset-bottom, 0px));
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
  display: flex;
  flex-direction: column;
  gap: 10px;
}}
.sheet-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
.sheet-title {{ font-size: 16px; font-weight: 800; line-height: 1.25; }}
.sheet-sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
.close-btn {{
  width: 30px; height: 30px; border-radius: 8px;
  border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
  font-size: 16px; cursor: pointer; flex-shrink: 0;
}}
.sheet-price {{
  background: var(--surface-2); border-radius: 10px; padding: 10px 12px;
  display: flex; flex-direction: column; gap: 3px;
}}
.sheet-price .big {{ font-size: 20px; font-weight: 800; color: #fff; }}
.sheet-price .sub {{ font-size: 12px; color: #cbd5e1; }}
.act-tag {{
  display: inline-block;
  font-size: 10.5px;
  font-weight: 700;
  color: #86efac;
  background: rgba(34, 197, 94, 0.14);
  border: 1px solid rgba(34, 197, 94, 0.3);
  border-radius: 6px;
  padding: 1px 6px;
  margin-top: 2px;
  width: fit-content;
}}
.sheet-box {{
  background: rgba(255, 255, 255, 0.03); border: 1px solid var(--border);
  border-radius: 10px; padding: 9px 11px; display: flex; flex-direction: column; gap: 4px; font-size: 12.5px;
}}
.sheet-box.warn {{ border-color: rgba(251, 146, 60, 0.5); background: rgba(251, 146, 60, 0.08); }}
.box-label {{ font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); font-weight: 700; }}
.leg-line {{ font-size: 12px; color: #e2e8f0; font-variant-numeric: tabular-nums; }}
.quote {{ font-size: 11.5px; color: #cbd5e1; font-style: italic; }}
.sheet-actions {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px; margin-top: 2px; }}
.act-btn {{
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  padding: 10px; border-radius: 10px; text-decoration: none; font-weight: 700; font-size: 12.5px; text-align: center;
}}
.act-primary {{ background: #2563eb; color: #fff; }}
.act-secondary {{ background: #0f766e; color: #fff; }}
.act-map {{ background: var(--surface-2); color: #e2e8f0; border: 1px solid var(--border); }}
.toast {{
  position: fixed; bottom: 62px; left: 50%; transform: translateX(-50%);
  background: #1e293b; color: #f8fafc; border: 1px solid rgba(148, 163, 184, 0.35);
  padding: 8px 12px; border-radius: 10px; font-size: 12px; z-index: 200;
  display: none; max-width: 92vw; text-align: center;
}}
</style>
</head>
<body>
<div class="app">
  <!-- Верхняя полоса -->
  <header class="topbar">
    <div class="topbar-left">
      <span class="brand">{APP_NAME}</span>
      <span class="ts-pill" id="topTs">—</span>
      <div class="rates" id="topRates"></div>
    </div>
    <button class="icon-btn" id="pwaBtn" type="button" title="Установить приложение «{APP_NAME}»">📲</button>
  </header>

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

    <!-- ВКЛАДКА 2: ТАБЛИЦЫ ПО СТРАНАМ -->
    <section class="view" id="view-tables">
      <div class="subtabs" id="tblCountryTabs"></div>
      <div class="tbl-controls">
        <input class="tbl-input" id="tblSearch" type="search" placeholder="Поиск по отелю, курорту, городу…">
        <select class="tbl-select" id="tblSort">
          <option value="date_desc">Свежие</option>
          <option value="price_asc">Дешевле</option>
        </select>
      </div>
      <div class="tbl-scroll">
        <table class="hist-table">
          <thead>
            <tr>
              <th>Замер</th>
              <th>Цена</th>
              <th>Отель · Пляж</th>
              <th>Рейс</th>
            </tr>
          </thead>
          <tbody id="tblBody"></tbody>
        </table>
      </div>
    </section>

    <!-- ВКЛАДКА 3: НАСТРОЙКИ ПРИЛОЖЕНИЯ -->
    <section class="view scroll-view" id="view-settings">
      <div class="set-card">
        <div class="set-title">Фильтры по странам</div>
        <div class="subtabs" id="setCountryTabs"></div>
        <div id="setCountryBody" style="display:flex;flex-direction:column;gap:8px;"></div>
      </div>

      <div class="set-card">
        <div class="set-title">Пляж и расстояние до моря</div>
        <div class="field">
          <div class="field-row">
            <label for="setMaxBeach">Макс. расстояние до моря (м)</label>
            <input class="inp" id="setMaxBeach" type="number" min="50" max="5000" step="50" style="width:92px;text-align:right;">
          </div>
          <div class="chips" id="beachPresetChips"></div>
        </div>
        <label class="toggle">
          <span>Исключать отели с шаттлом / автобусом до пляжа</span>
          <input type="checkbox" id="setExcludeShuttle">
        </label>
      </div>

      <div class="set-card">
        <div class="set-title">Даты, ночи и перелёт</div>
        <div class="grid-2">
          <div class="field">
            <label for="setDateFrom">Вылет с (ДД.ММ.ГГГГ)</label>
            <input class="inp" id="setDateFrom" type="text">
          </div>
          <div class="field">
            <label for="setDateTo">Вылет по</label>
            <input class="inp" id="setDateTo" type="text">
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label for="setNightsFrom">Ночей от</label>
            <input class="inp" id="setNightsFrom" type="number" min="1" max="30">
          </div>
          <div class="field">
            <label for="setNightsTo">Ночей до</label>
            <input class="inp" id="setNightsTo" type="number" min="1" max="30">
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label for="setMaxStops">Макс. пересадок</label>
            <select class="inp" id="setMaxStops">
              <option value="0">Только прямые (0)</option>
              <option value="1">До 1 пересадки</option>
              <option value="2">До 2 пересадок</option>
            </select>
          </div>
          <div class="field">
            <label for="setMaxLayover">Макс. стыковка (ч)</label>
            <input class="inp" id="setMaxLayover" type="number" min="1" max="24" step="0.5">
          </div>
        </div>
        <label class="toggle">
          <span>Только профильный аэропорт курорта (без прилёта в Бангкок / др. город)</span>
          <input type="checkbox" id="setStrictAirport">
        </label>
        <label class="toggle">
          <span>🛡️ Исключать пересадки в Персидском заливе (ОАЭ, Доха, Бахрейн, Кувейт, Оман)</span>
          <input type="checkbox" id="setExcludeGulf">
        </label>
        <label class="toggle">
          <span>🚫 Исключать GDS-сборщиков (PAC Group и др.) — только классические ТО</span>
          <input type="checkbox" id="setExcludeGds">
        </label>
      </div>

      <div class="set-card">
        <div class="field-row">
          <div class="set-title">Города вылета</div>
          <span class="hint" id="citiesCount" style="font-weight:700;color:#bae6fd;">0 / 20</span>
        </div>
        <div class="chips" id="setCitiesChips"></div>
        <div style="display:flex;gap:5px;">
          <input class="inp" id="addCityInput" type="search" placeholder="Добавить город (Москва, Тюмень, Самара, Пермь…)">
          <button class="pill-btn active" id="addCityBtn" type="button">+ Добавить</button>
        </div>
        <div class="chips" id="citySuggestChips"></div>
        <div class="hint" id="citiesHint">Нажмите на активный город, чтобы убрать, или выберите новый из 107 городов Tourvisor (до 20 шт.).</div>
        <div class="grid-3" style="margin-top:4px;">
          <div class="field">
            <label for="setFam1">1 номер</label>
            <input class="inp" id="setFam1" type="text">
          </div>
          <div class="field">
            <label for="setFamR1">2 ном. (№1)</label>
            <input class="inp" id="setFamR1" type="text">
          </div>
          <div class="field">
            <label for="setFamR2">2 ном. (№2)</label>
            <input class="inp" id="setFamR2" type="text">
          </div>
        </div>
        <div class="hint">Формат состава: взрослые:возрасты детей через запятую (например 2:7,13,15).</div>
      </div>

      <div class="set-card">
        <div class="set-title">Сохранение на смартфоне и запуск</div>
        <div class="field">
          <label for="ghTokenInput">GitHub Token (хранится только в памяти этого телефона)</label>
          <div style="display:flex;gap:5px;">
            <input class="inp" id="ghTokenInput" type="password" placeholder="Вставьте GitHub Token (для сохранения в 1 клик)">
            <button class="pill-btn" id="clearTokenBtn" type="button">Очистить</button>
          </div>
          <div class="hint">Если указать токен один раз — кнопка ниже сама сохранит settings.json в GitHub и запустит новый сбор цен. Без токена JSON скопируется в буфер и откроется редактор GitHub.</div>
        </div>
        <div id="setStatus" class="status-msg"></div>
        <div class="btn-row">
          <button class="btn-main" id="saveAndRunBtn" type="button">💾 Сохранить настройки и запустить сбор</button>
          <button class="btn-sec" id="runOnlyBtn" type="button">🔄 Запустить сбор с текущими настройками</button>
          <button class="btn-sec" id="installPwaCardBtn" type="button">📲 Установить «{APP_NAME}» на главный экран</button>
          <a class="btn-sec" href="./combo/">🏆 Открыть единое «Тур+Авиа-В» (Туры + Авиасейлс) ↗</a>
          <a class="btn-sec" href="./tourvisor-v.apk" download="Tourvisor-V.apk">📦 Скачать APK для Android (на другой телефон / почту)</a>
        </div>
      </div>
    </section>
  </div>

  <!-- Нижняя панель навигации -->
  <nav class="bottom-nav">
    <button class="nav-btn active" data-tab="charts" type="button"><span class="ico">📊</span><span>Графики</span></button>
    <button class="nav-btn" data-tab="tables" type="button"><span class="ico">📋</span><span>Таблицы</span></button>
    <button class="nav-btn" data-tab="settings" type="button"><span class="ico">⚙️</span><span>Настройки</span></button>
  </nav>
</div>

<!-- Всплывающая карточка подробностей тура -->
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
  "Новосибирск": "Нск", "Омск": "Омск", "Москва": "Мск", "С.Петербург": "СПб",
  "Самара": "Сам", "Тюмень": "Тюм", "Пермь": "Пермь", "Красноярск": "Крск",
  "Сургут": "Сург", "Иркутск": "Ирк", "Барнаул": "Барн", "Оренбург": "Орен",
  "Астана": "Аст", "Алматы": "Алм", "Костанай": "Кост", "Актобе": "Акт",
  "Шымкент": "Шым", "Караганды": "Кар", "Бишкек": "Биш", "Минск": "Минск", "Сочи": "Сочи"
}};
const TOKEN_KEY = "tv_v_github_token";

let activeTab = "charts";
let selectedRunIdx = Math.max(0, APP.runs.length - 1);
let selectedCountry = null;
let tblCountry = APP.countries[0] || "Египет";
let setCountry = APP.countries[0] || "Египет";
let draftSettings = JSON.parse(JSON.stringify(APP.settings || {{}}));
let chart = null;

function esc(s) {{
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}}
function fmtRub(n) {{
  if (!n && n !== 0) return "—";
  return Math.round(n).toString().replace(/\\B(?=(\\d{{3}})+(?!\\d))/g, " ") + " ₽";
}}
function fmtK(n) {{
  if (!n) return "—";
  return Math.round(n / 1000) + " т.₽";
}}
function shortTs(ts) {{
  if (!ts) return "—";
  const m = String(ts).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})\\s+(\\d{{2}}:\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}} ${{m[4]}}` : ts;
}}
function shortDate(iso) {{
  if (!iso) return "";
  const m = String(iso).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}}` : iso;
}}
function shortCity(c) {{ return SHORT_CITY[c] || c || ""; }}
function showToast(msg) {{
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => {{ el.style.display = "none"; }}, 3400);
}}

// === PWA ===
let deferredPrompt = null;
const pwaBtn = document.getElementById("pwaBtn");
window.addEventListener("beforeinstallprompt", (e) => {{
  e.preventDefault();
  deferredPrompt = e;
  pwaBtn.classList.add("pwa-ready");
}});
async function triggerPwaInstall() {{
  if (deferredPrompt) {{
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    pwaBtn.classList.remove("pwa-ready");
  }} else {{
    showToast("В Chrome нажмите ⋮ (меню) → «Установить приложение» / «На главный экран»");
  }}
}}
pwaBtn.addEventListener("click", triggerPwaInstall);
document.getElementById("installPwaCardBtn").addEventListener("click", triggerPwaInstall);
if ("serviceWorker" in navigator) {{
  navigator.serviceWorker.register("./sw.js").catch(() => {{}});
}}

// === НАВИГАЦИЯ ПО ВКЛАДКАМ ===
document.querySelectorAll(".nav-btn").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    const tab = btn.dataset.tab;
    if (tab === activeTab) return;
    activeTab = tab;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + tab));
    if (tab === "charts" && chart) {{
      setTimeout(() => chart.resize(), 30);
    }} else if (tab === "tables") {{
      renderTableView();
    }} else if (tab === "settings") {{
      renderSettingsView();
    }}
  }});
}});

// === ВКЛАДКА 1: ГРАФИКИ И ОБЗОР ===
function renderHeader(run) {{
  document.getElementById("topTs").textContent = run ? shortTs(run.timestamp_msk) : APP.built_msk;
  const usd = run && run.usd_rub ? `$${{Number(run.usd_rub).toFixed(1)}}` : "$—";
  const kzt = run && run.kzt_rub ? `₸${{Number(run.kzt_rub).toFixed(3)}}` : "₸—";
  document.getElementById("topRates").innerHTML = `<span><b>${{usd}}</b></span><span><b>${{kzt}}</b></span>`;
}}

function renderCorr() {{
  const parts = APP.countries.map((cn) => {{
    const r = APP.correlations[cn];
    const sc = SHORT_CN[cn] || cn.slice(0, 2);
    return r == null ? null : `${{sc}} <b>${{r.toFixed(2)}}</b>`;
  }}).filter(Boolean);
  document.getElementById("corrBar").innerHTML = parts.length ? `r: ${{parts.join(" · ")}}` : `r: ≥2 замера`;
}}

function renderTiles(run, prevRun) {{
  const el = document.getElementById("tiles");
  el.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const cards = (run && run.countries && run.countries[cn]) || [];
    const best = cards[0] || null;
    const prevCards = (prevRun && prevRun.countries && prevRun.countries[cn]) || [];
    const prevBest = prevCards[0] || null;

    let deltaHtml = `<span class="tile-delta flat">•</span>`;
    if (best && prevBest && prevBest.total_price_rub) {{
      const diffK = Math.round((best.total_price_rub - prevBest.total_price_rub) / 1000);
      if (diffK < 0) deltaHtml = `<span class="tile-delta down">▼${{diffK}}т</span>`;
      else if (diffK > 0) deltaHtml = `<span class="tile-delta up">▲+${{diffK}}т</span>`;
      else deltaHtml = `<span class="tile-delta flat">=0</span>`;
    }}

    const tile = document.createElement("div");
    const isActive = selectedCountry === cn;
    const isDim = selectedCountry !== null && !isActive;
    tile.className = "tile" + (isActive ? " active" : "") + (isDim ? " dim" : "");
    tile.style.setProperty("--accent", COLORS[cn] || "#94a3b8");

    if (best) {{
      const fl = best.stops === 0 ? "✈️прям" : (best.stops != null ? `✈️${{best.stops}}пер` : "✈️уточн");
      const bCls = best.has_shuttle ? "shuttle" : "";
      const tileBeach = best.has_shuttle
        ? (String(best.beach_badge || "").includes("Автобус") ? "⚠️автоб." : "🚌шаттл")
        : (best.beach_distance_m ? `🏖️${{best.beach_distance_m}}м` : "🏖️1-я л.");
      tile.innerHTML = `
        <div class="tile-head"><span class="tile-name">${{esc(cn)}}</span>${{deltaHtml}}</div>
        <div class="tile-price">${{fmtK(best.total_price_rub)}}</div>
        <div class="tile-meta">${{esc(shortCity(best.departure_city))}} · ${{esc(best.rooms_short || "")}}</div>
        <div class="tile-badges"><span>${{esc(fl)}}</span><span class="${{bCls}}">${{esc(tileBeach)}}</span></div>`;
    }} else {{
      tile.innerHTML = `
        <div class="tile-head"><span class="tile-name">${{esc(cn)}}</span></div>
        <div class="tile-price">—</div>
        <div class="tile-meta">нет туров</div>
        <div class="tile-badges">&nbsp;</div>`;
    }}

    tile.onclick = () => {{
      selectedCountry = (selectedCountry === cn) ? null : cn;
      renderDashboard(false);
      updateChartHighlight();
    }};
    el.appendChild(tile);
  }});
}}

function renderHotels(run) {{
  const secBar = document.getElementById("secBar");
  const list = document.getElementById("hotelsList");
  const isLatest = selectedRunIdx === APP.runs.length - 1;

  if (!run) {{
    secBar.className = "section-bar";
    secBar.innerHTML = `<span class="sec-left">Ожидание первого замера…</span>`;
    list.innerHTML = `<div class="empty-row">Запустите сбор цен во вкладке «Настройки» или GitHub Actions</div>`;
    return;
  }}

  const modeLabel = selectedCountry ? `${{selectedCountry}} · Топ-3` : "Лучшие туры (Все)";
  if (!isLatest) {{
    secBar.className = "section-bar hist";
    secBar.innerHTML = `
      <span class="sec-left">📅 ${{esc(shortTs(run.timestamp_msk))}} · ${{esc(modeLabel)}}</span>
      <button class="pill-btn" id="backLatestBtn" type="button">К последнему</button>`;
    document.getElementById("backLatestBtn").onclick = () => {{
      selectedRunIdx = APP.runs.length - 1;
      renderDashboard(false);
      updateChartHighlight();
    }};
  }} else {{
    secBar.className = "section-bar";
    secBar.innerHTML = `
      <span class="sec-left">${{esc(modeLabel)}}</span>
      <button class="pill-btn ${{selectedCountry === null ? "active" : ""}}" id="allModeBtn" type="button">Все</button>`;
    document.getElementById("allModeBtn").onclick = () => {{
      if (selectedCountry !== null) {{
        selectedCountry = null;
        renderDashboard(false);
        updateChartHighlight();
      }}
    }};
  }}

  let items = [];
  if (selectedCountry) {{
    items = ((run.countries && run.countries[selectedCountry]) || []).slice(0, 3).map((c, idx) => ({{
      card: c, badge: "#" + (idx + 1), color: COLORS[selectedCountry] || "#94a3b8"
    }}));
  }} else {{
    APP.countries.forEach((cn) => {{
      const c = ((run.countries && run.countries[cn]) || [])[0];
      if (c) items.push({{ card: c, badge: SHORT_CN[cn] || cn.slice(0, 2), color: COLORS[cn] || "#94a3b8" }});
    }});
  }}

  list.innerHTML = "";
  if (!items.length) {{
    list.innerHTML = `<div class="empty-row">По выбранным фильтрам предложений не найдено</div>`;
    return;
  }}

  items.forEach(({{ card, badge, color }}) => {{
    const row = document.createElement("div");
    row.className = "hrow";
    row.style.setProperty("--accent", color);
    const starsStr = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
    const ratHtml = card.hotel_rating > 0
      ? `<span class="hstars">${{esc(starsStr)}} ${{Number(card.hotel_rating).toFixed(1)}}</span>`
      : `<span class="hstars">${{esc(starsStr)}}</span><span class="hnew">новый</span>`;
    const beachWarn = card.has_shuttle ? " warn" : "";
    const noBagHtml = card.baggage_included === false ? `<span class="htag warn">🎒без баг.</span>` : "";
    row.innerHTML = `
      <div class="hrow-body">
        <div class="hrow-l1">
          <span class="cbadge">${{esc(badge)}}</span>
          <span class="hprice">${{fmtRub(card.total_price_rub)}}</span>
          <span class="hcity">${{esc(shortCity(card.departure_city))}}</span>
          <span class="hdates">${{esc(shortDate(card.checkin_date))}}·${{esc(card.nights)}}н</span>
          <span class="rmpill">${{esc(card.rooms_short || "")}}</span>
        </div>
        <div class="hrow-l2">
          <span class="hname">${{esc(card.hotel_name)}}</span>
          ${{ratHtml}}
          <span class="hmeal">${{esc(card.meal_type)}}</span>
          <span class="htag">${{esc(card.flight_badge || "✈️—")}}</span>
          <span class="htag${{beachWarn}}">${{esc(card.beach_badge || "")}}</span>
          ${{noBagHtml}}
        </div>
      </div>
      <div class="hopen">↗</div>`;
    row.onclick = () => openModal(card, run.timestamp_msk);
    list.appendChild(row);
  }});
}}

function initChart() {{
  if (!APP.runs.length || typeof Chart === "undefined") return;
  const ctx = document.getElementById("mainChart").getContext("2d");
  const labels = APP.runs.map((r) => shortTs(r.timestamp_msk));
  const ptR = APP.runs.length <= 14 ? 4.5 : 2.8;

  const datasets = APP.countries.map((cn) => ({{
    label: cn,
    data: APP.runs.map((r) => {{
      const c = ((r.countries && r.countries[cn]) || [])[0];
      return c ? c.total_price_rub : null;
    }}),
    borderColor: COLORS[cn] || "#94a3b8",
    backgroundColor: COLORS[cn] || "#94a3b8",
    borderWidth: 2.2,
    tension: 0.25,
    spanGaps: true,
    yAxisID: "y",
    pointRadius: (c2) => (c2.dataIndex === selectedRunIdx ? ptR + 2.5 : ptR),
    pointHoverRadius: ptR + 3,
    pointHitRadius: 22,
    pointBorderColor: "#0b1120",
    pointBorderWidth: 1.5,
  }}));

  datasets.push({{
    label: "USD/RUB",
    data: APP.runs.map((r) => r.usd_rub || null),
    borderColor: "#f43f5e",
    backgroundColor: "#f43f5e",
    borderWidth: 1.5,
    borderDash: [4, 3],
    tension: 0.2,
    spanGaps: true,
    yAxisID: "y1",
    pointRadius: (c2) => (c2.dataIndex === selectedRunIdx ? 4 : 2),
    pointHitRadius: 18,
  }});

  chart = new Chart(ctx, {{
    type: "line",
    data: {{ labels, datasets }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: {{ duration: 200 }},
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
          backgroundColor: "rgba(15, 23, 42, 0.94)",
          borderColor: "rgba(148, 163, 184, 0.25)",
          borderWidth: 1,
          titleFont: {{ size: 11 }},
          bodyFont: {{ size: 11 }},
          padding: 7,
          callbacks: {{
            label: (c) => c.dataset.yAxisID === "y1"
              ? ` USD: ${{Number(c.parsed.y).toFixed(2)}} ₽`
              : ` ${{c.dataset.label}}: ${{fmtRub(c.parsed.y)}}`
          }}
        }}
      }},
      scales: {{
        x: {{ ticks: {{ color: "#94a3b8", font: {{ size: 9 }}, maxTicksLimit: 6, maxRotation: 0 }}, grid: {{ color: "rgba(148, 163, 184, 0.08)" }} }},
        y: {{ position: "left", ticks: {{ color: "#94a3b8", font: {{ size: 9 }}, maxTicksLimit: 5, callback: (v) => Math.round(v / 1000) + "т" }}, grid: {{ color: "rgba(148, 163, 184, 0.1)" }} }},
        y1: {{ position: "right", grid: {{ drawOnChartArea: false }}, ticks: {{ color: "#fda4af", font: {{ size: 9 }}, maxTicksLimit: 4, callback: (v) => "$" + Number(v).toFixed(0) }} }}
      }}
    }}
  }});
}}

function updateChartHighlight() {{
  if (!chart) return;
  chart.data.datasets.forEach((ds) => {{
    if (ds.yAxisID === "y1") return;
    if (!selectedCountry) {{
      ds.borderWidth = 2.2; ds.borderColor = COLORS[ds.label] || "#94a3b8"; ds.backgroundColor = ds.borderColor;
    }} else if (ds.label === selectedCountry) {{
      ds.borderWidth = 3.2; ds.borderColor = COLORS[ds.label]; ds.backgroundColor = COLORS[ds.label];
    }} else {{
      ds.borderWidth = 1.2; ds.borderColor = "rgba(148, 163, 184, 0.25)"; ds.backgroundColor = "rgba(148, 163, 184, 0.25)";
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

// === ВКЛАДКА 2: ТАБЛИЦЫ ПО СТРАНАМ ===
function renderTableTabs() {{
  const wrap = document.getElementById("tblCountryTabs");
  wrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "subtab" + (tblCountry === cn ? " active" : "");
    b.style.setProperty("--accent", COLORS[cn] || "#38bdf8");
    b.textContent = cn;
    b.onclick = () => {{ tblCountry = cn; renderTableView(); }};
    wrap.appendChild(b);
  }});
}}

function renderTableView() {{
  renderTableTabs();
  const q = (document.getElementById("tblSearch").value || "").trim().toLowerCase();
  const sortMode = document.getElementById("tblSort").value;
  const groupsMap = new Map();

  APP.runs.forEach((run, rIdx) => {{
    const tblCards = (run.table_offers && run.table_offers[tblCountry] && run.table_offers[tblCountry].length)
      ? run.table_offers[tblCountry]
      : ((run.countries && run.countries[tblCountry]) || []);
    tblCards.forEach((card) => {{
      if (q) {{
        const hay = `${{card.hotel_name}} ${{card.resort}} ${{card.departure_city}} ${{card.tour_operator}}`.toLowerCase();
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
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:var(--muted);padding:20px;">Замеров пока нет</td></tr>`;
    return;
  }}

  const runCounters = {{}};
  groups.forEach((grp) => {{
    runCounters[grp.rIdx] = (runCounters[grp.rIdx] || 0) + 1;
    const gNum = runCounters[grp.rIdx];
    const gTr = document.createElement("tr");
    gTr.className = "t-group";
    gTr.innerHTML = `
      <td colspan="4">
        <div class="t-group-flex">
          <span class="t-group-title">${{gNum}}. ✈️ ${{esc(grp.city)}} · ${{esc(shortTs(grp.ts))}}</span>
          <span class="t-group-meta">от ${{fmtRub(grp.minPrice)}} · ${{grp.rows.length}} шт.</span>
        </div>
      </td>`;
    tbody.appendChild(gTr);

    grp.rows.forEach(({{ ts, card }}, idx) => {{
      const tr = document.createElement("tr");
      const ratStr = card.hotel_rating > 0 ? `${{Number(card.hotel_rating).toFixed(1)}}` : "новый";
      const stars = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
      const dist = card.beach_distance_m ? `${{card.beach_distance_m}}м` : "1л";
      const bagTag = card.baggage_included === false ? " · 🎒без баг." : "";
      tr.innerHTML = `
        <td class="t-date">${{esc(shortDate(card.checkin_date))}}·${{card.nights}}н<span class="t-sub">#${{idx + 1}} · ${{esc(card.rooms_short || "")}}</span></td>
        <td class="t-price">${{fmtK(card.total_price_rub)}}<span class="t-sub">${{esc(shortCity(card.departure_city))}}</span></td>
        <td><div class="t-hotel">${{esc(card.hotel_name)}}</div><span class="t-sub">${{esc(stars)}} ${{esc(ratStr)}} · ${{esc(card.meal_type)}} · 🏖️${{esc(dist)}}${{bagTag}}</span></td>
        <td style="white-space:nowrap;font-size:10.5px;">${{esc(card.flight_badge || "—")}}<span class="t-sub">${{esc(card.tour_operator || "")}}</span></td>`;
      tr.onclick = () => openModal(card, ts);
      tbody.appendChild(tr);
    }});
  }});
}}
document.getElementById("tblSearch").addEventListener("input", renderTableView);
document.getElementById("tblSort").addEventListener("change", renderTableView);

// === ВКЛАДКА 3: НАСТРОЙКИ ===
function ensureCountryFilter(cn) {{
  draftSettings.country_filters = draftSettings.country_filters || {{}};
  if (!draftSettings.country_filters[cn]) {{
    draftSettings.country_filters[cn] = {{ room_mode: "both", meal: ["BB","HB","FB","AI","UAI"], min_stars: 0, min_rating: 0, allow_unrated: true, regions: [] }};
  }}
  return draftSettings.country_filters[cn];
}}

function renderSettingsCountryEditor() {{
  const tabs = document.getElementById("setCountryTabs");
  tabs.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "subtab" + (setCountry === cn ? " active" : "");
    b.style.setProperty("--accent", COLORS[cn] || "#38bdf8");
    b.textContent = cn;
    b.onclick = () => {{ setCountry = cn; renderSettingsCountryEditor(); }};
    tabs.appendChild(b);
  }});

  const cf = ensureCountryFilter(setCountry);
  const body = document.getElementById("setCountryBody");
  body.innerHTML = "";

  // 1. Размещение (1 / 2 / оба)
  const roomField = document.createElement("div");
  roomField.className = "field";
  roomField.innerHTML = `<label>Вариант размещения (${{esc(setCountry)}})</label><div class="chips" id="setRoomChips"></div>`;
  body.appendChild(roomField);
  const roomModes = [
    ["1_room", "1 номер"],
    ["2_rooms", "2 номера"],
    ["both", "1 или 2 (лучшая цена)"]
  ];
  roomModes.forEach(([val, lbl]) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip" + (cf.room_mode === val ? " on" : "");
    btn.textContent = lbl;
    btn.onclick = () => {{ cf.room_mode = val; renderSettingsCountryEditor(); }};
    roomField.querySelector("#setRoomChips").appendChild(btn);
  }});

  // 2. Звёздность
  const starField = document.createElement("div");
  starField.className = "field";
  starField.innerHTML = `<label>Звёздность отеля</label><div class="chips" id="setStarChips"></div>`;
  body.appendChild(starField);
  [[0, "Любые"], [3, "3★+"], [4, "4★+"], [5, "5★"]].forEach(([val, lbl]) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip" + (Number(cf.min_stars || 0) === val ? " on" : "");
    btn.textContent = lbl;
    btn.onclick = () => {{ cf.min_stars = val; renderSettingsCountryEditor(); }};
    starField.querySelector("#setStarChips").appendChild(btn);
  }});

  // 3. Рейтинг + без рейтинга
  const ratField = document.createElement("div");
  ratField.className = "field";
  ratField.innerHTML = `
    <div class="field-row">
      <label>Мин. рейтинг отеля (строго выше)</label>
      <input class="inp" id="setMinRatingInp" type="number" min="0" max="5" step="0.1" value="${{Number(cf.min_rating || 0)}}" style="width:76px;text-align:right;">
    </div>
    <div class="chips" id="setRatChips"></div>`;
  body.appendChild(ratField);
  [[0, "Любой"], [3.5, "> 3.5"], [4.0, "> 4.0"], [4.2, "> 4.2"], [4.5, "> 4.5"]].forEach(([val, lbl]) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip" + (Math.abs(Number(cf.min_rating || 0) - val) < 0.01 ? " on" : "");
    btn.textContent = lbl;
    btn.onclick = () => {{ cf.min_rating = val; renderSettingsCountryEditor(); }};
    ratField.querySelector("#setRatChips").appendChild(btn);
  }});
  ratField.querySelector("#setMinRatingInp").addEventListener("change", (e) => {{
    cf.min_rating = Math.max(0, Math.min(5, parseFloat(e.target.value) || 0));
    renderSettingsCountryEditor();
  }});

  const unratedLbl = document.createElement("label");
  unratedLbl.className = "toggle";
  const allowUnr = cf.allow_unrated !== false;
  unratedLbl.innerHTML = `<span>Учитывать отели без рейтинга (новые)</span><input type="checkbox" ${{allowUnr ? "checked" : ""}}>`;
  unratedLbl.querySelector("input").addEventListener("change", (e) => {{ cf.allow_unrated = e.target.checked; }});
  body.appendChild(unratedLbl);

  // 4. Питание
  const mealField = document.createElement("div");
  mealField.className = "field";
  mealField.innerHTML = `<label>Питание</label><div class="chips" id="setMealChips"></div>`;
  body.appendChild(mealField);
  const meals = new Set(cf.meal || []);
  APP.all_meals.forEach((m) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip" + (meals.has(m) ? " on" : "");
    btn.textContent = m;
    btn.onclick = () => {{
      if (meals.has(m)) {{ if (meals.size > 1) meals.delete(m); }}
      else meals.add(m);
      cf.meal = APP.all_meals.filter((x) => meals.has(x));
      renderSettingsCountryEditor();
    }};
    mealField.querySelector("#setMealChips").appendChild(btn);
  }});

  // 5. Курорты (если есть справочник)
  const availRegs = (APP.regions_by_country && APP.regions_by_country[setCountry]) || [];
  if (availRegs.length) {{
    const regField = document.createElement("div");
    regField.className = "field";
    regField.innerHTML = `<label>Курорты (пусто = все курорты страны)</label><div class="chips" id="setRegChips"></div>`;
    body.appendChild(regField);
    const chosenRegs = new Set(cf.regions || []);
    availRegs.forEach((rg) => {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (chosenRegs.has(rg) ? " on" : "");
      btn.textContent = rg;
      btn.onclick = () => {{
        if (chosenRegs.has(rg)) chosenRegs.delete(rg);
        else chosenRegs.add(rg);
        cf.regions = Array.from(chosenRegs);
        renderSettingsCountryEditor();
      }};
      regField.querySelector("#setRegChips").appendChild(btn);
    }});
  }}
}}

function renderSettingsView() {{
  renderSettingsCountryEditor();

  // Расстояние до моря
  const beachInp = document.getElementById("setMaxBeach");
  beachInp.value = Number(draftSettings.max_beach_m || 1000);
  const bChips = document.getElementById("beachPresetChips");
  bChips.innerHTML = "";
  [300, 500, 800, 1000, 1500].forEach((m) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (Number(draftSettings.max_beach_m) === m ? " on" : "");
    b.textContent = m + " м";
    b.onclick = () => {{ draftSettings.max_beach_m = m; renderSettingsView(); }};
    bChips.appendChild(b);
  }});
  document.getElementById("setExcludeShuttle").checked = Boolean(draftSettings.exclude_shuttle_beaches);

  // Даты, ночи, перелёт
  document.getElementById("setDateFrom").value = draftSettings.date_from || "";
  document.getElementById("setDateTo").value = draftSettings.date_to || "";
  document.getElementById("setNightsFrom").value = draftSettings.nights_from || 10;
  document.getElementById("setNightsTo").value = draftSettings.nights_to || 14;
  document.getElementById("setMaxStops").value = String(draftSettings.max_stops != null ? draftSettings.max_stops : 2);
  document.getElementById("setMaxLayover").value = draftSettings.max_layover_hours != null ? draftSettings.max_layover_hours : 8;
  document.getElementById("setStrictAirport").checked = draftSettings.strict_resort_airport !== false;

  // Города вылета (до 20 шт.)
  renderCitiesSection();

  // Состав
  document.getElementById("setFam1").value = draftSettings.family_1room || "2:7,13,15";
  document.getElementById("setFamR1").value = draftSettings.family_room1 || "1:7,13";
  document.getElementById("setFamR2").value = draftSettings.family_room2 || "1:15";

  // Токен из localStorage
  const savedTok = localStorage.getItem(TOKEN_KEY) || "";
  document.getElementById("ghTokenInput").value = savedTok;
}}

const POPULAR_EXTRA_CITIES = [
  "Москва", "С.Петербург", "Тюмень", "Самара", "Пермь", "Красноярск",
  "Сургут", "Оренбург", "Иркутск", "Барнаул", "Томск", "Кемерово",
  "Сочи", "Мин.Воды", "Шымкент", "Караганды", "Бишкек", "Минск"
];

function resolveCityInput(raw) {{
  const q = String(raw || "").trim();
  if (!q) return null;
  const low = q.toLowerCase();
  if (APP.city_aliases && APP.city_aliases[low]) return APP.city_aliases[low];
  const exact = APP.all_cities.find((c) => c.toLowerCase() === low);
  if (exact) return exact;
  const pref = APP.all_cities.find((c) => c.toLowerCase().startsWith(low));
  if (pref) return pref;
  const sub = APP.all_cities.find((c) => c.toLowerCase().includes(low));
  return sub || null;
}}

function addCityToDraft(raw) {{
  const maxC = APP.max_cities || 20;
  draftSettings.departure_cities = draftSettings.departure_cities || [];
  if (draftSettings.departure_cities.length >= maxC) {{
    showToast(`Максимум ${{maxC}} городов вылета — сначала уберите один из списка`);
    return;
  }}
  const canon = resolveCityInput(raw);
  if (!canon) {{
    showToast(`Город «${{raw}}» не найден в справочнике Tourvisor`);
    return;
  }}
  if (draftSettings.departure_cities.includes(canon)) {{
    showToast(`Город «${{canon}}» уже в списке`);
    return;
  }}
  draftSettings.departure_cities.push(canon);
  document.getElementById("addCityInput").value = "";
  renderCitiesSection();
}}

function renderCitiesSection() {{
  const maxC = APP.max_cities || 20;
  const list = draftSettings.departure_cities || [];
  const chosenSet = new Set(list);
  document.getElementById("citiesCount").textContent = `${{list.length}} / ${{maxC}}`;

  const cWrap = document.getElementById("setCitiesChips");
  cWrap.innerHTML = "";
  list.forEach((ct) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip on";
    b.textContent = `${{ct}} ×`;
    b.onclick = () => {{
      if (list.length <= 1) {{
        showToast("Должен остаться хотя бы 1 город вылета");
        return;
      }}
      draftSettings.departure_cities = list.filter((x) => x !== ct);
      renderCitiesSection();
    }};
    cWrap.appendChild(b);
  }});

  const inp = document.getElementById("addCityInput");
  const addBtn = document.getElementById("addCityBtn");
  const full = list.length >= maxC;
  inp.disabled = full;
  addBtn.disabled = full;
  document.getElementById("citiesHint").textContent = full
    ? `Достигнут лимит (${{maxC}} городов). Нажмите на любой город выше, чтобы убрать его.`
    : `Нажмите на активный город, чтобы убрать, или добавьте любой из ${{APP.all_cities.length}} городов Tourvisor (до ${{maxC}} шт.).`;

  const q = (inp.value || "").trim().toLowerCase();
  const sWrap = document.getElementById("citySuggestChips");
  sWrap.innerHTML = "";
  if (full) return;

  let suggestions = [];
  if (q) {{
    const aliasHit = APP.city_aliases && APP.city_aliases[q];
    if (aliasHit && !chosenSet.has(aliasHit)) suggestions.push(aliasHit);
    APP.all_cities.forEach((c) => {{
      if (!chosenSet.has(c) && !suggestions.includes(c) && c.toLowerCase().includes(q)) {{
        suggestions.push(c);
      }}
    }});
    suggestions = suggestions.slice(0, 12);
  }} else {{
    suggestions = POPULAR_EXTRA_CITIES.filter((c) => !chosenSet.has(c) && APP.all_cities.includes(c)).slice(0, 8);
  }}

  suggestions.forEach((ct) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip";
    b.textContent = `+ ${{ct}}`;
    b.onclick = () => addCityToDraft(ct);
    sWrap.appendChild(b);
  }});
}}

document.getElementById("addCityInput").addEventListener("input", renderCitiesSection);
document.getElementById("addCityInput").addEventListener("keydown", (e) => {{
  if (e.key === "Enter") {{
    e.preventDefault();
    addCityToDraft(e.target.value);
  }}
}});
document.getElementById("addCityBtn").addEventListener("click", () => {{
  addCityToDraft(document.getElementById("addCityInput").value);
}});

function syncInputsToDraft() {{
  draftSettings.max_beach_m = Math.max(0, parseInt(document.getElementById("setMaxBeach").value, 10) || 1000);
  draftSettings.exclude_shuttle_beaches = document.getElementById("setExcludeShuttle").checked;
  draftSettings.strict_resort_airport = document.getElementById("setStrictAirport").checked;
  draftSettings.exclude_persian_gulf_transit = document.getElementById("setExcludeGulf").checked;
  draftSettings.exclude_gds_packagers = document.getElementById("setExcludeGds").checked;
  draftSettings.date_from = document.getElementById("setDateFrom").value.trim();
  draftSettings.date_to = document.getElementById("setDateTo").value.trim();
  draftSettings.nights_from = Math.max(1, parseInt(document.getElementById("setNightsFrom").value, 10) || 10);
  draftSettings.nights_to = Math.max(draftSettings.nights_from, parseInt(document.getElementById("setNightsTo").value, 10) || 14);
  draftSettings.max_stops = parseInt(document.getElementById("setMaxStops").value, 10);
  draftSettings.max_layover_hours = parseFloat(document.getElementById("setMaxLayover").value) || 8;
  draftSettings.family_1room = document.getElementById("setFam1").value.trim();
  draftSettings.family_room1 = document.getElementById("setFamR1").value.trim();
  draftSettings.family_room2 = document.getElementById("setFamR2").value.trim();
}}

document.getElementById("setMaxBeach").addEventListener("change", () => {{
  syncInputsToDraft();
  renderSettingsView();
}});
document.getElementById("clearTokenBtn").addEventListener("click", () => {{
  localStorage.removeItem(TOKEN_KEY);
  document.getElementById("ghTokenInput").value = "";
  showToast("Токен удалён с устройства");
}});

function setSettingsStatus(kind, msg) {{
  const el = document.getElementById("setStatus");
  el.className = "status-msg " + kind;
  el.textContent = msg;
}}

function toBase64Utf8(str) {{
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  bytes.forEach((b) => {{ bin += String.fromCharCode(b); }});
  return btoa(bin);
}}

async function triggerWorkflow(token) {{
  const res = await fetch(`https://api.github.com/repos/${{APP.repo}}/actions/workflows/monitor.yml/dispatches`, {{
    method: "POST",
    headers: {{
      "Authorization": `Bearer ${{token}}`,
      "Accept": "application/vnd.github+json",
      "Content-Type": "application/json"
    }},
    body: JSON.stringify({{ ref: "main" }})
  }});
  if (!res.ok) {{
    const t = await res.text();
    throw new Error(`Запуск workflow не удался (HTTP ${{res.status}}): ${{t.slice(0, 120)}}`);
  }}
}}

document.getElementById("saveAndRunBtn").addEventListener("click", async () => {{
  syncInputsToDraft();
  const jsonText = JSON.stringify(draftSettings, null, 2) + "\\n";
  const token = document.getElementById("ghTokenInput").value.trim();

  if (!token) {{
    try {{ await navigator.clipboard.writeText(jsonText); }} catch (_) {{}}
    setSettingsStatus("info", "Токен не указан: JSON настроек скопирован в буфер. Вставьте его на открывшейся странице GitHub и нажмите Commit.");
    window.open(APP.edit_url, "_blank", "noopener");
    return;
  }}

  localStorage.setItem(TOKEN_KEY, token);
  const btn = document.getElementById("saveAndRunBtn");
  btn.disabled = true;
  setSettingsStatus("info", "Сохраняем settings.json в GitHub…");
  try {{
    const headers = {{
      "Authorization": `Bearer ${{token}}`,
      "Accept": "application/vnd.github+json"
    }};
    const getR = await fetch(`https://api.github.com/repos/${{APP.repo}}/contents/settings.json?ref=main`, {{ headers }});
    if (!getR.ok) throw new Error(`Не удалось прочитать settings.json (HTTP ${{getR.status}})`);
    const meta = await getR.json();

    const putR = await fetch(`https://api.github.com/repos/${{APP.repo}}/contents/settings.json`, {{
      method: "PUT",
      headers: {{ ...headers, "Content-Type": "application/json" }},
      body: JSON.stringify({{
        message: "Обновление настроек из приложения Турвизор-В",
        content: toBase64Utf8(jsonText),
        sha: meta.sha,
        branch: "main"
      }})
    }});
    if (!putR.ok) {{
      const errT = await putR.text();
      throw new Error(`Ошибка сохранения (HTTP ${{putR.status}}): ${{errT.slice(0, 120)}}`);
    }}

    setSettingsStatus("info", "Настройки сохранены! Запускаем сбор цен…");
    await triggerWorkflow(token);
    setSettingsStatus("ok", "Готово! Настройки сохранены в GitHub, сбор цен запущен (~8–12 мин до обновления на сайте).");
  }} catch (err) {{
    setSettingsStatus("err", err.message || String(err));
  }} finally {{
    btn.disabled = false;
  }}
}});

document.getElementById("runOnlyBtn").addEventListener("click", async () => {{
  const token = document.getElementById("ghTokenInput").value.trim();
  if (!token) {{
    setSettingsStatus("err", "Для запуска сбора из приложения укажите GitHub Token выше.");
    return;
  }}
  localStorage.setItem(TOKEN_KEY, token);
  setSettingsStatus("info", "Запускаем сбор цен…");
  try {{
    await triggerWorkflow(token);
    setSettingsStatus("ok", "Сбор цен запущен! Новые данные появятся через ~8–12 мин.");
  }} catch (err) {{
    setSettingsStatus("err", err.message || String(err));
  }}
}});

// === МОДАЛЬНОЕ ОКНО ПОДРОБНОСТЕЙ ТУРА ===
function formatSegmentsHtml(segs, title) {{
  if (!segs || !segs.length) return "";
  const lines = segs.map((s) => {{
    const fn = s.flight_no ? ` (${{esc(s.flight_no)}})` : "";
    return `<div class="leg-line">${{esc(s.dep_date)}} <b>${{esc(s.dep_time)}}</b> ${{esc(s.dep_port)}} → ${{esc(s.arr_date)}} <b>${{esc(s.arr_time)}}</b> ${{esc(s.arr_port)}} · ${{esc(s.airline)}}${{fn}}</div>`;
  }}).join("");
  return `<div style="margin-top:3px"><span style="color:var(--muted);font-size:11px">${{title}}:</span>${{lines}}</div>`;
}}

function openModal(card, runTs) {{
  const sheet = document.getElementById("sheet");
  const stars = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
  const rating = card.hotel_rating > 0 ? ` · рейтинг ${{Number(card.hotel_rating).toFixed(1)}}` : " · новый (без рейтинга)";
  const regTag = card.is_regular ? " · GDS/Регулярный" : "";
  const roomLine = card.rooms_config === "2 номера"
    ? "2 номера: №1 (1 взр + 2 реб: 7, 13) + №2 (1 взр + 1 реб: 15)"
    : "1 номер: 2 взр + 3 реб (7, 13, 15)";
  const stopsText = card.stops === 0
    ? "Прямой рейс"
    : (card.stops != null ? `Пересадок: ${{card.stops}}, макс. стыковка: ${{card.max_layover_hours}} ч` : "Детали рейса уточняются у оператора");

  let actHtml = "";
  if (card.price_actualized) {{
    if (card.search_price_rub && card.search_price_rub !== card.total_price_rub) {{
      actHtml = `<div class="act-tag">✓ Цена после загрузки рейсов (в поиске: ${{fmtRub(card.search_price_rub)}})</div>`;
    }} else {{
      actHtml = `<div class="act-tag">✓ Цена подтверждена после загрузки рейсов</div>`;
    }}
  }}

  const segs = card.segments || {{}};
  const fwdHtml = formatSegmentsHtml(segs.forward, "Туда");
  const revHtml = formatSegmentsHtml(segs.reverse, "Обратно");
  const btn1Label = card.tour_url_room2 ? "Открыть тур (Номер 1)" : "Открыть тур на Tourvisor";
  const btn2Html = card.tour_url_room2
    ? `<a class="act-btn act-secondary" href="${{esc(card.tour_url_room2)}}" target="_blank" rel="noopener">Номер 2 ↗</a>`
    : "";

  sheet.innerHTML = `
    <div class="sheet-head">
      <div>
        <div class="sheet-title">${{esc(card.hotel_name)}} ${{esc(stars)}}</div>
        <div class="sheet-sub">${{esc(card.country)}} · ${{esc(card.resort || "")}}${{esc(rating)}}</div>
        ${{runTs ? `<div class="sheet-sub">Замер: ${{esc(shortTs(runTs))}} МСК</div>` : ""}}
      </div>
      <button class="close-btn" id="closeModalBtn" type="button" aria-label="Закрыть">✕</button>
    </div>

    <div class="sheet-price">
      <div class="big">${{esc(card.price_breakdown || fmtRub(card.total_price_rub))}}</div>
      ${{actHtml}}
      <div class="sub">${{esc(roomLine)}}</div>
      <div class="sub">Вылет: <b>${{esc(card.departure_city)}}</b> · ${{esc((card.checkin_date || "").replace(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}}).*/, "$3.$2.$1"))}} · <b>${{esc(card.nights)}} ноч.</b> · Питание: <b>${{esc(card.meal_type)}}</b></div>
      <div class="sub">Оператор: <b>${{esc(card.tour_operator)}}</b>${{esc(regTag)}}${{card.room_name ? " · Номер: " + esc(card.room_name) : ""}}</div>
    </div>

    <div class="sheet-box">
      <div class="box-label">Перелёт</div>
      <div><b>${{esc(stopsText)}}</b> · ${{esc(card.airlines || "уточнять")}}</div>
      <div style="color:#cbd5e1;font-size:12px">Багаж: ${{esc(card.baggage || "уточнять")}}</div>
      ${{fwdHtml}}${{revHtml}}
    </div>

    <div class="sheet-box ${{card.has_shuttle ? "warn" : ""}}">
      <div class="box-label">Реальный пляж (${{card.beach_distance_m ? card.beach_distance_m + " м" : "1-я линия"}})</div>
      <div><b>${{esc(card.beach_label || card.beach_badge || "—")}}</b></div>
      ${{card.beach_quote ? `<div class="quote">«${{esc(card.beach_quote)}}»</div>` : ""}}
    </div>

    <div class="sheet-actions">
      <a class="act-btn act-primary" href="${{esc(card.tour_url_room1)}}" target="_blank" rel="noopener">${{esc(btn1Label)}} ↗</a>
      ${{btn2Html}}
      <a class="act-btn act-map" href="${{esc(card.maps_url)}}" target="_blank" rel="noopener">📍 На карте</a>
    </div>`;

  document.getElementById("closeModalBtn").onclick = closeModal;
  document.getElementById("modalBg").classList.add("open");
}}

function closeModal() {{ document.getElementById("modalBg").classList.remove("open"); }}
document.getElementById("modalBg").addEventListener("click", (e) => {{ if (e.target.id === "modalBg") closeModal(); }});
document.addEventListener("keydown", (e) => {{ if (e.key === "Escape") closeModal(); }});

renderDashboard(true);
</script>
</body>
</html>
"""


def main():
    history_path = os.path.join(ROOT, "data", "history.json")
    docs_dir = os.path.join(ROOT, "docs")
    os.makedirs(docs_dir, exist_ok=True)

    runs = load_history(history_path)
    current_settings = C.load_settings()
    html_out = build_html(runs, current_settings)
    with open(os.path.join(docs_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)

    write_pwa_assets(docs_dir)
    print(f"Собрано приложение «{APP_NAME}» (docs/index.html + PWA, замеров: {len(runs)})")


if __name__ == "__main__":
    main()
