"""
overpass_loader.py - Connecteur OpenStreetMap Overpass API (Hydrants, Points d'eau & Voirie).
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Récupère les Points d'Eau Incendie (PEI) autour d'un sinistre via Overpass API :
   - Poteaux / bouches incendie (`emergency=fire_hydrant`)
   - Citernes / bâches souples (`emergency=water_tank`)
   - Mares / bassins incendie (`emergency=fire_water_pond`, `emergency=suction_point`)
2. Fusionne ces points d'eau avec les surfaces hydrographiques IGN BD TOPO V3.
3. Calcule la distance au foyer et le débit / capacité théorique de chaque point d'eau
   pour alimenter le module hydraulique et norias (`hydraulics_ops.py`).
"""

import os
import json
import time
import math
import hashlib
import logging
from typing import Dict, Any, List, Optional

import requests

import config
from stations_loader import haversine_distance_km
from ign_connector import fetch_bdtopo_water

logger = logging.getLogger("overpass_loader")
USER_AGENT = {"User-Agent": "SDIS-PyroSim/5.0 (Securite-Civile)"}


def _cache_path(key: str) -> str:
    digest = hashlib.md5(key.encode("utf-8")).hexdigest()
    return os.path.join(config.CACHE_DIR, f"overpass_{digest}.json")


def fetch_water_points(lat: float, lon: float, radius_m: int = 3000) -> Dict[str, Any]:
    """
    Récupère les hydrants et points d'eau incendie (OSM Overpass + BD TOPO V3)
    dans un rayon donné autour du sinistre (par défaut 3 km).
    """
    radius = max(500, min(8000, int(radius_m)))
    cpath = _cache_path(f"water_{lat:.3f}_{lon:.3f}_{radius}")
    if os.path.exists(cpath) and (time.time() - os.path.getmtime(cpath)) <= config.CACHE_TTL_SECONDS:
        try:
            with open(cpath, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    query = f"""
    [out:json][timeout:6];
    (
      node["emergency"="fire_hydrant"](around:{radius},{lat:.5f},{lon:.5f});
      node["emergency"="water_tank"](around:{radius},{lat:.5f},{lon:.5f});
      node["emergency"="fire_water_pond"](around:{radius},{lat:.5f},{lon:.5f});
      node["emergency"="suction_point"](around:{radius},{lat:.5f},{lon:.5f});
      way["emergency"="fire_water_pond"](around:{radius},{lat:.5f},{lon:.5f});
    );
    out center 80;
    """

    points: List[Dict[str, Any]] = []
    osm_live = False

    try:
        resp = requests.post(
            config.OVERPASS_API_URL,
            data={"data": query},
            headers=USER_AGENT,
            timeout=6.0,
        )
        if resp.status_code == 200:
            osm_live = True
            data = resp.json()
            for el in data.get("elements", []):
                e_lat = el.get("lat") or (el.get("center") or {}).get("lat")
                e_lon = el.get("lon") or (el.get("center") or {}).get("lon")
                if e_lat is None or e_lon is None:
                    continue
                tags = el.get("tags") or {}
                em = tags.get("emergency", "fire_hydrant")

                if em == "fire_hydrant":
                    kind = "Poteau / Bouche Incendie (PI/BI)"
                    flow_l_min = 1000.0  # Norme NFS 62-200 : 60 m³/h = 1000 L/min
                    capacity_m3 = None
                elif em == "water_tank":
                    kind = "Citerne DFCI / Réserve incendie"
                    flow_l_min = 1000.0
                    try:
                        capacity_m3 = float(str(tags.get("water_volume", "120")).replace("m3", "").strip())
                    except Exception:
                        capacity_m3 = 120.0
                else:
                    kind = "Point d'aspiration / Bassin incendie"
                    flow_l_min = 1500.0
                    capacity_m3 = 240.0

                dist_km = haversine_distance_km(lat, lon, float(e_lat), float(e_lon))
                points.append({
                    "id": f"osm-{el.get('id')}",
                    "lat": round(float(e_lat), 5),
                    "lon": round(float(e_lon), 5),
                    "type": em,
                    "label": tags.get("name") or tags.get("ref") or kind,
                    "kind": kind,
                    "flow_l_min": flow_l_min,
                    "capacity_m3": capacity_m3,
                    "distance_km": round(dist_km, 2),
                    "source": "OpenStreetMap Overpass",
                })
    except Exception as exc:
        logger.debug(f"Overpass API indisponible ({exc}).")

    # Complément avec les surfaces hydrographiques BD TOPO V3
    delta_lat = radius / 111139.0
    cos_lat = max(1e-6, math.cos(math.radians(lat)))
    delta_lon = radius / (111139.0 * cos_lat)
    bbox = (lat - delta_lat, lon - delta_lon, lat + delta_lat, lon + delta_lon)
    bdtopo_eau = fetch_bdtopo_water(bbox, max_features=15)
    for wb in bdtopo_eau.get("water_bodies", []):
        dist_km = haversine_distance_km(lat, lon, wb["lat"], wb["lon"])
        points.append({
            "id": f"bdtopo-{wb['id']}",
            "lat": wb["lat"],
            "lon": wb["lon"],
            "type": "water_body",
            "label": wb["name"],
            "kind": f"Point d'eau naturel ({wb['nature']})",
            "flow_l_min": 2000.0,
            "capacity_m3": 1000.0,
            "distance_km": round(dist_km, 2),
            "source": "IGN BD TOPO V3",
        })

    # Repli pédagogique si aucun hydrant n'a été retourné (zone rurale non cartographiée ou hors-ligne)
    fallback_used = False
    if not points:
        fallback_used = True
        offsets = [
            (0.004, 0.005, "fire_hydrant", "PI-01 (Estimation DFCI)", "Poteau Incendie (NFS 62-200)", 1000.0, None),
            (-0.006, 0.008, "water_tank", "Citerne DFCI 120 m³ (Estimée)", "Citerne DFCI", 1000.0, 120.0),
            (0.009, -0.007, "fire_water_pond", "Bassin de rétention (Estimé)", "Point d'aspiration", 1500.0, 240.0),
        ]
        for idx, (dlat, dlon, ptype, lbl, kind, flow, cap) in enumerate(offsets, start=1):
            plat, plon = lat + dlat, lon + dlon
            points.append({
                "id": f"est-{idx}",
                "lat": round(plat, 5),
                "lon": round(plon, 5),
                "type": ptype,
                "label": lbl,
                "kind": kind,
                "flow_l_min": flow,
                "capacity_m3": cap,
                "distance_km": round(haversine_distance_km(lat, lon, plat, plon), 2),
                "source": "Estimation locale (aucun PEI OSM/BD TOPO référencé dans le rayon)",
            })

    points.sort(key=lambda p: p["distance_km"])
    result = {
        "live_osm": osm_live,
        "live_bdtopo": bdtopo_eau.get("live", False),
        "fallback_used": fallback_used,
        "radius_m": radius,
        "count": len(points),
        "water_points": points[:60],
    }

    if osm_live or bdtopo_eau.get("live"):
        try:
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False)
        except Exception:
            pass

    return result
