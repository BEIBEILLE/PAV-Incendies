"""
station_alert.py - Arrivée claire des pompiers (Timeline ETA) & Mode Alerte Caserne SDIS.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. `compute_rescue_arrival_plan` : rend l'arrivée des pompiers immédiatement lisible :
   - Classement des 4 casernes SDIS les plus proches avec distance routière (IGN bdtopo-osrm
     pour le 1er appel, facteur sinuosité 1.25 pour les renforts).
   - Décomposition claire du délai : Alerte/Départ caserne + Temps de transit engin lourd
     (CCF/FPT) + Mise en œuvre 1ère lance = Chronologie opérationnelle pas-à-pas.
   - Croisement avec la simulation pour estimer la surface du feu à l'arrivée du 1er engin.
2. `StationAlertManager` (Mode Alerte Caserne) :
   - Permet à une caserne SDIS de sélectionner son centre (parmi les 599 casernes de France)
     et d'activer un rayon de veille (ex. 25 km).
   - Évalue immédiatement tout départ de feu (simulé ou détecté) : niveau d'alerte
     (VEILLE / PRÉ-ALERTE / ALERTE ROUGE), ETA de LEUR caserne, prévision d'évolution du feu
     (T+1h, T+3h, T+6h, T+24h), moyens à engager, points d'eau PEI et consignes tactiques
     concrètes d'intervention.
"""

import math
from typing import Dict, Any, List, Optional, Tuple

from stations_loader import load_all_stations, get_fire_stations, haversine_distance_km
from ign_connector import fetch_ign_route
from meteo_loader import fetch_current_weather, wind_direction_to_compass
from overpass_loader import fetch_water_points
from hydraulics_ops import compute_hydraulic_balance, compute_noria_plan
from prevention_routing import analyze_wui_interfaces


def _station_dispatch_delay_min(station_type: str) -> float:
    """Délai réglementaire moyen de départ caserne (garde postée CSP vs mixte CIS)."""
    st = (station_type or "").upper()
    if "CSP" in st or "BSPP" in st or "BMPM" in st:
        return 2.0
    return 4.5


def _estimate_area_at_minutes(keyframes: Optional[List[Dict[str, Any]]], target_min: float) -> Optional[float]:
    """Estime la surface brûlée (ha) à un instant T (minutes) à partir des keyframes."""
    if not keyframes:
        return None
    best = keyframes[0]
    for kf in keyframes:
        if float(kf.get("elapsed_minutes", 0.0)) <= target_min:
            best = kf
        else:
            break
    return round(float(best.get("burned_area_ha", 1.0)), 1)


STRATEGY_LABELS: Dict[str, str] = {
    "start": "Point de départ du feu",
    "head": "Tête de feu (front le plus rapide)",
    "flank_left": "Flanc gauche du front",
    "flank_right": "Flanc droit du front",
    "rear": "Arrière / lisière de sécurité",
    "custom": "Point personnalisé sur la carte",
}


def _find_station_by_name(station_name: Optional[str]) -> Optional[Dict[str, Any]]:
    if not station_name:
        return None
    stations = load_all_stations()
    target = station_name.strip().lower()
    for s in stations:
        if s["name"].lower() == target:
            return dict(s)
    for s in stations:
        if target in s["name"].lower():
            return dict(s)
    return None


def compute_multi_station_intervention_plan(
    fire_lat: float,
    fire_lon: float,
    primary_station_name: Optional[str] = None,
    primary_strategy: str = "start",
    primary_custom_target: Optional[Dict[str, float]] = None,
    reinforcements: Optional[List[Dict[str, Any]]] = None,
    simulation: Any = None,
    keyframes: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Construit un plan multi-casernes avec itinéraires routiers réels (IGN bdtopo-osrm)
    vers le point d'intervention choisi selon l'heure d'engagement :
    - Caserne principale : intervient dès l'alerte (au départ ou sur le flanc/tête).
    - Casernes en renfort : chacune choisit son heure d'intervention (ex. T+3h) et son
      point cible (tête de feu à T+3h, flanc gauche/droit à T+3h, arrière, départ ou clic carte).
    Retourne les itinéraires de conduite complets ET la liste des interventions prête pour
    re-simuler la propagation avec l'effet d'arrêt des secours !
    """
    nearest = get_fire_stations(fire_lat=fire_lat, fire_lon=fire_lon, max_stations=4)
    primary_st = _find_station_by_name(primary_station_name) or (dict(nearest[0]) if nearest else None)

    plan_entries: List[Dict[str, Any]] = []
    engine_interventions: List[Dict[str, Any]] = []

    def _resolve_target(strategy: str, hour: float, custom_pt: Optional[Dict[str, float]]) -> Tuple[float, float]:
        if strategy == "custom" and custom_pt and custom_pt.get("lat") is not None and custom_pt.get("lon") is not None:
            return float(custom_pt["lat"]), float(custom_pt["lon"])
        if strategy == "start" or simulation is None:
            return fire_lat, fire_lon
        tgt = simulation.get_front_target_at_hour(hour, strategy=strategy)
        return float(tgt["lat"]), float(tgt["lon"])

    def _build_leg(
        station: Dict[str, Any],
        role: str,
        order_idx: int,
        engagement_hour: float,
        strategy: str,
        custom_pt: Optional[Dict[str, float]],
        barrier_half_cells: int,
    ) -> Dict[str, Any]:
        dispatch_min = _station_dispatch_delay_min(station.get("type", ""))
        # Pour le 1er appel, on cible la position à ~ETA si pas 'start'
        est_straight_init = haversine_distance_km(station["lat"], station["lon"], fire_lat, fire_lon)
        est_eta_h = (dispatch_min + (est_straight_init * 1.25 / 52.0) * 60.0) / 60.0
        eval_hour = max(engagement_hour, est_eta_h) if engagement_hour <= 0.05 else engagement_hour

        t_lat, t_lon = _resolve_target(strategy, eval_hour, custom_pt)
        straight_km = haversine_distance_km(station["lat"], station["lon"], t_lat, t_lon)

        ign_route = fetch_ign_route(station["lat"], station["lon"], t_lat, t_lon, profile="car")
        if ign_route and ign_route.get("coords"):
            road_km = float(ign_route["distance_km"])
            driving_min = round(float(ign_route["duration_min"]) * 1.15, 1)  # Poids lourd CCF/FPT
            route_coords = ign_route["coords"]
            route_source = ign_route["source"]
        else:
            road_km = round(straight_km * 1.25, 2)
            driving_min = round((road_km / 52.0) * 60.0, 1)
            route_coords = [[station["lat"], station["lon"]], [t_lat, t_lon]]
            route_source = "Estimation routière (sinuosité x1,25)"

        if engagement_hour <= 0.05:
            departure_min = dispatch_min
            arrival_min = round(dispatch_min + driving_min, 1)
        else:
            # L'opérateur demande que la caserne intervienne à T + engagement_hour
            arrival_min = round(engagement_hour * 60.0, 1)
            departure_min = round(max(0.0, arrival_min - driving_min - dispatch_min), 1)

        engine_interventions.append({
            "station_name": station["name"],
            "arrival_min": arrival_min,
            "target_lat": round(t_lat, 5),
            "target_lon": round(t_lon, 5),
            "barrier_half_cells": barrier_half_cells,
            "strategy": strategy,
        })

        return {
            "order": order_idx,
            "role": role,
            "station_name": station["name"],
            "station_type": station.get("type", "CIS"),
            "dept": station.get("dept", ""),
            "station_lat": station["lat"],
            "station_lon": station["lon"],
            "target_lat": round(t_lat, 5),
            "target_lon": round(t_lon, 5),
            "strategy": strategy,
            "strategy_label": STRATEGY_LABELS.get(strategy, strategy),
            "engagement_hour": round(engagement_hour, 1),
            "departure_min": departure_min,
            "driving_min": driving_min,
            "arrival_min": arrival_min,
            "road_km": round(road_km, 2),
            "area_at_arrival_ha": _estimate_area_at_minutes(keyframes, arrival_min),
            "route_source": route_source,
            "route_coords": route_coords,
        }

    if primary_st:
        plan_entries.append(
            _build_leg(
                station=primary_st,
                role="Caserne principale (1er appel)",
                order_idx=1,
                engagement_hour=0.0,
                strategy=primary_strategy,
                custom_pt=primary_custom_target,
                barrier_half_cells=3,
            )
        )

    for idx, r in enumerate(reinforcements or [], start=2):
        st = _find_station_by_name(r.get("station_name"))
        if not st:
            continue
        eng_h = max(0.5, min(240.0, float(r.get("engagement_hour", 3.0))))
        strat = str(r.get("strategy", "head"))
        custom_pt = None
        if r.get("target_lat") is not None and r.get("target_lon") is not None:
            custom_pt = {"lat": float(r["target_lat"]), "lon": float(r["target_lon"])}
        plan_entries.append(
            _build_leg(
                station=st,
                role=f"Renfort #{idx - 1} (à T+{eng_h:g}h)",
                order_idx=idx,
                engagement_hour=eng_h,
                strategy=strat,
                custom_pt=custom_pt,
                barrier_half_cells=4,
            )
        )

    return {
        "fire_lat": round(fire_lat, 5),
        "fire_lon": round(fire_lon, 5),
        "dispatches": plan_entries,
        "engine_interventions": engine_interventions,
    }


def compute_rescue_arrival_plan(
    fire_lat: float,
    fire_lon: float,
    keyframes: Optional[List[Dict[str, Any]]] = None,
    max_stations: int = 4,
) -> Dict[str, Any]:
    """
    Construit un plan d'arrivée des secours clair et visuel pour les 4 casernes les plus proches,
    avec itinéraire routier IGN pour la caserne 1er appel et chronologie pas-à-pas.
    """
    nearest = get_fire_stations(fire_lat=fire_lat, fire_lon=fire_lon, max_stations=max_stations)
    dispatches: List[Dict[str, Any]] = []

    for rank, st in enumerate(nearest, start=1):
        straight_km = float(st.get("distance_km") or haversine_distance_km(fire_lat, fire_lon, st["lat"], st["lon"]))
        dispatch_min = _station_dispatch_delay_min(st.get("type", ""))

        route_coords = [[st["lat"], st["lon"]], [fire_lat, fire_lon]]
        route_source = "Estimation routière (sinuosité x1,25)"
        road_km = round(straight_km * 1.25, 2)
        # Vitesse moyenne engin incendie lourd (CCF/FPT) : ~52 km/h
        transit_min = round((road_km / 52.0) * 60.0, 1)

        # Pour les 2 premières casernes, interroger l'API IGN Itinéraire réelle
        if rank <= 2:
            ign_route = fetch_ign_route(st["lat"], st["lon"], fire_lat, fire_lon, profile="car")
            if ign_route and ign_route.get("coords"):
                road_km = float(ign_route["distance_km"])
                # Majoration +15 % sur temps VL IGN pour un poids lourd incendie (CCF/FPT)
                transit_min = round(float(ign_route["duration_min"]) * 1.15, 1)
                route_coords = ign_route["coords"]
                route_source = ign_route["source"]

        eta_min = round(dispatch_min + transit_min, 1)
        water_on_fire_min = round(eta_min + 5.0, 1)  # +5 min établissement 1ère lance
        role = "1er Appel (Attaque initiale)" if rank == 1 else ("Renfort immédiat (GIFF)" if rank == 2 else "Renfort de secteur")
        vehicles = "1 CCFM + 1 VLHR" if rank == 1 else ("2 CCF + 1 CCGC" if rank == 2 else "1 GIFF (4 CCF)")

        dispatches.append({
            "rank": rank,
            "station_name": st["name"],
            "station_type": st.get("type", "CIS"),
            "dept": st.get("dept", ""),
            "dept_name": st.get("dept_name", ""),
            "lat": st["lat"],
            "lon": st["lon"],
            "role": role,
            "vehicles_suggested": vehicles,
            "straight_km": round(straight_km, 1),
            "road_km": round(road_km, 1),
            "dispatch_delay_min": dispatch_min,
            "transit_min": transit_min,
            "eta_min": eta_min,
            "water_on_fire_min": water_on_fire_min,
            "area_at_eta_ha": _estimate_area_at_minutes(keyframes, eta_min),
            "route_source": route_source,
            "route_coords": route_coords,
        })

    timeline_steps = []
    if dispatches:
        first = dispatches[0]
        timeline_steps = [
            {"time": "T+0 min", "title": "Alerte CODIS / 18-112", "detail": "Localisation du départ de feu et déclenchement automatique."},
            {"time": f"T+{first['dispatch_delay_min']:.0f} min", "title": f"Départ {first['station_name']}", "detail": f"Mise en route {first['vehicles_suggested']} ({first['road_km']} km par la route)."},
            {"time": f"T+{first['eta_min']:.0f} min", "title": "Arrivée 1er engin sur zone", "detail": f"Reconnaissance COS" + (f" — feu estimé à {first['area_at_eta_ha']} ha." if first["area_at_eta_ha"] is not None else ".")},
            {"time": f"T+{first['water_on_fire_min']:.0f} min", "title": "1ère lance en eau", "detail": "Attaque initiale de flanc et protection des points sensibles."},
        ]
        if len(dispatches) >= 2:
            sec = dispatches[1]
            timeline_steps.append({
                "time": f"T+{sec['eta_min']:.0f} min",
                "title": f"Arrivée renfort ({sec['station_name']})",
                "detail": f"Renforcement {sec['vehicles_suggested']} et mise en place noria/hydraulique.",
            })

    return {
        "fire_lat": round(fire_lat, 5),
        "fire_lon": round(fire_lon, 5),
        "first_arrival_min": dispatches[0]["eta_min"] if dispatches else None,
        "dispatches": dispatches,
        "timeline_steps": timeline_steps,
    }


class StationAlertManager:
    """
    Mode Alerte Caserne SDIS : une caserne s'abonne à son secteur et reçoit
    un dossier d'alerte complet (évolution du feu + plan d'intervention concret).
    """

    def __init__(self):
        self.active: bool = False
        self.selected_station: Optional[Dict[str, Any]] = None
        self.watch_radius_km: float = 30.0

    def configure(self, active: bool, station_name: Optional[str] = None, watch_radius_km: float = 30.0) -> Dict[str, Any]:
        """Active/désactive le mode alerte et sélectionne la caserne surveillée."""
        self.active = bool(active)
        self.watch_radius_km = max(5.0, min(150.0, float(watch_radius_km)))

        if station_name:
            stations = load_all_stations()
            target_lower = station_name.strip().lower()
            found = None
            for s in stations:
                if s["name"].lower() == target_lower:
                    found = s
                    break
            if found is None:
                for s in stations:
                    if target_lower in s["name"].lower():
                        found = s
                        break
            if found:
                self.selected_station = dict(found)

        return self.get_status()

    def get_status(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "watch_radius_km": self.watch_radius_km,
            "station": self.selected_station,
        }

    def evaluate_alert(
        self,
        fire_lat: float,
        fire_lon: float,
        simulation: Any = None,
        geogrid: Any = None,
        keyframes: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Évalue l'alerte pour la caserne sélectionnée face à un départ de feu à (fire_lat, fire_lon) :
        1. Distance, itinéraire d'accès et ETA de CETTE caserne.
        2. Niveau d'alerte (ALERTE ROUGE / PRÉ-ALERTE / VEILLE).
        3. Prévision d'évolution du feu (direction, surfaces jalons T+1h/3h/6h/24h).
        4. Plan d'intervention concret (« Comment intervenir » : moyens, PEI, tactique, sécurité).
        """
        if not self.selected_station:
            return {
                "configured": False,
                "active": self.active,
                "message": "Veuillez d'abord sélectionner votre caserne SDIS pour activer le Mode Alerte.",
            }

        st = self.selected_station
        straight_km = haversine_distance_km(st["lat"], st["lon"], fire_lat, fire_lon)
        dispatch_min = _station_dispatch_delay_min(st.get("type", ""))

        ign_route = fetch_ign_route(st["lat"], st["lon"], fire_lat, fire_lon, profile="car")
        if ign_route and ign_route.get("coords"):
            road_km = float(ign_route["distance_km"])
            transit_min = round(float(ign_route["duration_min"]) * 1.15, 1)
            route_coords = ign_route["coords"]
            route_source = ign_route["source"]
        else:
            road_km = round(straight_km * 1.25, 2)
            transit_min = round((road_km / 52.0) * 60.0, 1)
            route_coords = [[st["lat"], st["lon"]], [fire_lat, fire_lon]]
            route_source = "Estimation routière (x1,25)"

        eta_min = round(dispatch_min + transit_min, 1)

        # Détermination du niveau d'alerte pour cette caserne
        if straight_km <= self.watch_radius_km * 0.55:
            alert_level = "ALERTE ROUGE — DÉPART IMMÉDIAT (1er ÉCHELON)"
            alert_code = "rouge"
            alert_color = "#e74c3c"
        elif straight_km <= self.watch_radius_km:
            alert_level = "PRÉ-ALERTE — RENFORT SECTEUR MOBILISABLE"
            alert_code = "orange"
            alert_color = "#e67e22"
        else:
            alert_level = "VEILLE — FEU HORS SECTEUR DIRECT"
            alert_code = "vert"
            alert_color = "#27ae60"

        # Météo & prévision d'évolution
        weather = fetch_current_weather(fire_lat, fire_lon)
        wind_spd = float(simulation.wind_speed_kmh) if simulation is not None else float(weather["wind_speed_kmh"])
        wind_dir = float(simulation.wind_direction_deg) if simulation is not None else float(weather["wind_direction_deg"])
        spread_toward_deg = (wind_dir + 180.0) % 360.0
        spread_toward_compass = wind_direction_to_compass(spread_toward_deg)

        # Jalons d'évolution de la surface
        if keyframes and len(keyframes) >= 2:
            evolution = {
                "t_eta_ha": _estimate_area_at_minutes(keyframes, eta_min),
                "t_1h_ha": _estimate_area_at_minutes(keyframes, 60.0),
                "t_3h_ha": _estimate_area_at_minutes(keyframes, 180.0),
                "t_6h_ha": _estimate_area_at_minutes(keyframes, 360.0),
                "t_final_ha": round(float(keyframes[-1].get("burned_area_ha", 1.0)), 1),
                "t_final_str": keyframes[-1].get("elapsed_str", ""),
                "from_simulation": True,
            }
        else:
            # Prévision rapide analytique cohérente BDIFF si aucune simulation n'a encore été lancée
            base_rate = 18.0 * (1.0 + wind_spd / 25.0)
            evolution = {
                "t_eta_ha": round(max(1.0, base_rate * (eta_min / 60.0) * 0.6), 1),
                "t_1h_ha": round(base_rate * 0.9, 1),
                "t_3h_ha": round(base_rate * 2.8, 1),
                "t_6h_ha": round(base_rate * 5.8, 1),
                "t_final_ha": round(base_rate * 18.0, 1),
                "t_final_str": "24h (estimation analytique)",
                "from_simulation": False,
            }

        # Points d'eau PEI + dimensionnement hydraulique/noria + WUI
        water_data = fetch_water_points(fire_lat, fire_lon, radius_m=3000)
        wps = water_data.get("water_points", [])
        area_for_sizing = max(2.0, float(evolution.get("t_1h_ha") or 10.0))
        hydraulic = compute_hydraulic_balance("foret", active_area_ha=area_for_sizing, water_points=wps)
        nearest_wp_km = wps[0]["distance_km"] if wps else 2.5
        noria = compute_noria_plan(hydraulic["required_flow_l_min"], distance_km=max(0.5, nearest_wp_km), vehicle_type="CCF_4000")
        wui = analyze_wui_interfaces(fire_lat, fire_lon, geogrid=geogrid, simulation=simulation)

        # Construction des consignes d'intervention concrètes (« Comment intervenir »)
        if area_for_sizing >= 40.0 or wind_spd >= 35.0:
            train_depart = "1 GIFF complet (4 CCF + 1 VLHR) + 1 CCGC 12 000 L + demande HBE/ABE"
        elif area_for_sizing >= 10.0:
            train_depart = "Demi-GIFF (2 CCFM + 1 VLHR) + 1 CCGC en alimentation"
        else:
            train_depart = "1 CCFM 4 000 L + 1 VLHR (attaque initiale rapide)"

        flank_side = wind_direction_to_compass((spread_toward_deg + 90.0) % 360.0)
        rear_side = wind_direction_to_compass(wind_dir)
        tactical_steps = [
            f"1. **Départ & Transit ({eta_min:.0f} min)** : engager {train_depart} depuis {st['name']} ({road_km:.1f} km par la route).",
            f"2. **Axe d'attaque sécurisé** : le front progresse vers le **{spread_toward_compass}** (vent {wind_spd:.0f} km/h). Aborder par l'arrière (**{rear_side}**) ou en attaque de flanc (**{flank_side}**), jamais en tête de feu.",
            f"3. **Alimentation en eau** : débit cible **{hydraulic['required_flow_l_min']:.0f} L/min** ({hydraulic['nozzles_count']} lances). "
            + (
                f"PEI prioritaire : **{wps[0]['label']}** à {wps[0]['distance_km']} km ({wps[0]['flow_l_min']:.0f} L/min)."
                if wps
                else f"Aucun PEI proche — engager une noria de **{noria['vehicles_needed']} CCF**."
            ),
            f"4. **Protection des enjeux (WUI)** : **{wui['risk_counts']['critique']} bâtiment(s) en zone critique OLD < 50 m** identifié(s) — prioriser la défense de points sensibles (DPS) en aval vers le {spread_toward_compass}.",
            "5. **Sécurité personnels** : maintenir 15 % de réserve autoprotection cabine CCF, identifier une zone de repli en zone déjà brûlée (noir) et planifier les relèves ARI/équipages.",
        ]

        return {
            "configured": True,
            "active": self.active,
            "alert_level": alert_level,
            "alert_code": alert_code,
            "alert_color": alert_color,
            "watch_radius_km": self.watch_radius_km,
            "station": st,
            "fire_location": {"lat": round(fire_lat, 5), "lon": round(fire_lon, 5)},
            "distance_straight_km": round(straight_km, 1),
            "distance_road_km": round(road_km, 1),
            "dispatch_delay_min": dispatch_min,
            "transit_min": transit_min,
            "eta_min": eta_min,
            "route_source": route_source,
            "route_coords": route_coords,
            "spread_toward_compass": spread_toward_compass,
            "wind_speed_kmh": round(wind_spd, 1),
            "fwi": weather["fwi"],
            "evolution": evolution,
            "train_depart": train_depart,
            "hydraulic_summary": {
                "required_flow_l_min": hydraulic["required_flow_l_min"],
                "nozzles_count": hydraulic["nozzles_count"],
                "nearest_water_point": wps[0] if wps else None,
                "noria_vehicles_needed": noria["vehicles_needed"],
            },
            "wui_critical_count": wui["risk_counts"]["critique"],
            "tactical_steps": tactical_steps,
        }
