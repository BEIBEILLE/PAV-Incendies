"""
tests/test_ops_prevention.py - Tests des modules opérationnels SDIS (Hydraulique, Norias, ARI),
de prévention (WUI OLD 50m/200m, évacuation A*) et des nouvelles routes API Flask.
"""

import numpy as np
import pytest

import app as app_module
import config
from map_loader import GeoGrid
from hydraulics_ops import compute_hydraulic_balance, compute_noria_plan, compute_ari_and_rotations
from prevention_routing import _astar_grid_evacuation, analyze_wui_interfaces


def test_hydraulic_balance_profiles_and_relay():
    """Vérifie le bilan hydraulique sur les 3 risques et le déclenchement d'un engin relais."""
    foret = compute_hydraulic_balance("foret", active_area_ha=10.0, elevation_delta_m=20.0, hose_length_m=200.0)
    indus = compute_hydraulic_balance("industriel", active_area_ha=10.0, elevation_delta_m=20.0, hose_length_m=200.0)
    assert indus["required_flow_l_min"] > foret["required_flow_l_min"]
    assert foret["pump_pressure_bar"] > 6.0

    # Dénivelé important (+110 m = 11 bar) + lance 6 bar -> > 15 bar -> relais requis
    steep = compute_hydraulic_balance("foret", active_area_ha=5.0, elevation_delta_m=110.0, hose_length_m=200.0)
    assert steep["relay_pump_needed"] is True


def test_noria_and_ari_calculations():
    """Vérifie les formules de noria CCF/CCGC et d'autonomie ARI + planning de relèves."""
    n_close = compute_noria_plan(required_flow_l_min=1500.0, distance_km=1.0, vehicle_type="CCGC_12000")
    n_far = compute_noria_plan(required_flow_l_min=1500.0, distance_km=8.0, vehicle_type="CCGC_12000")
    assert n_far["cycle_time_min"] > n_close["cycle_time_min"]
    assert n_far["vehicles_needed"] >= n_close["vehicles_needed"]

    # ARI : 6.8 L à 300 bar, réserve 55 bar -> air utile = 6.8 * 245 = 1666 L ; à 60 L/min -> 27.8 min
    ari = compute_ari_and_rotations(bottle_volume_l=6.8, pressure_bar=300.0, reserve_bar=55.0, consumption_l_min=60.0, intervention_hours=3.0)
    assert abs(ari["usable_air_l"] - 1666.0) < 1.0
    assert abs(ari["working_time_min"] - (1666.0 / 60.0)) < 0.2
    assert ari["firefighters_needed"] >= 6
    assert len(ari["schedule"]) >= 3


def test_astar_evacuation_avoids_fire_wall():
    """Vérifie que l'algorithme A* contourne un mur de flammes infranchissable."""
    size = 15
    lats_1d = np.linspace(43.6, 43.5, size)
    lons_1d = np.linspace(5.5, 5.6, size)
    lons_g, lats_g = np.meshgrid(lons_1d, lats_1d)
    grid = GeoGrid(
        center_lat=43.55,
        center_lon=5.55,
        bbox=(43.5, 5.5, 43.6, 5.6),
        grid_size_rows=size,
        grid_size_cols=size,
        zone_size_meters_y=1500.0,
        zone_size_meters_x=1500.0,
        cell_size_meters=100.0,
        terrain_matrix=np.full((size, size), config.TYPE_GRASS, dtype=np.int32),
        elevation_matrix=np.full((size, size), 100.0, dtype=np.float32),
        lats_grid=lats_g,
        lons_grid=lons_g,
    )
    hazard = np.zeros((size, size), dtype=np.float32)
    # Mur de feu bloquant la colonne 7 sauf tout en haut (ligne 0)
    hazard[1:, 7] = 100.0

    path = _astar_grid_evacuation(grid, (7, 2), (7, 12), hazard)
    assert path is not None
    assert path[0] == (7, 2) and path[-1] == (7, 12)
    # Aucune cellule traversée ne doit être en feu (hazard >= 100)
    assert all(hazard[r, c] < 100.0 for r, c in path)


def test_new_flask_api_endpoints():
    """Vérifie toutes les nouvelles routes REST Flask (Météo, Satellites, Validation, Ops, Prévention)."""
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as client:
        # 1. Géocodage IGN
        r_geo = client.get("/api/ign/geocode?q=Marseille")
        assert r_geo.status_code == 200
        assert r_geo.get_json()["status"] == "success"

        # 2. Météo Open-Meteo + CAMS + FWI
        r_met = client.get("/api/meteo?lat=43.531&lon=5.612")
        assert r_met.status_code == 200
        met = r_met.get_json()
        assert met["status"] == "success" and "fwi" in met["weather"] and "european_aqi" in met["air_quality"]

        # 3. Satellites FIRMS & EFFIS
        r_firms = client.get("/api/satellites/firms?source=VIIRS_SNPP_NRT&days=2")
        assert r_firms.status_code == 200 and r_firms.get_json()["status"] == "success"

        r_effis = client.get("/api/satellites/effis")
        assert r_effis.status_code == 200 and r_effis.get_json()["status"] == "success"

        # 4. Scénarios de validation + import CSV BDIFF
        r_scen = client.get("/api/validation/scenarios")
        assert r_scen.status_code == 200 and len(r_scen.get_json()["scenarios"]) >= 4

        r_bdiff = client.post("/api/historical/import_bdiff", json={"use_sample": True})
        assert r_bdiff.status_code == 200 and r_bdiff.get_json()["status"] == "success"

        # 5. Opérationnel Hydraulique / Norias / ARI
        r_ops = client.post("/api/ops/hydraulics", json={"lat": 43.531, "lon": 5.612, "fire_type": "periurbain", "active_area_ha": 12})
        assert r_ops.status_code == 200
        ops = r_ops.get_json()
        assert ops["status"] == "success"
        assert "hydraulic_balance" in ops and "noria" in ops and "ari" in ops

        # 6. Prévention WUI + Itinéraires A*/IGN
        r_prev = client.post("/api/prevention/analyze", json={"lat": 43.531, "lon": 5.612})
        assert r_prev.status_code == 200
        prev = r_prev.get_json()
        assert prev["status"] == "success"
        assert "wui" in prev and "routes" in prev

        # 7. Chatbot connecté au nouveau contexte opérationnel
        r_chat = client.post("/api/chatbot/query", json={"message": "Synthèse météo, hydraulique et WUI"})
        assert r_chat.status_code == 200
        chat = r_chat.get_json()
        assert chat["status"] == "success"
        assert "Hydraulique" in chat["response"] or "FWI" in chat["response"]
