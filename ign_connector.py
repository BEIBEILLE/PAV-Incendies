"""
ign_connector.py - Connecteur Open-Data Géoplateforme IGN (WFS, Géocodage, Itinéraire).
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Interroge les flux ouverts gratuits (sans clé) de la Géoplateforme IGN (data.geopf.fr) :
1. WFS BD Forêt V2 (`LANDCOVER.FORESTINVENTORY.V2:formation_vegetale`) : essences & combustibilité.
2. WFS BD TOPO V3 (`batiment`, `troncon_de_route`, `surface_hydrographique`).
3. Géocodage (`data.geopf.fr/geocodage/search`) : recherche d'adresse, commune ou massif en France.
4. Itinéraire routier (`data.geopf.fr/navigation/itineraire`, ressource `bdtopo-osrm`).
5. Cache disque JSON avec TTL configurable (`config.CACHE_TTL_SECONDS`) dans `data/cache/`.
"""

import os
import json
import time
import math
import hashlib
import logging
from typing import Dict, Any, List, Tuple, Optional

import requests

import config

logger = logging.getLogger("ign_connector")
USER_AGENT = {"User-Agent": "SDIS-PyroSim/5.0 (Securite-Civile)"}


def _json_cache_path(prefix: str, key_str: str) -> str:
    digest = hashlib.md5(f"{prefix}_{key_str}".encode("utf-8")).hexdigest()
    return os.path.join(config.CACHE_DIR, f"{prefix}_{digest}.json")


def _load_json_cache(path: str, ttl_seconds: Optional[int] = None) -> Optional[Any]:
    ttl = config.CACHE_TTL_SECONDS if ttl_seconds is None else ttl_seconds
    if not os.path.exists(path):
        return None
    try:
        age = time.time() - os.path.getmtime(path)
        if age <= ttl:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return None
    return None


def _save_json_cache(path: str, payload: Any) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception as exc:
        logger.debug(f"Échec écriture cache {path}: {exc}")


def classify_bdforet_essence(tfv: str = "", essence: str = "") -> Tuple[str, float]:
    """
    Associe un libellé BD Forêt V2 (tfv / essence) à une classe de combustibilité
    et à son multiplicateur physique dans `config.BDFORET_FUEL_MODIFIERS`.
    """
    blob = f"{tfv} {essence}".lower()
    if any(k in blob for k in ("conif", "pin", "résineux", "resineux", "sapin", "épicéa", "epicea", "cèdre", "cedre", "mélèze", "douglas")):
        return "coniferes", config.BDFORET_FUEL_MODIFIERS["coniferes"]
    if any(k in blob for k in ("mélange", "melange", "mixte")):
        return "mixte", config.BDFORET_FUEL_MODIFIERS["mixte"]
    if any(k in blob for k in ("lande", "garrigue", "maquis", "fourré", "fourre", "formation herbacée")):
        return "garrigue_lande", config.BDFORET_FUEL_MODIFIERS["garrigue_lande"]
    if any(k in blob for k in ("feuillu", "chêne", "chene", "hêtre", "hetre", "châtaignier", "peuplier", "hêtraie", "chênaie")):
        return "feuillus", config.BDFORET_FUEL_MODIFIERS["feuillus"]
    return "default", config.BDFORET_FUEL_MODIFIERS["default"]


def fetch_wfs_features(
    typename: str,
    bbox: Tuple[float, float, float, float],
    max_features: int = 120,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """
    Requête WFS 2.0.0 générique sur la Géoplateforme IGN (`CRS:84`, ordre lon/lat).
    `bbox` attendu : (min_lat, min_lon, max_lat, max_lon).
    """
    min_lat, min_lon, max_lat, max_lon = bbox
    key_str = f"{typename}_{min_lat:.4f}_{min_lon:.4f}_{max_lat:.4f}_{max_lon:.4f}_{max_features}"
    cache_path = _json_cache_path("ign_wfs", key_str)
    cached = _load_json_cache(cache_path)
    if cached is not None:
        return cached

    params = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": typename,
        "BBOX": f"{min_lon:.6f},{min_lat:.6f},{max_lon:.6f},{max_lat:.6f},CRS:84",
        "COUNT": str(max_features),
        "OUTPUTFORMAT": "application/json",
    }

    try:
        resp = requests.get(config.IGN_WFS_URL, params=params, headers=USER_AGENT, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            result = {
                "source": "IGN Géoplateforme WFS",
                "layer": typename,
                "live": True,
                "features": data.get("features", []),
            }
            _save_json_cache(cache_path, result)
            return result
    except Exception as exc:
        logger.debug(f"WFS IGN {typename} indisponible ({exc}).")

    return {
        "source": "IGN Géoplateforme WFS (hors-ligne / timeout)",
        "layer": typename,
        "live": False,
        "features": [],
    }


def _geometry_centroid(geometry: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Calcule un centroïde approximatif (lat, lon) pour une géométrie GeoJSON."""
    if not geometry:
        return None
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if not coords:
        return None

    pts: List[Tuple[float, float]] = []

    def _collect(obj: Any) -> None:
        if isinstance(obj, (list, tuple)) and len(obj) >= 2 and isinstance(obj[0], (int, float)):
            pts.append((float(obj[1]), float(obj[0])))  # GeoJSON [lon, lat] -> (lat, lon)
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                _collect(item)

    _collect(coords)
    if not pts:
        return None
    avg_lat = sum(p[0] for p in pts) / len(pts)
    avg_lon = sum(p[1] for p in pts) / len(pts)
    return (avg_lat, avg_lon)


def fetch_bdforet_summary(bbox: Tuple[float, float, float, float], max_features: int = 80) -> Dict[str, Any]:
    """
    Récupère les formations végétales BD Forêt V2 sur une emprise et calcule :
    - la répartition par classe de combustibilité (conifères, feuillus, mixte, garrigue/lande) ;
    - le multiplicateur moyen de combustibilité forestière ;
    - les polygones simplifiés (centroïde + essence + modificateur) pour enrichir la grille 2D.
    """
    raw = fetch_wfs_features(config.IGN_WFS_BDFORET_LAYER, bbox, max_features=max_features)
    features = raw.get("features", [])

    counts: Dict[str, int] = {"coniferes": 0, "mixte": 0, "garrigue_lande": 0, "feuillus": 0, "default": 0}
    essences_seen: Dict[str, int] = {}
    patches: List[Dict[str, Any]] = []

    for feat in features:
        props = feat.get("properties") or {}
        tfv = str(props.get("tfv") or props.get("tfv_g11") or "").strip()
        raw_essence = str(props.get("essence") or "").strip()
        essence = raw_essence if (raw_essence and raw_essence.upper() != "NC") else (tfv or "Formation végétale")
        fuel_cls, modifier = classify_bdforet_essence(tfv, essence)
        counts[fuel_cls] = counts.get(fuel_cls, 0) + 1
        essences_seen[essence] = essences_seen.get(essence, 0) + 1

        centroid = _geometry_centroid(feat.get("geometry") or {})
        if centroid:
            patches.append({
                "lat": round(centroid[0], 5),
                "lon": round(centroid[1], 5),
                "tfv": tfv,
                "essence": essence,
                "fuel_class": fuel_cls,
                "fuel_modifier": modifier,
            })

    total = len(features)
    if total > 0:
        weighted_mod = sum(counts[k] * config.BDFORET_FUEL_MODIFIERS[k] for k in counts) / total
        dominant_essence = max(essences_seen.items(), key=lambda x: x[1])[0]
        dominant_class = max(counts.items(), key=lambda x: x[1])[0]
    else:
        weighted_mod = 1.0
        dominant_essence = "Forêt mixte (par défaut)"
        dominant_class = "default"

    return {
        "live": raw.get("live", False),
        "source": raw.get("source", "BD Forêt V2"),
        "feature_count": total,
        "dominant_essence": dominant_essence,
        "dominant_class": dominant_class,
        "mean_fuel_modifier": round(weighted_mod, 3),
        "class_counts": counts,
        "patches": patches[:80],
    }


def fetch_bdtopo_buildings(bbox: Tuple[float, float, float, float], max_features: int = 120) -> Dict[str, Any]:
    """Récupère les bâtiments BD TOPO V3 (centroïdes + usage) sur une emprise."""
    raw = fetch_wfs_features(config.IGN_WFS_BDTOPO_BATIMENT, bbox, max_features=max_features)
    buildings: List[Dict[str, Any]] = []

    for feat in raw.get("features", []):
        props = feat.get("properties") or {}
        centroid = _geometry_centroid(feat.get("geometry") or {})
        if not centroid:
            continue
        buildings.append({
            "id": props.get("cleabs") or feat.get("id", ""),
            "lat": round(centroid[0], 5),
            "lon": round(centroid[1], 5),
            "usage": props.get("usage_1") or props.get("nature") or "Bâtiment",
            "nature": props.get("nature") or "Indifférenciée",
            "hauteur_m": props.get("hauteur"),
            "light_structure": bool(props.get("construction_legere")),
        })

    return {
        "live": raw.get("live", False),
        "source": raw.get("source", "BD TOPO V3"),
        "count": len(buildings),
        "buildings": buildings,
    }


def fetch_bdtopo_water(bbox: Tuple[float, float, float, float], max_features: int = 60) -> Dict[str, Any]:
    """Récupère les surfaces hydrographiques BD TOPO V3 (plans d'eau, rivières)."""
    raw = fetch_wfs_features(config.IGN_WFS_BDTOPO_EAU, bbox, max_features=max_features)
    water_points: List[Dict[str, Any]] = []

    for feat in raw.get("features", []):
        props = feat.get("properties") or {}
        centroid = _geometry_centroid(feat.get("geometry") or {})
        if not centroid:
            continue
        water_points.append({
            "id": props.get("cleabs") or feat.get("id", ""),
            "lat": round(centroid[0], 5),
            "lon": round(centroid[1], 5),
            "name": props.get("toponyme") or props.get("nature") or "Surface hydrographique BD TOPO",
            "nature": props.get("nature") or "Plan d'eau",
            "source": "IGN BD TOPO V3",
        })

    return {
        "live": raw.get("live", False),
        "count": len(water_points),
        "water_bodies": water_points,
    }


def fetch_bdtopo_roads(bbox: Tuple[float, float, float, float], max_features: int = 120) -> Dict[str, Any]:
    """Récupère les tronçons routiers BD TOPO V3 (polylignes lat/lon + nature)."""
    raw = fetch_wfs_features(config.IGN_WFS_BDTOPO_ROUTE, bbox, max_features=max_features)
    roads: List[Dict[str, Any]] = []

    for feat in raw.get("features", []):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []

        lines = []
        if gtype == "LineString":
            lines = [coords]
        elif gtype == "MultiLineString":
            lines = coords

        for line in lines:
            pts = [[round(float(p[1]), 6), round(float(p[0]), 6)] for p in line if len(p) >= 2]
            if len(pts) >= 2:
                roads.append({
                    "id": props.get("cleabs") or feat.get("id", ""),
                    "nature": props.get("nature") or "Route",
                    "importance": props.get("importance") or "5",
                    "name": props.get("nom_collaboratif_gauche") or props.get("numero") or props.get("nature") or "Voie",
                    "coords": pts,
                })

    return {
        "live": raw.get("live", False),
        "count": len(roads),
        "roads": roads,
    }


def geocode_address(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """
    Interroge l'API Géocodage de la Géoplateforme IGN (`data.geopf.fr/geocodage/search`)
    et filtre les résultats situés en France métropolitaine.
    """
    q = query.strip()
    if not q:
        return []

    cache_path = _json_cache_path("ign_geo", f"{q.lower()}_{limit}")
    cached = _load_json_cache(cache_path)
    if cached is not None:
        return cached

    results: List[Dict[str, Any]] = []
    try:
        resp = requests.get(
            config.IGN_GEOCODAGE_URL,
            params={"q": q, "limit": limit},
            headers=USER_AGENT,
            timeout=5.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            for feat in data.get("features", []):
                geom = feat.get("geometry") or {}
                coords = geom.get("coordinates") or []
                props = feat.get("properties") or {}
                if len(coords) >= 2:
                    lon, lat = float(coords[0]), float(coords[1])
                    if (
                        config.FRANCE_BOUNDS["min_lat"] <= lat <= config.FRANCE_BOUNDS["max_lat"]
                        and config.FRANCE_BOUNDS["min_lon"] <= lon <= config.FRANCE_BOUNDS["max_lon"]
                    ):
                        results.append({
                            "label": props.get("label") or props.get("name") or q,
                            "city": props.get("city") or "",
                            "postcode": props.get("postcode") or "",
                            "context": props.get("context") or "",
                            "lat": round(lat, 5),
                            "lon": round(lon, 5),
                            "score": round(float(props.get("score", 0.0)), 3),
                        })
            _save_json_cache(cache_path, results)
    except Exception as exc:
        logger.debug(f"Géocodage IGN indisponible ({exc}).")

    return results


def fetch_ign_route(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
    profile: str = "car",
) -> Optional[Dict[str, Any]]:
    """
    Calcule un itinéraire routier réel via l'API Navigation IGN (`bdtopo-osrm`).
    Retourne distance (km), durée (min) et géométrie GeoJSON [[lat, lon], ...].
    """
    key_str = f"{start_lat:.4f}_{start_lon:.4f}_{end_lat:.4f}_{end_lon:.4f}_{profile}"
    cache_path = _json_cache_path("ign_route", key_str)
    cached = _load_json_cache(cache_path)
    if cached is not None:
        return cached

    params = {
        "resource": "bdtopo-osrm",
        "start": f"{start_lon:.6f},{start_lat:.6f}",
        "end": f"{end_lon:.6f},{end_lat:.6f}",
        "profile": profile,
        "geometryFormat": "geojson",
    }
    try:
        resp = requests.get(config.IGN_ITINERAIRE_URL, params=params, headers=USER_AGENT, timeout=6.0)
        if resp.status_code == 200:
            data = resp.json()
            geom = data.get("geometry") or {}
            coords_raw = geom.get("coordinates") or []
            coords_latlon = [[round(float(p[1]), 5), round(float(p[0]), 5)] for p in coords_raw if len(p) >= 2]
            distance_m = float(data.get("distance", 0.0))
            duration_s = float(data.get("duration", 0.0))
            if data.get("distanceUnit") == "kilometer":
                distance_km = distance_m
            else:
                distance_km = distance_m / 1000.0
            if data.get("timeUnit") == "minute":
                duration_min = duration_s
            else:
                duration_min = duration_s / 60.0

            res = {
                "source": "IGN Géoplateforme Itinéraire (bdtopo-osrm)",
                "distance_km": round(distance_km, 2),
                "duration_min": round(duration_min, 1),
                "coords": coords_latlon,
            }
            _save_json_cache(cache_path, res)
            return res
    except Exception as exc:
        logger.debug(f"API Itinéraire IGN indisponible ({exc}).")

    return None
