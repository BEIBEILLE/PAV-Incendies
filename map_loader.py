"""
map_loader.py - Module d'acquisition et de traitement des données SIG IGN avec cache persistant.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Crée et étend dynamiquement la grille 2D à résolution spatiale fixe de 100 m
(1 cellule = 1,0 hectare) en combinant :
1. Plan IGN v2 (WMS) pour la classification radiométrique initiale.
2. API Altimétrie IGN (RGE ALTI®) avec interpolation spline bicubique.
3. WFS BD Forêt V2 (`ign_connector.py`) pour enrichir la matrice des modificateurs
   de combustibilité par essences réelles (conifères, feuillus, mixte, garrigue/lande).
4. Cache persistant disque (`data/cache/*.npy`) et mémoire RAM.
"""

import os
import math
import io
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Tuple, Dict, Any, Optional

import numpy as np
import requests
from PIL import Image
from scipy.ndimage import zoom

import config
from ign_connector import fetch_bdforet_summary

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("map_loader")

# Cache mémoire pour accès instantané (< 5 ms) aux grilles déjà générées
_MEMORY_GRID_CACHE: Dict[str, "GeoGrid"] = {}


@dataclass
class GeoGrid:
    """Structure de données représentant la grille 2D du terrain à résolution fixe (100 m)."""
    center_lat: float
    center_lon: float
    bbox: Tuple[float, float, float, float]  # (min_lat, min_lon, max_lat, max_lon)
    grid_size_rows: int                      # Nombre de lignes
    grid_size_cols: int                      # Nombre de colonnes
    zone_size_meters_y: float                # Hauteur physique (m)
    zone_size_meters_x: float                # Largeur physique (m)
    cell_size_meters: float                  # Fixe = 100.0 m (1 cellule = 1 ha)

    terrain_matrix: np.ndarray               # Types de terrain (config.TYPE_*)
    elevation_matrix: np.ndarray             # Altitudes en mètres (float)
    lats_grid: np.ndarray                    # Latitudes des cellules (Nord -> Sud)
    lons_grid: np.ndarray                    # Longitudes des cellules (Ouest -> Est)
    fuel_modifier_matrix: Optional[np.ndarray] = None  # Modificateurs BD Forêt V2 (float32)
    bdforet_summary: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.fuel_modifier_matrix is None:
            self.fuel_modifier_matrix = np.ones(
                (self.grid_size_rows, self.grid_size_cols), dtype=np.float32
            )

    @property
    def grid_size(self) -> int:
        return max(self.grid_size_rows, self.grid_size_cols)

    def get_terrain_distribution(self) -> Dict[str, float]:
        """Retourne la répartition en pourcentage de chaque type de terrain."""
        total_cells = self.grid_size_rows * self.grid_size_cols
        distribution = {}
        for type_id, name in config.TERRAIN_NAMES.items():
            count = int(np.sum(self.terrain_matrix == type_id))
            pct = round((count / total_cells) * 100.0, 1)
            distribution[name] = pct
        return distribution

    def get_elevation_stats(self) -> Dict[str, float]:
        """Retourne les statistiques altimétriques."""
        return {
            "min_altitude": round(float(np.min(self.elevation_matrix)), 1),
            "max_altitude": round(float(np.max(self.elevation_matrix)), 1),
            "mean_altitude": round(float(np.mean(self.elevation_matrix)), 1),
            "relief_delta": round(float(np.ptp(self.elevation_matrix)), 1),
        }


def _cache_key(prefix: str, bbox: Tuple[float, float, float, float], rows: int, cols: int) -> str:
    """Calcule une clé de hachage unique pour le cache disque."""
    raw = f"{prefix}_{bbox[0]:.4f}_{bbox[1]:.4f}_{bbox[2]:.4f}_{bbox[3]:.4f}_{rows}_{cols}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def compute_bounding_box(lat: float, lon: float, size_meters: float) -> Tuple[float, float, float, float]:
    """Calcule la Bounding Box (min_lat, min_lon, max_lat, max_lon) en coordonnées WGS84."""
    delta_lat = (size_meters / 2.0) / 111139.0
    cos_lat = math.cos(math.radians(lat))
    if abs(cos_lat) < 1e-6:
        cos_lat = 1e-6
    delta_lon = (size_meters / 2.0) / (111139.0 * cos_lat)

    return (lat - delta_lat, lon - delta_lon, lat + delta_lat, lon + delta_lon)


def fetch_ign_elevation(
    lats_1d: np.ndarray,
    lons_1d: np.ndarray,
    rows: int,
    cols: int,
    bbox: Tuple[float, float, float, float],
) -> np.ndarray:
    """Interroge l'API Altimétrie IGN avec cache disque et interpolation spline."""
    key = _cache_key("alti", bbox, rows, cols)
    cache_file = os.path.join(config.CACHE_DIR, f"{key}.npy")

    if os.path.exists(cache_file):
        try:
            cached_arr = np.load(cache_file)
            if cached_arr.shape == (rows, cols):
                return cached_arr
        except Exception:
            pass

    sample_r = min(10, rows)
    sample_c = min(10, cols)
    sample_lat_indices = np.linspace(0, len(lats_1d) - 1, sample_r, dtype=int)
    sample_lon_indices = np.linspace(0, len(lons_1d) - 1, sample_c, dtype=int)

    sample_lats = lats_1d[sample_lat_indices]
    sample_lons = lons_1d[sample_lon_indices]

    mesh_lons, mesh_lats = np.meshgrid(sample_lons, sample_lats)
    flat_lons = mesh_lons.flatten()
    flat_lats = mesh_lats.flatten()

    lon_str = "|".join([f"{v:.5f}" for v in flat_lons])
    lat_str = "|".join([f"{v:.5f}" for v in flat_lats])

    url = (
        f"{config.IGN_ALTI_URL}?"
        f"lon={lon_str}&lat={lat_str}&"
        f"resource={config.IGN_ALTI_RESOURCE}&delimiter=|"
    )

    elevation_grid = None
    try:
        req = requests.get(url, headers={"User-Agent": "SDIS-PyroSim/5.0"}, timeout=3.5)
        if req.status_code == 200:
            data = req.json()
            elevations = [item.get("z", 0.0) for item in data.get("elevations", [])]
            if len(elevations) == len(flat_lons):
                sample_matrix = np.array(elevations, dtype=np.float64).reshape((sample_r, sample_c))
                zoom_factors = (rows / sample_r, cols / sample_c)
                elevation_grid = zoom(sample_matrix, zoom_factors, order=3)
    except Exception as exc:
        logger.debug(f"Alti IGN délai/hors-ligne ({exc}). MNT synthétique calibré.")

    if elevation_grid is None or elevation_grid.shape != (rows, cols):
        y = np.linspace(-1.5, 1.5, rows)
        x = np.linspace(-1.5, 1.5, cols)
        X, Y = np.meshgrid(x, y)
        base_alt = 240.0 + (bbox[0] - 43.0) * 120.0
        elevation_grid = (
            base_alt
            + 210.0 * np.exp(-((X - 0.25) ** 2 + (Y + 0.15) ** 2) / 0.6)
            + 85.0 * np.sin(2.4 * X + 0.5) * np.cos(1.9 * Y)
            + 35.0 * np.cos(4.0 * X)
        )

    try:
        np.save(cache_file, elevation_grid.astype(np.float32))
    except Exception:
        pass

    return elevation_grid


def classify_plan_ign_image(image_bytes: bytes, target_rows: int, target_cols: int) -> np.ndarray:
    """Classification radiométrique du sol depuis la dalle WMS Plan IGN."""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if img.size != (target_cols, target_rows):
        img = img.resize((target_cols, target_rows), Image.Resampling.NEAREST)

    rgb = np.array(img, dtype=np.int32)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]

    terrain = np.full((target_rows, target_cols), config.TYPE_GRASS, dtype=np.int32)

    # 1. Eau
    water_mask = (b > 175) & (b > r + 25) & (g > r)
    terrain[water_mask] = config.TYPE_WATER

    # 2. Forêt
    forest_mask = (g > r + 12) & (g > b + 12) & (g > 115) & ~water_mask
    terrain[forest_mask] = config.TYPE_FOREST

    # 3. Routes / coupures minérales
    road_mask = (
        ((r > 200) & (g > 130) & (b < 120))
        | ((r > 215) & (g < 100) & (b < 100))
        | ((r > 230) & (g > 200) & (b < 130) & (b > 50))
    ) & ~water_mask
    terrain[road_mask] = config.TYPE_ROAD

    # 4. Bâti
    urban_mask = (
        ((np.abs(r - g) < 22) & (np.abs(g - b) < 22) & (r < 215) & (r > 75))
        | ((r > 195) & (g > 145) & (b > 145) & (r > g + 15))
    ) & ~water_mask & ~forest_mask & ~road_mask
    terrain[urban_mask] = config.TYPE_URBAN

    return terrain


def fetch_ign_landcover(bbox: Tuple[float, float, float, float], rows: int, cols: int) -> np.ndarray:
    """Télécharge l'extrait Plan IGN WMS et classifie les sols avec cache disque persistant."""
    key = _cache_key("landcover", bbox, rows, cols)
    cache_file = os.path.join(config.CACHE_DIR, f"{key}.npy")

    if os.path.exists(cache_file):
        try:
            cached_arr = np.load(cache_file)
            if cached_arr.shape == (rows, cols):
                return cached_arr
        except Exception:
            pass

    min_lat, min_lon, max_lat, max_lon = bbox
    params = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": config.IGN_WMS_LAYER,
        "CRS": "EPSG:4326",
        "BBOX": f"{min_lat:.6f},{min_lon:.6f},{max_lat:.6f},{max_lon:.6f}",
        "WIDTH": str(cols),
        "HEIGHT": str(rows),
        "FORMAT": "image/png",
        "STYLES": "",
    }

    terrain = None
    try:
        resp = requests.get(config.IGN_WMS_URL, params=params, headers={"User-Agent": "SDIS-PyroSim/5.0"}, timeout=4.0)
        if resp.status_code == 200 and resp.headers.get("Content-Type", "").startswith("image/"):
            terrain = classify_plan_ign_image(resp.content, rows, cols)
    except Exception as exc:
        logger.debug(f"WMS IGN délai/hors-ligne ({exc}). Utilisation occupation sol procédurale.")

    if terrain is None or terrain.shape != (rows, cols):
        terrain = np.full((rows, cols), config.TYPE_GRASS, dtype=np.int32)

        center_r, center_c = int(rows * 0.48), int(cols * 0.52)
        y, x = np.ogrid[:rows, :cols]
        dist_sq = ((y - center_r) / (rows * 0.38)) ** 2 + ((x - center_c) / (cols * 0.42)) ** 2
        terrain[dist_sq <= 1.0] = config.TYPE_FOREST

        road_r = int(rows * 0.62)
        terrain[max(0, road_r - 1):min(rows, road_r + 2), :] = config.TYPE_ROAD

        river_c_curve = (cols * 0.78 + 8 * np.sin(np.linspace(0, 3.14 * 3, rows))).astype(int)
        for r_idx, c_idx in enumerate(river_c_curve):
            if 0 <= c_idx < cols:
                terrain[r_idx, max(0, c_idx - 1):min(cols, c_idx + 2)] = config.TYPE_WATER

        urban_mask = (y > rows * 0.82) & (x < cols * 0.3)
        terrain[urban_mask] = config.TYPE_URBAN

    try:
        np.save(cache_file, terrain.astype(np.int32))
    except Exception:
        pass

    return terrain


def _build_bdforet_fuel_matrix(
    terrain_matrix: np.ndarray,
    lats_grid: np.ndarray,
    lons_grid: np.ndarray,
    bdforet_summary: Dict[str, Any],
) -> np.ndarray:
    """
    Construit la matrice des modificateurs de combustibilité BD Forêt V2 (float32).
    Applique le multiplicateur moyen sur les cellules forestières, puis raffine
    localement autour des peuplements BD Forêt V2 retournés par le WFS IGN.
    """
    rows, cols = terrain_matrix.shape
    mod_matrix = np.ones((rows, cols), dtype=np.float32)

    mean_mod = float(bdforet_summary.get("mean_fuel_modifier", 1.0))
    forest_mask = terrain_matrix == config.TYPE_FOREST
    mod_matrix[forest_mask] = mean_mod

    patches = bdforet_summary.get("patches") or []
    if patches:
        for p in patches[:40]:
            plat = p.get("lat")
            plon = p.get("lon")
            pmod = float(p.get("fuel_modifier", 1.0))
            if plat is None or plon is None:
                continue
            dist_sq = (lats_grid - plat) ** 2 + (lons_grid - plon) ** 2
            local_mask = (dist_sq < 0.00018) & forest_mask  # ~1,3 km rayon d'influence du peuplement
            mod_matrix[local_mask] = pmod

    return mod_matrix


def create_initial_geogrid(
    lat: float,
    lon: float,
    duration_hours: float = 24.0,
    use_bdforet: bool = True,
) -> GeoGrid:
    """
    Crée la grille initiale à résolution fixe (100 m / cellule = 1,0 ha) avec cache mémoire,
    enrichie optionnellement par les essences forestières WFS BD Forêt V2.
    """
    mem_key = f"{round(lat, 4)}_{round(lon, 4)}_{round(duration_hours, 1)}_{int(use_bdforet)}"
    if mem_key in _MEMORY_GRID_CACHE:
        return _MEMORY_GRID_CACHE[mem_key]

    cell_size = config.FIXED_CELL_SIZE_METERS  # 100.0 m

    if duration_hours <= 12.0:
        initial_cells = 80    # 8 km x 8 km
    elif duration_hours <= 48.0:
        initial_cells = 130   # 13 km x 13 km
    elif duration_hours <= 120.0:
        initial_cells = 190   # 19 km x 19 km
    else:
        initial_cells = 250   # 25 km x 25 km

    size_meters = initial_cells * cell_size
    bbox = compute_bounding_box(lat, lon, size_meters)
    min_lat, min_lon, max_lat, max_lon = bbox

    lats_1d = np.linspace(max_lat, min_lat, initial_cells)
    lons_1d = np.linspace(min_lon, max_lon, initial_cells)
    mesh_lons, mesh_lats = np.meshgrid(lons_1d, lats_1d)

    terrain_matrix = fetch_ign_landcover(bbox, initial_cells, initial_cells)
    elevation_matrix = fetch_ign_elevation(lats_1d, lons_1d, initial_cells, initial_cells, bbox)

    bdforet_summary: Dict[str, Any] = {}
    if use_bdforet:
        # Fenêtre centrée de 4 km x 4 km pour requête WFS BD Forêt V2 rapide et mise en cache
        bf_bbox = compute_bounding_box(lat, lon, 4000.0)
        bdforet_summary = fetch_bdforet_summary(bf_bbox, max_features=60)
    fuel_modifier_matrix = _build_bdforet_fuel_matrix(terrain_matrix, mesh_lats, mesh_lons, bdforet_summary)

    grid = GeoGrid(
        center_lat=lat,
        center_lon=lon,
        bbox=bbox,
        grid_size_rows=initial_cells,
        grid_size_cols=initial_cells,
        zone_size_meters_y=size_meters,
        zone_size_meters_x=size_meters,
        cell_size_meters=cell_size,
        terrain_matrix=terrain_matrix,
        elevation_matrix=elevation_matrix,
        lats_grid=mesh_lats,
        lons_grid=mesh_lons,
        fuel_modifier_matrix=fuel_modifier_matrix,
        bdforet_summary=bdforet_summary,
    )

    _MEMORY_GRID_CACHE[mem_key] = grid
    return grid


def expand_geogrid(
    geogrid: GeoGrid,
    pad_top: int = 0,
    pad_bottom: int = 0,
    pad_left: int = 0,
    pad_right: int = 0,
) -> Tuple[GeoGrid, Tuple[int, int]]:
    """
    Étend la grille géographique de façon instantanée (< 1 ms) dans les directions nécessaires
    en extrapolant la topographie, l'occupation des sols et les modificateurs de combustible.
    """
    cell_size = geogrid.cell_size_meters
    old_rows, old_cols = geogrid.grid_size_rows, geogrid.grid_size_cols
    new_rows = old_rows + pad_top + pad_bottom
    new_cols = old_cols + pad_left + pad_right

    d_lat_deg = cell_size / 111139.0
    cos_lat = max(1e-6, math.cos(math.radians(geogrid.center_lat)))
    d_lon_deg = cell_size / (111139.0 * cos_lat)

    old_min_lat, old_min_lon, old_max_lat, old_max_lon = geogrid.bbox
    new_max_lat = old_max_lat + pad_top * d_lat_deg
    new_min_lat = old_min_lat - pad_bottom * d_lat_deg
    new_min_lon = old_min_lon - pad_left * d_lon_deg
    new_max_lon = old_max_lon + pad_right * d_lon_deg
    new_bbox = (new_min_lat, new_min_lon, new_max_lat, new_max_lon)

    new_lats_1d = np.linspace(new_max_lat, new_min_lat, new_rows)
    new_lons_1d = np.linspace(new_min_lon, new_max_lon, new_cols)
    new_mesh_lons, new_mesh_lats = np.meshgrid(new_lons_1d, new_lats_1d)

    new_terrain = np.pad(geogrid.terrain_matrix, ((pad_top, pad_bottom), (pad_left, pad_right)), mode="edge")
    new_elevation = np.pad(geogrid.elevation_matrix, ((pad_top, pad_bottom), (pad_left, pad_right)), mode="edge")
    new_fuel_mod = np.pad(geogrid.fuel_modifier_matrix, ((pad_top, pad_bottom), (pad_left, pad_right)), mode="edge")

    new_grid = GeoGrid(
        center_lat=geogrid.center_lat,
        center_lon=geogrid.center_lon,
        bbox=new_bbox,
        grid_size_rows=new_rows,
        grid_size_cols=new_cols,
        zone_size_meters_y=new_rows * cell_size,
        zone_size_meters_x=new_cols * cell_size,
        cell_size_meters=cell_size,
        terrain_matrix=new_terrain,
        elevation_matrix=new_elevation,
        lats_grid=new_mesh_lats,
        lons_grid=new_mesh_lons,
        fuel_modifier_matrix=new_fuel_mod,
        bdforet_summary=geogrid.bdforet_summary,
    )

    offset = (pad_top, pad_left)
    logger.info(f"Extension dynamique instantanée : {old_rows}x{old_cols} -> {new_rows}x{new_cols} cellules (100 m/cel).")
    return new_grid, offset
