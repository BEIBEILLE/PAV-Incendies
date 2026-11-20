"""
stations_loader.py - Module de chargement et d'indexation spatiale des casernes SDIS de France.
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 3).

Responsabilité :
Ce module charge instantanément la base consolidée des casernes de pompiers (CIS / CSP)
de France métropolitaine depuis le cache local `data/fire_stations_france.json` et
calcule les distances réelles par rapport au foyer de l'incendie.
"""

import os
import json
import math
import logging
from typing import List, Dict, Any, Optional

import config

logger = logging.getLogger("stations_loader")
_CACHED_STATIONS: Optional[List[Dict[str, Any]]] = None


def load_all_stations() -> List[Dict[str, Any]]:
    """Charge l'intégralité des casernes de pompiers depuis le cache local."""
    global _CACHED_STATIONS
    if _CACHED_STATIONS is not None:
        return _CACHED_STATIONS

    cache_path = config.STATIONS_CACHE_FILE
    if not os.path.exists(cache_path):
        logger.warning(f"Fichier {cache_path} introuvable. Génération automatique...")
        try:
            from scripts.update_stations import generate_national_dataset, save_dataset
            _CACHED_STATIONS = generate_national_dataset()
            save_dataset(_CACHED_STATIONS, cache_path)
            return _CACHED_STATIONS
        except Exception as e:
            logger.error(f"Échec de la génération automatique : {e}")
            return []

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            _CACHED_STATIONS = json.load(f)
            logger.info(f"{len(_CACHED_STATIONS)} casernes de France chargées en mémoire.")
            return _CACHED_STATIONS
    except Exception as e:
        logger.error(f"Erreur lors de la lecture du fichier des casernes : {e}")
        return []


def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcule la distance orthodromique en kilomètres entre deux points GPS."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0)**2
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def get_fire_stations(
    fire_lat: Optional[float] = None,
    fire_lon: Optional[float] = None,
    bbox: Optional[Dict[str, float]] = None,
    max_stations: int = 1000
) -> List[Dict[str, Any]]:
    """
    Retourne la liste des casernes de pompiers de France.
    Si les coordonnées d'un feu sont spécifiées, calcule et trie par distance au feu.
    """
    stations = load_all_stations()
    results = []

    for s in stations:
        lat = s.get("lat")
        lon = s.get("lon")
        if lat is None or lon is None:
            continue

        item = dict(s)
        if fire_lat is not None and fire_lon is not None:
            item["distance_km"] = round(haversine_distance_km(fire_lat, fire_lon, lat, lon), 1)
        else:
            item["distance_km"] = None

        if bbox:
            min_lat, max_lat = bbox.get("min_lat", -90), bbox.get("max_lat", 90)
            min_lon, max_lon = bbox.get("min_lon", -180), bbox.get("max_lon", 180)
            if not ((min_lat - 0.5) <= lat <= (max_lat + 0.5) and (min_lon - 0.5) <= lon <= (max_lon + 0.5)):
                continue

        results.append(item)

    if fire_lat is not None and fire_lon is not None:
        results.sort(key=lambda x: (x["distance_km"] if x["distance_km"] is not None else float("inf")))

    return results[:max_stations]
