"""
tests/test_non_regression.py - Suite pytest de non-régression du socle V4.

Vérifie que 100 % des fonctionnalités existantes de SDIS PyroSim restent
opérationnelles après chaque évolution incrémentale.
"""

import json
import os
import pytest

import app as app_module
import config
from historical_data import (
    load_historical_fires,
    get_empirical_calibration,
    get_historical_synthesis,
    search_historical_fires,
)
from stations_loader import load_all_stations, get_fire_stations
from chatbot import FireChatbot


@pytest.fixture()
def client():
    """Client Flask de test avec remise à zéro de l'inspecteur GPS."""
    app_module.app.config["TESTING"] = True
    app_module.inspector.clear()
    with app_module.app.test_client() as c:
        yield c


def test_env_and_config_defaults():
    """Vérifie la configuration chargée via config.py (sans secret en dur)."""
    assert config.FIXED_CELL_SIZE_METERS == 100.0
    assert config.MAX_SIMULATION_HOURS == 240.0
    assert isinstance(config.NASA_FIRMS_MAP_KEY, str)
    assert isinstance(config.CACHE_TTL_SECONDS, int) and config.CACHE_TTL_SECONDS > 0
    assert os.path.isdir(config.CACHE_DIR)


def test_index_and_static_assets(client):
    """Vérifie le chargement de la page principale et des fichiers statiques extraits."""
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "SDIS PyroSim" in html
    assert "Chatbot IA" in html
    assert "Analyse GPS" in html
    assert "static/css/style.css" in html
    assert "static/js/app.js" in html

    css_resp = client.get("/static/css/style.css")
    assert css_resp.status_code == 200
    assert b"--sdis-red" in css_resp.data

    js_resp = client.get("/static/js/app.js")
    assert js_resp.status_code == 200
    assert b"launchSimulation" in js_resp.data
    assert b"setNewStartPoint" in js_resp.data


def test_fire_stations_loaded_and_api(client):
    """Vérifie le chargement des 599 casernes SDIS et le tri par distance."""
    all_stations = load_all_stations()
    assert len(all_stations) >= 500

    nearby = get_fire_stations(fire_lat=43.531, fire_lon=5.612, max_stations=10)
    assert len(nearby) == 10
    distances = [s["distance_km"] for s in nearby]
    assert distances == sorted(distances)

    resp = client.get("/api/stations?fire_lat=43.531&fire_lon=5.612")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["status"] == "success"
    assert len(payload["stations"]) >= 500


def test_historical_data_and_synthesis_api(client):
    """Vérifie la base historique BDIFF locale et son endpoint."""
    fires = load_historical_fires()
    assert len(fires) >= 12
    calib = get_empirical_calibration()
    assert calib["mean_spread_rate_m_h"] > 0
    assert len(search_historical_fires("Landiras")) >= 1

    resp = client.get("/api/historical/synthesis")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["status"] == "success"
    assert payload["synthesis"]["total_fires_analyzed"] == len(fires)


def test_simulation_france_restriction(client):
    """Vérifie le blocage strict des coordonnées hors France métropolitaine."""
    resp = client.post("/api/simulate", json={"lat": 35.0, "lon": 15.0, "duration_hours": 12.0})
    assert resp.status_code == 400
    payload = resp.get_json()
    assert payload["status"] == "error"


def test_simulation_and_gps_inspector_workflow(client):
    """Vérifie le cycle complet : simulation -> inspection GPS -> suppression -> RAZ."""
    resp = client.post("/api/simulate", json={"lat": 43.531, "lon": 5.612, "duration_hours": 12.0})
    assert resp.status_code == 200
    sim_data = resp.get_json()
    assert sim_data["status"] == "success"
    assert len(sim_data["keyframes"]) >= 2
    assert "explanation" in sim_data and "summary_text" in sim_data["explanation"]
    assert "terrain_stats" in sim_data and "elevation_stats" in sim_data

    # Ajout d'un point GPS au foyer
    add_resp = client.post("/api/inspector/add", json={"lat": 43.531, "lon": 5.612, "name": "Test Foyer"})
    assert add_resp.status_code == 200
    pt = add_resp.get_json()["point"]
    assert pt["is_in_grid"] is True
    assert pt["justification_title"]
    assert pt["justification_detail"]
    pt_id = pt["id"]

    # Lecture de la liste
    list_resp = client.get("/api/inspector/points")
    assert list_resp.status_code == 200
    points = list_resp.get_json()["points"]
    assert len(points) == 1
    assert points[0]["id"] == pt_id

    # Suppression d'un point
    del_resp = client.post("/api/inspector/delete", json={"id": pt_id})
    assert del_resp.status_code == 200
    assert del_resp.get_json()["deleted"] is True

    # RAZ
    clear_resp = client.post("/api/inspector/clear")
    assert clear_resp.status_code == 200
    assert client.get("/api/inspector/points").get_json()["points"] == []


def test_chatbot_all_intents(client):
    """Vérifie le Chatbot IA sur les 4 grandes intentions (simulation, BDIFF, risques, GPS)."""
    # Assurer une simulation active
    client.post("/api/simulate", json={"lat": 43.531, "lon": 5.612, "duration_hours": 6.0})

    for query, expected in [
        ("Bilan de la simulation en cours", "Bilan Opérationnel"),
        ("Parle-moi de Landiras", "Landiras"),
        ("Quelles sont les zones à risques en France ?", "Méditerranéen"),
        ("Explique le point 43.531, 5.612", "Diagnostic Biophysique"),
    ]:
        resp = client.post("/api/chatbot/query", json={"message": query})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert expected in data["response"]
