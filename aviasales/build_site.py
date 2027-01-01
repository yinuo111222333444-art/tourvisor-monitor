"""Генератор мобильного PWA-приложения «Авиасейлс-В» (docs/aviasales/).

Создаёт:
  - docs/aviasales/index.html   (3 вкладки: Графики 100dvh, Таблицы, Настройки + тумблеры ✈️ Авиа / 🏨 Отели)
  - docs/aviasales/manifest.json
  - docs/aviasales/sw.js        (Network-First для всегда свежих цен)
  - docs/aviasales/icon-192.png (генерируется стандартной библиотекой zlib/struct без Pillow)
  - docs/aviasales/icon-512.png
"""
import json
import math
import os
import struct
import sys
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

import config as C

DEFAULT_REPO = "yinuo111222333444-art/tourvisor-monitor"
APP_NAME = "Авиасейлс-В"
COUNTRIES_ORDER = ["Вьетнам", "Таиланд", "Гоа"]


def repo_slug():
    return os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO


def settings_edit_url():
    return f"https://github.com/{repo_slug()}/edit/main/aviasales/settings.json"


def _png_chunk(chunk_type, data):
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _point_in_plane(nx, ny):
    """Возвращает альфа-маску (0..1) стилизованного силуэта самолёта в координатах [0..1]x[0..1]."""
    # Поворачиваем координаты на -35° (самолёт летит вправо-вверх)
    ang = math.radians(35)
    dx = nx - 0.50
    dy = ny - 0.44
    rx = dx * math.cos(ang) - dy * math.sin(ang)
    ry = dx * math.sin(ang) + dy * math.cos(ang)

    # Фюзеляж (вытянутый эллипс вдоль оси rx)
    fuselage = ((rx / 0.25) ** 2 + (ry / 0.045) ** 2) <= 1.0
    # Основные крылья (стреловидные)
    wing = (-0.06 <= rx <= 0.08) and (abs(ry) <= 0.26) and (rx <= 0.08 - abs(ry) * 0.48) and (rx >= -0.05 - abs(ry) * 0.20)
    # Хвостовое оперение
    tail = (-0.25 <= rx <= -0.14) and (abs(ry) <= 0.11) and (rx <= -0.14 - abs(ry) * 0.55)
    return fuselage or wing or tail


def generate_pwa_icon(size, out_path):
    """Генерирует чёткую PNG-иконку приложения «Авиасейлс-В» средствами zlib/struct (без Pillow)."""
    rows = []
    sun_cx, sun_cy = size * 0.72, size * 0.27
    sun_r = size * 0.14
    glow_r = size * 0.30
    wave1_y = size * 0.72
    wave2_y = size * 0.83

    for y in range(size):
        row = bytearray([0])
        ny = y / size
        # Глубокий авиационно-морской градиент
        bg_r = int(10 + (14 - 10) * ny)
        bg_g = int(18 + (86 - 18) * ny)
        bg_b = int(42 + (176 - 42) * ny)

        for x in range(size):
            nx = x / size
            r, g, b, a = bg_r, bg_g, bg_b, 255

            # Тёплое свечение солнца справа сверху
            dist_sun = math.hypot(x - sun_cx, y - sun_cy)
            if dist_sun < glow_r:
                t = max(0.0, 1.0 - dist_sun / glow_r)
                t2 = t * t * 0.52
                r = min(255, int(r + (251 - r) * t2))
                g = min(255, int(g + (191 - g) * t2))
                b = min(255, int(b + (36 - b) * t2))
            if dist_sun <= sun_r:
                edge = min(1.0, max(0.0, (sun_r - dist_sun) * 1.3))
                r = int(r * (1 - edge) + 253 * edge)
                g = int(g * (1 - edge) + 204 * edge)
                b = int(b * (1 - edge) + 46 * edge)

            # Морские волны внизу
            w1 = wave1_y + math.sin(nx * math.tau * 1.4) * (size * 0.028)
            if y >= w1:
                blend = min(1.0, (y - w1) * 0.9)
                r = int(r * (1 - blend) + 14 * blend)
                g = int(g * (1 - blend) + 165 * blend)
                b = int(b * (1 - blend) + 233 * blend)

            w2 = wave2_y + math.cos(nx * math.tau * 1.4 + 0.7) * (size * 0.025)
            if y >= w2:
                blend = min(1.0, (y - w2) * 0.9)
                r = int(r * (1 - blend) + 2 * blend)
                g = int(g * (1 - blend) + 132 * blend)
                b = int(b * (1 - blend) + 199 * blend)

            # Белый силуэт самолёта в центре (с лёгким сглаживанием 2×2)
            if 0.14 <= nx <= 0.86 and 0.12 <= ny <= 0.78:
                hits = 0
                step = 0.5 / size
                for ox in (-step, step):
                    for oy in (-step, step):
                        if _point_in_plane(nx + ox, ny + oy):
                            hits += 1
                if hits:
                    alpha_p = hits / 4.0
                    r = int(r * (1 - alpha_p) + 248 * alpha_p)
                    g = int(g * (1 - alpha_p) + 250 * alpha_p)
                    b = int(b * (1 - alpha_p) + 252 * alpha_p)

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
        "description": "Мониторинг сборных путешествий: Авиарейсы Aviasales + Отели Trip.com в рублях",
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

    sw_js = """const CACHE_NAME = 'aviasales-v-app-v1';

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

// Network-First: всегда загружаются свежие цены и настройки, кеш используется только при отсутствии сети
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = event.request.url || '';
  if (url.endsWith('.apk')) return;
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


def build_html(runs, current_settings):
    built_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m %H:%M")
    countries = list(COUNTRIES_ORDER)
    for r in runs:
        for cn in (r.get("countries") or {}):
            if cn not in countries:
                countries.append(cn)

    airports_by_country = {
        cn: [
            {"iata": code, "name": meta["name"]}
            for code, meta in (C.ARRIVAL_AIRPORTS.get(cn) or {}).items()
        ]
        for cn in countries
    }

    payload = {
        "app_name": APP_NAME,
        "built_msk": built_msk,
        "repo": repo_slug(),
        "edit_url": settings_edit_url(),
        "countries": countries,
        "all_cities": list(C.DEPARTURE_CITIES.keys()),
        "city_iata": C.DEPARTURE_CITIES,
        "max_cities": C.MAX_DEPARTURE_CITIES,
        "city_aliases": C.CITY_ALIASES,
        "airports_by_country": airports_by_country,
        "all_meals": ["RO", "BB", "HB", "FB", "AI"],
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
  --vn: #38bdf8;
  --th: #10b981;
  --goa: #f59e0b;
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
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  padding: 0 7px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
}}
.topbar-left {{
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
}}
.brand {{
  font-weight: 800;
  font-size: 12px;
  color: #38bdf8;
  letter-spacing: -0.02em;
}}
.ts-pill {{
  font-weight: 600;
  font-size: 10.5px;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}}
.rates {{
  font-size: 10.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}}
.rates b {{ color: #e2e8f0; font-weight: 700; }}
.topbar-right {{
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}}
.mode-pill {{
  height: 25px;
  padding: 0 6px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
  font-size: 11px;
  font-weight: 700;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  transition: background .12s, border-color .12s, color .12s;
}}
.mode-pill.on {{
  background: rgba(56, 189, 248, 0.2);
  border-color: rgba(56, 189, 248, 0.6);
  color: #e0f2fe;
}}
.mode-pill.hotel.on {{
  background: rgba(16, 185, 129, 0.2);
  border-color: rgba(16, 185, 129, 0.6);
  color: #d1fae5;
}}
.icon-btn {{
  width: 25px;
  height: 25px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  font-size: 12.5px;
  cursor: pointer;
  padding: 0;
  flex-shrink: 0;
}}
.icon-btn.pwa-ready {{
  border-color: rgba(56, 189, 248, 0.65);
  background: rgba(56, 189, 248, 0.18);
}}
@media (max-width: 380px) {{
  .topbar {{ gap: 3px; padding: 0 5px; }}
  .topbar-left {{ gap: 4px; }}
  .brand {{ font-size: 11px; }}
  .ts-pill, .rates {{ font-size: 9.8px; }}
  .mode-pill {{ padding: 0 5px; font-size: 10px; }}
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
  padding-bottom: 12px;
}}

/* === ВКЛАДКА 1: ГРАФИКИ (100dvh без вертикальной прокрутки) === */
.tiles {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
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
.tile.dim {{ opacity: 0.48; }}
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
  font-size: 14.5px;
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
  font-size: 9px;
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

.items-wrap {{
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
.items-list {{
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

/* === ВКЛАДКА 2: ТАБЛИЦЫ === */
.mode-bar {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 5px;
}}
.mode-btn-lg {{
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  border-radius: 9px;
  padding: 7px 8px;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
}}
.mode-btn-lg.on {{
  background: rgba(56, 189, 248, 0.18);
  border-color: rgba(56, 189, 248, 0.55);
  color: #e0f2fe;
}}
.mode-btn-lg.hotel.on {{
  background: rgba(16, 185, 129, 0.18);
  border-color: rgba(16, 185, 129, 0.55);
  color: #d1fae5;
}}
.subtabs {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 5px;
}}
.subtab {{
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--muted);
  border-radius: 9px;
  padding: 6px 4px;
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
table.htbl {{
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}}
table.htbl th {{
  position: sticky;
  top: 0;
  background: var(--surface-2);
  color: var(--muted);
  font-weight: 700;
  text-align: left;
  padding: 6px;
  border-bottom: 1px solid var(--border);
  font-size: 10.5px;
  z-index: 2;
}}
table.htbl td {{
  padding: 6px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.1);
  vertical-align: middle;
}}
table.htbl tr {{ cursor: pointer; }}
table.htbl tr:active {{ background: var(--surface-2); }}
.t-price {{ font-weight: 800; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.t-sub {{ font-size: 10px; color: var(--muted); }}
.t-main {{ font-weight: 600; color: var(--text); }}

/* === ВКЛАДКА 3: НАСТРОЙКИ === */
.scard {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 11px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.scard-title {{
  font-size: 12.5px;
  font-weight: 800;
  color: #e2e8f0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}}
.slabel {{
  font-size: 11px;
  color: var(--muted);
  font-weight: 600;
  margin-bottom: 3px;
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
  padding: 5px 8px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}}
.chip.on {{
  background: rgba(37, 99, 235, 0.28);
  border-color: rgba(96, 165, 250, 0.7);
  color: #dbeafe;
}}
.seg {{
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 5px;
}}
.seg.seg4 {{ grid-template-columns: repeat(4, 1fr); }}
.seg button {{
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
  border-radius: 8px;
  padding: 6px 4px;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
}}
.seg button.on {{
  background: rgba(56, 189, 248, 0.2);
  border-color: rgba(56, 189, 248, 0.65);
  color: #e0f2fe;
}}
.fgrid {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 7px;
}}
.fgrid3 {{
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 6px;
}}
.finput {{
  width: 100%;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  color: var(--text);
  padding: 7px 8px;
  font-size: 12.5px;
  outline: none;
}}
.toggle-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12px;
  color: #e2e8f0;
  padding: 3px 0;
}}
.toggle-row input[type="checkbox"] {{
  width: 18px;
  height: 18px;
  accent-color: #38bdf8;
  flex-shrink: 0;
}}
.hint {{
  font-size: 11px;
  color: var(--muted);
  line-height: 1.35;
}}
.btn {{
  border: none;
  border-radius: 9px;
  padding: 10px 12px;
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  text-align: center;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
}}
.btn-primary {{ background: var(--primary); color: #fff; }}
.btn-success {{ background: #059669; color: #fff; }}
.btn-secondary {{ background: var(--surface-2); color: var(--text); border: 1px solid var(--border); }}
.btn:disabled {{ opacity: 0.55; cursor: not-allowed; }}
.status-msg {{
  font-size: 11.5px;
  border-radius: 8px;
  padding: 8px;
  display: none;
  line-height: 1.35;
}}
.status-msg.info {{ display: block; background: rgba(56,189,248,0.14); color: #bae6fd; border: 1px solid rgba(56,189,248,0.35); }}
.status-msg.ok {{ display: block; background: rgba(34,197,94,0.14); color: #bbf7d0; border: 1px solid rgba(34,197,94,0.35); }}
.status-msg.err {{ display: block; background: rgba(239,68,68,0.14); color: #fecaca; border: 1px solid rgba(239,68,68,0.35); }}

/* Нижняя навигация */
.nav {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 4px;
  padding: 4px 0 calc(env(safe-area-inset-bottom, 4px) + 4px);
  border-top: 1px solid var(--border);
  background: var(--bg);
}}
.nav-btn {{
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  border-radius: 9px;
  padding: 5px 4px;
  font-size: 11px;
  font-weight: 700;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 1px;
}}
.nav-btn .ico {{ font-size: 15px; line-height: 1.1; }}
.nav-btn.active {{
  background: var(--surface);
  border-color: var(--border);
  color: #38bdf8;
}}

/* Модальное окно (bottom-sheet) */
.modal-bg {{
  position: fixed;
  inset: 0;
  background: rgba(2, 6, 23, 0.78);
  display: none;
  align-items: flex-end;
  justify-content: center;
  z-index: 60;
}}
.modal-bg.open {{ display: flex; }}
.sheet {{
  width: 100%;
  max-width: 680px;
  max-height: 88dvh;
  overflow-y: auto;
  background: #0f172a;
  border: 1px solid var(--border);
  border-radius: 16px 16px 0 0;
  padding: 13px 13px calc(env(safe-area-inset-bottom, 8px) + 14px);
  display: flex;
  flex-direction: column;
  gap: 9px;
}}
.sheet-head {{
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}}
.sheet-title {{ font-size: 15px; font-weight: 800; color: var(--text); }}
.sheet-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
.close-btn {{
  width: 28px;
  height: 28px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 14px;
  cursor: pointer;
  flex-shrink: 0;
}}
.sheet-price {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.sheet-price .big {{ font-size: 16px; font-weight: 800; color: #38bdf8; }}
.sheet-price .sub {{ font-size: 11.5px; color: #cbd5e1; }}
.sheet-box {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
}}
.sheet-box.warn {{
  border-color: rgba(251, 146, 60, 0.5);
  background: rgba(251, 146, 60, 0.09);
}}
.box-label {{
  font-size: 10.5px;
  font-weight: 700;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}}
.leg-line {{
  font-size: 11.5px;
  color: #e2e8f0;
  font-variant-numeric: tabular-nums;
}}
.quote {{
  font-size: 11px;
  color: var(--muted);
  font-style: italic;
}}
.sheet-actions {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}
.act-btn {{
  flex: 1 1 130px;
  padding: 9px 10px;
  border-radius: 9px;
  font-size: 12px;
  font-weight: 700;
  text-align: center;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
}}
.act-avia {{ background: #0284c7; color: #fff; }}
.act-avia-bag {{ background: #0369a1; color: #e0f2fe; border: 1px solid rgba(56,189,248,0.4); }}
.act-avia-nobag {{ background: #1e293b; color: #bae6fd; border: 1px solid rgba(56,189,248,0.35); }}
.act-trip {{ background: #059669; color: #fff; }}
.act-trip2 {{ background: #047857; color: #fff; }}
.act-map {{ background: var(--surface-2); color: var(--text); border: 1px solid var(--border); }}
.sheet-note {{
  font-size: 11px;
  color: #94a3b8;
  line-height: 1.35;
  margin-top: 2px;
  padding-top: 4px;
  border-top: 1px dashed rgba(148,163,184,0.22);
}}

.toast {{
  position: fixed;
  left: 50%;
  bottom: 66px;
  transform: translateX(-50%);
  background: #1e293b;
  color: #f8fafc;
  border: 1px solid rgba(56,189,248,0.45);
  border-radius: 9px;
  padding: 7px 12px;
  font-size: 12px;
  font-weight: 600;
  z-index: 80;
  display: none;
  max-width: 90vw;
  text-align: center;
}}
.toast.show {{ display: block; }}
</style>
</head>
<body>
<div class="app">
  <!-- Верхняя полоса -->
  <header class="topbar">
    <div class="topbar-left">
      <span class="brand">{APP_NAME}</span>
      <span class="ts-pill" id="topTs">—</span>
      <span class="rates">$<b id="topUsd">—</b></span>
    </div>
    <div class="topbar-right">
      <button type="button" class="mode-pill on" id="topToggleFlights" title="Вкл/выкл авиабилеты">✈️ Авиа</button>
      <button type="button" class="mode-pill hotel on" id="topToggleHotels" title="Вкл/выкл отели">🏨 Отели</button>
      <button type="button" class="icon-btn" id="pwaInstallBtn" title="Установить приложение">📲</button>
    </div>
  </header>

  <!-- Контейнер 3 вкладок -->
  <main class="views">
    <!-- Вкладка 1: Графики (100dvh без скролла) -->
    <section class="view active" id="view-charts">
      <div class="tiles" id="tilesWrap"></div>
      <div class="chart-card">
        <div class="chart-bar">
          <div class="legend">
            <span class="leg-item"><span class="dot" style="background:var(--vn)"></span>ВТ</span>
            <span class="leg-item"><span class="dot" style="background:var(--th)"></span>ТЙ</span>
            <span class="leg-item"><span class="dot" style="background:var(--goa)"></span>ГОА</span>
            <span class="leg-item"><span class="dot dash"></span>$</span>
          </div>
          <div class="corr" id="corrText">r: —</div>
        </div>
        <div class="chart-wrap">
          <canvas id="priceChart"></canvas>
        </div>
      </div>
      <div class="items-wrap">
        <div class="section-bar" id="secBar">
          <span class="sec-left" id="secLabel">Топ-3 · Авиа + Отель</span>
          <button type="button" class="pill-btn" id="resetHistBtn" style="display:none">К последнему</button>
        </div>
        <div class="items-list" id="itemsList"></div>
      </div>
    </section>

    <!-- Вкладка 2: Таблицы по странам -->
    <section class="view" id="view-tables">
      <div class="mode-bar">
        <button type="button" class="mode-btn-lg on" id="tblToggleFlights">✈️ Авиарейсы (Aviasales)</button>
        <button type="button" class="mode-btn-lg hotel on" id="tblToggleHotels">🏨 Отели (Trip.com)</button>
      </div>
      <div class="subtabs" id="tblSubtabs"></div>
      <div class="tbl-controls">
        <input type="search" class="tbl-input" id="tblSearch" placeholder="Поиск: город, аэропорт, курорт, отель…">
        <select class="tbl-select" id="tblSort">
          <option value="fresh">Свежие</option>
          <option value="cheap">Дешевле</option>
        </select>
      </div>
      <div class="tbl-scroll">
        <table class="htbl">
          <thead>
            <tr>
              <th>Замер</th>
              <th>Вариант</th>
              <th style="text-align:right">Цена ₽</th>
            </tr>
          </thead>
          <tbody id="tblBody"></tbody>
        </table>
      </div>
    </section>

    <!-- Вкладка 3: Настройки -->
    <section class="view scroll-view" id="view-settings">
      <!-- Фильтры по странам -->
      <div class="scard">
        <div class="scard-title">
          <span>Фильтры по странам</span>
          <span class="t-sub" id="setCountryHint">Вьетнам</span>
        </div>
        <div class="subtabs" id="setCountryTabs"></div>

        <div>
          <div class="slabel">Размещение семьи (отель Trip.com)</div>
          <div class="seg" id="setRoomMode"></div>
        </div>

        <div>
          <div class="slabel">Звёздность отеля</div>
          <div class="seg seg4" id="setStars"></div>
        </div>

        <div class="fgrid">
          <div>
            <div class="slabel">Мин. рейтинг (0–10 или 0–5)</div>
            <input type="number" step="0.5" min="0" max="10" class="finput" id="setMinRating">
          </div>
          <div style="display:flex;align-items:flex-end">
            <label class="toggle-row" style="width:100%">
              <span>Учитывать новые (без рейтинга)</span>
              <input type="checkbox" id="setAllowUnrated">
            </label>
          </div>
        </div>

        <div>
          <div class="slabel">Питание</div>
          <div class="chips" id="setMealChips"></div>
        </div>

        <div>
          <div class="slabel">Целевые аэропорты прилёта</div>
          <div class="chips" id="setAirportChips"></div>
        </div>
      </div>

      <!-- Расстояния и пляж -->
      <div class="scard">
        <div class="scard-title"><span>Расстояния: аэропорт и пляж</span></div>

        <div>
          <div class="slabel">Макс. расстояние от аэропорта до отеля на машине (км)</div>
          <div class="chips" id="roadPresetChips" style="margin-bottom:5px"></div>
          <input type="number" min="10" max="800" step="10" class="finput" id="setMaxRoadKm">
        </div>

        <div>
          <div class="slabel">Макс. расстояние до моря / пляжа (м)</div>
          <div class="chips" id="beachPresetChips" style="margin-bottom:5px"></div>
          <input type="number" min="50" max="5000" step="50" class="finput" id="setMaxBeachM">
        </div>

        <label class="toggle-row">
          <span>Исключать отели с шаттлом / автобусом до пляжа</span>
          <input type="checkbox" id="setExcludeShuttle">
        </label>
        <label class="toggle-row">
          <span>Строгий контроль аэропорта прилёта (без подмены)</span>
          <input type="checkbox" id="setStrictAirport">
        </label>
      </div>

      <!-- Даты, перелёт и состав семьи -->
      <div class="scard">
        <div class="scard-title"><span>Даты, перелёт и состав семьи</span></div>
        <div class="fgrid">
          <div>
            <div class="slabel">Вылет с (ДД.ММ.ГГГГ)</div>
            <input type="text" class="finput" id="setDateFrom">
          </div>
          <div>
            <div class="slabel">Вылет по (ДД.ММ.ГГГГ)</div>
            <input type="text" class="finput" id="setDateTo">
          </div>
        </div>
        <div class="fgrid">
          <div>
            <div class="slabel">Ночей от</div>
            <input type="number" min="1" max="30" class="finput" id="setNightsFrom">
          </div>
          <div>
            <div class="slabel">Ночей до</div>
            <input type="number" min="1" max="30" class="finput" id="setNightsTo">
          </div>
        </div>
        <div class="fgrid">
          <div>
            <div class="slabel">Макс. пересадок</div>
            <select class="finput" id="setMaxStops">
              <option value="0">0 (только прямые)</option>
              <option value="1">До 1 пересадки</option>
              <option value="2">До 2 пересадок</option>
            </select>
          </div>
          <div>
            <div class="slabel">Макс. стыковка (ч)</div>
            <input type="number" min="1" max="24" step="1" class="finput" id="setMaxLayover">
          </div>
        </div>
        <div>
          <div class="slabel">Мин. багаж на семью (шт. × 23 кг туда-обратно)</div>
          <div class="chips" id="bagPresetChips"></div>
          <div class="fgrid" style="margin-top:5px">
            <div>
              <div class="slabel">Кол-во багажа (шт.)</div>
              <input type="number" min="0" max="5" step="1" class="finput" id="setMinBags">
            </div>
            <div>
              <div class="slabel">1 багаж туда-обр. (₽)</div>
              <input type="number" min="0" max="30000" step="500" class="finput" id="setBagPrice">
            </div>
          </div>
        </div>
        <div>
          <div class="slabel">Поправка цены на 5 мест (%) — рост тарифа на группу</div>
          <div class="chips" id="markupPresetChips"></div>
          <input type="number" min="0" max="60" step="1" class="finput" id="setGroupMarkup" style="margin-top:5px">
        </div>
        <label class="toggle-row">
          <span>Приоритет единому билету (1 авиакомпания)</span>
          <input type="checkbox" id="setPreferSingle">
        </label>
        <div class="fgrid3">
          <div>
            <div class="slabel">1 номер (взр:дети)</div>
            <input type="text" class="finput" id="setFam1">
          </div>
          <div>
            <div class="slabel">Номер 1</div>
            <input type="text" class="finput" id="setFamR1">
          </div>
          <div>
            <div class="slabel">Номер 2</div>
            <input type="text" class="finput" id="setFamR2">
          </div>
        </div>
      </div>

      <!-- Города вылета (до 20) -->
      <div class="scard">
        <div class="scard-title">
          <span>Города вылета</span>
          <span class="t-sub" id="citiesCount">0 / 20</span>
        </div>
        <div class="chips" id="setCitiesChips"></div>
        <div style="display:flex;gap:5px">
          <input type="text" class="finput" id="addCityInput" placeholder="Добавить город (РФ, Казахстан, СНГ)…" style="flex:1">
          <button type="button" class="btn btn-secondary" id="addCityBtn" style="padding:7px 11px">+ Добавить</button>
        </div>
        <div class="chips" id="citySuggestChips"></div>
        <div class="hint" id="citiesHint"></div>
      </div>

      <!-- Сохранение в GitHub и перенос на Android -->
      <div class="scard">
        <div class="scard-title"><span>Сохранение и запуск сбора</span></div>
        <div>
          <div class="slabel">GitHub Token (хранится только в localStorage телефона)</div>
          <div style="display:flex;gap:5px">
            <input type="password" class="finput" id="ghTokenInput" placeholder="github_pat_..." style="flex:1">
            <button type="button" class="btn btn-secondary" id="clearTokenBtn" style="padding:7px 10px">Очистить</button>
          </div>
        </div>
        <button type="button" class="btn btn-primary" id="saveAndRunBtn">💾 Сохранить настройки и запустить сбор</button>
        <button type="button" class="btn btn-secondary" id="runOnlyBtn">🔄 Запустить сбор сейчас</button>
        <div class="status-msg" id="setStatus"></div>
      </div>

      <!-- Android APK и PWA -->
      <div class="scard">
        <div class="scard-title"><span>Приложение для Android</span></div>
        <a class="btn btn-success" href="./aviasales-v.apk" download="Aviasales-V.apk">📦 Скачать APK для Android (отправить на почту)</a>
        <button type="button" class="btn btn-secondary" id="setPwaInstallBtn">📲 Установить как PWA</button>
        <div class="hint">APK-файл подписан (v1+v2/v3), открывает всегда свежие цены без переустановки. Его можно переслать себе на почту и установить на другой смартфон Android.</div>
      </div>
    </section>
  </main>

  <!-- Нижняя панель навигации -->
  <nav class="nav">
    <button type="button" class="nav-btn active" data-tab="charts"><span class="ico">📊</span><span>Графики</span></button>
    <button type="button" class="nav-btn" data-tab="tables"><span class="ico">📋</span><span>Таблицы</span></button>
    <button type="button" class="nav-btn" data-tab="settings"><span class="ico">⚙️</span><span>Настройки</span></button>
  </nav>
</div>

<!-- Всплывающая карточка подробностей -->
<div class="modal-bg" id="modalBg">
  <div class="sheet" id="sheet"></div>
</div>
<div class="toast" id="toast"></div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
<script>
const APP = {data_json};
const TOKEN_KEY = "aviasales_v_gh_token";
const ACCENTS = {{ "Вьетнам": "#38bdf8", "Таиланд": "#10b981", "Гоа": "#f59e0b" }};
const SHORT_CN = {{ "Вьетнам": "ВТ", "Таиланд": "ТЙ", "Гоа": "ГОА" }};
const POPULAR_EXTRA_CITIES = [
  "Москва", "С.Петербург", "Пермь", "Тюмень", "Самара", "Красноярск",
  "Иркутск", "Сочи", "Мин.Воды", "Шымкент", "Караганды", "Бишкек", "Минск"
];

let state = {{
  tab: "charts",
  showFlights: true,
  showHotels: true,
  selectedCountry: null,
  selectedRunIdx: APP.runs.length ? APP.runs.length - 1 : -1,
  tableCountry: APP.countries[0] || "Вьетнам",
  settingsCountry: APP.countries[0] || "Вьетнам",
}};

let draftSettings = JSON.parse(JSON.stringify(APP.settings || {{}}));
let priceChart = null;
let deferredPwaPrompt = null;

// --- Service Worker & PWA ---
if ("serviceWorker" in navigator) {{
  window.addEventListener("load", () => {{
    navigator.serviceWorker.register("./sw.js").catch(() => {{}});
  }});
}}
window.addEventListener("beforeinstallprompt", (e) => {{
  e.preventDefault();
  deferredPwaPrompt = e;
  document.getElementById("pwaInstallBtn").classList.add("pwa-ready");
}});

function triggerPwaInstall() {{
  if (deferredPwaPrompt) {{
    deferredPwaPrompt.prompt();
    deferredPwaPrompt.userChoice.finally(() => {{ deferredPwaPrompt = null; }});
  }} else {{
    showToast("Откройте меню браузера (⋮) → «Добавить на главный экран» или скачайте APK во вкладке «Настройки».");
  }}
}}
document.getElementById("pwaInstallBtn").addEventListener("click", triggerPwaInstall);
document.getElementById("setPwaInstallBtn").addEventListener("click", triggerPwaInstall);

// --- Утилиты ---
function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({{ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }}[c]));
}}
function fmtRub(v) {{
  if (v == null || isNaN(v)) return "—";
  return Math.round(Number(v)).toLocaleString("ru-RU") + " ₽";
}}
function fmtK(v) {{
  if (v == null || isNaN(v)) return "—";
  const n = Number(v);
  if (n >= 1000) return Math.round(n / 1000) + "к";
  return String(Math.round(n));
}}
function shortTs(ts) {{
  if (!ts) return "—";
  const m = String(ts).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})\\s+(\\d{{2}}:\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}} ${{m[4]}}` : String(ts);
}}
function shortIsoDate(iso) {{
  if (!iso) return "";
  const m = String(iso).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}}` : String(iso);
}}
function showToast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(showToast._tm);
  showToast._tm = setTimeout(() => t.classList.remove("show"), 3200);
}}

// --- Активный режим: combo / flights / hotels ---
function activeMode() {{
  if (state.showFlights && state.showHotels) return "combo";
  if (state.showFlights) return "flights";
  return "hotels";
}}
function activeModeLabel() {{
  const m = activeMode();
  if (m === "combo") return "Авиа + Отель";
  if (m === "flights") return "Только Авиа";
  return "Только Отель";
}}
function getBucket(run, country, mode) {{
  if (!run || !run.countries || !run.countries[country]) return [];
  const b = run.countries[country];
  const m = mode || activeMode();
  return Array.isArray(b[m]) ? b[m] : [];
}}
function itemPrice(item, mode) {{
  if (!item) return null;
  const m = mode || activeMode();
  if (m === "flights") return item.flight_price_rub ?? item.total_price_rub ?? null;
  if (m === "hotels") return item.hotel_price_rub ?? item.total_price_rub ?? null;
  return item.total_price_rub ?? null;
}}
function pearson(xs, ys) {{
  const n = xs.length;
  if (n < 2) return null;
  const mx = xs.reduce((a, b) => a + b, 0) / n;
  const my = ys.reduce((a, b) => a + b, 0) / n;
  let num = 0, dx2 = 0, dy2 = 0;
  for (let i = 0; i < n; i++) {{
    const vx = xs[i] - mx;
    const vy = ys[i] - my;
    num += vx * vy;
    dx2 += vx * vx;
    dy2 += vy * vy;
  }}
  if (dx2 === 0 || dy2 === 0) return null;
  return Math.round((num / Math.sqrt(dx2 * dy2)) * 100) / 100;
}}

function syncModeButtons() {{
  const tf = document.getElementById("topToggleFlights");
  const th = document.getElementById("topToggleHotels");
  const bf = document.getElementById("tblToggleFlights");
  const bh = document.getElementById("tblToggleHotels");
  tf.classList.toggle("on", state.showFlights);
  th.classList.toggle("on", state.showHotels);
  bf.classList.toggle("on", state.showFlights);
  bh.classList.toggle("on", state.showHotels);
}}

function toggleMode(which) {{
  if (which === "flights") {{
    if (state.showFlights && !state.showHotels) {{
      state.showFlights = false;
      state.showHotels = true;
    }} else {{
      state.showFlights = !state.showFlights;
    }}
  }} else {{
    if (state.showHotels && !state.showFlights) {{
      state.showHotels = false;
      state.showFlights = true;
    }} else {{
      state.showHotels = !state.showHotels;
    }}
  }}
  syncModeButtons();
  renderDashboard(true);
  if (state.tab === "tables") renderTablesView();
}}

document.getElementById("topToggleFlights").addEventListener("click", () => toggleMode("flights"));
document.getElementById("topToggleHotels").addEventListener("click", () => toggleMode("hotels"));
document.getElementById("tblToggleFlights").addEventListener("click", () => toggleMode("flights"));
document.getElementById("tblToggleHotels").addEventListener("click", () => toggleMode("hotels"));

// --- Навигация вкладок ---
function switchTab(tab) {{
  state.tab = tab;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.getElementById("view-" + tab).classList.add("active");
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  if (tab === "charts") renderDashboard(true);
  if (tab === "tables") renderTablesView();
  if (tab === "settings") renderSettingsView();
}}
document.querySelectorAll(".nav-btn").forEach((b) => {{
  b.addEventListener("click", () => switchTab(b.dataset.tab));
}});

// --- Вкладка 1: Графики ---
function renderDashboard(rebuildChart) {{
  syncModeButtons();
  const runs = APP.runs || [];
  const mode = activeMode();
  const idx = state.selectedRunIdx >= 0 && state.selectedRunIdx < runs.length ? state.selectedRunIdx : runs.length - 1;
  state.selectedRunIdx = idx;
  const run = idx >= 0 ? runs[idx] : null;
  const prevRun = idx > 0 ? runs[idx - 1] : null;

  document.getElementById("topTs").textContent = run ? shortTs(run.timestamp_msk) : APP.built_msk;
  document.getElementById("topUsd").textContent = run && run.usd_rub ? Number(run.usd_rub).toFixed(1) : "—";

  // 3 плитки стран
  const tilesWrap = document.getElementById("tilesWrap");
  tilesWrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const arr = getBucket(run, cn, mode);
    const best = arr[0] || null;
    const prevArr = getBucket(prevRun, cn, mode);
    const prevBest = prevArr[0] || null;
    const price = itemPrice(best, mode);
    const prevPrice = itemPrice(prevBest, mode);

    let deltaHtml = `<span class="tile-delta flat">•</span>`;
    if (price != null && prevPrice != null && prevPrice > 0) {{
      const diff = price - prevPrice;
      if (diff < -500) deltaHtml = `<span class="tile-delta down">▼${{fmtK(Math.abs(diff))}}</span>`;
      else if (diff > 500) deltaHtml = `<span class="tile-delta up">▲${{fmtK(diff)}}</span>`;
    }}

    let meta = "Нет данных";
    let badges = "";
    if (best) {{
      if (mode === "flights") {{
        meta = `${{best.departure_city || best.origin_iata}} → ${{best.arrival_airport}}`;
        const st = best.stops === 0 ? "✈️прям" : `✈️${{best.stops}}п`;
        badges = `<span>${{st}}</span><span>${{shortIsoDate(best.depart_date)}}·${{best.nights}}н</span>`;
      }} else if (mode === "hotels") {{
        meta = `${{best.resort || cn}} · ${{best.rooms_config === "2 номера" ? "2н" : "1н"}}`;
        const bm = best.beach_distance_m != null ? `🏖️${{best.beach_distance_m}}м` : "";
        const rk = best.road_km != null ? `🚗${{best.road_km}}км` : "";
        const sh = best.has_shuttle ? `<span class="shuttle">🚌</span>` : "";
        badges = `<span>${{bm}}</span><span>${{rk}}</span>${{sh}}`;
      }} else {{
        meta = `${{best.origin_iata}}→${{best.arrival_airport}} · ${{best.resort || ""}}`;
        const st = best.stops === 0 ? "✈️прям" : `✈️${{best.stops}}п`;
        const bm = best.beach_distance_m != null ? `🏖️${{best.beach_distance_m}}м` : "";
        const rk = best.road_km != null ? `🚗${{best.road_km}}км` : "";
        badges = `<span>${{st}}</span><span>${{bm}}</span><span>${{rk}}</span>`;
      }}
    }}

    const tile = document.createElement("div");
    tile.className = "tile" + (state.selectedCountry === cn ? " active" : (state.selectedCountry ? " dim" : ""));
    tile.style.setProperty("--accent", ACCENTS[cn] || "#38bdf8");
    tile.innerHTML = `
      <div class="tile-head">
        <span class="tile-name">${{esc(cn)}}</span>
        ${{deltaHtml}}
      </div>
      <div class="tile-price">${{price != null ? fmtRub(price) : "—"}}</div>
      <div class="tile-meta">${{esc(meta)}}</div>
      <div class="tile-badges">${{badges || "&nbsp;"}}</div>
    `;
    tile.onclick = () => {{
      state.selectedCountry = state.selectedCountry === cn ? null : cn;
      renderDashboard(true);
    }};
    tilesWrap.appendChild(tile);
  }});

  // Корреляции Пирсона под текущий режим
  const corrParts = APP.countries.map((cn) => {{
    const xs = [], ys = [];
    runs.forEach((r) => {{
      const u = r.usd_rub;
      const b0 = getBucket(r, cn, mode)[0];
      const p = itemPrice(b0, mode);
      if (u && p) {{ xs.push(Number(p)); ys.push(Number(u)); }}
    }});
    const cv = pearson(xs, ys);
    return `${{SHORT_CN[cn] || cn}} <b>${{cv == null ? "—" : cv.toFixed(2)}}</b>`;
  }});
  document.getElementById("corrText").innerHTML = "r: " + corrParts.join(" · ");

  // График Chart.js
  if (rebuildChart) renderChart(runs, mode, idx);

  // Заголовок и 3 строки списка
  const isHist = runs.length > 0 && idx < runs.length - 1;
  const secBar = document.getElementById("secBar");
  secBar.classList.toggle("hist", isHist);
  const resetBtn = document.getElementById("resetHistBtn");
  resetBtn.style.display = isHist ? "inline-flex" : "none";

  const scopeText = state.selectedCountry ? `Топ-3 ${{state.selectedCountry}}` : "Лучшее по странам";
  document.getElementById("secLabel").textContent = isHist
    ? `📅 Замер ${{shortTs(run.timestamp_msk)}} · ${{scopeText}} (${{activeModeLabel()}})`
    : `${{scopeText}} · ${{activeModeLabel()}}`;

  const listEl = document.getElementById("itemsList");
  listEl.innerHTML = "";

  let rows = [];
  if (run) {{
    if (state.selectedCountry) {{
      rows = getBucket(run, state.selectedCountry, mode).slice(0, 3).map((it) => ({{ cn: state.selectedCountry, item: it }}));
    }} else {{
      APP.countries.forEach((cn) => {{
        const b0 = getBucket(run, cn, mode)[0];
        if (b0) rows.push({{ cn, item: b0 }});
      }});
    }}
  }}

  if (!rows.length) {{
    listEl.innerHTML = `<div class="empty-row">Нет данных для режима «${{esc(activeModeLabel())}}» в выбранном замере</div>`;
    return;
  }}

  rows.slice(0, 3).forEach(({{ cn, item }}) => {{
    const el = document.createElement("div");
    el.className = "hrow";
    el.style.setProperty("--accent", ACCENTS[cn] || "#38bdf8");
    const pr = itemPrice(item, mode);

    let line1 = "";
    let line2 = "";
    if (mode === "flights") {{
      const st = item.stops === 0 ? "Прямой" : `${{item.stops}} перес.`;
      const bg = item.baggage_pieces > 0 ? `<span class="htag">🧳${{item.baggage_pieces}}б</span>` : "";
      line1 = `<span class="cbadge">${{esc(SHORT_CN[cn] || cn)}}</span>
               <span class="hprice">${{fmtRub(pr)}}</span>
               <span class="hcity">${{esc(item.departure_city)}} (${{esc(item.origin_iata)}}) → ${{esc(item.arrival_airport)}}</span>
               <span class="hdates">${{shortIsoDate(item.depart_date)}}–${{shortIsoDate(item.return_date)}}</span>`;
      line2 = `<span class="hname">${{esc(item.arrival_airport_name || item.arrival_airport)}} · ${{esc(item.airlines || "Aviasales")}}</span>
               <span class="htag">✈️ ${{esc(st)}}</span>
               ${{bg}}`;
    }} else if (mode === "hotels") {{
      const st = item.hotel_stars ? `${{item.hotel_stars}}★` : "";
      const rt = item.is_new_hotel ? `<span class="hnew">новый</span>` : (item.hotel_rating > 0 ? `<span class="htag">★${{Number(item.hotel_rating).toFixed(1)}}</span>` : "");
      const rm = item.rooms_config === "2 номера" ? "2н" : "1н";
      const rk = item.road_km != null ? `🚗${{item.road_km}}км` : "";
      const bm = item.beach_distance_m != null ? `🏖️${{item.beach_distance_m}}м` : "";
      line1 = `<span class="cbadge">${{esc(SHORT_CN[cn] || cn)}}</span>
               <span class="hprice">${{fmtRub(pr)}}</span>
               <span class="rmpill">${{rm}}</span>
               <span class="hcity">${{esc(item.resort)}} (от ${{esc(item.arrival_airport)}})</span>
               <span class="hdates">${{shortIsoDate(item.checkin_date)}}·${{item.nights}}н</span>`;
      line2 = `<span class="hname">${{esc(item.hotel_name)}}</span>
               ${{st ? `<span class="hstars">${{st}}</span>` : ""}}
               ${{rt}}
               <span class="hmeal">${{esc(item.meal_type || "RO")}}</span>
               <span class="htag">${{bm}}</span>
               <span class="htag">${{rk}}</span>`;
    }} else {{
      const st = item.hotel_stars ? `${{item.hotel_stars}}★` : "";
      const rt = item.is_new_hotel ? `<span class="hnew">новый</span>` : "";
      const rm = item.rooms_config === "2 номера" ? "2н" : "1н";
      const fls = item.stops === 0 ? "прям" : `${{item.stops}}п`;
      const rk = item.road_km != null ? `🚗${{item.road_km}}км` : "";
      const bm = item.beach_distance_m != null ? `🏖️${{item.beach_distance_m}}м` : "";
      line1 = `<span class="cbadge">${{esc(SHORT_CN[cn] || cn)}}</span>
               <span class="hprice">${{fmtRub(pr)}}</span>
               <span class="rmpill">${{rm}}</span>
               <span class="hcity">${{esc(item.origin_iata)}}→${{esc(item.arrival_airport)}} · ${{esc(item.resort)}}</span>
               <span class="hdates">${{shortIsoDate(item.depart_date)}}·${{item.nights}}н</span>`;
      line2 = `<span class="hname">${{esc(item.hotel_name)}}</span>
               ${{st ? `<span class="hstars">${{st}}</span>` : ""}}
               ${{rt}}
               <span class="htag">✈️${{fls}}</span>
               <span class="htag">${{bm}}</span>
               <span class="htag">${{rk}}</span>`;
    }}

    el.innerHTML = `<div class="hrow-body"><div class="hrow-l1">${{line1}}</div><div class="hrow-l2">${{line2}}</div></div><div class="hopen">›</div>`;
    el.onclick = () => openModal(item, mode, run.timestamp_msk);
    listEl.appendChild(el);
  }});
}}

document.getElementById("resetHistBtn").addEventListener("click", () => {{
  state.selectedRunIdx = APP.runs.length - 1;
  renderDashboard(true);
}});

function renderChart(runs, mode, activeIdx) {{
  const canvas = document.getElementById("priceChart");
  if (!canvas || typeof Chart === "undefined") return;
  const labels = runs.map((r) => shortTs(r.timestamp_msk));

  const datasets = APP.countries.map((cn) => {{
    const isDim = state.selectedCountry && state.selectedCountry !== cn;
    const col = ACCENTS[cn] || "#38bdf8";
    return {{
      label: cn,
      yAxisID: "y",
      data: runs.map((r) => itemPrice(getBucket(r, cn, mode)[0], mode)),
      borderColor: isDim ? col + "44" : col,
      backgroundColor: col,
      borderWidth: isDim ? 1.3 : 2.3,
      pointRadius: runs.map((_, i) => (i === activeIdx ? 4.5 : (runs.length <= 12 ? 2.5 : 1.5))),
      pointHoverRadius: 5,
      tension: 0.25,
      spanGaps: true,
    }};
  }});

  datasets.push({{
    label: "USD/RUB",
    yAxisID: "y1",
    data: runs.map((r) => r.usd_rub || null),
    borderColor: "#f43f5e",
    borderDash: [4, 3],
    borderWidth: 1.6,
    pointRadius: runs.length <= 12 ? 2 : 0,
    tension: 0.2,
    spanGaps: true,
  }});

  if (priceChart) {{
    priceChart.destroy();
    priceChart = null;
  }}

  priceChart = new Chart(canvas.getContext("2d"), {{
    type: "line",
    data: {{ labels, datasets }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "index", intersect: false }},
      onClick: (_, elems) => {{
        if (elems && elems.length) {{
          state.selectedRunIdx = elems[0].index;
          renderDashboard(true);
        }}
      }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          backgroundColor: "#0f172a",
          borderColor: "rgba(148,163,184,0.3)",
          borderWidth: 1,
          titleFont: {{ size: 11 }},
          bodyFont: {{ size: 11 }},
          callbacks: {{
            label: (ctx) => ctx.dataset.yAxisID === "y1"
              ? `USD/RUB: ${{ctx.parsed.y}} ₽`
              : `${{ctx.dataset.label}}: ${{fmtRub(ctx.parsed.y)}}`,
          }},
        }},
      }},
      scales: {{
        x: {{
          ticks: {{ color: "#94a3b8", font: {{ size: 9 }}, maxTicksLimit: 5, maxRotation: 0 }},
          grid: {{ color: "rgba(148,163,184,0.08)" }},
        }},
        y: {{
          position: "left",
          ticks: {{
            color: "#cbd5e1",
            font: {{ size: 9 }},
            maxTicksLimit: 5,
            callback: (v) => fmtK(v),
          }},
          grid: {{ color: "rgba(148,163,184,0.1)" }},
        }},
        y1: {{
          position: "right",
          ticks: {{ color: "#fda4af", font: {{ size: 9 }}, maxTicksLimit: 4 }},
          grid: {{ drawOnChartArea: false }},
        }},
      }},
    }},
  }});
}}

// --- Вкладка 2: Таблицы ---
function renderTablesView() {{
  syncModeButtons();
  const mode = activeMode();
  const subWrap = document.getElementById("tblSubtabs");
  subWrap.innerHTML = "";
  APP.countries.forEach((cn) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "subtab" + (state.tableCountry === cn ? " active" : "");
    b.style.setProperty("--accent", ACCENTS[cn] || "#38bdf8");
    b.textContent = cn;
    b.onclick = () => {{ state.tableCountry = cn; renderTablesView(); }};
    subWrap.appendChild(b);
  }});

  const q = (document.getElementById("tblSearch").value || "").trim().toLowerCase();
  const sortBy = document.getElementById("tblSort").value;
  const groupsMap = new Map();

  (APP.runs || []).forEach((r, rIdx) => {{
    const items = getBucket(r, state.tableCountry, mode);
    items.forEach((it) => {{
      const p = itemPrice(it, mode) || 0;
      const hay = [
        it.departure_city, it.origin_iata, it.arrival_airport, it.resort,
        it.hotel_name, it.airlines, it.meal_type, it.rooms_config, r.timestamp_msk
      ].join(" ").toLowerCase();
      if (q && !hay.includes(q)) return;

      const isHotel = mode === "hotels";
      const gLabel = isHotel
        ? (it.resort || state.tableCountry)
        : (it.departure_city || it.origin_iata || "Вылет");
      const gCode = isHotel ? (it.arrival_airport || "") : (it.origin_iata || "");
      const gKey = `${{rIdx}}||${{gLabel}}`;

      if (!groupsMap.has(gKey)) {{
        groupsMap.set(gKey, {{
          rIdx,
          ts: r.timestamp_msk,
          label: gLabel,
          code: gCode,
          isHotel,
          minPrice: p,
          rows: [],
        }});
      }}
      const grp = groupsMap.get(gKey);
      if (p > 0 && (grp.minPrice === 0 || p < grp.minPrice)) grp.minPrice = p;
      grp.rows.push({{ ts: r.timestamp_msk, rIdx, price: p, item: it }});
    }});
  }});

  const groups = Array.from(groupsMap.values());
  groups.forEach((g) => g.rows.sort((a, b) => a.price - b.price));
  if (sortBy === "cheap") {{
    groups.sort((a, b) => (a.minPrice - b.minPrice) || (b.rIdx - a.rIdx));
  }} else {{
    groups.sort((a, b) => (b.rIdx - a.rIdx) || (a.minPrice - b.minPrice));
  }}

  const tbody = document.getElementById("tblBody");
  tbody.innerHTML = "";
  if (!groups.length) {{
    tbody.innerHTML = `<tr><td colspan="3" style="text-align:center;color:var(--muted);padding:16px">Нет записей для «${{esc(state.tableCountry)}}» (${{esc(activeModeLabel())}})</td></tr>`;
    return;
  }}

  const runGroupCounters = {{}};
  groups.forEach((grp) => {{
    runGroupCounters[grp.rIdx] = (runGroupCounters[grp.rIdx] || 0) + 1;
    const gNum = runGroupCounters[grp.rIdx];

    const gTr = document.createElement("tr");
    gTr.className = "t-group";
    const ico = grp.isHotel ? "🏨" : "✈️";
    const codePart = grp.code ? (grp.isHotel ? ` (от ${{grp.code}})` : ` (${{grp.code}})`) : "";
    const titleCls = grp.isHotel ? "t-group-title hotel" : "t-group-title";
    gTr.innerHTML = `
      <td colspan="3">
        <div class="t-group-flex">
          <span class="${{titleCls}}">${{gNum}}. ${{ico}} ${{esc(grp.label)}}${{esc(codePart)}}</span>
          <span class="t-group-meta">от ${{fmtRub(grp.minPrice)}} · ${{grp.rows.length}} шт.</span>
        </div>
      </td>`;
    tbody.appendChild(gTr);

    grp.rows.forEach((row) => {{
      const it = row.item;
      const tr = document.createElement("tr");
      let main = "", sub = "";
      if (mode === "flights") {{
        const st = it.stops === 0 ? "Прямой" : `${{it.stops}} перес.`;
        const bg = it.baggage_pieces > 0 ? ` · 🧳${{it.baggage_pieces}}б` : "";
        main = `${{it.departure_city}} (${{it.origin_iata}}) → ${{it.arrival_airport}}`;
        sub = `${{shortIsoDate(it.depart_date)}}–${{shortIsoDate(it.return_date)}} · ${{it.nights}}н · ${{st}}${{bg}} · ${{it.airlines || "Aviasales"}}`;
      }} else if (mode === "hotels") {{
        const rt = it.is_new_hotel ? "новый" : (it.hotel_rating > 0 ? `★${{Number(it.hotel_rating).toFixed(1)}}` : "");
        main = `${{it.hotel_name}} ${{it.hotel_stars ? it.hotel_stars + "★" : ""}}`;
        sub = `${{it.resort}} · ${{it.rooms_config}} · ${{it.meal_type}} · 🏖️${{it.beach_distance_m}}м · 🚗${{it.road_km}}км ${{rt}}`;
      }} else {{
        const fls = it.stops === 0 ? "прям" : `${{it.stops}}п`;
        const bg = it.baggage_pieces > 0 ? ` · 🧳${{it.baggage_pieces}}б` : "";
        main = `${{it.hotel_name}} ${{it.hotel_stars ? it.hotel_stars + "★" : ""}}`;
        sub = `${{it.origin_iata}}→${{it.arrival_airport}} (${{fls}}${{bg}}) · ${{shortIsoDate(it.depart_date)}} (${{it.nights}}н) · ${{it.resort}} · 🏖️${{it.beach_distance_m}}м · 🚗${{it.road_km}}км · Авиа ${{fmtK(it.flight_price_rub)}} + Отель ${{fmtK(it.hotel_price_rub)}}`;
      }}

      tr.innerHTML = `
        <td class="t-sub" style="white-space:nowrap">${{esc(shortTs(row.ts))}}</td>
        <td><div class="t-main">${{esc(main)}}</div><div class="t-sub">${{esc(sub)}}</div></td>
        <td class="t-price" style="text-align:right">${{fmtRub(row.price)}}</td>
      `;
      tr.onclick = () => openModal(it, mode, row.ts);
      tbody.appendChild(tr);
    }});
  }});
}}
document.getElementById("tblSearch").addEventListener("input", renderTablesView);
document.getElementById("tblSort").addEventListener("change", renderTablesView);

// --- Вкладка 3: Настройки ---
function ensureCountryFilter(cn) {{
  draftSettings.country_filters = draftSettings.country_filters || {{}};
  if (!draftSettings.country_filters[cn]) {{
    draftSettings.country_filters[cn] = {{
      airports: (APP.airports_by_country[cn] || []).map((x) => x.iata),
      room_mode: "both",
      meal: ["RO", "BB", "HB", "FB", "AI"],
      min_stars: 0,
      min_rating: 0,
      allow_unrated: true,
    }};
  }}
  return draftSettings.country_filters[cn];
}}

function renderSettingsView() {{
  const cn = state.settingsCountry;
  const cf = ensureCountryFilter(cn);
  document.getElementById("setCountryHint").textContent = cn;

  // Вкладки стран
  const ctWrap = document.getElementById("setCountryTabs");
  ctWrap.innerHTML = "";
  APP.countries.forEach((c) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "subtab" + (c === cn ? " active" : "");
    b.style.setProperty("--accent", ACCENTS[c] || "#38bdf8");
    b.textContent = c;
    b.onclick = () => {{ syncInputsToDraft(); state.settingsCountry = c; renderSettingsView(); }};
    ctWrap.appendChild(b);
  }});

  // Размещение (1 номер / 2 номера / 1 или 2)
  const rmWrap = document.getElementById("setRoomMode");
  rmWrap.innerHTML = "";
  [["1room", "1 номер"], ["2rooms", "2 номера"], ["both", "1 или 2"]].forEach(([val, lbl]) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = cf.room_mode === val ? "on" : "";
    b.textContent = lbl;
    b.onclick = () => {{ cf.room_mode = val; renderSettingsView(); }};
    rmWrap.appendChild(b);
  }});

  // Звёздность
  const stWrap = document.getElementById("setStars");
  stWrap.innerHTML = "";
  [[0, "Любые"], [3, "3★+"], [4, "4★+"], [5, "5★"]].forEach(([val, lbl]) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = (Number(cf.min_stars) || 0) === val ? "on" : "";
    b.textContent = lbl;
    b.onclick = () => {{ cf.min_stars = val; renderSettingsView(); }};
    stWrap.appendChild(b);
  }});

  document.getElementById("setMinRating").value = cf.min_rating ?? 0;
  document.getElementById("setAllowUnrated").checked = cf.allow_unrated !== false;

  // Питание
  const mWrap = document.getElementById("setMealChips");
  mWrap.innerHTML = "";
  const chosenMeals = new Set(cf.meal || APP.all_meals);
  APP.all_meals.forEach((m) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (chosenMeals.has(m) ? " on" : "");
    b.textContent = m;
    b.onclick = () => {{
      if (chosenMeals.has(m)) {{
        if (chosenMeals.size <= 1) {{ showToast("Выберите хотя бы один тип питания"); return; }}
        chosenMeals.delete(m);
      }} else {{
        chosenMeals.add(m);
      }}
      cf.meal = APP.all_meals.filter((x) => chosenMeals.has(x));
      renderSettingsView();
    }};
    mWrap.appendChild(b);
  }});

  // Аэропорты прилёта
  const apWrap = document.getElementById("setAirportChips");
  apWrap.innerHTML = "";
  const allAps = APP.airports_by_country[cn] || [];
  const chosenAps = new Set(cf.airports || allAps.map((a) => a.iata));
  allAps.forEach((ap) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (chosenAps.has(ap.iata) ? " on" : "");
    b.textContent = `${{ap.iata}} · ${{ap.name}}`;
    b.onclick = () => {{
      if (chosenAps.has(ap.iata)) {{
        if (chosenAps.size <= 1) {{ showToast("Должен остаться хотя бы 1 аэропорт прилёта"); return; }}
        chosenAps.delete(ap.iata);
      }} else {{
        chosenAps.add(ap.iata);
      }}
      cf.airports = allAps.map((x) => x.iata).filter((x) => chosenAps.has(x));
      renderSettingsView();
    }};
    apWrap.appendChild(b);
  }});

  // Пресеты расстояния от аэропорта
  const roadWrap = document.getElementById("roadPresetChips");
  roadWrap.innerHTML = "";
  const curRoad = Number(draftSettings.max_airport_road_km) || 400;
  [50, 100, 200, 300, 400].forEach((km) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (curRoad === km ? " on" : "");
    b.textContent = `${{km}} км`;
    b.onclick = () => {{ draftSettings.max_airport_road_km = km; renderSettingsView(); }};
    roadWrap.appendChild(b);
  }});
  document.getElementById("setMaxRoadKm").value = curRoad;

  // Пресеты пляжа
  const beachWrap = document.getElementById("beachPresetChips");
  beachWrap.innerHTML = "";
  const curBeach = Number(draftSettings.max_beach_m) || 1000;
  [300, 500, 800, 1000, 1500].forEach((m) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (curBeach === m ? " on" : "");
    b.textContent = `${{m}} м`;
    b.onclick = () => {{ draftSettings.max_beach_m = m; renderSettingsView(); }};
    beachWrap.appendChild(b);
  }});
  document.getElementById("setMaxBeachM").value = curBeach;
  document.getElementById("setExcludeShuttle").checked = !!draftSettings.exclude_shuttle_beaches;
  document.getElementById("setStrictAirport").checked = draftSettings.strict_arrival_airport !== false;

  // Даты, перелёт, семья
  document.getElementById("setDateFrom").value = draftSettings.date_from || "23.04.2027";
  document.getElementById("setDateTo").value = draftSettings.date_to || "27.04.2027";
  document.getElementById("setNightsFrom").value = draftSettings.nights_from ?? 10;
  document.getElementById("setNightsTo").value = draftSettings.nights_to ?? 14;
  document.getElementById("setMaxStops").value = String(draftSettings.max_stops ?? 2);
  document.getElementById("setMaxLayover").value = draftSettings.max_layover_hours ?? 8;

  // Багаж (шт. × 23 кг) и цена чемодана
  const bagWrap = document.getElementById("bagPresetChips");
  bagWrap.innerHTML = "";
  const curBags = Number(draftSettings.min_baggage_pieces ?? 2);
  [0, 1, 2, 3, 5].forEach((n) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (curBags === n ? " on" : "");
    b.textContent = n === 0 ? "0 (ручн.)" : `${{n}} баг.`;
    b.onclick = () => {{ draftSettings.min_baggage_pieces = n; draftSettings.check_baggage = n > 0; renderSettingsView(); }};
    bagWrap.appendChild(b);
  }});
  document.getElementById("setMinBags").value = curBags;
  document.getElementById("setBagPrice").value = draftSettings.baggage_price_rub ?? 6000;

  // Поправка на 5 мест (%)
  const mkWrap = document.getElementById("markupPresetChips");
  mkWrap.innerHTML = "";
  const curMk = Number(draftSettings.group_fare_markup_pct ?? 20);
  [0, 15, 20, 25].forEach((pct) => {{
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (curMk === pct ? " on" : "");
    b.textContent = pct === 0 ? "0%" : `+${{pct}}%`;
    b.onclick = () => {{ draftSettings.group_fare_markup_pct = pct; renderSettingsView(); }};
    mkWrap.appendChild(b);
  }});
  document.getElementById("setGroupMarkup").value = curMk;
  document.getElementById("setPreferSingle").checked = draftSettings.prefer_single_ticket !== false;

  document.getElementById("setFam1").value = draftSettings.family_1room || "2:7,13,15";
  document.getElementById("setFamR1").value = draftSettings.family_room1 || "1:7,13";
  document.getElementById("setFamR2").value = draftSettings.family_room2 || "1:15";

  // Токен из localStorage
  const savedTok = localStorage.getItem(TOKEN_KEY) || "";
  if (savedTok && !document.getElementById("ghTokenInput").value) {{
    document.getElementById("ghTokenInput").value = savedTok;
  }}

  renderCitiesSection();
}}

function resolveCityInput(raw) {{
  const q = String(raw || "").trim();
  if (!q) return null;
  const low = q.toLowerCase();
  if (APP.city_aliases && APP.city_aliases[low]) return APP.city_aliases[low];
  return APP.all_cities.find((c) => c.toLowerCase() === low)
    || APP.all_cities.find((c) => c.toLowerCase().startsWith(low))
    || APP.all_cities.find((c) => c.toLowerCase().includes(low))
    || null;
}}

function addCityToDraft(raw) {{
  const maxC = APP.max_cities || 20;
  draftSettings.departure_cities = draftSettings.departure_cities || [];
  if (draftSettings.departure_cities.length >= maxC) {{
    showToast(`Максимум ${{maxC}} городов — сначала уберите один из списка`);
    return;
  }}
  const canon = resolveCityInput(raw);
  if (!canon) {{ showToast(`Город «${{raw}}» не найден в справочнике`); return; }}
  if (draftSettings.departure_cities.includes(canon)) {{ showToast(`Город «${{canon}}» уже добавлен`); return; }}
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
    const iata = (APP.city_iata && APP.city_iata[ct]) || "";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip on";
    b.textContent = `${{ct}} (${{iata}}) ×`;
    b.onclick = () => {{
      if (list.length <= 1) {{ showToast("Должен остаться хотя бы 1 город вылета"); return; }}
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
    : `Доступно ${{APP.all_cities.length}} городов РФ, Казахстана, Беларуси и СНГ (до ${{maxC}} одновременно).`;

  const q = (inp.value || "").trim().toLowerCase();
  const sWrap = document.getElementById("citySuggestChips");
  sWrap.innerHTML = "";
  if (full) return;

  let suggestions = [];
  if (q) {{
    const aliasHit = APP.city_aliases && APP.city_aliases[q];
    if (aliasHit && !chosenSet.has(aliasHit)) suggestions.push(aliasHit);
    APP.all_cities.forEach((c) => {{
      const iata = ((APP.city_iata && APP.city_iata[c]) || "").toLowerCase();
      if (!chosenSet.has(c) && !suggestions.includes(c) && (c.toLowerCase().includes(q) || iata.includes(q))) {{
        suggestions.push(c);
      }}
    }});
    suggestions = suggestions.slice(0, 10);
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
  if (e.key === "Enter") {{ e.preventDefault(); addCityToDraft(e.target.value); }}
}});
document.getElementById("addCityBtn").addEventListener("click", () => addCityToDraft(document.getElementById("addCityInput").value));

function syncInputsToDraft() {{
  const cf = ensureCountryFilter(state.settingsCountry);
  cf.min_rating = Math.max(0, parseFloat(document.getElementById("setMinRating").value) || 0);
  cf.allow_unrated = document.getElementById("setAllowUnrated").checked;

  draftSettings.max_airport_road_km = Math.max(10, parseInt(document.getElementById("setMaxRoadKm").value, 10) || 400);
  draftSettings.max_beach_m = Math.max(50, parseInt(document.getElementById("setMaxBeachM").value, 10) || 1000);
  draftSettings.exclude_shuttle_beaches = document.getElementById("setExcludeShuttle").checked;
  draftSettings.strict_arrival_airport = document.getElementById("setStrictAirport").checked;
  draftSettings.date_from = document.getElementById("setDateFrom").value.trim();
  draftSettings.date_to = document.getElementById("setDateTo").value.trim();
  draftSettings.nights_from = Math.max(1, parseInt(document.getElementById("setNightsFrom").value, 10) || 10);
  draftSettings.nights_to = Math.max(draftSettings.nights_from, parseInt(document.getElementById("setNightsTo").value, 10) || 14);
  draftSettings.max_stops = parseInt(document.getElementById("setMaxStops").value, 10);
  draftSettings.max_layover_hours = parseFloat(document.getElementById("setMaxLayover").value) || 8;
  const bags = Math.max(0, Math.min(5, parseInt(document.getElementById("setMinBags").value, 10) || 0));
  draftSettings.min_baggage_pieces = bags;
  draftSettings.check_baggage = bags > 0;
  draftSettings.baggage_price_rub = Math.max(0, parseInt(document.getElementById("setBagPrice").value, 10) || 0);
  draftSettings.group_fare_markup_pct = Math.max(0, Math.min(60, parseInt(document.getElementById("setGroupMarkup").value, 10) || 0));
  draftSettings.prefer_single_ticket = document.getElementById("setPreferSingle").checked;
  draftSettings.family_1room = document.getElementById("setFam1").value.trim();
  draftSettings.family_room1 = document.getElementById("setFamR1").value.trim();
  draftSettings.family_room2 = document.getElementById("setFamR2").value.trim();
}}

document.getElementById("setMinRating").addEventListener("change", syncInputsToDraft);
document.getElementById("setAllowUnrated").addEventListener("change", syncInputsToDraft);
document.getElementById("setMaxRoadKm").addEventListener("change", () => {{ syncInputsToDraft(); renderSettingsView(); }});
document.getElementById("setMaxBeachM").addEventListener("change", () => {{ syncInputsToDraft(); renderSettingsView(); }});
document.getElementById("setMinBags").addEventListener("change", () => {{ syncInputsToDraft(); renderSettingsView(); }});
document.getElementById("setGroupMarkup").addEventListener("change", () => {{ syncInputsToDraft(); renderSettingsView(); }});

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
  const res = await fetch(`https://api.github.com/repos/${{APP.repo}}/actions/workflows/aviasales.yml/dispatches`, {{
    method: "POST",
    headers: {{
      "Authorization": `Bearer ${{token}}`,
      "Accept": "application/vnd.github+json",
      "Content-Type": "application/json",
    }},
    body: JSON.stringify({{ ref: "main" }}),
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
    setSettingsStatus("info", "Токен не указан: JSON настроек скопирован в буфер. Вставьте его в aviasales/settings.json на GitHub и нажмите Commit.");
    window.open(APP.edit_url, "_blank", "noopener");
    return;
  }}

  localStorage.setItem(TOKEN_KEY, token);
  const btn = document.getElementById("saveAndRunBtn");
  btn.disabled = true;
  setSettingsStatus("info", "Сохраняем aviasales/settings.json в GitHub…");
  try {{
    const headers = {{ "Authorization": `Bearer ${{token}}`, "Accept": "application/vnd.github+json" }};
    const getR = await fetch(`https://api.github.com/repos/${{APP.repo}}/contents/aviasales/settings.json?ref=main`, {{ headers }});
    if (!getR.ok) throw new Error(`Не удалось прочитать aviasales/settings.json (HTTP ${{getR.status}})`);
    const meta = await getR.json();

    const putR = await fetch(`https://api.github.com/repos/${{APP.repo}}/contents/aviasales/settings.json`, {{
      method: "PUT",
      headers: {{ ...headers, "Content-Type": "application/json" }},
      body: JSON.stringify({{
        message: "Обновление настроек из приложения Авиасейлс-В",
        content: toBase64Utf8(jsonText),
        sha: meta.sha,
        branch: "main",
      }}),
    }});
    if (!putR.ok) {{
      const errT = await putR.text();
      throw new Error(`Ошибка сохранения (HTTP ${{putR.status}}): ${{errT.slice(0, 120)}}`);
    }}

    setSettingsStatus("info", "Настройки сохранены! Запускаем сбор «Авиасейлс-В»…");
    await triggerWorkflow(token);
    setSettingsStatus("ok", "Готово! Настройки сохранены, сбор цен запущен (~2–4 мин до обновления на сайте).");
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
  setSettingsStatus("info", "Запускаем сбор «Авиасейлс-В»…");
  try {{
    await triggerWorkflow(token);
    setSettingsStatus("ok", "Сбор цен запущен! Новые данные появятся через ~2–4 мин.");
  }} catch (err) {{
    setSettingsStatus("err", err.message || String(err));
  }}
}});

// --- Всплывающая карточка (bottom-sheet) ---
function formatSegmentsHtml(segs, title) {{
  if (!segs || !segs.length) return "";
  const lines = segs.map((s) => {{
    const fn = s.flight_no ? ` (${{esc(s.flight_no)}})` : "";
    const st = s.stops === 0 ? "прямой" : (s.stops != null ? `${{s.stops}} перес.` : "");
    const dur = s.duration_h ? ` · ~${{s.duration_h}} ч` : "";
    return `<div class="leg-line">${{esc(s.dep_date)}} <b>${{esc(s.dep_port)}}</b> → ${{esc(s.arr_date)}} <b>${{esc(s.arr_port)}}</b> · ${{esc(s.airline)}}${{fn}} (${{esc(st)}}${{dur}})</div>`;
  }}).join("");
  return `<div style="margin-top:3px"><span style="color:var(--muted);font-size:11px">${{title}}:</span>${{lines}}</div>`;
}}

function openModal(card, mode, runTs) {{
  const sheet = document.getElementById("sheet");
  const isFlight = mode === "flights";
  const isHotel = mode === "hotels";
  const isCombo = mode === "combo";

  const title = isFlight
    ? `${{card.departure_city}} (${{card.origin_iata}}) → ${{card.arrival_airport_name || card.arrival_airport}} (${{card.arrival_airport}})`
    : `${{card.hotel_name || "Отель"}} ${{card.hotel_stars ? card.hotel_stars + "★" : ""}}`;

  const ratingStr = isFlight
    ? `${{card.country}} · Перелёт туда-обратно`
    : `${{card.country}} · ${{card.resort || ""}}${{card.is_new_hotel ? " · новый (без рейтинга)" : (card.hotel_rating > 0 ? " · рейтинг " + Number(card.hotel_rating).toFixed(1) + "/10" : "")}}`;

  const bagCnt = Number(card.baggage_pieces ?? 0);
  const priceBig = isCombo
    ? (card.price_breakdown || fmtRub(card.total_price_rub))
    : (isFlight
      ? `Авиа (5 чел.${{bagCnt > 0 ? ", " + bagCnt + " баг." : ""}}): ${{fmtRub(card.flight_price_rub)}}`
      : `Отель (${{card.rooms_config}}): ${{fmtRub(card.hotel_price_rub)}}`);

  let flightBox = "";
  if (isCombo || isFlight) {{
    const stText = card.stops === 0 ? "Прямой рейс туда и обратно" : `До ${{card.stops}} пересадок (всего стыковок туда+обратно: ${{card.total_transfers ?? card.stops}})`;
    const ticketType = card.is_roundtrip_ticket === false
      ? "Составной туда+обратно (проверьте единый билет на Aviasales)"
      : "Единый тариф туда-обратно";
    const mkPct = card.group_markup_pct != null ? card.group_markup_pct : 20;
    const segs = card.segments || {{}};
    flightBox = `
      <div class="sheet-box">
        <div class="box-label">✈️ Авиарейс (Aviasales · RUB)</div>
        <div><b>${{esc(card.departure_city)}} (${{esc(card.origin_iata)}}) → ${{esc(card.arrival_airport)}}</b> · ${{esc(stText)}}</div>
        <div style="color:#93c5fd;font-size:11px">${{esc(ticketType)}}</div>
        <div style="color:#cbd5e1;font-size:11.5px">${{esc(card.flight_breakdown || "")}}</div>
        <div style="color:#cbd5e1;font-size:11.5px">Багаж: ${{esc(card.baggage || "проверить на Aviasales")}}</div>
        ${{formatSegmentsHtml(segs.forward, "Туда")}}
        ${{formatSegmentsHtml(segs.reverse, "Обратно")}}
        <div class="sheet-note">ℹ️ Расчёт учитывает поправку +${{mkPct}}% на 5 мест${{bagCnt > 0 ? " и " + bagCnt + " багажа по 23 кг" : ""}}. Точную цену и рейс одной авиакомпанией проверяйте по кнопкам Aviasales ниже.</div>
      </div>`;
  }}

  let hotelBox = "";
  if (isCombo || isHotel) {{
    const roadStr = card.road_km != null
      ? `🚗 ~${{card.road_km}} км · ~${{card.road_hours}} ч на машине от ${{card.arrival_airport}}`
      : `Аэропорт: ${{card.arrival_airport}}`;
    hotelBox = `
      <div class="sheet-box ${{card.has_shuttle ? "warn" : ""}}">
        <div class="box-label">🏨 Отель (Trip.com · RUB)</div>
        <div><b>${{esc(card.hotel_name)}} ${{card.hotel_stars ? card.hotel_stars + "★" : ""}}</b> · ${{esc(card.meal_type || "RO")}}</div>
        <div style="color:#cbd5e1;font-size:11.5px">${{esc(card.rooms_config)}} · ${{esc(card.room_name || "Стандартный / Семейный")}}</div>
        <div style="color:#cbd5e1;font-size:11.5px">${{esc(card.hotel_breakdown || fmtRub(card.hotel_price_rub))}}</div>
        <div style="margin-top:3px"><b>${{esc(roadStr)}}</b></div>
        <div>🏖️ ${{esc(card.beach_label || (card.beach_distance_m + " м до моря"))}}</div>
        ${{card.beach_quote ? `<div class="quote">«${{esc(card.beach_quote)}}»</div>` : ""}}
      </div>`;
  }}

  const actions = [];
  if ((isCombo || isFlight) && card.aviasales_url) {{
    actions.push(`<a class="act-btn act-avia" href="${{esc(card.aviasales_url)}}" target="_blank" rel="noopener">✈️ Aviasales (5 чел.) ↗</a>`);
  }}
  if ((isCombo || isFlight) && card.aviasales_url_bag && card.aviasales_url_nobag) {{
    actions.push(`<a class="act-btn act-avia-bag" href="${{esc(card.aviasales_url_bag)}}" target="_blank" rel="noopener">🧳 ${{bagCnt || 2}} чел. с багажом ↗</a>`);
    actions.push(`<a class="act-btn act-avia-nobag" href="${{esc(card.aviasales_url_nobag)}}" target="_blank" rel="noopener">🎒 Остальные без баг. ↗</a>`);
  }}
  if ((isCombo || isHotel) && card.trip_url_room1) {{
    const lbl1 = card.trip_url_room2 ? "🏨 Trip.com №1 ↗" : "🏨 Trip.com ↗";
    actions.push(`<a class="act-btn act-trip" href="${{esc(card.trip_url_room1)}}" target="_blank" rel="noopener">${{lbl1}}</a>`);
  }}
  if ((isCombo || isHotel) && card.trip_url_room2) {{
    actions.push(`<a class="act-btn act-trip2" href="${{esc(card.trip_url_room2)}}" target="_blank" rel="noopener">🏨 Trip.com №2 ↗</a>`);
  }}
  if ((isCombo || isHotel) && card.maps_url) {{
    actions.push(`<a class="act-btn act-map" href="${{esc(card.maps_url)}}" target="_blank" rel="noopener">📍 На карте</a>`);
  }}

  const datesSub = isFlight
    ? `Вылет: <b>${{shortIsoDate(card.depart_date)}}</b> → Обратно: <b>${{shortIsoDate(card.return_date)}}</b> · <b>${{card.nights}} ноч.</b>`
    : (isHotel
      ? `Заселение: <b>${{shortIsoDate(card.checkin_date)}}</b> – Выезд: <b>${{shortIsoDate(card.checkout_date)}}</b> · <b>${{card.nights}} ноч.</b>`
      : `Вылет: <b>${{shortIsoDate(card.depart_date)}}</b> → Отель: <b>${{shortIsoDate(card.checkin_date)}}–${{shortIsoDate(card.checkout_date)}}</b> (+1 дн. перелёт, <b>${{card.nights}} ноч.</b>)`);

  sheet.innerHTML = `
    <div class="sheet-head">
      <div>
        <div class="sheet-title">${{esc(title)}}</div>
        <div class="sheet-sub">${{esc(ratingStr)}}</div>
        ${{runTs ? `<div class="sheet-sub">Замер: ${{esc(shortTs(runTs))}} МСК</div>` : ""}}
      </div>
      <button class="close-btn" id="closeModalBtn" type="button" aria-label="Закрыть">✕</button>
    </div>
    <div class="sheet-price">
      <div class="big">${{esc(priceBig)}}</div>
      <div class="sub">${{datesSub}}</div>
    </div>
    ${{flightBox}}
    ${{hotelBox}}
    <div class="sheet-actions">${{actions.join("")}}</div>
  `;

  document.getElementById("closeModalBtn").onclick = closeModal;
  document.getElementById("modalBg").classList.add("open");
}}

function closeModal() {{
  document.getElementById("modalBg").classList.remove("open");
}}
window.__aviasalesCloseModal = function() {{
  const bg = document.getElementById("modalBg");
  if (bg && bg.classList.contains("open")) {{
    closeModal();
    return true;
  }}
  if (state.tab !== "charts") {{
    switchTab("charts");
    return true;
  }}
  return false;
}};

document.getElementById("modalBg").addEventListener("click", (e) => {{ if (e.target.id === "modalBg") closeModal(); }});
document.addEventListener("keydown", (e) => {{ if (e.key === "Escape") closeModal(); }});

renderDashboard(true);
</script>
</body>
</html>
"""


def main():
    history_path = os.path.join(C.DATA_DIR, "history.json")
    docs_dir = C.DOCS_DIR
    os.makedirs(docs_dir, exist_ok=True)

    runs = load_history(history_path)
    current_settings = C.load_settings()
    html_out = build_html(runs, current_settings)
    with open(os.path.join(docs_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)

    write_pwa_assets(docs_dir)
    print(f"Собрано приложение «{APP_NAME}» ({docs_dir}/index.html + PWA, замеров: {len(runs)})")


if __name__ == "__main__":
    main()
