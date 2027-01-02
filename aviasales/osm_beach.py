"""Проверка через OSM Overpass API: проходит ли проезжая дорога между отелем и пляжем.

Кэширует результаты в aviasales/data/osm_road_cache.json по округлённым координатам
отеля (точность ~11 м), чтобы не повторять запросы к Overpass для уже проверенных отелей.
"""
import json
import math
import os
import time

import requests

AVIASALES_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_PATH = os.path.join(AVIASALES_DIR, "data", "osm_road_cache.json")

OVERPASS_ENDPOINTS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

ROAD_REGEX = "^(motorway|trunk|primary|secondary|tertiary)$"


def _ccw(ax, ay, bx, by, cx, cy):
    return (cy - ay) * (bx - ax) > (by - ay) * (cx - ax)


def _segments_intersect(a, b, c, d):
    """Проверяет пересечение отрезков AB и CD на плоскости (lat, lon)."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    dx, dy = d
    if max(ax, bx) < min(cx, dx) or max(cx, dx) < min(ax, bx):
        return False
    if max(ay, by) < min(cy, dy) or max(cy, dy) < min(ay, by):
        return False
    return (_ccw(ax, ay, cx, cy, dx, dy) != _ccw(bx, by, cx, cy, dx, dy)) and (
        _ccw(ax, ay, bx, by, cx, cy) != _ccw(ax, ay, bx, by, dx, dy)
    )


def _haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def load_cache():
    if os.path.exists(CACHE_PATH):
        try:
            with open(CACHE_PATH, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {}


def save_cache(cache):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _query_overpass_roads(lat, lon, radius_m=280, session=None):
    sess = session or requests
    query = (
        f'[out:json][timeout:10];'
        f'way(around:{int(radius_m)},{lat:.5f},{lon:.5f})["highway"~"{ROAD_REGEX}"];'
        f'out geom;'
    )
    for ep in OVERPASS_ENDPOINTS:
        try:
            r = sess.post(ep, data={"data": query}, timeout=12)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict) and "elements" in data:
                    return data["elements"]
        except Exception:
            continue
    return None


def check_road_between_hotel_and_beach(lat, lon, beach_points, cache=None, allow_network=True, session=None):
    """Проверяет, пересекает ли автомобильная дорога отрезок от отеля до ближайшей точки пляжа.

    Возвращает dict: {"checked": bool, "road_between": bool, "road_name": str, "highway": str}
    """
    if lat is None or lon is None or not beach_points:
        return {"checked": False, "road_between": False, "road_name": "", "highway": ""}
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return {"checked": False, "road_between": False, "road_name": "", "highway": ""}

    # Находим ближайшую точку береговой линии / пляжа
    best_pt = None
    best_d = 1e9
    for pt in beach_points:
        d = _haversine_m(lat, lon, pt[0], pt[1])
        if d < best_d:
            best_d = d
            best_pt = pt

    # Проверяем только отели в пределах 450 м от пляжа (дальше и так не 1-я линия)
    if not best_pt or best_d > 450:
        return {"checked": False, "road_between": False, "road_name": "", "highway": ""}

    key = f"{lat:.4f},{lon:.4f}"
    if cache is not None and key in cache:
        return cache[key]

    if not allow_network:
        return {"checked": False, "road_between": False, "road_name": "", "highway": ""}

    radius = max(220, min(420, int(best_d) + 80))
    elements = _query_overpass_roads(lat, lon, radius_m=radius, session=session)
    if elements is None:
        return {"checked": False, "road_between": False, "road_name": "", "highway": ""}

    a = (lat, lon)
    b = (best_pt[0], best_pt[1])
    hit_name = ""
    hit_hw = ""
    road_between = False

    for el in elements:
        geom = el.get("geometry") or []
        if len(geom) < 2:
            continue
        tags = el.get("tags") or {}
        if tags.get("tunnel") in ("yes", "building_passage"):
            continue
        for i in range(len(geom) - 1):
            c = (geom[i]["lat"], geom[i]["lon"])
            d = (geom[i + 1]["lat"], geom[i + 1]["lon"])
            if _segments_intersect(a, b, c, d):
                road_between = True
                hit_name = tags.get("name") or tags.get("name:en") or tags.get("ref") or ""
                hit_hw = tags.get("highway") or ""
                break
        if road_between:
            break

    result = {
        "checked": True,
        "road_between": road_between,
        "road_name": hit_name,
        "highway": hit_hw,
    }
    if cache is not None:
        cache[key] = result
    time.sleep(0.3)
    return result
