"""
ignition_risk.py - Détection des points sensibles au départ de feu dans le secteur d'une caserne SDIS.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Calcule un Indice de Susceptibilité d'Éclosion (ISE, 0 à 100) centré sur la caserne SDIS
sélectionnée par l'utilisateur (et son rayon de veille), en croisant :
1. Combustibilité de la végétation locale (GeoGrid + essences IGN BD Forêt V2 — 30 pts).
2. Facteur d'éclosion anthropique (proximité routes / bâti : > 90 % des départs BDIFF — 25 pts).
3. Topographie locale (pente raide favorable à une accélération immédiate — 15 pts).
4. Météo temps réel Open-Meteo AROME & Indice FWI Van Wagner (30 pts).
Pour chaque point sensible détecté, calcule la distance et le temps d'arrivée estimé (ETA)
depuis la caserne sélectionnée.
"""

from typing import Dict, Any, List, Optional

import numpy as np

import config
from map_loader import GeoGrid, create_initial_geogrid
from meteo_loader import fetch_current_weather
from historical_data import get_department_risk_ranking
from stations_loader import haversine_distance_km


NATIONAL_HOTSPOTS_REF: List[Dict[str, Any]] = [
    {"name": "Massif des Maures / Axe A57 (Gonfaron)", "dept": "83", "lat": 43.321, "lon": 6.292, "veg": "Maquis dense & pinède d'Alep", "cause": "Interface autoroutière A57 + Mistral"},
    {"name": "Pinède de Landiras / Pistes DFCI", "dept": "33", "lat": 44.518, "lon": -0.562, "veg": "Pin maritime & landes sèches", "cause": "Massif continu résineux sur sol sableux"},
    {"name": "Montagne Sainte-Victoire / D17", "dept": "13", "lat": 43.531, "lon": 5.612, "veg": "Garrigue & pin d'Alep sur pente raide", "cause": "Route touristique + couloir Mistral"},
    {"name": "Forêt Usagère de La Teste-de-Buch", "dept": "33", "lat": 44.588, "lon": -1.168, "veg": "Pinède littorale dense", "cause": "Forte fréquentation estivale + dunes"},
    {"name": "Plateau de l'Arbois / Rognac-Vitrolles", "dept": "13", "lat": 43.485, "lon": 5.240, "veg": "Garrigue calcaire & interface urbaine", "cause": "Nœud routier A7/D113 + vent violent"},
    {"name": "Nebbio / Désert des Agriates", "dept": "2B", "lat": 42.665, "lon": 9.315, "veg": "Maquis corse très inflammable", "cause": "Crêtes exposées au Libeccio"},
    {"name": "Gorges du Tarn / Causse Sauveterre", "dept": "12", "lat": 44.205, "lon": 3.185, "veg": "Résineux sur versants escarpés", "cause": "Relief encaissé à forte accélération"},
    {"name": "Côte Vermeille / Albères (Cerbère)", "dept": "66", "lat": 42.444, "lon": 3.164, "veg": "Maquis sec sur schistes", "cause": "Couloir Tramontane > 90 km/h"},
]


def _estimate_station_eta_min(distance_km: float, station_type: str = "") -> float:
    """Estime l'ETA (départ caserne + transit routier CCF ~52 km/h avec sinuosité x1,25)."""
    st = (station_type or "").upper()
    dispatch_min = 2.0 if any(k in st for k in ("CSP", "BSPP", "BMPM")) else 4.5
    road_km = distance_km * 1.25
    transit_min = (road_km / 52.0) * 60.0
    return round(dispatch_min + transit_min, 1)


def detect_sensitive_ignition_points(
    lat: float,
    lon: float,
    geogrid: Optional[GeoGrid] = None,
    max_points: int = 10,
    station: Optional[Dict[str, Any]] = None,
    radius_km: float = 15.0,
) -> Dict[str, Any]:
    """
    Détecte les points les plus sensibles au départ de feu (score ISE 0–100).
    Si une `station` (caserne SDIS) est fournie, le scan est centré sur CETTE caserne
    dans son secteur de veille, avec calcul de distance et d'ETA depuis la caserne.
    """
    center_lat = float(station["lat"]) if station else float(lat)
    center_lon = float(station["lon"]) if station else float(lon)
    eff_radius_km = max(4.0, min(50.0, float(radius_km)))

    # Taille de grille adaptée au secteur de la caserne (8 km à 19 km de côté)
    scan_duration = 12.0 if eff_radius_km <= 8.0 else (36.0 if eff_radius_km <= 18.0 else 72.0)

    grid = geogrid
    if (
        station is not None
        or grid is None
        or not (grid.bbox[0] <= center_lat <= grid.bbox[2] and grid.bbox[1] <= center_lon <= grid.bbox[3])
    ):
        grid = create_initial_geogrid(center_lat, center_lon, duration_hours=scan_duration, use_bdforet=True)

    weather = fetch_current_weather(center_lat, center_lon)
    fwi_val = float((weather.get("fwi") or {}).get("fwi", 18.0))
    fwi_score = min(30.0, (fwi_val / 50.0) * 30.0)

    rows, cols = grid.grid_size_rows, grid.grid_size_cols
    terrain = grid.terrain_matrix
    elev = grid.elevation_matrix
    fuel_mod = grid.fuel_modifier_matrix if grid.fuel_modifier_matrix is not None else np.ones((rows, cols), dtype=np.float32)

    gy, gx = np.gradient(elev, grid.cell_size_meters)
    slope_mag = np.hypot(gx, gy)

    human_mask = (terrain == config.TYPE_ROAD) | (terrain == config.TYPE_URBAN)
    human_indices = np.argwhere(human_mask)

    candidates: List[Dict[str, Any]] = []
    step = max(2, min(rows, cols) // 24)
    st_type = station.get("type", "CIS") if station else "CIS"

    for r in range(2, rows - 2, step):
        for c in range(2, cols - 2, step):
            t_type = int(terrain[r, c])
            if t_type not in (config.TYPE_FOREST, config.TYPE_GRASS):
                continue

            plat = float(grid.lats_grid[r, c])
            plon = float(grid.lons_grid[r, c])
            dist_km = haversine_distance_km(center_lat, center_lon, plat, plon)
            if dist_km > eff_radius_km:
                continue

            mod = float(fuel_mod[r, c])
            veg_score = min(30.0, (22.0 if t_type == config.TYPE_FOREST else 20.0) * mod)

            human_score = 8.0
            human_reason = "Zone naturelle isolée"
            if len(human_indices) > 0:
                dists_cells = np.hypot(human_indices[:, 0] - r, human_indices[:, 1] - c)
                min_d_m = float(np.min(dists_cells)) * grid.cell_size_meters
                if min_d_m <= 200.0:
                    human_score = 25.0
                    human_reason = f"Interface directe route/bâti ({min_d_m:.0f} m — facteur humain BDIFF)"
                elif min_d_m <= 500.0:
                    human_score = 18.0
                    human_reason = f"Proximité axe routier/habitat ({min_d_m:.0f} m)"
                elif min_d_m <= 1000.0:
                    human_score = 12.0
                    human_reason = f"Accès anthropique à {min_d_m:.0f} m"

            s_pct = float(slope_mag[r, c]) * 100.0
            slope_score = min(15.0, (s_pct / 30.0) * 15.0)
            total_ise = round(min(100.0, veg_score + human_score + slope_score + fwi_score), 1)

            if total_ise >= 72.0:
                level, color = "Critique", "#e74c3c"
            elif total_ise >= 55.0:
                level, color = "Élevé", "#e67e22"
            else:
                level, color = "Modéré", "#f1c40f"

            eta_min = _estimate_station_eta_min(dist_km, st_type)
            reasons = [
                f"Combustible : {config.TERRAIN_NAMES[t_type]} (coeff BD Forêt x{mod:.2f})",
                human_reason,
                f"Pente locale : {s_pct:.1f}%",
                f"Météo AROME : FWI {fwi_val:.1f} ({weather['fwi']['danger_level']})",
            ]

            candidates.append({
                "lat": round(plat, 5),
                "lon": round(plon, 5),
                "ise_score": total_ise,
                "risk_level": level,
                "color": color,
                "terrain_name": config.TERRAIN_NAMES[t_type],
                "altitude_m": round(float(elev[r, c]), 1),
                "slope_pct": round(s_pct, 1),
                "distance_center_km": round(dist_km, 2),
                "eta_from_station_min": eta_min,
                "factors": {
                    "vegetation_pts": round(veg_score, 1),
                    "human_interface_pts": round(human_score, 1),
                    "slope_pts": round(slope_score, 1),
                    "meteo_fwi_pts": round(fwi_score, 1),
                },
                "reasons": reasons,
            })

    candidates.sort(key=lambda x: x["ise_score"], reverse=True)
    selected: List[Dict[str, Any]] = []
    for cand in candidates:
        too_close = any(
            haversine_distance_km(cand["lat"], cand["lon"], s["lat"], s["lon"]) < 0.65
            for s in selected
        )
        if not too_close:
            cand["rank"] = len(selected) + 1
            cand["name"] = f"Point Sensible #{cand['rank']} ({cand['risk_level']})"
            selected.append(cand)
        if len(selected) >= max_points:
            break

    dept_ranking = {d["department"]: d["total_surface_ha"] for d in get_department_risk_ranking()}
    national = [{**ref, "dept_bdiff_ha": dept_ranking.get(ref["dept"], 0.0)} for ref in NATIONAL_HOTSPOTS_REF]

    return {
        "center": {"lat": round(center_lat, 5), "lon": round(center_lon, 5)},
        "station": station,
        "radius_km": eff_radius_km,
        "weather_context": {
            "source": weather["source"],
            "temperature_c": weather["temperature_c"],
            "humidity_pct": weather["humidity_pct"],
            "wind_speed_kmh": weather["wind_speed_kmh"],
            "wind_compass": weather["wind_compass"],
            "fwi": weather["fwi"],
        },
        "dominant_essence": grid.bdforet_summary.get("dominant_essence", "Forêt mixte"),
        "local_points_count": len(selected),
        "critical_count": sum(1 for p in selected if p["risk_level"] == "Critique"),
        "local_points": selected,
        "national_hotspots": national,
    }
