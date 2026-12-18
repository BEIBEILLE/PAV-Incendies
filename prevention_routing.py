"""
prevention_routing.py - Prévention (Interfaces Habitat-Forêt WUI) & Itinéraires A* d'Évacuation / Accès Secours.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Cartographie des interfaces Habitat-Forêt (WUI — Wildland-Urban Interface) :
   Croise les bâtiments IGN BD TOPO V3 avec les peuplements BD Forêt V2 (et la grille 2D)
   pour classer chaque bâtiment selon la réglementation des Obligations Légales de
   Débroussaillement (OLD) :
   - Zone critique (< 50 m de la forêt ou directement menacée par le front simulé)
   - Zone élevée (50 m à 200 m de la forêt)
   - Zone modérée (> 200 m)
2. Calcul d'itinéraires d'évacuation et d'accès secours :
   - Algorithme A* explicite en Python sur grille/réseau pondéré évitant dynamiquement
     les cellules en feu, brûlées et la zone tampon de fumées (évacuation tactique).
   - Calcul de l'itinéraire d'accès secours depuis la caserne SDIS la plus proche via
     l'API IGN Itinéraire (`bdtopo-osrm`), avec repli A* local si hors-ligne.
"""

import math
import heapq
from typing import Dict, Any, List, Tuple, Optional

import numpy as np

import config
from map_loader import GeoGrid, compute_bounding_box
from stations_loader import haversine_distance_km
from ign_connector import fetch_bdtopo_buildings, fetch_bdforet_summary, fetch_ign_route


def analyze_wui_interfaces(
    lat: float,
    lon: float,
    geogrid: Optional[GeoGrid] = None,
    simulation: Any = None,
    radius_m: float = 2500.0,
) -> Dict[str, Any]:
    """
    Croise les bâtiments BD TOPO V3 avec la forêt (BD Forêt V2 + GeoGrid) et l'état
    du front de feu simulé pour identifier et hiérarchiser les interfaces Habitat-Forêt (WUI).
    """
    bbox = compute_bounding_box(lat, lon, radius_m * 2.0)
    bat_res = fetch_bdtopo_buildings(bbox, max_features=120)
    bf_res = fetch_bdforet_summary(bbox, max_features=60)

    buildings = list(bat_res.get("buildings", []))
    fallback_buildings = False
    if not buildings:
        # Bâtiments d'illustration si zone purement sauvage ou WFS hors-ligne
        fallback_buildings = True
        sample_offsets = [
            (0.003, 0.004, "Habitation isolée (WUI)"),
            (-0.004, 0.006, "Hameau périurbain"),
            (0.006, -0.005, "ERP / Camping forestier"),
            (-0.007, -0.006, "Zone pavillonnaire"),
            (0.011, 0.009, "Bâtiment agricole"),
        ]
        for idx, (dlat, dlon, usage) in enumerate(sample_offsets, start=1):
            buildings.append({
                "id": f"est-bat-{idx}",
                "lat": round(lat + dlat, 5),
                "lon": round(lon + dlon, 5),
                "usage": usage,
                "nature": "Indifférenciée",
                "hauteur_m": 6.0,
                "light_structure": idx == 3,
            })

    # Coordonnées des cellules forestières dans GeoGrid (si disponible)
    forest_pts = None
    fire_pts = None
    if geogrid is not None:
        f_idx = np.argwhere(geogrid.terrain_matrix == config.TYPE_FOREST)
        if len(f_idx) > 0:
            step = max(1, len(f_idx) // 600)
            sub = f_idx[::step]
            forest_pts = np.column_stack((geogrid.lats_grid[sub[:, 0], sub[:, 1]], geogrid.lons_grid[sub[:, 0], sub[:, 1]]))

    if simulation is not None:
        active_mask = (simulation.state_matrix == config.STATE_BURNING) | (simulation.state_matrix == config.STATE_BURNED)
        a_idx = np.argwhere(active_mask)
        if len(a_idx) > 0:
            step = max(1, len(a_idx) // 400)
            sub = a_idx[::step]
            fire_pts = np.column_stack((
                simulation.geogrid.lats_grid[sub[:, 0], sub[:, 1]],
                simulation.geogrid.lons_grid[sub[:, 0], sub[:, 1]],
            ))

    bf_patches = bf_res.get("patches") or []

    classified: List[Dict[str, Any]] = []
    counts = {"critique": 0, "eleve": 0, "modere": 0}
    cos_lat = max(1e-6, math.cos(math.radians(lat)))

    for b in buildings:
        blat, blon = b["lat"], b["lon"]

        # 1. Distance à la forêt la plus proche (mètres)
        min_forest_m = 500.0
        if forest_pts is not None:
            dlat_m = (forest_pts[:, 0] - blat) * 111139.0
            dlon_m = (forest_pts[:, 1] - blon) * 111139.0 * cos_lat
            min_forest_m = min(min_forest_m, float(np.sqrt(np.min(dlat_m ** 2 + dlon_m ** 2))))
        for p in bf_patches[:40]:
            d_m = haversine_distance_km(blat, blon, p["lat"], p["lon"]) * 1000.0
            min_forest_m = min(min_forest_m, d_m)

        # 2. Distance au front de feu simulé (mètres)
        min_fire_m: Optional[float] = None
        if fire_pts is not None:
            dlat_m = (fire_pts[:, 0] - blat) * 111139.0
            dlon_m = (fire_pts[:, 1] - blon) * 111139.0 * cos_lat
            min_fire_m = float(np.sqrt(np.min(dlat_m ** 2 + dlon_m ** 2)))
        else:
            min_fire_m = haversine_distance_km(blat, blon, lat, lon) * 1000.0

        # 3. Classification réglementaire OLD (50 m / 200 m) + menace front de feu
        if min_forest_m <= 50.0 or (min_fire_m is not None and min_fire_m <= 250.0):
            risk = "critique"
            risk_label = "Critique (OLD < 50 m / Front proche)"
            color = "#e74c3c"
        elif min_forest_m <= 200.0 or (min_fire_m is not None and min_fire_m <= 600.0):
            risk = "eleve"
            risk_label = "Élevé (Zone OLD 50–200 m)"
            color = "#e67e22"
        else:
            risk = "modere"
            risk_label = "Modéré (> 200 m)"
            color = "#f1c40f"

        counts[risk] += 1
        classified.append({
            "id": b["id"],
            "lat": blat,
            "lon": blon,
            "usage": b["usage"],
            "dist_forest_m": round(min_forest_m, 0),
            "dist_fire_m": round(min_fire_m, 0) if min_fire_m is not None else None,
            "risk_level": risk,
            "risk_label": risk_label,
            "color": color,
        })

    # Prioriser les bâtiments les plus exposés
    order = {"critique": 0, "eleve": 1, "modere": 2}
    classified.sort(key=lambda x: (order[x["risk_level"]], x["dist_fire_m"] or 99999.0))

    return {
        "live_bdtopo": bat_res.get("live", False),
        "live_bdforet": bf_res.get("live", False),
        "fallback_buildings": fallback_buildings,
        "dominant_essence": bf_res.get("dominant_essence", "Forêt mixte"),
        "total_buildings": len(classified),
        "risk_counts": counts,
        "buildings": classified[:80],
    }


def _astar_grid_evacuation(
    geogrid: GeoGrid,
    start_rc: Tuple[int, int],
    goal_rc: Tuple[int, int],
    hazard_matrix: np.ndarray,
) -> Optional[List[Tuple[int, int]]]:
    """
    Algorithme A* explicite (heuristique euclidienne admissible) sur la grille 2D :
    - Coût de traversée minimal sur les routes (`TYPE_ROAD` : 0,4)
    - Coût standard sur terrain dégagé (`TYPE_URBAN` : 0,7, `TYPE_GRASS` : 1,1, `TYPE_FOREST` : 1,6)
    - Obstacles infranchissables : `TYPE_WATER` et cellules en feu actif (`hazard >= 100`)
    - Forte pénalité sur les cellules proches du feu ou sous le panache (`hazard > 0`).
    """
    rows, cols = geogrid.grid_size_rows, geogrid.grid_size_cols
    sr, sc = start_rc
    gr, gc = goal_rc

    def heuristic(r: int, c: int) -> float:
        return math.hypot(r - gr, c - gc) * 0.4

    open_heap: List[Tuple[float, float, Tuple[int, int]]] = [(heuristic(sr, sc), 0.0, (sr, sc))]
    came_from: Dict[Tuple[int, int], Tuple[int, int]] = {}
    g_score: Dict[Tuple[int, int], float] = {(sr, sc): 0.0}

    neighbors = [
        (-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
        (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414),
    ]

    terrain_cost = {
        config.TYPE_ROAD: 0.4,
        config.TYPE_URBAN: 0.7,
        config.TYPE_GRASS: 1.1,
        config.TYPE_FOREST: 1.6,
        config.TYPE_WATER: 9999.0,
    }

    visited = 0
    max_expansions = rows * cols

    while open_heap and visited < max_expansions:
        _, cur_g, current = heapq.heappop(open_heap)
        if current == (gr, gc):
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path

        if cur_g > g_score.get(current, float("inf")):
            continue
        visited += 1

        cr, cc = current
        for dr, dc, dist in neighbors:
            nr, nc = cr + dr, cc + dc
            if not (0 <= nr < rows and 0 <= nc < cols):
                continue
            t_type = int(geogrid.terrain_matrix[nr, nc])
            if t_type == config.TYPE_WATER and (nr, nc) != (gr, gc):
                continue

            haz = float(hazard_matrix[nr, nc])
            if haz >= 100.0 and (nr, nc) != (gr, gc):
                continue  # Cellule en flammes infranchissable

            step_cost = dist * (terrain_cost.get(t_type, 1.2) + haz)
            tentative_g = cur_g + step_cost
            if tentative_g < g_score.get((nr, nc), float("inf")):
                came_from[(nr, nc)] = current
                g_score[(nr, nc)] = tentative_g
                f = tentative_g + heuristic(nr, nc)
                heapq.heappush(open_heap, (f, tentative_g, (nr, nc)))

    return None


def compute_evacuation_and_access_routes(
    origin_lat: float,
    origin_lon: float,
    geogrid: Optional[GeoGrid] = None,
    simulation: Any = None,
    stations: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Calcule simultanément :
    1. L'itinéraire tactique d'évacuation par algorithme A* contournant la zone en feu
       vers le point de rassemblement sûr (route/zone urbaine en bordure sûre).
    2. L'itinéraire d'accès secours depuis la caserne SDIS la plus proche (API IGN Itinéraire
       `bdtopo-osrm` avec repli géométrique).
    """
    evac_route: Dict[str, Any] = {
        "algorithm": "A* tactique avec évitement du feu",
        "found": False,
        "distance_km": 0.0,
        "estimated_time_min": 0.0,
        "safe_point": None,
        "coords": [],
    }

    if geogrid is not None:
        rows, cols = geogrid.grid_size_rows, geogrid.grid_size_cols
        dist_sq = (geogrid.lats_grid - origin_lat) ** 2 + (geogrid.lons_grid - origin_lon) ** 2
        sr, sc = np.unravel_index(np.argmin(dist_sq), dist_sq.shape)
        start_rc = (int(sr), int(sc))

        # Matrice de danger (feu actif = 100 infranchissable, brûlé = 25, tampon proximité = 10)
        hazard = np.zeros((rows, cols), dtype=np.float32)
        if simulation is not None and simulation.state_matrix.shape == (rows, cols):
            hazard[simulation.state_matrix == config.STATE_BURNING] = 100.0
            hazard[simulation.state_matrix == config.STATE_BURNED] = 25.0
            # Tampon de sécurité 1 cellule autour du front actif
            burning = np.argwhere(simulation.state_matrix == config.STATE_BURNING)
            for br, bc in burning:
                r0, r1 = max(0, br - 2), min(rows, br + 3)
                c0, c1 = max(0, bc - 2), min(cols, bc + 3)
                hazard[r0:r1, c0:c1] = np.maximum(hazard[r0:r1, c0:c1], 12.0)

        # Sélection du point sûr le plus proche hors zone de danger (privilégier route/urbain en périphérie)
        safe_candidates = np.argwhere(
            (hazard < 1.0)
            & (geogrid.terrain_matrix != config.TYPE_WATER)
            & ((np.arange(rows)[:, None] <= 4) | (np.arange(rows)[:, None] >= rows - 5)
               | (np.arange(cols)[None, :] <= 4) | (np.arange(cols)[None, :] >= cols - 5))
        )

        goal_rc = (2, 2)
        if len(safe_candidates) > 0:
            # Préférer les routes/zones urbaines en bordure, sinon le bord sûr le plus proche
            road_or_urb = [
                (int(r), int(c))
                for r, c in safe_candidates
                if geogrid.terrain_matrix[r, c] in (config.TYPE_ROAD, config.TYPE_URBAN)
            ]
            pool = road_or_urb if road_or_urb else [(int(r), int(c)) for r, c in safe_candidates[::max(1, len(safe_candidates) // 100)]]
            goal_rc = min(pool, key=lambda rc: math.hypot(rc[0] - start_rc[0], rc[1] - start_rc[1]))

        path = _astar_grid_evacuation(geogrid, start_rc, goal_rc, hazard)
        if path:
            coords = [
                [round(float(geogrid.lats_grid[r, c]), 5), round(float(geogrid.lons_grid[r, c]), 5)]
                for r, c in path
            ]
            # Calcul de la distance réelle cumulée (km)
            dist_km = 0.0
            for i in range(len(coords) - 1):
                dist_km += haversine_distance_km(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
            evac_route = {
                "algorithm": "A* pondéré (priorité routes, évitement feu & tampon sécurité)",
                "found": True,
                "distance_km": round(dist_km, 2),
                "estimated_time_min": round((dist_km / 30.0) * 60.0, 1),  # 30 km/h évacuation prudente
                "safe_point": {"lat": coords[-1][0], "lon": coords[-1][1]},
                "coords": coords,
            }

    # 2. Itinéraire d'accès secours depuis la caserne SDIS la plus proche (IGN bdtopo-osrm)
    access_route: Dict[str, Any] = {
        "found": False,
        "station_name": None,
        "source": None,
        "distance_km": 0.0,
        "duration_min": 0.0,
        "coords": [],
    }
    if stations:
        nearest = stations[0]
        ign_res = fetch_ign_route(nearest["lat"], nearest["lon"], origin_lat, origin_lon, profile="car")
        if ign_res and ign_res.get("coords"):
            access_route = {
                "found": True,
                "station_name": nearest["name"],
                "station_dept": nearest.get("dept", ""),
                "source": ign_res["source"],
                "distance_km": ign_res["distance_km"],
                "duration_min": ign_res["duration_min"],
                "coords": ign_res["coords"],
            }
        else:
            d_km = haversine_distance_km(nearest["lat"], nearest["lon"], origin_lat, origin_lon)
            access_route = {
                "found": True,
                "station_name": nearest["name"],
                "station_dept": nearest.get("dept", ""),
                "source": "Estimation directe (repli hors-ligne)",
                "distance_km": round(d_km * 1.25, 2),
                "duration_min": round((d_km * 1.25 / 55.0) * 60.0, 1),
                "coords": [[nearest["lat"], nearest["lon"]], [origin_lat, origin_lon]],
            }

    return {
        "evacuation_route": evac_route,
        "rescue_access_route": access_route,
    }
