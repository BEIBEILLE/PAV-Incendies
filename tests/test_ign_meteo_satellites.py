"""
tests/test_ign_meteo_satellites.py - Tests unitaires & intégration des connecteurs Open-Data :
IGN Géoplateforme, Open-Meteo (AROME/ERA5/CAMS/FWI), Copernicus EFFIS et NASA FIRMS.
"""

import config
from ign_connector import classify_bdforet_essence, geocode_address
from meteo_loader import compute_fwi_van_wagner, wind_direction_to_compass, fetch_current_weather, fetch_air_quality_cams
from effis_loader import list_validation_scenarios, build_reference_polygon_latlon, HISTORICAL_REFERENCE_SCENARIOS
from firms_loader import parse_firms_csv, fetch_firms_hotspots


def test_bdforet_essence_classification():
    """Vérifie le classement physique des essences BD Forêt V2."""
    cls_pin, mod_pin = classify_bdforet_essence("Forêt fermée de conifères", "Pin maritime")
    assert cls_pin == "coniferes" and mod_pin > 1.2

    cls_ch, mod_ch = classify_bdforet_essence("Forêt fermée de feuillus purs", "Chêne pubescent")
    assert cls_ch == "feuillus" and mod_ch < 1.0

    cls_gar, mod_gar = classify_bdforet_essence("Lande / Garrigue", "")
    assert cls_gar == "garrigue_lande" and mod_gar > 1.1


def test_fwi_van_wagner_monotonicity():
    """Vérifie la cohérence physique du FWI : chaud+sec+venté > frais+humide+pluvieux."""
    extreme = compute_fwi_van_wagner(temp_c=40.0, rh_pct=12.0, wind_kmh=60.0, rain_mm=0.0, month=8)
    mild = compute_fwi_van_wagner(temp_c=14.0, rh_pct=85.0, wind_kmh=5.0, rain_mm=15.0, month=4)

    assert extreme["fwi"] > mild["fwi"] * 5.0
    assert extreme["ffmc"] > mild["ffmc"]
    assert extreme["danger_level"] in ("Élevé", "Très élevé", "Extrême")
    assert mild["danger_level"] in ("Très faible", "Faible")
    assert wind_direction_to_compass(0) == "N"
    assert wind_direction_to_compass(315) == "NO"


def test_open_meteo_and_cams_structure():
    """Vérifie la structure complète retournée par Open-Meteo et CAMS (live ou fallback)."""
    w = fetch_current_weather(43.531, 5.612)
    for k in ("temperature_c", "humidity_pct", "wind_speed_kmh", "wind_direction_deg", "precipitation_mm", "fwi"):
        assert k in w
    assert "fwi" in w["fwi"]

    aq = fetch_air_quality_cams(43.531, 5.612)
    for k in ("pm2_5_ug_m3", "pm10_ug_m3", "co_ug_m3", "european_aqi", "quality_label"):
        assert k in aq


def test_effis_scenarios_and_polygon():
    """Vérifie la génération des polygones de référence EFFIS/BDIFF."""
    scenarios = list_validation_scenarios()
    assert len(scenarios) >= 4
    sc = HISTORICAL_REFERENCE_SCENARIOS["BDIFF-2021-83-01"]
    ring = build_reference_polygon_latlon(sc)
    assert len(ring) >= 20
    assert ring[0] == ring[-1]  # Polygone fermé


def test_firms_csv_parser_and_fetch():
    """Vérifie le parseur CSV NASA FIRMS et le fonctionnement avec/sans clé API."""
    sample_csv = (
        "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight\n"
        "43.321,6.292,350.5,0.4,0.4,2024-08-14,1325,N,h,2.0NRT,301.2,72.4,D\n"
    )
    parsed = parse_firms_csv(sample_csv, source_label="VIIRS_SNPP_NRT")
    assert len(parsed) == 1
    assert parsed[0]["frp_mw"] == 72.4
    assert parsed[0]["acq_time"] == "13:25 UTC"

    res = fetch_firms_hotspots(source="VIIRS_SNPP_NRT", day_range=2)
    assert res["count"] >= 1
    assert res["mode"] in ("live", "demo")


def test_ign_geocode_graceful():
    """Vérifie le géocodage IGN (doit retourner une liste structurée sans erreur)."""
    results = geocode_address("Aix-en-Provence", limit=3)
    assert isinstance(results, list)
    if results:
        assert "lat" in results[0] and "lon" in results[0]
        assert config.FRANCE_BOUNDS["min_lat"] <= results[0]["lat"] <= config.FRANCE_BOUNDS["max_lat"]
