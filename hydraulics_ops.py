"""
hydraulics_ops.py - Module Opérationnel SDIS : Bilan Hydraulique, Norias, Autonomie ARI & Relèves.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Implémente de manière explicite et auditable (pour la soutenance devant jury) les calculs
de dimensionnement des moyens sapeurs-pompiers sur feux de forêt, périurbains et industriels :
1. Bilan hydraulique : débit requis, nombre de lances (LDV 500), pertes de charge linéaires
   et dénivelé (P_pompe = P_lance + J_linéaire + ΔZ / 10), adéquation avec les PEI OSM/BD TOPO.
2. Gestion des norias d'alimentation (CCF 4000 L, CCFM 6000 L, CCGC 12000 L) :
   temps de cycle complet, débit effectif par engin, nombre d'engins requis et cadence.
3. Autonomie ARI (Appareil Respiratoire Isolant) et planification des relèves d'équipes.
"""

import math
from typing import Dict, Any, List, Optional


# Doctrine de taux d'application indicatifs (L/min par unité de risque)
FIRE_SCENARIO_PROFILES: Dict[str, Dict[str, Any]] = {
    "foret": {
        "label": "Feu d'espace naturel / Forêt",
        "nozzle_flow_l_min": 500.0,       # LDV 500 / LDT 250-500
        "nozzle_pressure_bar": 6.0,
        "base_flow_l_min": 500.0,         # 1 GIFF attaque initiale
        "flow_per_ha_l_min": 35.0,        # Montée en puissance proportionnelle au front
        "max_flow_l_min": 6000.0,
        "hose_diameter_mm": 70,
        "loss_per_100m_at_500_bar": 1.5,  # Formule pratique SDIS : ~1,5 bar/100 m à 500 L/min en Ø70
    },
    "periurbain": {
        "label": "Feu périurbain / Interface Habitat-Forêt (WUI)",
        "nozzle_flow_l_min": 500.0,
        "nozzle_pressure_bar": 6.0,
        "base_flow_l_min": 1000.0,        # Protection immédiate des points sensibles (2 LDV 500)
        "flow_per_ha_l_min": 65.0,
        "max_flow_l_min": 8000.0,
        "hose_diameter_mm": 70,
        "loss_per_100m_at_500_bar": 1.5,
    },
    "industriel": {
        "label": "Feu industriel / Entrepôt / Hydrocarbures",
        "nozzle_flow_l_min": 1000.0,      # Canon / LDV grand débit
        "nozzle_pressure_bar": 7.0,
        "base_flow_l_min": 2000.0,        # Minimum 120 m³/h (règle D9)
        "flow_per_ha_l_min": 250.0,
        "max_flow_l_min": 12000.0,
        "hose_diameter_mm": 110,
        "loss_per_100m_at_500_bar": 0.35, # Établissement Ø110 faibles pertes de charge
    },
}

VEHICLE_PROFILES: Dict[str, Dict[str, Any]] = {
    "CCF_4000": {
        "label": "CCF Moyen (4 000 L)",
        "tank_l": 4000.0,
        "usable_ratio": 0.85,  # 15 % conservés pour l'autoprotection cabine
        "avg_speed_kmh": 35.0,
        "fill_rate_l_min": 800.0,
        "dump_rate_l_min": 1000.0,
    },
    "CCFM_6000": {
        "label": "CCF Super / Moyen+ (6 000 L)",
        "tank_l": 6000.0,
        "usable_ratio": 0.88,
        "avg_speed_kmh": 32.0,
        "fill_rate_l_min": 1000.0,
        "dump_rate_l_min": 1200.0,
    },
    "CCGC_12000": {
        "label": "CCGC Grande Capacité (12 000 L)",
        "tank_l": 12000.0,
        "usable_ratio": 0.92,
        "avg_speed_kmh": 40.0,
        "fill_rate_l_min": 1500.0,
        "dump_rate_l_min": 1800.0,
    },
}


def compute_hydraulic_balance(
    fire_type: str = "foret",
    active_area_ha: float = 15.0,
    elevation_delta_m: float = 25.0,
    hose_length_m: float = 200.0,
    water_points: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Calcule le bilan hydraulique complet selon la doctrine sapeurs-pompiers :
    - Débit requis Q_req (L/min et m³/h) et nombre de lances
    - Pertes de charge linéaires quadratiques : J = J_ref * (L / 100) * (Q_ligne / 500)^2
    - Perte/gain hydrostatique : ΔP_z = ΔZ / 10 (bar)
    - Pression requise au refoulement pompe : P_pompe = P_lance + J + ΔP_z
    - Vérification de couverture par les hydrants / points d'eau OSM + BD TOPO à proximité.
    """
    profile = FIRE_SCENARIO_PROFILES.get(fire_type, FIRE_SCENARIO_PROFILES["foret"])
    area = max(0.5, float(active_area_ha))
    length = max(20.0, float(hose_length_m))
    dz = float(elevation_delta_m)

    raw_flow = profile["base_flow_l_min"] + area * profile["flow_per_ha_l_min"]
    required_flow_l_min = min(profile["max_flow_l_min"], round(raw_flow / 250.0) * 250.0)
    required_flow_m3_h = required_flow_l_min * 60.0 / 1000.0

    nozzle_flow = profile["nozzle_flow_l_min"]
    nozzles_count = max(1, int(math.ceil(required_flow_l_min / nozzle_flow)))

    # Pertes de charge sur une ligne d'établissement alimentant 1 lance (débit = nozzle_flow)
    j_linear_bar = profile["loss_per_100m_at_500_bar"] * (length / 100.0) * ((nozzle_flow / 500.0) ** 2)
    dp_elevation_bar = dz / 10.0  # 1 bar = 10 mCE
    pump_pressure_bar = max(profile["nozzle_pressure_bar"], profile["nozzle_pressure_bar"] + j_linear_bar + dp_elevation_bar)
    relay_pump_needed = pump_pressure_bar > 15.0  # Au-delà de 15 bar, un engin relais est requis

    # Capacité mobilisable sur les 5 points d'eau les plus proches
    wps = water_points or []
    nearby_wps = [w for w in wps if (w.get("distance_km") or 99.0) <= 3.0][:5]
    available_flow_l_min = sum(float(w.get("flow_l_min") or 1000.0) for w in nearby_wps)
    deficit_l_min = max(0.0, required_flow_l_min - available_flow_l_min)
    water_2h_m3 = required_flow_m3_h * 2.0  # Règle des 2 heures d'extinction

    if deficit_l_min == 0 and nearby_wps:
        coverage_status = "Couverture PEI suffisante à proximité"
    elif available_flow_l_min > 0:
        coverage_status = f"Déficit hydraulique de {deficit_l_min:.0f} L/min — Noria / CCGC requis"
    else:
        coverage_status = "Aucun PEI référencé à < 3 km — Alimentation autonome par noria obligatoire"

    return {
        "fire_type": fire_type,
        "scenario_label": profile["label"],
        "active_area_ha": round(area, 1),
        "required_flow_l_min": round(required_flow_l_min, 1),
        "required_flow_m3_h": round(required_flow_m3_h, 1),
        "water_volume_2h_m3": round(water_2h_m3, 1),
        "nozzle_flow_l_min": nozzle_flow,
        "nozzles_count": nozzles_count,
        "hose_diameter_mm": profile["hose_diameter_mm"],
        "hose_length_m": length,
        "elevation_delta_m": dz,
        "linear_loss_bar": round(j_linear_bar, 2),
        "elevation_loss_bar": round(dp_elevation_bar, 2),
        "pump_pressure_bar": round(pump_pressure_bar, 2),
        "relay_pump_needed": relay_pump_needed,
        "nearby_water_points_count": len(nearby_wps),
        "available_flow_l_min": round(available_flow_l_min, 1),
        "deficit_l_min": round(deficit_l_min, 1),
        "coverage_status": coverage_status,
    }


def compute_noria_plan(
    required_flow_l_min: float = 1000.0,
    distance_km: float = 2.5,
    vehicle_type: str = "CCGC_12000",
    maneuver_time_min: float = 4.0,
) -> Dict[str, Any]:
    """
    Calcule le dimensionnement d'une noria d'alimentation en eau :
    - Volume utile par rotation : V_u = V_citerne * ratio_utile
    - Temps de cycle : T_c = 2 * (d / v) * 60 + V_u/Q_rempl + V_u/Q_vid + t_manoeuvre
    - Débit continu assuré par 1 engin : Q_1 = V_u / T_c (L/min)
    - Nombre d'engins nécessaires : N = ceil(Q_req / Q_1)
    """
    veh = VEHICLE_PROFILES.get(vehicle_type, VEHICLE_PROFILES["CCGC_12000"])
    req_q = max(100.0, float(required_flow_l_min))
    dist = max(0.2, float(distance_km))

    usable_l = veh["tank_l"] * veh["usable_ratio"]
    travel_roundtrip_min = (2.0 * dist / veh["avg_speed_kmh"]) * 60.0
    fill_time_min = usable_l / veh["fill_rate_l_min"]
    dump_time_min = usable_l / veh["dump_rate_l_min"]
    cycle_time_min = travel_roundtrip_min + fill_time_min + dump_time_min + float(maneuver_time_min)

    flow_per_vehicle_l_min = usable_l / max(1.0, cycle_time_min)
    vehicles_needed = max(1, int(math.ceil(req_q / flow_per_vehicle_l_min)))
    total_delivered_l_min = vehicles_needed * flow_per_vehicle_l_min
    arrival_cadence_min = cycle_time_min / vehicles_needed

    return {
        "vehicle_type": vehicle_type,
        "vehicle_label": veh["label"],
        "tank_l": veh["tank_l"],
        "usable_volume_l": round(usable_l, 0),
        "distance_km": round(dist, 2),
        "avg_speed_kmh": veh["avg_speed_kmh"],
        "travel_roundtrip_min": round(travel_roundtrip_min, 1),
        "fill_time_min": round(fill_time_min, 1),
        "dump_time_min": round(dump_time_min, 1),
        "cycle_time_min": round(cycle_time_min, 1),
        "flow_per_vehicle_l_min": round(flow_per_vehicle_l_min, 1),
        "vehicles_needed": vehicles_needed,
        "total_delivered_l_min": round(total_delivered_l_min, 1),
        "arrival_cadence_min": round(arrival_cadence_min, 1),
    }


def compute_ari_and_rotations(
    bottle_volume_l: float = 6.8,
    pressure_bar: float = 300.0,
    reserve_bar: float = 55.0,
    consumption_l_min: float = 60.0,
    intervention_hours: float = 4.0,
    binomes_on_line: int = 2,
    rest_time_min: float = 30.0,
) -> Dict[str, Any]:
    """
    Calcule l'autonomie d'un Appareil Respiratoire Isolant (ARI) et génère le planning
    des relèves d'équipes (règle 1 binôme engagé + 1 binôme sécurité + rotation/récupération).
    - Volume d'air total : V_tot = V_bouteille * P_initiale (L)
    - Volume utilisable avant sifflet de fin de charge : V_utile = V_bouteille * (P_initiale - P_réserve)
    - Temps de travail effectif : T_travail = V_utile / C (min)
    - Marge de repli (sifflet) : T_repli = (V_bouteille * P_réserve) / C (min)
    """
    vol = max(2.0, float(bottle_volume_l))
    p_init = max(100.0, float(pressure_bar))
    p_res = max(30.0, min(p_init - 20.0, float(reserve_bar)))
    cons = max(20.0, float(consumption_l_min))
    hours = max(0.5, min(24.0, float(intervention_hours)))
    engaged = max(1, int(binomes_on_line))

    total_air_l = vol * p_init
    usable_air_l = vol * (p_init - p_res)
    reserve_air_l = vol * p_res

    total_autonomy_min = total_air_l / cons
    working_time_min = usable_air_l / cons
    retreat_time_min = reserve_air_l / cons

    # Cycle complet d'un binôme = travail sous ARI + reconditionnement/repos
    # Nombre minimal de binômes pour assurer la continuité + 1 binôme de sécurité (RIT)
    cycle_ratio = (working_time_min + float(rest_time_min)) / max(1.0, working_time_min)
    binomes_pool_needed = int(math.ceil(engaged * cycle_ratio)) + 1  # +1 binôme sécurité
    firefighters_needed = binomes_pool_needed * 2

    # Génération du planning horaire de relèves (jusqu'à 12 rotations affichées)
    total_minutes = int(hours * 60)
    slot_min = max(10, int(round(working_time_min)))
    schedule: List[Dict[str, Any]] = []
    t_cur = 0
    rotation_idx = 0
    while t_cur < total_minutes and len(schedule) < 12:
        t_end = min(total_minutes, t_cur + slot_min)
        active_ids = [
            f"Binôme #{((rotation_idx * engaged + i) % binomes_pool_needed) + 1}"
            for i in range(engaged)
        ]
        safety_id = f"Binôme #{((rotation_idx * engaged + engaged) % binomes_pool_needed) + 1} (Sécurité)"
        schedule.append({
            "rotation": rotation_idx + 1,
            "start_str": f"T+{t_cur // 60:02d}h{t_cur % 60:02d}",
            "end_str": f"T+{t_end // 60:02d}h{t_end % 60:02d}",
            "active_teams": active_ids,
            "safety_team": safety_id,
        })
        t_cur = t_end
        rotation_idx += 1

    bottles_total = int(math.ceil((total_minutes / max(1.0, working_time_min)) * engaged * 2))

    return {
        "bottle_volume_l": vol,
        "pressure_bar": p_init,
        "reserve_bar": p_res,
        "consumption_l_min": cons,
        "total_air_l": round(total_air_l, 0),
        "usable_air_l": round(usable_air_l, 0),
        "total_autonomy_min": round(total_autonomy_min, 1),
        "working_time_min": round(working_time_min, 1),
        "retreat_margin_min": round(retreat_time_min, 1),
        "binomes_on_line": engaged,
        "binomes_pool_needed": binomes_pool_needed,
        "firefighters_needed": firefighters_needed,
        "bottles_total_needed": bottles_total,
        "schedule": schedule,
    }
