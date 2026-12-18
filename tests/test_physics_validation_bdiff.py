"""
tests/test_physics_validation_bdiff.py - Tests du moteur 2D v2 (vent, pluie, BD Forêt V2),
de l'import CSV BDIFF et de la validation spatiale IoU / Sørensen-Dice.
"""

import os
import numpy as np

import config
from map_loader import GeoGrid
from fire_model import FireSimulation
from historical_data import parse_bdiff_csv_text, import_bdiff_csv_file
from validation_engine import compute_spatial_metrics, rasterize_polygon_mask, run_historical_validation


def _make_flat_forest_grid(size: int = 50, fuel_mod: float = 1.0) -> GeoGrid:
    """Construit une grille forestière plane et homogène pour isoler les effets physiques."""
    lats_1d = np.linspace(43.6, 43.5, size)
    lons_1d = np.linspace(5.5, 5.6, size)
    lons_g, lats_g = np.meshgrid(lons_1d, lats_1d)
    return GeoGrid(
        center_lat=43.55,
        center_lon=5.55,
        bbox=(43.5, 5.5, 43.6, 5.6),
        grid_size_rows=size,
        grid_size_cols=size,
        zone_size_meters_y=size * 100.0,
        zone_size_meters_x=size * 100.0,
        cell_size_meters=100.0,
        terrain_matrix=np.full((size, size), config.TYPE_FOREST, dtype=np.int32),
        elevation_matrix=np.full((size, size), 200.0, dtype=np.float32),
        lats_grid=lats_g,
        lons_grid=lons_g,
        fuel_modifier_matrix=np.full((size, size), fuel_mod, dtype=np.float32),
    )


def test_wind_directional_anisotropy():
    """Un vent venant du Nord (0°) doit pousser nettement plus de cellules brûlées vers le Sud."""
    grid = _make_flat_forest_grid(50)
    sim = FireSimulation(
        geogrid=grid,
        start_lat=43.55,
        start_lon=5.55,
        wind_speed_kmh=55.0,
        wind_direction_deg=0.0,  # Vent du Nord -> souffle vers le Sud (lignes croissantes)
        humidity_pct=25.0,
        random_seed=123,
    )
    sim.run_multi_day_simulation(6.0, max_keyframes=5)

    impacted = (sim.state_matrix == config.STATE_BURNING) | (sim.state_matrix == config.STATE_BURNED)
    south_cells = int(np.sum(impacted[sim.start_row + 1:, :]))
    north_cells = int(np.sum(impacted[:sim.start_row, :]))
    assert south_cells > north_cells


def test_heavy_rain_suppresses_fire():
    """De fortes précipitations doivent fortement réduire la propagation par rapport à un temps sec."""
    grid = _make_flat_forest_grid(40)
    sim_dry = FireSimulation(grid, 43.55, 5.55, wind_speed_kmh=15.0, humidity_pct=25.0, precipitation_mm_h=0.0, random_seed=7)
    sim_dry.run_multi_day_simulation(6.0, max_keyframes=4)

    sim_rain = FireSimulation(grid, 43.55, 5.55, wind_speed_kmh=15.0, humidity_pct=85.0, precipitation_mm_h=8.0, random_seed=7)
    sim_rain.run_multi_day_simulation(6.0, max_keyframes=4)

    assert sim_dry.get_metrics().burned_area_ha > sim_rain.get_metrics().burned_area_ha * 3.0


def test_bdiff_csv_parser_and_sample_import():
    """Vérifie le parseur CSV BDIFF (conversion m² -> ha) et l'import du fichier d'exemple."""
    csv_txt = (
        "Année;Numéro;Département;Commune;Date de première alerte;Surface parcourue (m2);Type de peuplement\n"
        "2023;999;83;Le Luc;2023-08-05 14:00:00;2500000;Pinède d'Alep\n"
    )
    records = parse_bdiff_csv_text(csv_txt)
    assert len(records) == 1
    assert records[0]["burned_surface_ha"] == 250.0
    assert records[0]["department"] == "83"

    sample_path = os.path.join(config.DATA_DIR, "bdiff_sample.csv")
    summary = import_bdiff_csv_file(sample_path)
    assert summary["parsed_count"] >= 5


def test_iou_dice_exact_math_and_polygon_raster():
    """Vérifie les formules exactes IoU et Sørensen-Dice sur masques connus."""
    a = np.zeros((10, 10), dtype=bool)
    b = np.zeros((10, 10), dtype=bool)
    a[2:6, 2:6] = True  # 16 cellules
    b[4:8, 2:6] = True  # 16 cellules, intersection = 8 cellules, union = 24 cellules

    scores = compute_spatial_metrics(a, b)
    assert abs(scores["iou"] - (8.0 / 24.0)) < 0.002
    assert abs(scores["dice"] - (16.0 / 32.0)) < 0.002
    assert scores["precision"] == 0.5
    assert scores["recall"] == 0.5

    # Vérification rastérisation d'un carré
    lats_1d = np.linspace(10.0, 0.0, 11)
    lons_1d = np.linspace(0.0, 10.0, 11)
    lons_g, lats_g = np.meshgrid(lons_1d, lats_1d)
    square = [[2.5, 2.5], [2.5, 7.5], [7.5, 7.5], [7.5, 2.5], [2.5, 2.5]]
    mask = rasterize_polygon_mask(lats_g, lons_g, square)
    assert int(np.sum(mask)) == 25  # 5x5 points intérieurs (3..7 x 3..7)


def test_historical_validation_run():
    """Vérifie le pipeline complet ERA5 + Simulation 2D + EFFIS/BDIFF -> IoU & Dice."""
    res = run_historical_validation("BDIFF-1989-13-01", random_seed=42)
    assert "scores" in res and "era5_weather" in res
    assert 0.0 <= res["scores"]["iou"] <= 1.0
    assert 0.0 <= res["scores"]["dice"] <= 1.0
    assert res["scores"]["simulated_area_ha"] > 0
    assert res["scores"]["reference_area_ha"] > 0
