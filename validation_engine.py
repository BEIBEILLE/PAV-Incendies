"""
validation_engine.py - Validation quantitative du moteur 2D face aux incendies historiques réels.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Rejoue un incendie historique réel (Landiras 2022, Gonfaron/Maures 2021, La Teste 2022,
   Sainte-Victoire 1989) avec sa météo historique ERA5 (Open-Meteo Archive).
2. Rastérise le périmètre satellitaire de référence (Copernicus EFFIS / BDIFF) sur la grille 2D.
3. Calcule les métriques spatiales rigoureuses pour la soutenance :
   - IoU (Indice de Jaccard) : |A ∩ B| / |A ∪ B|
   - Indice de Sørensen-Dice (F1 spatial) : 2|A ∩ B| / (|A| + |B|)
   - Précision, Rappel et Ratio de surface simulée / observée.
"""

from typing import Dict, Any, List, Tuple

import numpy as np

import config
from map_loader import create_initial_geogrid
from fire_model import FireSimulation
from meteo_loader import fetch_historical_weather_era5
from effis_loader import HISTORICAL_REFERENCE_SCENARIOS, build_reference_polygon_latlon


def rasterize_polygon_mask(
    lats_grid: np.ndarray,
    lons_grid: np.ndarray,
    polygon_latlon: List[List[float]],
) -> np.ndarray:
    """
    Algorithme vectorisé de lancer de rayon (Even-Odd rule) testant l'appartenance
    de chaque cellule de la grille (lats_grid, lons_grid) à un polygone fermé [[lat, lon], ...].
    """
    inside = np.zeros(lats_grid.shape, dtype=bool)
    n = len(polygon_latlon)
    if n < 3:
        return inside

    px = lons_grid
    py = lats_grid

    for i in range(n - 1):
        y1, x1 = polygon_latlon[i][0], polygon_latlon[i][1]
        y2, x2 = polygon_latlon[i + 1][0], polygon_latlon[i + 1][1]
        cond = (y1 > py) != (y2 > py)
        denom = (y2 - y1) if abs(y2 - y1) > 1e-12 else 1e-12
        x_intersect = (x2 - x1) * (py - y1) / denom + x1
        inside ^= cond & (px < x_intersect)

    return inside


def compute_spatial_metrics(sim_mask: np.ndarray, ref_mask: np.ndarray) -> Dict[str, Any]:
    """
    Calcule les métriques de recouvrement spatial entre le masque simulé A et le masque de référence B :
    - IoU (Jaccard) = |A ∩ B| / |A ∪ B|
    - Sørensen-Dice = 2|A ∩ B| / (|A| + |B|)
    - Précision = |A ∩ B| / |A|
    - Rappel = |A ∩ B| / |B|
    """
    a = sim_mask.astype(bool)
    b = ref_mask.astype(bool)

    inter = int(np.sum(a & b))
    union = int(np.sum(a | b))
    area_a = int(np.sum(a))
    area_b = int(np.sum(b))

    iou = (inter / union) if union > 0 else 0.0
    dice = (2.0 * inter / (area_a + area_b)) if (area_a + area_b) > 0 else 0.0
    precision = (inter / area_a) if area_a > 0 else 0.0
    recall = (inter / area_b) if area_b > 0 else 0.0
    area_ratio = (area_a / area_b) if area_b > 0 else 0.0

    if dice >= 0.65:
        verdict = "Concordance élevée"
    elif dice >= 0.45:
        verdict = "Concordance satisfaisante (modèle 2D simplifié)"
    else:
        verdict = "Écart notable (effets locaux / lutte aérienne non modélisés)"

    return {
        "iou": round(iou, 3),
        "dice": round(dice, 3),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "intersection_ha": float(inter),
        "union_ha": float(union),
        "simulated_area_ha": float(area_a),
        "reference_area_ha": float(area_b),
        "area_ratio": round(area_ratio, 2),
        "verdict": verdict,
    }


def run_historical_validation(scenario_id: str, random_seed: int = 42) -> Dict[str, Any]:
    """
    Rejoue un incendie historique réel avec sa météo ERA5, superpose le périmètre
    de référence EFFIS/BDIFF et calcule IoU & Sørensen-Dice.
    """
    if scenario_id not in HISTORICAL_REFERENCE_SCENARIOS:
        raise ValueError(f"Scénario historique inconnu : {scenario_id}")

    sc = HISTORICAL_REFERENCE_SCENARIOS[scenario_id]
    lat = sc["start_lat"]
    lon = sc["start_lon"]
    duration_hours = sc["duration_hours"]

    # 1. Météo historique réelle Open-Meteo ERA5
    era5 = fetch_historical_weather_era5(lat, lon, sc["start_date"], sc["end_date"])

    # 2. Grille 2D IGN (100 m) + essences BD Forêt V2
    geogrid = create_initial_geogrid(lat, lon, duration_hours=duration_hours)

    # 3. Simulation 2D avec conditions ERA5 et graine reproductible
    sim = FireSimulation(
        geogrid=geogrid,
        start_lat=lat,
        start_lon=lon,
        wind_speed_kmh=era5["wind_speed_kmh"],
        wind_direction_deg=era5["wind_direction_deg"],
        humidity_pct=era5["humidity_pct"],
        precipitation_mm_h=era5["precipitation_mm"] / max(1.0, duration_hours),
        random_seed=random_seed,
    )
    keyframes = sim.run_multi_day_simulation(duration_hours, max_keyframes=24)

    # 4. Périmètre de référence EFFIS/BDIFF et calcul IoU / Dice
    ref_polygon = build_reference_polygon_latlon(sc)
    sim_mask = (sim.state_matrix == config.STATE_BURNING) | (sim.state_matrix == config.STATE_BURNED)
    ref_mask = rasterize_polygon_mask(sim.geogrid.lats_grid, sim.geogrid.lons_grid, ref_polygon)
    scores = compute_spatial_metrics(sim_mask, ref_mask)

    min_lat, min_lon, max_lat, max_lon = sim.geogrid.bbox
    return {
        "scenario": sc,
        "era5_weather": era5,
        "scores": scores,
        "reference_polygon": ref_polygon,
        "bbox": {
            "min_lat": min_lat,
            "min_lon": min_lon,
            "max_lat": max_lat,
            "max_lon": max_lon,
        },
        "final_overlay": keyframes[-1]["fire_overlay"] if keyframes else "",
        "keyframes": keyframes,
        "explanation": sim.get_global_explanation(),
    }
