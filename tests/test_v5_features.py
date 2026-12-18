"""
tests/test_v5_features.py - Tests unitaires & intégration des 5 nouvelles fonctionnalités :
1. Historique persistant de toutes les simulations réalisées.
2. Mode détection des points sensibles au départ de feu (Indice ISE 0–100).
3. Calibration cohérente de la génération de feux sur TOUS les anciens feux BDIFF.
4. Arrivée claire des pompiers (chronologie ETA, délais, renforts).
5. Mode Alerte Caserne SDIS (veille par caserne, prévision d'évolution & plan d'intervention).
"""

import os
import tempfile
import pytest

import app as app_module
from historical_data import load_historical_fires, get_empirical_calibration, find_historical_analogues
from map_loader import create_initial_geogrid
from fire_model import FireSimulation
from simulation_history import SimulationHistoryManager
from ignition_risk import detect_sensitive_ignition_points
from station_alert import (
    compute_rescue_arrival_plan,
    compute_multi_station_intervention_plan,
    StationAlertManager,
)
from config import STATE_CONTAINED


def test_bdiff_unified_corpus_and_coherent_fire_generation():
    """Vérifie la fusion JSON+CSV BDIFF et la cohérence physique calme < modéré < Mistral."""
    fires = load_historical_fires()
    assert len(fires) >= 15  # 12 JSON + nouveaux enregistrements uniques du CSV BDIFF
    calib = get_empirical_calibration()
    assert calib["fires_count"] >= 15
    assert calib["median_ha_per_hour"] > 0
    assert calib["power_law_a"] > 0 and calib["power_law_b"] > 0

    grid = create_initial_geogrid(43.531, 5.612, 24.0)
    sim_rain = FireSimulation(grid, 43.531, 5.612, wind_speed_kmh=15.0, humidity_pct=85.0, precipitation_mm_h=6.0, random_seed=42)
    sim_rain.run_multi_day_simulation(24.0, max_keyframes=5)

    sim_calm = FireSimulation(grid, 43.531, 5.612, wind_speed_kmh=0.0, humidity_pct=45.0, precipitation_mm_h=0.0, random_seed=42)
    sim_calm.run_multi_day_simulation(24.0, max_keyframes=5)

    sim_wind = FireSimulation(grid, 43.531, 5.612, wind_speed_kmh=60.0, wind_direction_deg=315.0, humidity_pct=15.0, precipitation_mm_h=0.0, random_seed=42)
    sim_wind.run_multi_day_simulation(24.0, max_keyframes=5)

    area_rain = sim_rain.get_metrics().burned_area_ha
    area_calm = sim_calm.get_metrics().burned_area_ha
    area_wind = sim_wind.get_metrics().burned_area_ha

    assert area_rain < area_calm < area_wind
    assert area_calm < 2500.0  # Fini l'emballement irréaliste > 4 800 ha à vent nul
    exp = sim_wind.get_global_explanation()
    assert "bdiff_coherence" in exp
    assert len(exp.get("historical_analogues", [])) >= 1
    assert len(find_historical_analogues(1000.0, 24.0)) == 2


def test_simulation_history_persistence():
    """Vérifie la persistance disque, le listage, le rechargement et la suppression."""
    with tempfile.TemporaryDirectory() as tmpdir:
        hfile = os.path.join(tmpdir, "hist.json")
        mgr = SimulationHistoryManager(history_file=hfile)
        assert mgr.list_simulations() == []

        rec = mgr.record_simulation(
            lat=43.531, lon=5.612, duration_hours=12.0,
            weather_used={"wind_speed_kmh": 25.0},
            metrics={"burned_area_ha": 420.0, "spread_rate_m_h": 140.0, "elapsed_time_str": "12h 00min"},
            explanation={"bdiff_coherence": "Cohérent", "summary_text": "Test"},
            bbox={"min_lat": 43.4, "min_lon": 5.5, "max_lat": 43.6, "max_lon": 5.7},
            final_overlay="data:image/png;base64,AAA",
            terrain_stats={}, elevation_stats={},
        )
        assert os.path.exists(hfile)

        # Rechargement depuis disque par une nouvelle instance
        mgr2 = SimulationHistoryManager(history_file=hfile)
        listed = mgr2.list_simulations(include_overlays=False)
        assert len(listed) == 1
        assert "final_overlay" not in listed[0]
        full = mgr2.get_simulation(rec["id"])
        assert full is not None and full["final_overlay"] == "data:image/png;base64,AAA"
        assert mgr2.delete_simulation(rec["id"]) is True
        assert mgr2.list_simulations() == []


def test_ignition_sensitive_points_detector():
    """Vérifie le calcul de l'indice ISE (0–100) lié à une caserne SDIS sélectionnée."""
    mgr = StationAlertManager()
    st_cfg = mgr.configure(active=True, station_name="Aix-en-Provence", watch_radius_km=20.0)
    station = st_cfg["station"]
    assert station is not None

    res = detect_sensitive_ignition_points(43.531, 5.612, max_points=8, station=station, radius_km=20.0)
    assert res["station"]["name"] == station["name"]
    assert res["local_points_count"] >= 1
    scores = [p["ise_score"] for p in res["local_points"]]
    assert scores == sorted(scores, reverse=True)
    for pt in res["local_points"]:
        assert 0.0 <= pt["ise_score"] <= 100.0
        assert pt["distance_center_km"] <= 20.0
        assert pt["eta_from_station_min"] > 0.0
        assert pt["risk_level"] in ("Critique", "Élevé", "Modéré")
        assert len(pt["reasons"]) >= 3


def test_simulation_runs_full_requested_duration():
    """Vérifie qu'une simulation demandée sur 24h ou 48h couvre bien toute la durée (bug 1h corrigé)."""
    grid = create_initial_geogrid(43.531, 5.612, 24.0)
    sim24 = FireSimulation(grid, 43.531, 5.612, wind_speed_kmh=20.0, humidity_pct=35.0, random_seed=7)
    kfs24 = sim24.run_multi_day_simulation(24.0, max_keyframes=30)
    assert kfs24[-1]["elapsed_hours"] == 24.0
    assert sim24.get_metrics().burned_area_ha > 50.0

    # Même en partant près de la côte (Ajaccio), la timeline couvre bien toute la durée demandée
    grid_aj = create_initial_geogrid(41.930, 8.750, 24.0)
    sim_aj = FireSimulation(grid_aj, 41.930, 8.750, wind_speed_kmh=25.0, humidity_pct=30.0, random_seed=1)
    kfs_aj = sim_aj.run_multi_day_simulation(24.0, max_keyframes=20)
    assert kfs_aj[-1]["elapsed_hours"] == 24.0


def test_ui_consolidated_four_tabs_no_satellites():
    """Vérifie 4 onglets propres (dont Historique non affiché par défaut), bouton rond Chatbot PAV et aucun Satellites & Air."""
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as client:
        html = client.get("/").data.decode("utf-8")
        assert html.count('class="tab-pane') == 4
        assert 'id="tabHistory" class="tab-pane"' in html  # Pas actif par défaut !
        assert "Satellites &amp; Air" not in html and "Satellites & Air" not in html
        assert "Points Sensibles au Départ de Feu (Secteur Caserne)" in html
        assert 'id="pavChatbotFab"' in html
        assert "Chatbot" in html and "PAV" in html
        assert 'id="tabChat"' not in html


def test_rescue_arrival_plan_clarity():
    """Vérifie la chronologie claire d'arrivée des pompiers (ETA, délais, renforts)."""
    plan = compute_rescue_arrival_plan(43.531, 5.612, max_stations=4)
    assert len(plan["dispatches"]) == 4
    first = plan["dispatches"][0]
    assert first["eta_min"] == round(first["dispatch_delay_min"] + first["transit_min"], 1)
    assert first["water_on_fire_min"] > first["eta_min"]
    assert len(plan["timeline_steps"]) >= 4


def test_station_alert_mode_levels_and_tactics():
    """Vérifie le Mode Alerte Caserne : niveaux ROUGE/VERT, prévision et plan d'intervention."""
    mgr = StationAlertManager()
    # Sélection d'une caserne proche d'Aix / Sainte-Victoire
    st = mgr.configure(active=True, station_name="Aix-en-Provence", watch_radius_km=35.0)
    assert st["active"] is True and st["station"] is not None

    # Feu tout proche -> ALERTE ROUGE
    ev_close = mgr.evaluate_alert(43.531, 5.612)
    assert ev_close["configured"] is True
    assert ev_close["alert_code"] == "rouge"
    assert ev_close["eta_min"] > 0
    assert len(ev_close["tactical_steps"]) == 5
    assert ev_close["evolution"]["t_1h_ha"] > 0

    # Feu très loin (Brest) -> VEILLE (vert)
    ev_far = mgr.evaluate_alert(48.390, -4.486)
    assert ev_far["alert_code"] == "vert"


def test_v5_flask_endpoints():
    """Vérifie toutes les nouvelles routes Flask : historique, points sensibles, arrivée et alerte."""
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as client:
        # 1. Simulation enregistrée automatiquement dans l'historique + rescue_arrival
        r_sim = client.post("/api/simulate", json={"lat": 43.531, "lon": 5.612, "duration_hours": 6.0, "wind_speed_kmh": 20.0})
        assert r_sim.status_code == 200
        sim_data = r_sim.get_json()
        assert sim_data["simulation_id"] is not None
        assert sim_data["rescue_arrival"]["first_arrival_min"] > 0

        # 2. Liste & lecture historique
        r_list = client.get("/api/history/list")
        assert r_list.status_code == 200 and r_list.get_json()["count"] >= 1
        sim_id = sim_data["simulation_id"]
        r_one = client.get(f"/api/history/{sim_id}")
        assert r_one.status_code == 200 and r_one.get_json()["simulation"]["id"] == sim_id

        # 3. Points sensibles au départ de feu
        r_ign = client.post("/api/ignition/detect", json={"lat": 43.531, "lon": 5.612})
        assert r_ign.status_code == 200 and r_ign.get_json()["local_points_count"] >= 1

        # 4. Arrivée pompiers
        r_arr = client.post("/api/rescue/arrival", json={"lat": 43.531, "lon": 5.612})
        assert r_arr.status_code == 200 and len(r_arr.get_json()["rescue_arrival"]["dispatches"]) >= 3

        # 5. Mode Alerte Caserne
        r_cfg = client.post("/api/alert/config", json={"active": True, "station_name": "Aix-en-Provence", "watch_radius_km": 30})
        assert r_cfg.status_code == 200 and r_cfg.get_json()["active"] is True

        r_eval = client.post("/api/alert/evaluate", json={"lat": 43.531, "lon": 5.612})
        assert r_eval.status_code == 200
        al = r_eval.get_json()["alert"]
        assert al["configured"] is True and len(al["tactical_steps"]) == 5

        # Nettoyage de l'entrée de test dans l'historique
        client.post("/api/history/delete", json={"id": sim_id})
        client.post("/api/alert/config", json={"active": False})


def test_ui_top_right_layers_and_contextual_click_mode():
    """Vérifie le sélecteur de fond de carte en haut à droite (Google Maps), l'interface P.A.V. plein écran et les graphiques."""
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as client:
        html = client.get("/").data.decode("utf-8")
        assert 'id="mapLayerWidget"' in html
        assert 'id="activePickModeChip"' in html
        assert 'id="btnToggleGpsPick"' in html
        assert 'id="reinforcementsList"' in html
        assert 'class="click-mode-selector"' not in html
        # Nouvelle identité P.A.V. & architecture carte grand format + petit onglet + 4 graphiques
        assert "P.A.V." in html
        assert "Corentin Peretti" in html and "Clément Vacle" in html and "Noémie Alix" in html
        assert 'id="btnFullscreenMap"' in html
        assert 'id="quickSimDrawer"' in html
        assert 'id="chartPropagation"' in html
        assert 'id="chartTerrain"' in html
        assert 'id="chartRescueEta"' in html
        assert 'id="chartBdiffCompare"' in html
        # Pied de page gratuit style grand site + bandeau 0 cookie + liens légaux vers /meme
        assert "Site 100% gratuit" in html
        assert 'id="pavCookieBanner"' in html
        assert "Accepter les cookies" in html
        assert 'href="/meme?ref=' in html

        # Vérifie la page /meme adaptée selon le lien cliqué (Conditions générales, YouTube, Cookies)
        r_meme = client.get("/meme?ref=Conditions+g%C3%A9n%C3%A9rales")
        assert r_meme.status_code == 200
        meme_html = r_meme.data.decode("utf-8")
        assert "Conditions générales" in meme_html
        assert "personne ne lit jamais" in meme_html
        assert "Un autre mème au hasard" in meme_html

        r_yt = client.get("/meme?ref=YouTube+PAV")
        assert r_yt.status_code == 200
        assert "vidéos YouTube" in r_yt.data.decode("utf-8")

        r_ck = client.get("/meme?ref=Gestion+des+cookies")
        assert r_ck.status_code == 200
        assert "AUCUN cookie" in r_ck.data.decode("utf-8")

        # Vérifie les cartes Environnement (Air / FWI / Points d'eau) + calques carte + endpoint /api/water_points
        assert 'id="airQualityCard"' in html
        assert 'id="fwiStatusCard"' in html
        assert 'id="waterPointsCard"' in html
        assert 'id="layerWaterCheck"' in html
        assert 'id="layerFirmsCheck"' in html

        r_water = client.get("/api/water_points?lat=43.531&lon=5.612&radius_m=3000")
        assert r_water.status_code == 200
        wdata = r_water.get_json()
        assert wdata["status"] == "success"
        assert "points" in wdata and isinstance(wdata["points"], list)

        # Vérifie le QR code scannable mobile (/api/qrcode + /api/mobile_info + UI modale/footer)
        assert 'id="mobileQrModal"' in html
        assert 'id="footerQrBox"' in html
        assert 'id="btnOpenMobileQr"' in html

        r_minfo = client.get("/api/mobile_info")
        assert r_minfo.status_code == 200
        minfo = r_minfo.get_json()
        assert minfo["status"] == "success" and minfo["mobile_url"].startswith("http://")

        r_qr = client.get("/api/qrcode")
        assert r_qr.status_code == 200
        assert "image/svg+xml" in r_qr.content_type
        assert b"<svg" in r_qr.data and b"<path" in r_qr.data

        # 1. Filtrage casernes dans un rayon strict de 100 km
        r_st100 = client.get("/api/stations?fire_lat=43.531&fire_lon=5.612&radius_km=100")
        assert r_st100.status_code == 200
        st100 = r_st100.get_json()["stations"]
        assert 1 <= len(st100) < 200
        assert all(s["distance_km"] <= 100.0 for s in st100)

        # 2. Météo automatique avec prévisions potentielles (+3h, +6h, +12h, +24h)
        r_met = client.get("/api/meteo?lat=43.531&lon=5.612")
        assert r_met.status_code == 200
        fc = r_met.get_json()["weather"].get("forecast", [])
        assert len(fc) == 4 and fc[0]["label"] == "+3h"

        # 3. Chatbot PAV répond vraiment aux questions naturelles (sans accents / langage courant)
        for q, expected_type in [
            ("Quelle est la meteo et la qualite de l'air ?", "weather_air"),
            ("Ou sont les bornes incendie autour ?", "water_points"),
            ("Que faire en cas d'incendie ?", "safety_advice"),
            ("Comment utiliser PAV ?", "help_pav"),
        ]:
            r_cb = client.post("/api/chatbot/query", json={"message": q, "lat": 43.531, "lon": 5.612})
            assert r_cb.status_code == 200
            cb = r_cb.get_json()
            assert cb["status"] == "success"
            assert cb["type"] == expected_type and len(cb["response"]) > 40


def test_fire_front_targeting_and_scheduled_containment():
    """Vérifie get_front_target_at_hour (tête/flancs/arrière) et la barrière hydraulique STATE_CONTAINED."""
    grid = create_initial_geogrid(43.531, 5.612, 12.0)
    sim_base = FireSimulation(
        grid, 43.531, 5.612,
        wind_speed_kmh=40.0, wind_direction_deg=315.0,
        humidity_pct=25.0, random_seed=42,
    )
    sim_base.run_multi_day_simulation(12.0, max_keyframes=20)

    # Cibles dynamiques sur le front à T+3h
    head = sim_base.get_front_target_at_hour(3.0, "head")
    rear = sim_base.get_front_target_at_hour(3.0, "rear")
    fl = sim_base.get_front_target_at_hour(3.0, "flank_left")
    fr = sim_base.get_front_target_at_hour(3.0, "flank_right")
    assert (head["lat"], head["lon"]) != (rear["lat"], rear["lon"])
    assert (fl["lat"], fl["lon"]) != (fr["lat"], fr["lon"])

    # Simulation avec intervention programmée sur la tête de feu à T+3h (180 min)
    interventions = [
        {
            "station_name": "CSP Aix-en-Provence",
            "role": "primary",
            "arrival_min": 25.0,
            "target_lat": 43.531,
            "target_lon": 5.612,
            "strategy": "start",
            "barrier_half_cells": 3,
        },
        {
            "station_name": "CIS Gardanne",
            "role": "reinforcement",
            "arrival_min": 180.0,
            "target_lat": head["lat"],
            "target_lon": head["lon"],
            "strategy": "head",
            "barrier_half_cells": 5,
        },
    ]
    sim_ops = FireSimulation(
        grid, 43.531, 5.612,
        wind_speed_kmh=40.0, wind_direction_deg=315.0,
        humidity_pct=25.0, random_seed=42,
        interventions=interventions,
    )
    sim_ops.run_multi_day_simulation(12.0, max_keyframes=20)
    assert sim_ops.get_metrics().contained_cells > 0
    assert int((sim_ops.state_matrix == STATE_CONTAINED).sum()) == sim_ops.get_metrics().contained_cells
    # Au moins une cellule porte la justification INTERVENTION_SECOURS
    has_tag = any(
        str(v).startswith("INTERVENTION_SECOURS:")
        for v in sim_ops.justification_code_matrix.flat
        if v
    )
    assert has_tag is True


def test_multi_station_intervention_plan_and_api():
    """Vérifie le plan multi-casernes (caserne principale + renfort à T+3h sur tête de feu) via module & API."""
    app_module.app.config["TESTING"] = True
    with app_module.app.test_client() as client:
        # Lancer une simulation de référence (8h)
        r_sim = client.post("/api/simulate", json={
            "lat": 43.531, "lon": 5.612, "duration_hours": 8.0,
            "wind_speed_kmh": 35.0, "wind_direction_deg": 315.0,
        })
        assert r_sim.status_code == 200
        sim_id_1 = r_sim.get_json()["simulation_id"]

        # Planifier caserne principale au départ + renfort à T+3h sur la tête de feu avec ré-exécution
        r_plan = client.post("/api/rescue/plan", json={
            "fire_lat": 43.531,
            "fire_lon": 5.612,
            "primary_station": "Aix-en-Provence",
            "primary_strategy": "start",
            "reinforcements": [
                {
                    "station_name": "Gardanne",
                    "engagement_hour": 3.0,
                    "strategy": "head",
                }
            ],
            "apply_to_simulation": True,
        })
        assert r_plan.status_code == 200
        payload = r_plan.get_json()
        plan = payload["plan"]
        assert len(plan["dispatches"]) == 2
        assert "principale" in plan["dispatches"][0]["role"].lower()
        assert "renfort" in plan["dispatches"][1]["role"].lower()
        assert plan["dispatches"][1]["engagement_hour"] == 3.0
        assert plan["dispatches"][1]["strategy"] == "head"
        assert len(plan["dispatches"][1]["route_coords"]) >= 2
        assert payload["simulation"] is not None
        assert payload["simulation"]["keyframes"][-1]["contained_cells"] > 0
        assert payload["simulation"]["explanation"]["contained_ha"] > 0

        # Nettoyage historique
        client.post("/api/history/delete", json={"id": sim_id_1})
        sim_id_2 = payload["simulation"].get("simulation_id")
        if sim_id_2:
            client.post("/api/history/delete", json={"id": sim_id_2})

