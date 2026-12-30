"""Генератор одноэкранного мобильного дашборда (100dvh) и PWA-файлов из data/history.json.

Использует строго стандартную библиотеку Python (включая zlib/struct для PNG-иконок).
"""
import json
import math
import os
import struct
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = "yinuo111222333444-art/tourvisor-monitor"
COUNTRIES_ORDER = ["Египет", "Таиланд", "Вьетнам"]


def settings_edit_url():
    repo = os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPO
    return f"https://github.com/{repo}/edit/main/settings.json"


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
    """Генерирует чёткую PNG-иконку (солнце, волны и бирюзовый акцент) средствами zlib/struct."""
    rows = []
    cx, cy = size * 0.5, size * 0.40
    sun_r = size * 0.21
    glow_r = size * 0.34
    wave1_y = size * 0.65
    wave2_y = size * 0.77

    for y in range(size):
        row = bytearray([0])  # filter type 0
        ny = y / size
        # Градиент тёмно-синего неба (#0f172a -> #1d4ed8)
        bg_r = int(15 + (29 - 15) * ny)
        bg_g = int(23 + (78 - 23) * ny)
        bg_b = int(42 + (216 - 42) * ny)

        for x in range(size):
            r, g, b, a = bg_r, bg_g, bg_b, 255
            dx = x - cx
            dy = y - cy
            dist = math.hypot(dx, dy)

            # Мягкое свечение вокруг солнца
            if dist < glow_r:
                t = max(0.0, 1.0 - dist / glow_r)
                t2 = t * t * 0.45
                r = min(255, int(r + (251 - r) * t2))
                g = min(255, int(g + (191 - g) * t2))
                b = min(255, int(b + (36 - b) * t2))

            # Солнце (#fbbf24 -> #f59e0b)
            if dist <= sun_r:
                edge = min(1.0, max(0.0, (sun_r - dist) * 1.4))
                sr = 251
                sg = int(198 - 22 * (y / size))
                sb = 36
                r = int(r * (1 - edge) + sr * edge)
                g = int(g * (1 - edge) + sg * edge)
                b = int(b * (1 - edge) + sb * edge)

            # Волна 1 (бирюзовая #0ea5e9)
            w1 = wave1_y + math.sin((x / size) * math.tau * 1.5) * (size * 0.032)
            if y >= w1:
                blend = min(1.0, (y - w1) * 0.9)
                wr, wg, wb = 14, 165, 233
                r = int(r * (1 - blend) + wr * blend)
                g = int(g * (1 - blend) + wg * blend)
                b = int(b * (1 - blend) + wb * blend)

            # Волна 2 (глубокий морской #0369a1)
            w2 = wave2_y + math.cos((x / size) * math.tau * 1.5 + 0.8) * (size * 0.028)
            if y >= w2:
                blend = min(1.0, (y - w2) * 0.9)
                wr, wg, wb = 3, 105, 161
                r = int(r * (1 - blend) + wr * blend)
                g = int(g * (1 - blend) + wg * blend)
                b = int(b * (1 - blend) + wb * blend)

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
        "name": "Туры Tourvisor — Мониторинг цен",
        "short_name": "Туры",
        "description": "Мониторинг цен на туры в Египет, Таиланд и Вьетнам (2 взр + 3 реб)",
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

    sw_js = """const CACHE_NAME = 'tourvisor-monitor-v2';

self.addEventListener('install', (event) => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

// Network-First: всегда грузим свежие цены, кэш используем только офлайн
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


def build_html(runs, edit_url):
    built_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m %H:%M")
    countries = list(COUNTRIES_ORDER)
    for r in runs:
        for cn in (r.get("countries") or {}):
            if cn not in countries:
                countries.append(cn)
    corrs = compute_correlations(runs, countries)

    payload = {
        "built_msk": built_msk,
        "edit_url": edit_url,
        "countries": countries,
        "correlations": corrs,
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
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>Туры Tourvisor</title>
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
  padding: env(safe-area-inset-top, 4px) 8px env(safe-area-inset-bottom, 6px);
  display: flex;
  flex-direction: column;
  gap: 6px;
  overflow: hidden;
}}

/* 1. Верхняя полоса (~6-7%) */
.topbar {{
  flex: 0 0 auto;
  height: 36px;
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
  gap: 8px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
}}
.ts-pill {{
  font-weight: 700;
  font-size: 12px;
  color: var(--text);
  letter-spacing: -0.01em;
}}
.rates {{
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}}
.rates b {{ color: #e2e8f0; font-weight: 600; }}
.topbar-actions {{
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}}
.icon-btn {{
  width: 28px;
  height: 28px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  font-size: 14px;
  cursor: pointer;
  padding: 0;
}}
.icon-btn.pwa-ready {{
  border-color: rgba(56, 189, 248, 0.55);
  background: rgba(56, 189, 248, 0.16);
}}

/* 2. Плитки 3 стран (~15-16%) */
.tiles {{
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}}
.tile {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 2.5px solid var(--accent, var(--border));
  border-radius: 10px;
  padding: 6px 7px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  transition: transform .1s ease, background .15s ease, border-color .15s ease;
}}
.tile:active {{ transform: scale(0.98); }}
.tile.active {{
  background: var(--surface-2);
  border-color: var(--accent);
  box-shadow: 0 0 0 1px var(--accent) inset;
}}
.tile.dim {{ opacity: 0.52; }}
.tile-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 3px;
}}
.tile-name {{
  font-size: 11px;
  font-weight: 700;
  color: var(--accent);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-delta {{
  font-size: 10px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.tile-delta.down {{ color: var(--good); }}
.tile-delta.up {{ color: var(--bad); }}
.tile-delta.flat {{ color: var(--muted); }}
.tile-price {{
  font-size: 16px;
  font-weight: 800;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.tile-meta {{
  font-size: 10px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-badges {{
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 9.5px;
  color: #cbd5e1;
  white-space: nowrap;
  overflow: hidden;
}}
.tile-badges .shuttle {{ color: var(--warn); font-weight: 700; }}

/* 3. Общий график (~37-39%) */
.chart-card {{
  flex: 1.05 1 0;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 5px 8px 4px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow: hidden;
}}
.chart-bar {{
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  font-size: 10px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
}}
.legend {{
  display: flex;
  align-items: center;
  gap: 7px;
  overflow: hidden;
}}
.leg-item {{
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: #cbd5e1;
  font-weight: 600;
}}
.dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}}
.dot.dash {{
  width: 10px;
  height: 0;
  border-radius: 0;
  border-top: 2px dashed var(--usd);
}}
.corr {{
  font-variant-numeric: tabular-nums;
  font-size: 9.5px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
}}
.corr b {{ color: #e2e8f0; }}
.chart-wrap {{
  flex: 1 1 0;
  min-height: 0;
  position: relative;
  width: 100%;
}}
.chart-wrap canvas {{
  display: block;
  width: 100% !important;
  height: 100% !important;
}}

/* 4. Нижний блок отелей (~38%) */
.hotels-wrap {{
  flex: 1 1 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  overflow: hidden;
}}
.section-bar {{
  flex: 0 0 auto;
  height: 22px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 0 4px;
  font-size: 11px;
  color: var(--muted);
}}
.section-bar.hist {{
  background: rgba(245, 158, 11, 0.14);
  border: 1px solid rgba(245, 158, 11, 0.35);
  border-radius: 7px;
  padding: 0 7px;
  color: #fde68a;
}}
.sec-left {{
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.pill-btn {{
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  border-radius: 6px;
  padding: 2px 7px;
  font-size: 10.5px;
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
  gap: 5px;
  overflow: hidden;
}}
.hrow {{
  flex: 1 1 0;
  min-height: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent, var(--border));
  border-radius: 10px;
  padding: 5px 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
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
  gap: 3px;
}}
.hrow-l1, .hrow-l2 {{
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
}}
.cbadge {{
  font-size: 10px;
  font-weight: 800;
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(255,255,255,0.08);
  color: var(--accent);
  flex-shrink: 0;
}}
.hprice {{
  font-size: 14px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  flex-shrink: 0;
}}
.hcity {{
  font-size: 11px;
  color: #cbd5e1;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.hdates {{
  font-size: 10.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}}
.rmpill {{
  font-size: 10px;
  font-weight: 700;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--surface-2);
  color: #cbd5e1;
  flex-shrink: 0;
}}
.hname {{
  font-size: 11.5px;
  font-weight: 600;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  flex: 1 1 auto;
  min-width: 40px;
}}
.hstars {{
  font-size: 10.5px;
  color: #fbbf24;
  font-weight: 700;
  flex-shrink: 0;
}}
.hmeal {{
  font-size: 10px;
  font-weight: 700;
  color: #93c5fd;
  flex-shrink: 0;
}}
.htag {{
  font-size: 10px;
  color: #cbd5e1;
  flex-shrink: 0;
}}
.htag.warn {{
  color: var(--warn);
  font-weight: 700;
}}
.hopen {{
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--muted);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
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
  padding: 8px;
}}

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
.sheet-head {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}}
.sheet-title {{
  font-size: 16px;
  font-weight: 800;
  line-height: 1.25;
}}
.sheet-sub {{
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
}}
.close-btn {{
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text);
  font-size: 16px;
  cursor: pointer;
  flex-shrink: 0;
}}
.sheet-price {{
  background: var(--surface-2);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.sheet-price .big {{
  font-size: 20px;
  font-weight: 800;
  color: #fff;
}}
.sheet-price .sub {{
  font-size: 12px;
  color: #cbd5e1;
}}
.sheet-box {{
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
}}
.sheet-box.warn {{
  border-color: rgba(251, 146, 60, 0.5);
  background: rgba(251, 146, 60, 0.08);
}}
.box-label {{
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  font-weight: 700;
}}
.leg-line {{
  font-size: 12px;
  color: #e2e8f0;
  font-variant-numeric: tabular-nums;
}}
.quote {{
  font-size: 11.5px;
  color: #cbd5e1;
  font-style: italic;
}}
.sheet-actions {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 8px;
  margin-top: 2px;
}}
.act-btn {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 10px 10px;
  border-radius: 10px;
  text-decoration: none;
  font-weight: 700;
  font-size: 12.5px;
  text-align: center;
}}
.act-primary {{ background: #2563eb; color: #fff; }}
.act-secondary {{ background: #0f766e; color: #fff; }}
.act-map {{ background: var(--surface-2); color: #e2e8f0; border: 1px solid var(--border); }}
.toast {{
  position: fixed;
  bottom: 14px;
  left: 50%;
  transform: translateX(-50%);
  background: #1e293b;
  color: #f8fafc;
  border: 1px solid rgba(148, 163, 184, 0.35);
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 12px;
  z-index: 200;
  display: none;
  max-width: 92vw;
  text-align: center;
}}
</style>
</head>
<body>
<div class="app">
  <!-- 1. Верхняя полоса -->
  <header class="topbar">
    <div class="topbar-left">
      <span class="ts-pill" id="topTs">—</span>
      <div class="rates" id="topRates"></div>
    </div>
    <div class="topbar-actions">
      <a class="icon-btn" id="settingsBtn" target="_blank" rel="noopener" title="Настройки settings.json на GitHub">⚙️</a>
      <button class="icon-btn" id="pwaBtn" type="button" title="Установить приложение">📲</button>
    </div>
  </header>

  <!-- 2. Сводная панель 3 стран -->
  <section class="tiles" id="tiles"></section>

  <!-- 3. Общий интерактивный график -->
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

  <!-- 4. Нижний блок отелей выбранной даты -->
  <section class="hotels-wrap">
    <div class="section-bar" id="secBar"></div>
    <div class="hotels-list" id="hotelsList"></div>
  </section>
</div>

<!-- Всплывающая карточка подробностей тура -->
<div class="modal-bg" id="modalBg" role="dialog" aria-modal="true">
  <div class="sheet" id="sheet"></div>
</div>
<div class="toast" id="toast"></div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
<script>
const APP = {data_json};
const COLORS = {{ "Египет": "#f59e0b", "Таиланд": "#10b981", "Вьетнам": "#38bdf8" }};
const SHORT_CN = {{ "Египет": "ЕГ", "Таиланд": "ТЙ", "Вьетнам": "ВТ" }};
const SHORT_CITY = {{
  "Екатеринбург": "Екб", "Челябинск": "Чел", "Уфа": "Уфа", "Казань": "Каз",
  "Астана": "Аст", "Алматы": "Алм", "Костанай": "Кост", "Актобе": "Акт"
}};

let selectedRunIdx = Math.max(0, APP.runs.length - 1);
let selectedCountry = null; // null => режим "Все"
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
  // "YYYY-MM-DD HH:MM:SS" -> "DD.MM HH:MM"
  const m = String(ts).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})\\s+(\\d{{2}}:\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}} ${{m[4]}}` : ts;
}}
function shortDate(iso) {{
  if (!iso) return "";
  const m = String(iso).match(/(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
  return m ? `${{m[3]}}.${{m[2]}}` : iso;
}}
function shortCity(c) {{
  return SHORT_CITY[c] || c || "";
}}
function showToast(msg) {{
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(el._t);
  el._t = setTimeout(() => {{ el.style.display = "none"; }}, 3200);
}}

document.getElementById("settingsBtn").href = APP.edit_url;

// PWA install prompt
let deferredPrompt = null;
const pwaBtn = document.getElementById("pwaBtn");
window.addEventListener("beforeinstallprompt", (e) => {{
  e.preventDefault();
  deferredPrompt = e;
  pwaBtn.classList.add("pwa-ready");
}});
pwaBtn.addEventListener("click", async () => {{
  if (deferredPrompt) {{
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    pwaBtn.classList.remove("pwa-ready");
  }} else {{
    showToast("Меню браузера (⋮) → «Добавить на главный экран»");
  }}
}});
if ("serviceWorker" in navigator) {{
  navigator.serviceWorker.register("./sw.js").catch(() => {{}});
}}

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
  document.getElementById("corrBar").innerHTML = parts.length
    ? `r: ${{parts.join(" · ")}}`
    : `r: ≥2 замера`;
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
        <div class="tile-head">
          <span class="tile-name">${{esc(cn)}}</span>
          ${{deltaHtml}}
        </div>
        <div class="tile-price">${{fmtK(best.total_price_rub)}}</div>
        <div class="tile-meta">${{esc(shortCity(best.departure_city))}} · ${{esc(best.rooms_short || "")}}</div>
        <div class="tile-badges">
          <span>${{esc(fl)}}</span>
          <span class="${{bCls}}">${{esc(tileBeach)}}</span>
        </div>`;
    }} else {{
      tile.innerHTML = `
        <div class="tile-head"><span class="tile-name">${{esc(cn)}}</span></div>
        <div class="tile-price">—</div>
        <div class="tile-meta">нет туров</div>
        <div class="tile-badges">&nbsp;</div>`;
    }}

    tile.onclick = () => {{
      selectedCountry = (selectedCountry === cn) ? null : cn;
      renderAll(false);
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
    list.innerHTML = `<div class="empty-row">Запустите workflow monitor.yml на GitHub Actions</div>`;
    return;
  }}

  const modeLabel = selectedCountry ? `${{selectedCountry}} · Топ-3` : "Лучшие туры (Все)";
  if (!isLatest) {{
    secBar.className = "section-bar hist";
    secBar.innerHTML = `
      <span class="sec-left">📅 Замер ${{esc(shortTs(run.timestamp_msk))}} · ${{esc(modeLabel)}}</span>
      <button class="pill-btn" id="backLatestBtn" type="button">К последнему</button>`;
    document.getElementById("backLatestBtn").onclick = () => {{
      selectedRunIdx = APP.runs.length - 1;
      renderAll(false);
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
        renderAll(false);
        updateChartHighlight();
      }}
    }};
  }}

  let items = [];
  if (selectedCountry) {{
    items = ((run.countries && run.countries[selectedCountry]) || []).slice(0, 3).map((c, idx) => ({{
      card: c,
      badge: "#" + (idx + 1),
      color: COLORS[selectedCountry] || "#94a3b8"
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
    const ratStr = card.hotel_rating ? ` ${{Number(card.hotel_rating).toFixed(1)}}` : "";
    const beachWarn = card.has_shuttle ? " warn" : "";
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
          <span class="hstars">${{esc(starsStr + ratStr)}}</span>
          <span class="hmeal">${{esc(card.meal_type)}}</span>
          <span class="htag">${{esc(card.flight_badge || "✈️—")}}</span>
          <span class="htag${{beachWarn}}">${{esc(card.beach_badge || "")}}</span>
        </div>
      </div>
      <div class="hopen">↗</div>`;
    row.onclick = () => openModal(card);
    list.appendChild(row);
  }});
}}

function formatSegmentsHtml(segs, title) {{
  if (!segs || !segs.length) return "";
  const lines = segs.map((s) => {{
    const fn = s.flight_no ? ` (${{esc(s.flight_no)}})` : "";
    return `<div class="leg-line">${{esc(s.dep_date)}} <b>${{esc(s.dep_time)}}</b> ${{esc(s.dep_port)}} → ${{esc(s.arr_date)}} <b>${{esc(s.arr_time)}}</b> ${{esc(s.arr_port)}} · ${{esc(s.airline)}}${{fn}}</div>`;
  }}).join("");
  return `<div style="margin-top:3px"><span style="color:var(--muted);font-size:11px">${{title}}:</span>${{lines}}</div>`;
}}

function openModal(card) {{
  const sheet = document.getElementById("sheet");
  const stars = card.hotel_stars ? `${{card.hotel_stars}}★` : "";
  const rating = card.hotel_rating ? ` · рейтинг ${{Number(card.hotel_rating).toFixed(1)}}` : "";
  const regTag = card.is_regular ? " · GDS/Регулярный" : "";
  const roomLine = card.rooms_config === "2 номера"
    ? "2 номера: №1 (1 взр + 2 реб: 7, 13) + №2 (1 взр + 1 реб: 15)"
    : "1 номер: 2 взр + 3 реб (7, 13, 15)";
  const stopsText = card.stops === 0
    ? "Прямой рейс"
    : (card.stops != null ? `Пересадок: ${{card.stops}}, макс. стыковка: ${{card.max_layover_hours}} ч` : "Детали рейса уточняются у оператора");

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
      </div>
      <button class="close-btn" id="closeModalBtn" type="button" aria-label="Закрыть">✕</button>
    </div>

    <div class="sheet-price">
      <div class="big">${{esc(card.price_breakdown || fmtRub(card.total_price_rub))}}</div>
      <div class="sub">${{esc(roomLine)}}</div>
      <div class="sub">Вылет: <b>${{esc(card.departure_city)}}</b> · ${{esc(shortDate(card.checkin_date))}}.2027 · <b>${{esc(card.nights)}} ноч.</b> · Питание: <b>${{esc(card.meal_type)}}</b></div>
      <div class="sub">Оператор: <b>${{esc(card.tour_operator)}}</b>${{esc(regTag)}}${{card.room_name ? " · Номер: " + esc(card.room_name) : ""}}</div>
    </div>

    <div class="sheet-box">
      <div class="box-label">Перелёт</div>
      <div><b>${{esc(stopsText)}}</b> · ${{esc(card.airlines || "уточнять")}}</div>
      <div style="color:#cbd5e1;font-size:12px">Багаж: ${{esc(card.baggage || "уточнять")}}</div>
      ${{fwdHtml}}${{revHtml}}
    </div>

    <div class="sheet-box ${{card.has_shuttle ? "warn" : ""}}">
      <div class="box-label">Реальный пляж</div>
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

function closeModal() {{
  document.getElementById("modalBg").classList.remove("open");
}}
document.getElementById("modalBg").addEventListener("click", (e) => {{
  if (e.target.id === "modalBg") closeModal();
}});
document.addEventListener("keydown", (e) => {{
  if (e.key === "Escape") closeModal();
}});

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
    pointRadius: (ctx2) => (ctx2.dataIndex === selectedRunIdx ? ptR + 2.5 : ptR),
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
    pointRadius: (ctx2) => (ctx2.dataIndex === selectedRunIdx ? 4 : 2),
    pointHitRadius: 18,
  }});

  chart = new Chart(ctx, {{
    type: "line",
    data: {{ labels, datasets }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: {{ duration: 220 }},
      interaction: {{ mode: "index", intersect: false }},
      onClick: (evt) => {{
        const pts = chart.getElementsAtEventForMode(evt, "index", {{ intersect: false }}, true);
        if (pts && pts.length) {{
          selectedRunIdx = pts[0].index;
          renderAll(false);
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
            label: (c) => {{
              if (c.dataset.yAxisID === "y1") return ` USD: ${{Number(c.parsed.y).toFixed(2)}} ₽`;
              return ` ${{c.dataset.label}}: ${{fmtRub(c.parsed.y)}}`;
            }}
          }}
        }}
      }},
      scales: {{
        x: {{
          ticks: {{ color: "#94a3b8", font: {{ size: 9.5 }}, maxTicksLimit: 6, maxRotation: 0 }},
          grid: {{ color: "rgba(148, 163, 184, 0.08)" }}
        }},
        y: {{
          position: "left",
          ticks: {{
            color: "#94a3b8",
            font: {{ size: 9.5 }},
            maxTicksLimit: 5,
            callback: (v) => Math.round(v / 1000) + "т"
          }},
          grid: {{ color: "rgba(148, 163, 184, 0.1)" }}
        }},
        y1: {{
          position: "right",
          grid: {{ drawOnChartArea: false }},
          ticks: {{
            color: "#fda4af",
            font: {{ size: 9.5 }},
            maxTicksLimit: 4,
            callback: (v) => "$" + Number(v).toFixed(0)
          }}
        }}
      }}
    }}
  }});
}}

function updateChartHighlight() {{
  if (!chart) return;
  chart.data.datasets.forEach((ds) => {{
    if (ds.yAxisID === "y1") return;
    if (!selectedCountry) {{
      ds.borderWidth = 2.2;
      ds.borderColor = COLORS[ds.label] || "#94a3b8";
      ds.backgroundColor = ds.borderColor;
    }} else if (ds.label === selectedCountry) {{
      ds.borderWidth = 3.2;
      ds.borderColor = COLORS[ds.label];
      ds.backgroundColor = COLORS[ds.label];
    }} else {{
      ds.borderWidth = 1.2;
      ds.borderColor = "rgba(148, 163, 184, 0.25)";
      ds.backgroundColor = "rgba(148, 163, 184, 0.25)";
    }}
  }});
  chart.update("none");
}}

function renderAll(rebuildChart = true) {{
  const run = APP.runs[selectedRunIdx] || null;
  const prevRun = selectedRunIdx > 0 ? APP.runs[selectedRunIdx - 1] : null;
  renderHeader(run);
  renderCorr();
  renderTiles(run, prevRun);
  renderHotels(run);
  if (rebuildChart) initChart();
}}

renderAll(true);
</script>
</body>
</html>
"""


def main():
    history_path = os.path.join(ROOT, "data", "history.json")
    docs_dir = os.path.join(ROOT, "docs")
    os.makedirs(docs_dir, exist_ok=True)

    runs = load_history(history_path)
    html_out = build_html(runs, settings_edit_url())
    with open(os.path.join(docs_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)

    write_pwa_assets(docs_dir)
    print(f"Собран сайт docs/index.html и PWA-файлы (замеров: {len(runs)})")


if __name__ == "__main__":
    main()
