"""
test_v4_comprehensive.py - Script de validation complet pour la Version 4.
"""

import time
import json
import config
from historical_data import load_historical_fires, get_empirical_calibration, get_historical_synthesis, search_historical_fires
from map_loader import create_initial_geogrid
from fire_model import FireSimulation
from gps_inspector import GPSInspector
from stations_loader import load_all_stations, get_fire_stations
from chatbot import FireChatbot
from app import app


def test_historical_data():
    print("\n--- 1. Test Données Historiques BDIFF ---")
    fires = load_historical_fires()
    print(f"Nombre d'incendies chargés : {len(fires)}")
    assert len(fires) >= 10, "Base de données historique incomplète !"

    calib = get_empirical_calibration()
    print(f"Calibration BDIFF : {calib}")
    assert calib["mean_spread_rate_m_h"] > 0
    assert calib["mean_spared_pct"] > 0

    synthesis = get_historical_synthesis()
    print(f"Synthèse historique : {synthesis['total_burned_surface_ha']} ha totaux")

    search_res = search_historical_fires("Landiras")
    print(f"Recherche 'Landiras' : {search_res[0]['name']} ({search_res[0]['burned_surface_ha']} ha)")
    assert len(search_res) > 0


def test_simulation_and_performance():
    print("\n--- 2. Test Simulation et Performance ---")
    lat, lon = 43.531, 5.612  # Proche Sainte-Victoire
    duration = 24.0  # 24 heures

    t0 = time.time()
    geogrid = create_initial_geogrid(lat, lon, duration)
    t_grid = time.time() - t0
    print(f"Génération GeoGrid : {geogrid.grid_size_rows}x{geogrid.grid_size_cols} en {t_grid:.3f}s")

    # Deuxième appel pour tester le cache mémoire / disque
    t0_cache = time.time()
    geogrid_cached = create_initial_geogrid(lat, lon, duration)
    t_grid_cache = time.time() - t0_cache
    print(f"Génération GeoGrid depuis cache : {t_grid_cache:.4f}s (Accélération x{max(1.0, t_grid/max(0.0001, t_grid_cache)):.1f})")

    t1 = time.time()
    sim = FireSimulation(geogrid, lat, lon)
    keyframes = sim.run_multi_day_simulation(duration, max_keyframes=30)
    t_sim = time.time() - t1
    metrics = sim.get_metrics()
    explanation = sim.get_global_explanation()

    print(f"Simulation 24h ({metrics.step} pas) calculée en {t_sim:.3f}s")
    print(f"Surface brûlée : {metrics.burned_area_ha:.1f} ha, Fronts actifs : {metrics.active_front_cells}, Îlots épargnés : {metrics.spared_cells} ha")
    print(f"Vitesse de propagation : {metrics.spread_rate_m_h:.1f} m/h")
    print(f"Explication globale : {explanation['summary_text']}")

    assert t_sim < 2.0, f"Simulation trop lente ({t_sim:.2f}s)"
    assert len(keyframes) > 0
    assert metrics.burned_area_ha > 0

    return sim, geogrid


def test_gps_explainability(sim):
    print("\n--- 3. Test Explicabilité et Justification GPS ---")
    # Point au foyer initial
    pt_foyer = sim.inspect_point(sim.start_lat, sim.start_lon)
    print(f"Point Foyer : {pt_foyer['current_state_name']}")
    print(f"  Titre : {pt_foyer['justification_title']}")
    print(f"  Détail : {pt_foyer['justification_detail']}")
    assert pt_foyer["status_badge"] in ["en_feu", "brule"]

    # Point lointain non brûlé
    pt_lointain = sim.inspect_point(sim.start_lat + 0.08, sim.start_lon + 0.08)
    print(f"Point Lointain : {pt_lointain['current_state_name']}")
    print(f"  Titre : {pt_lointain['justification_title']}")
    print(f"  Détail : {pt_lointain['justification_detail']}")
    assert pt_lointain["status_badge"] == "sain" or pt_lointain["status_badge"] == "hors_zone"


def test_chatbot(sim, geogrid):
    print("\n--- 4. Test Chatbot IA ---")
    bot = FireChatbot()
    stations = get_fire_stations(fire_lat=sim.start_lat, fire_lon=sim.start_lon)

    # 1. Question simulation
    r_sim = bot.process_message("Fais-moi un bilan de la simulation en cours", simulation=sim, geogrid=geogrid, stations=stations)
    print("Réponse Simulation :\n", r_sim["response"][:160], "...\n")
    assert "Bilan Opérationnel" in r_sim["response"]

    # 2. Question historique BDIFF
    r_hist = bot.process_message("Raconte-moi le grand feu de Landiras en Gironde", simulation=sim, geogrid=geogrid)
    print("Réponse Historique :\n", r_hist["response"][:160], "...\n")
    assert "Landiras" in r_hist["response"]

    # 3. Question zones à risques
    r_zones = bot.process_message("Quelles sont les zones à risques majeurs en France ?", simulation=sim, geogrid=geogrid)
    print("Réponse Zones à risques :\n", r_zones["response"][:160], "...\n")
    assert "Méditerranéen" in r_zones["response"]

    # 4. Question point GPS
    r_gps = bot.process_message(f"Explique-moi pourquoi le point {sim.start_lat:.3f}, {sim.start_lon:.3f} a brûlé ?", simulation=sim, geogrid=geogrid)
    print("Réponse GPS :\n", r_gps["response"][:160], "...\n")
    assert "Diagnostic Biophysique" in r_gps["response"]


def test_flask_endpoints():
    print("\n--- 5. Test Endpoints Flask ---")
    client = app.test_client()

    # Index HTML
    resp_index = client.get("/")
    assert resp_index.status_code == 200
    assert b"SDIS PyroSim" in resp_index.data
    assert b"Chatbot IA" in resp_index.data

    # Stations
    resp_stations = client.get("/api/stations?fire_lat=43.5&fire_lon=5.6")
    assert resp_stations.status_code == 200
    st_data = json.loads(resp_stations.data)
    assert st_data["status"] == "success"
    assert len(st_data["stations"]) > 0

    # Simulation API
    resp_sim = client.post("/api/simulate", json={"lat": 43.531, "lon": 5.612, "duration_hours": 12.0})
    assert resp_sim.status_code == 200
    sim_data = json.loads(resp_sim.data)
    assert sim_data["status"] == "success"
    assert "keyframes" in sim_data
    assert "explanation" in sim_data
    print(f"Simulation API : {len(sim_data['keyframes'])} keyframes retournés avec succès.")

    # Chatbot API
    resp_chat = client.post("/api/chatbot/query", json={"message": "Quels sont les facteurs d'arrêt du feu ?"})
    assert resp_chat.status_code == 200
    chat_data = json.loads(resp_chat.data)
    assert chat_data["status"] == "success"
    assert "response" in chat_data
    print(f"Chatbot API : Réponse générée ({len(chat_data['response'])} car).")

    # Historical Synthesis API
    resp_synth = client.get("/api/historical/synthesis")
    assert resp_synth.status_code == 200
    synth_data = json.loads(resp_synth.data)
    assert synth_data["status"] == "success"
    print(f"Synthèse API : {synth_data['synthesis']['total_fires_analyzed']} feux documentés.")


if __name__ == "__main__":
    test_historical_data()
    sim, geogrid = test_simulation_and_performance()
    test_gps_explainability(sim)
    test_chatbot(sim, geogrid)
    test_flask_endpoints()
    print("\n==============================================")
    print("  TOUS LES TESTS DE LA VERSION 4 SONT VALIDÉS !")
    print("==============================================")
