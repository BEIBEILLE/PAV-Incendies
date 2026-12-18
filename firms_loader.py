"""
firms_loader.py - Connecteur NASA FIRMS (Détections thermiques satellitaires MODIS & VIIRS).
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Interroge l'API NASA FIRMS (MODIS / VIIRS SNPP / VIIRS NOAA-20) sur la France métropolitaine
   en utilisant EXCLUSIVEMENT la variable d'environnement `NASA_FIRMS_MAP_KEY` (jamais en dur).
2. Parse les détections thermiques : latitude, longitude, puissance radiative FRP (MW),
   niveau de confiance, satellite, horodatage UTC, jour/nuit.
3. Bascule de façon transparente et explicitement signalée (`mode="demo"`) sur un jeu
   de détections satellitaires de référence lorsque `NASA_FIRMS_MAP_KEY` n'est pas configurée
   ou en cas d'indisponibilité réseau, garantissant une soutenance 100 % reproductible.
"""

import os
import io
import csv
import json
import time
import hashlib
import logging
from typing import Dict, Any, List, Optional, Tuple

import requests

import config

logger = logging.getLogger("firms_loader")
USER_AGENT = {"User-Agent": "SDIS-PyroSim/5.0"}

SUPPORTED_SOURCES = {
    "VIIRS_SNPP_NRT": "VIIRS Suomi-NPP (375 m, Temps réel)",
    "VIIRS_NOAA20_NRT": "VIIRS NOAA-20 (375 m, Temps réel)",
    "MODIS_NRT": "MODIS Terra/Aqua (1 km, Temps réel)",
}

# Jeu de démonstration documenté (coordonnées réelles de massifs sensibles français)
DEMO_HOTSPOTS: List[Dict[str, Any]] = [
    {
        "lat": 43.324,
        "lon": 6.298,
        "frp_mw": 68.4,
        "brightness": 348.2,
        "confidence": "high",
        "satellite": "VIIRS-SNPP (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "14:25 UTC",
        "daynight": "D",
        "zone": "Massif des Maures (Var)",
    },
    {
        "lat": 43.318,
        "lon": 6.312,
        "frp_mw": 42.1,
        "brightness": 334.7,
        "confidence": "nominal",
        "satellite": "VIIRS-SNPP (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "14:25 UTC",
        "daynight": "D",
        "zone": "Plaine des Maures (Var)",
    },
    {
        "lat": 44.521,
        "lon": -0.558,
        "frp_mw": 94.7,
        "brightness": 361.5,
        "confidence": "high",
        "satellite": "VIIRS-NOAA20 (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "13:10 UTC",
        "daynight": "D",
        "zone": "Secteur Landiras / Landes (Gironde)",
    },
    {
        "lat": 43.533,
        "lon": 5.618,
        "frp_mw": 31.8,
        "brightness": 329.4,
        "confidence": "nominal",
        "satellite": "MODIS-Aqua (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "12:40 UTC",
        "daynight": "D",
        "zone": "Montagne Sainte-Victoire (Bouches-du-Rhône)",
    },
    {
        "lat": 42.665,
        "lon": 9.315,
        "frp_mw": 53.2,
        "brightness": 341.0,
        "confidence": "high",
        "satellite": "VIIRS-SNPP (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "14:22 UTC",
        "daynight": "D",
        "zone": "Nebbio / Agriates (Haute-Corse)",
    },
    {
        "lat": 42.512,
        "lon": 3.095,
        "frp_mw": 27.5,
        "brightness": 324.1,
        "confidence": "nominal",
        "satellite": "VIIRS-NOAA20 (Démo)",
        "acq_date": "2024-08-14",
        "acq_time": "13:12 UTC",
        "daynight": "D",
        "zone": "Côte Vermeille / Albères (Pyrénées-Orientales)",
    },
]


def parse_firms_csv(csv_text: str, source_label: str = "VIIRS") -> List[Dict[str, Any]]:
    """Parse une réponse CSV NASA FIRMS en liste structurée de détections thermiques."""
    hotspots: List[Dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        try:
            lat = float(row.get("latitude", 0.0))
            lon = float(row.get("longitude", 0.0))
            frp = float(row.get("frp", 0.0) or 0.0)
            bright = float(row.get("bright_ti4") or row.get("brightness") or 320.0)
            raw_time = str(row.get("acq_time", "0000")).zfill(4)
            time_fmt = f"{raw_time[:2]}:{raw_time[2:]} UTC"
            conf = str(row.get("confidence", "nominal")).strip()
            sat = str(row.get("satellite", source_label)).strip()

            hotspots.append({
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "frp_mw": round(frp, 1),
                "brightness": round(bright, 1),
                "confidence": conf,
                "satellite": sat,
                "acq_date": str(row.get("acq_date", "")),
                "acq_time": time_fmt,
                "daynight": str(row.get("daynight", "D")),
                "zone": "Détection NASA FIRMS",
            })
        except Exception:
            continue
    return hotspots


def fetch_firms_hotspots(
    source: str = "VIIRS_SNPP_NRT",
    day_range: int = 2,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    date_str: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Récupère les détections thermiques satellitaires NASA FIRMS sur la France (ou bbox).
    - Si `config.NASA_FIRMS_MAP_KEY` est renseignée dans `.env` : appel live officiel.
    - Sinon : retourne le jeu de démonstration reproductible avec `mode="demo"`.
    """
    src = source if source in SUPPORTED_SOURCES else "VIIRS_SNPP_NRT"
    days = max(1, min(10, int(day_range)))
    b = bbox or (
        config.FRANCE_BOUNDS["min_lat"],
        config.FRANCE_BOUNDS["min_lon"],
        config.FRANCE_BOUNDS["max_lat"],
        config.FRANCE_BOUNDS["max_lon"],
    )
    map_key = config.NASA_FIRMS_MAP_KEY

    if not map_key:
        total_frp = sum(h["frp_mw"] for h in DEMO_HOTSPOTS)
        return {
            "mode": "demo",
            "live": False,
            "api_key_configured": False,
            "source": f"NASA FIRMS — Mode Démonstration ({SUPPORTED_SOURCES[src]})",
            "notice": "Variable NASA_FIRMS_MAP_KEY absente du fichier .env : affichage du jeu de démonstration reproductible.",
            "count": len(DEMO_HOTSPOTS),
            "total_frp_mw": round(total_frp, 1),
            "max_frp_mw": max(h["frp_mw"] for h in DEMO_HOTSPOTS),
            "hotspots": DEMO_HOTSPOTS,
        }

    # Format NASA FIRMS Area API : west,south,east,north
    area_str = f"{b[1]:.3f},{b[0]:.3f},{b[3]:.3f},{b[2]:.3f}"
    cache_key = hashlib.md5(f"firms_{src}_{area_str}_{days}_{date_str or ''}".encode()).hexdigest()
    cache_path = os.path.join(config.CACHE_DIR, f"firms_{cache_key}.json")

    if os.path.exists(cache_path) and (time.time() - os.path.getmtime(cache_path)) <= min(1800, config.CACHE_TTL_SECONDS):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    url = f"{config.NASA_FIRMS_BASE_URL}/{map_key}/{src}/{area_str}/{days}"
    if date_str:
        url = f"{url}/{date_str}"

    try:
        resp = requests.get(url, headers=USER_AGENT, timeout=8.0)
        if resp.status_code == 200 and "latitude" in resp.text[:120].lower():
            hotspots = parse_firms_csv(resp.text, source_label=src)
            total_frp = sum(h["frp_mw"] for h in hotspots)
            result = {
                "mode": "live",
                "live": True,
                "api_key_configured": True,
                "source": f"NASA FIRMS Temps Réel ({SUPPORTED_SOURCES[src]})",
                "notice": f"{len(hotspots)} détection(s) thermique(s) active(s) sur les {days} derniers jours.",
                "count": len(hotspots),
                "total_frp_mw": round(total_frp, 1),
                "max_frp_mw": round(max((h["frp_mw"] for h in hotspots), default=0.0), 1),
                "hotspots": hotspots[:300],
            }
            try:
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(result, f, ensure_ascii=False)
            except Exception:
                pass
            return result
    except Exception as exc:
        logger.warning(f"NASA FIRMS API indisponible ({exc}). Bascule en mode démonstration.")

    return {
        "mode": "demo",
        "live": False,
        "api_key_configured": True,
        "source": "NASA FIRMS (repli démonstration après erreur réseau/clé)",
        "notice": "Impossible de joindre NASA FIRMS ou clé refusée : affichage des détections de démonstration.",
        "count": len(DEMO_HOTSPOTS),
        "total_frp_mw": round(sum(h["frp_mw"] for h in DEMO_HOTSPOTS), 1),
        "max_frp_mw": max(h["frp_mw"] for h in DEMO_HOTSPOTS),
        "hotspots": DEMO_HOTSPOTS,
    }
