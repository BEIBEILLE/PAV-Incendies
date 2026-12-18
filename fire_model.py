"""
fire_model.py - Moteur de simulation de propagation physique 2D calibré BDIFF + Interventions SDIS.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Logique physique rigoureuse :
1. Vitesse de propagation de base calme (vent nul, terrain plat) réaliste (~150–600 ha / 24h)
   et accélération monotone avec le vent (panache elliptique étiré dans le lit du vent +
   sautes de brandons sous vent fort >= 35 km/h), sans explosion artificielle en pinède plane.
2. Couplage Vent × Pente (RGE ALTI) × Essences BD Forêt V2 × Humidité/Précipitations (Open-Meteo).
3. Support natif des interventions planifiées des casernes SDIS :
   - Déploiement d'une ligne d'arrêt hydraulique (`STATE_CONTAINED`) au point cible et à l'heure
     exacte d'arrivée de chaque caserne (principale ou renfort à T+3h, T+6h...).
   - Extraction géométrique du front à un instant `T+Xh` (`get_front_target_at_hour`) pour cibler
     automatiquement la tête de feu, le flanc gauche, le flanc droit ou l'arrière du sinistre.
4. Explicabilité causale complète par point GPS (incluant la protection par les secours SDIS).
"""

import math
import io
import base64
from dataclasses import dataclass
from typing import Dict, Any, List, Tuple, Optional

import numpy as np
from PIL import Image

import config
from map_loader import GeoGrid, expand_geogrid
from historical_data import (
    get_empirical_calibration,
    predict_bdiff_expected_surface,
    find_historical_analogues,
)


@dataclass
class SimulationMetrics:
    """Indicateurs opérationnels SDIS."""
    step: int
    time_step_minutes: float
    elapsed_time_minutes: float
    elapsed_time_str: str
    burned_area_ha: float
    active_front_cells: int
    burned_cells: int
    spared_cells: int
    contained_cells: int
    intact_cells: int
    is_extinguished: bool
    spread_rate_m_h: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step": self.step,
            "time_step_minutes": self.time_step_minutes,
            "elapsed_time_minutes": self.elapsed_time_minutes,
            "elapsed_time_str": self.elapsed_time_str,
            "burned_area_ha": round(self.burned_area_ha, 1),
            "active_front_cells": self.active_front_cells,
            "burned_cells": self.burned_cells,
            "spared_cells": self.spared_cells,
            "contained_cells": self.contained_cells,
            "intact_cells": self.intact_cells,
            "is_extinguished": self.is_extinguished,
            "spread_rate_m_h": round(self.spread_rate_m_h, 1),
        }


def format_duration_str(minutes: float) -> str:
    """Formate une durée en 'Xj Yh Zmin' ou 'Yh Zmin'."""
    total_hours = minutes / 60.0
    days = int(total_hours // 24)
    hours = int(total_hours % 24)
    mins = int(minutes % 60)

    if days > 0:
        return f"{days}j {hours:02d}h {mins:02d}min"
    return f"{hours:02d}h {mins:02d}min"


class FireSimulation:
    """
    Automate cellulaire biophysique 2D calibré sur tous les incendies historiques BDIFF,
    avec propagation elliptique sous vent, sautes de brandons et interventions SDIS planifiées.
    """

    # Voisinage de Moore : (dr, dc, dist_factor, nom_origine, ux_east, uy_north)
    NEIGHBORS: List[Tuple[int, int, float, str, float, float]] = [
        (-1, 0, 1.0, "Sud", 0.0, 1.0),
        (1, 0, 1.0, "Nord", 0.0, -1.0),
        (0, -1, 1.0, "Est", -1.0, 0.0),
        (0, 1, 1.0, "Ouest", 1.0, 0.0),
        (-1, -1, math.sqrt(2), "Sud-Est", -1.0 / math.sqrt(2), 1.0 / math.sqrt(2)),
        (-1, 1, math.sqrt(2), "Sud-Ouest", 1.0 / math.sqrt(2), 1.0 / math.sqrt(2)),
        (1, -1, math.sqrt(2), "Nord-Est", -1.0 / math.sqrt(2), -1.0 / math.sqrt(2)),
        (1, 1, math.sqrt(2), "Nord-Ouest", 1.0 / math.sqrt(2), -1.0 / math.sqrt(2)),
    ]

    def __init__(
        self,
        geogrid: GeoGrid,
        start_lat: float,
        start_lon: float,
        time_step_minutes: float = config.FIXED_TIME_STEP_MINUTES,
        wind_speed_kmh: float = 0.0,
        wind_direction_deg: float = 315.0,
        humidity_pct: float = 38.0,
        precipitation_mm_h: float = 0.0,
        random_seed: Optional[int] = None,
        interventions: Optional[List[Dict[str, Any]]] = None,
    ):
        self.geogrid = geogrid
        self.rows = geogrid.grid_size_rows
        self.cols = geogrid.grid_size_cols
        self.cell_size_m = geogrid.cell_size_meters  # 100.0 m (1 ha)
        self.cell_area_ha = 1.0
        self.time_step_minutes = time_step_minutes

        # Paramètres météorologiques explicites
        self.wind_speed_kmh = max(0.0, float(wind_speed_kmh))
        self.wind_direction_deg = float(wind_direction_deg) % 360.0
        self.humidity_pct = max(5.0, min(100.0, float(humidity_pct)))
        self.precipitation_mm_h = max(0.0, float(precipitation_mm_h))

        # Vecteur unitaire de direction VERS laquelle souffle le vent (provenance + 180°)
        wind_to_rad = math.radians((self.wind_direction_deg + 180.0) % 360.0)
        self.wind_vec_east = math.sin(wind_to_rad)
        self.wind_vec_north = math.cos(wind_to_rad)

        # Facteurs météo (humidité combustible fin + extinction par précipitations)
        self.humidity_factor = max(0.28, min(1.35, 1.40 - 0.011 * self.humidity_pct))
        self.rain_factor = math.exp(-0.65 * self.precipitation_mm_h)
        self.meteo_multiplier = self.humidity_factor * self.rain_factor

        # Calibration empirique BDIFF
        self.calibration = get_empirical_calibration()
        bdiff_ref = max(250.0, min(650.0, float(self.calibration.get("mean_spread_rate_m_h", 400.0))))
        # Échelle calme volontairement modérée (~0,055/pas) pour que le vent joue un vrai rôle accélérateur
        self._bdiff_step_scale = (bdiff_ref / 400.0) * 0.058 * (self.time_step_minutes / 10.0)
        self._spared_prob = max(0.08, min(0.20, float(self.calibration.get("mean_spared_pct", 19.5)) / 100.0 * 0.65))

        # Facteur directionnel de vent (monotone et elliptique : vent fort accélère tête ET flancs)
        self._neighbor_wind_factors: List[float] = [
            self._compute_wind_factor_for_vec(ux, uy) for (_, _, _, _, ux, uy) in self.NEIGHBORS
        ]

        # Interventions SDIS planifiées (caserne principale + renforts à T+Xh)
        self.interventions: List[Dict[str, Any]] = []
        for itv in (interventions or []):
            entry = dict(itv)
            entry["_applied"] = False
            self.interventions.append(entry)

        self.rng = np.random.default_rng(random_seed)

        self.start_lat = start_lat
        self.start_lon = start_lon
        self.start_row, self.start_col = self._find_closest_cell(start_lat, start_lon)

        # Matrices d'état de l'automate cellulaire
        self.state_matrix = np.full((self.rows, self.cols), config.STATE_INTACT, dtype=np.int8)
        self.burn_duration_matrix = np.zeros((self.rows, self.cols), dtype=np.float32)
        self.ignition_step_matrix = np.full((self.rows, self.cols), -1, dtype=np.int32)
        self.extinction_step_matrix = np.full((self.rows, self.cols), -1, dtype=np.int32)

        # Matrices d'explicabilité physique
        self.source_direction_matrix = np.full((self.rows, self.cols), "", dtype=object)
        self.received_energy_matrix = np.zeros((self.rows, self.cols), dtype=np.float32)
        self.slope_factor_matrix = np.ones((self.rows, self.cols), dtype=np.float32)
        self.wind_factor_matrix = np.ones((self.rows, self.cols), dtype=np.float32)
        self.justification_code_matrix = np.full((self.rows, self.cols), "NON_ATTEINT", dtype=object)

        self.step_count: int = 0
        self.keyframes: List[Dict[str, Any]] = []

        self._ignite_start_cell()
        self._record_keyframe()

    def _compute_wind_factor_for_vec(self, ux_east: float, uy_north: float) -> float:
        """
        Modèle elliptique de vent (Rothermel / Richards) :
        - Tête de feu (cos > 0) : forte accélération exponentielle dans le lit du vent (jusqu'à x5,8).
        - Flancs (cos ≈ 0) : légère augmentation par turbulence convective (+15 à +45 %).
        - Feu de recul (cos < 0) : freinage modéré (x0,40 à x0,85) sans tuer la surface globale.
        Garantit une croissance monotone stricte : calme < modéré < vent fort.
        """
        if self.wind_speed_kmh <= 1.0:
            return 1.0
        cos_align = ux_east * self.wind_vec_east + uy_north * self.wind_vec_north
        if cos_align >= 0.0:
            return min(5.8, math.exp(0.038 * self.wind_speed_kmh * (0.30 + 0.70 * cos_align)))
        # Légère poussée sur flancs proches, freinage en vrai contre-vent
        return max(0.38, math.exp(0.015 * self.wind_speed_kmh * cos_align))

    def _find_closest_cell(self, lat: float, lon: float) -> Tuple[int, int]:
        dist_sq = (self.geogrid.lats_grid - lat) ** 2 + (self.geogrid.lons_grid - lon) ** 2
        row, col = np.unravel_index(np.argmin(dist_sq), dist_sq.shape)
        return int(row), int(col)

    def is_inside_grid(self, lat: float, lon: float) -> bool:
        min_lat, min_lon, max_lat, max_lon = self.geogrid.bbox
        return (min_lat <= lat <= max_lat) and (min_lon <= lon <= max_lon)

    def _ignite_start_cell(self) -> None:
        """
        Allume le foyer initial sur la cellule combustible la plus proche (rayon jusqu'à 1,2 km)
        et amorce un noyau d'éclosion réaliste (jusqu'à 3 cellules contiguës) afin d'éviter
        une extinction artificielle à T+1h.
        """
        r, c = self.start_row, self.start_col
        terrain_type = self.geogrid.terrain_matrix[r, c]

        if not config.TERRAIN_PROPERTIES[terrain_type]["flammable"]:
            best_dist = float("inf")
            best_coord = (r, c)
            for dr in range(-12, 13):
                for dc in range(-12, 13):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < self.rows and 0 <= nc < self.cols:
                        if config.TERRAIN_PROPERTIES[self.geogrid.terrain_matrix[nr, nc]]["flammable"]:
                            d = dr * dr + dc * dc
                            if d < best_dist:
                                best_dist = d
                                best_coord = (nr, nc)
            r, c = best_coord
            self.start_row, self.start_col = r, c

        seed_cells = [(r, c)]
        if self.precipitation_mm_h < 3.0:
            for dr, dc in [(0, 1), (1, 0), (-1, 0), (0, -1)]:
                nr, nc = r + dr, c + dc
                if 0 <= nr < self.rows and 0 <= nc < self.cols:
                    if config.TERRAIN_PROPERTIES[self.geogrid.terrain_matrix[nr, nc]]["flammable"]:
                        seed_cells.append((nr, nc))
                        if len(seed_cells) >= 3:
                            break

        for sr, sc in seed_cells:
            self.state_matrix[sr, sc] = config.STATE_BURNING
            self.burn_duration_matrix[sr, sc] = 0.0
            self.ignition_step_matrix[sr, sc] = 0
            self.source_direction_matrix[sr, sc] = "Point initial du foyer"
            self.justification_code_matrix[sr, sc] = "DEPART_INITIAL"
            self.received_energy_matrix[sr, sc] = 5.0

    def _apply_scheduled_interventions(self) -> None:
        """
        Déploie les lignes d'arrêt hydrauliques des casernes SDIS dès que l'horloge
        atteint leur heure d'arrivée (`arrival_min`).
        """
        elapsed_min = self.step_count * self.time_step_minutes
        for itv in self.interventions:
            if itv.get("_applied"):
                continue
            arrival_min = float(itv.get("arrival_min", 0.0))
            if elapsed_min < arrival_min:
                continue

            t_lat = float(itv.get("target_lat", self.start_lat))
            t_lon = float(itv.get("target_lon", self.start_lon))
            if not self.is_inside_grid(t_lat, t_lon):
                itv["_applied"] = True
                continue

            tr, tc = self._find_closest_cell(t_lat, t_lon)
            station_label = itv.get("station_name", "Secours SDIS")
            # Longueur de la ligne d'établissement / pare-feu humide (en cellules de 100 m)
            half_len = int(itv.get("barrier_half_cells", 3))
            # Ligne orientée perpendiculairement à la direction du vent pour couper la progression
            perp_r = self.wind_vec_east     # (dx, dy) -> perpendiculaire (-dy, dx) en indices (row=-y, col=+x)
            perp_c = self.wind_vec_north
            norm = max(1e-6, math.hypot(perp_r, perp_c))
            perp_r /= norm
            perp_c /= norm

            for k in range(-half_len, half_len + 1):
                for thick in (-1, 0, 1):
                    cr = int(round(tr + k * perp_r + thick * (-self.wind_vec_north)))
                    cc = int(round(tc + k * perp_c + thick * self.wind_vec_east))
                    if 0 <= cr < self.rows and 0 <= cc < self.cols:
                        if self.state_matrix[cr, cc] in (config.STATE_INTACT, config.STATE_BURNING):
                            if self.state_matrix[cr, cc] == config.STATE_BURNING:
                                self.extinction_step_matrix[cr, cc] = self.step_count
                            self.state_matrix[cr, cc] = config.STATE_CONTAINED
                            self.justification_code_matrix[cr, cc] = f"INTERVENTION_SECOURS:{station_label}"
            itv["_applied"] = True

    def get_front_target_at_hour(self, target_hour: float, strategy: str = "head") -> Dict[str, Any]:
        """
        Retourne les coordonnées GPS optimales du front de feu à `T + target_hour` selon
        la stratégie tactique choisie :
        - 'start'       : point de départ initial
        - 'head'        : tête de feu la plus avancée dans le lit du vent à T+Xh
        - 'flank_left'  : flanc gauche du front à T+Xh
        - 'flank_right' : flanc droit du front à T+Xh
        - 'rear'        : lisière arrière (au vent) à T+Xh
        """
        if strategy == "start":
            return {"lat": round(self.start_lat, 5), "lon": round(self.start_lon, 5), "strategy": "start"}

        target_step = max(0, int(round((target_hour * 60.0) / self.time_step_minutes)))
        # Cellules actives (ou récemment allumées) à target_step
        active_at_t = (self.ignition_step_matrix >= 0) & (self.ignition_step_matrix <= target_step) & (
            (self.extinction_step_matrix < 0) | (self.extinction_step_matrix >= target_step)
        )
        pts = np.argwhere(active_at_t)
        if len(pts) == 0:
            # Si le front s'est éteint avant target_step, prendre le périmètre brûlé jusqu'à target_step
            burned_at_t = (self.ignition_step_matrix >= 0) & (self.ignition_step_matrix <= target_step)
            pts = np.argwhere(burned_at_t)

        if len(pts) == 0:
            return {"lat": round(self.start_lat, 5), "lon": round(self.start_lon, 5), "strategy": strategy}

        # Projection des cellules du front sur les axes vent (u_along) et flanc (u_perp)
        # En indices grille : dr = -(dy_north), dc = +(dx_east)
        d_east = (pts[:, 1] - self.start_col).astype(np.float64)
        d_north = (self.start_row - pts[:, 0]).astype(np.float64)

        along = d_east * self.wind_vec_east + d_north * self.wind_vec_north
        # Flanc gauche = rotation +90° du vecteur vent (-wy, wx) en (east, north)
        left_perp = d_east * (-self.wind_vec_north) + d_north * self.wind_vec_east

        if strategy == "head":
            idx = int(np.argmax(along))
        elif strategy == "rear":
            idx = int(np.argmin(along))
        elif strategy == "flank_left":
            idx = int(np.argmax(left_perp))
        elif strategy == "flank_right":
            idx = int(np.argmin(left_perp))
        else:
            idx = int(np.argmax(along))

        tr, tc = int(pts[idx, 0]), int(pts[idx, 1])
        return {
            "lat": round(float(self.geogrid.lats_grid[tr, tc]), 5),
            "lon": round(float(self.geogrid.lons_grid[tr, tc]), 5),
            "strategy": strategy,
            "at_hour": round(float(target_hour), 1),
        }

    def _check_and_expand_grid_if_needed(self) -> None:
        """Étend dynamiquement la grille si le front approche des bords (plafonné à MAX_GRID_CELLS)."""
        burning_indices = np.argwhere(self.state_matrix == config.STATE_BURNING)
        if len(burning_indices) == 0:
            return

        min_r = np.min(burning_indices[:, 0])
        max_r = np.max(burning_indices[:, 0])
        min_c = np.min(burning_indices[:, 1])
        max_c = np.max(burning_indices[:, 1])

        margin = config.GRID_EXPANSION_MARGIN_CELLS
        padding = config.GRID_EXPANSION_PADDING_CELLS

        pad_top = padding if min_r < margin and self.rows < config.MAX_GRID_CELLS else 0
        pad_bottom = padding if (self.rows - 1 - max_r) < margin and self.rows < config.MAX_GRID_CELLS else 0
        pad_left = padding if min_c < margin and self.cols < config.MAX_GRID_CELLS else 0
        pad_right = padding if (self.cols - 1 - max_c) < margin and self.cols < config.MAX_GRID_CELLS else 0

        if pad_top > 0 or pad_bottom > 0 or pad_left > 0 or pad_right > 0:
            new_geogrid, _ = expand_geogrid(
                self.geogrid,
                pad_top=pad_top,
                pad_bottom=pad_bottom,
                pad_left=pad_left,
                pad_right=pad_right,
            )
            pad_spec = ((pad_top, pad_bottom), (pad_left, pad_right))
            self.state_matrix = np.pad(self.state_matrix, pad_spec, constant_values=config.STATE_INTACT)
            self.burn_duration_matrix = np.pad(self.burn_duration_matrix, pad_spec, constant_values=0.0)
            self.ignition_step_matrix = np.pad(self.ignition_step_matrix, pad_spec, constant_values=-1)
            self.extinction_step_matrix = np.pad(self.extinction_step_matrix, pad_spec, constant_values=-1)
            self.received_energy_matrix = np.pad(self.received_energy_matrix, pad_spec, constant_values=0.0)
            self.slope_factor_matrix = np.pad(self.slope_factor_matrix, pad_spec, constant_values=1.0)
            self.wind_factor_matrix = np.pad(self.wind_factor_matrix, pad_spec, constant_values=1.0)
            self.source_direction_matrix = np.pad(self.source_direction_matrix, pad_spec, constant_values="")
            self.justification_code_matrix = np.pad(self.justification_code_matrix, pad_spec, constant_values="NON_ATTEINT")

            self.geogrid = new_geogrid
            self.rows = new_geogrid.grid_size_rows
            self.cols = new_geogrid.grid_size_cols
            self.start_row += pad_top
            self.start_col += pad_left

    def compute_slope_factor(self, r_src: int, c_src: int, r_tgt: int, c_tgt: int, dist_factor: float) -> float:
        """Calcule le coefficient d'accélération/freinage lié à la pente topographique."""
        z_src = self.geogrid.elevation_matrix[r_src, c_src]
        z_tgt = self.geogrid.elevation_matrix[r_tgt, c_tgt]
        delta_z = z_tgt - z_src
        physical_dist = self.cell_size_m * dist_factor
        slope = delta_z / max(1.0, physical_dist)

        if slope >= 0.0:
            factor = math.exp(config.SLOPE_UPHILL_FACTOR * slope)
            return min(config.MAX_SLOPE_MULTIPLIER, factor)
        factor = math.exp(config.SLOPE_DOWNHILL_FACTOR * slope)
        return max(config.MIN_SLOPE_MULTIPLIER, factor)

    def step(self) -> SimulationMetrics:
        """Avance la simulation d'un pas de temps (10 minutes)."""
        self.step_count += 1
        dt_hours = self.time_step_minutes / 60.0

        self._check_and_expand_grid_if_needed()
        if self.interventions:
            self._apply_scheduled_interventions()

        new_state = self.state_matrix.copy()
        new_burn_duration = self.burn_duration_matrix.copy()

        # 1. Combustion et extinction (accélérée par la pluie)
        rain_ext_accel = 1.0 + 0.90 * self.precipitation_mm_h
        burning_indices = np.argwhere(self.state_matrix == config.STATE_BURNING)
        for r, c in burning_indices:
            new_burn_duration[r, c] += dt_hours * rain_ext_accel
            terrain_type = self.geogrid.terrain_matrix[r, c]
            base_dur = config.TERRAIN_PROPERTIES[terrain_type]["burn_duration_hours"]
            max_duration_h = max(1.5, base_dur * 1.25)

            if new_burn_duration[r, c] >= max_duration_h:
                new_state[r, c] = config.STATE_BURNED
                self.extinction_step_matrix[r, c] = self.step_count

        # 2. Flux thermique incident saturé (Vent × Pente × BD Forêt V2 × Météo)
        candidate_fluxes: Dict[Tuple[int, int], List[float]] = {}
        candidate_source: Dict[Tuple[int, int], Tuple[int, int, str, float, float]] = {}

        elapsed_hours = self.step_count * dt_hours
        day_index = elapsed_hours / 24.0
        hour_of_day = (14.0 + elapsed_hours) % 24.0
        if hour_of_day < 7.0 or hour_of_day >= 22.0:
            diurnal_factor = 0.72
        elif 13.0 <= hour_of_day <= 19.0:
            diurnal_factor = 1.12
        else:
            diurnal_factor = 0.94
        time_decay = max(0.55, math.pow(0.92, day_index)) * diurnal_factor

        fuel_mod_mat = self.geogrid.fuel_modifier_matrix
        spotting_candidates: List[Tuple[int, int, float]] = []
        wind_step_r = int(round(-2.0 * self.wind_vec_north))
        wind_step_c = int(round(2.0 * self.wind_vec_east))

        for r, c in burning_indices:
            src_terrain = self.geogrid.terrain_matrix[r, c]
            src_props = config.TERRAIN_PROPERTIES[src_terrain]
            src_fuel_load = src_props["fuel_load_t_ha"]
            src_bdforet_mod = float(fuel_mod_mat[r, c]) if fuel_mod_mat is not None else 1.0
            reaction_intensity = src_props["base_p_burn"] * math.sqrt(max(1.0, src_fuel_load)) * 0.98

            for idx_n, (dr, dc, dist_factor, dir_name, _, _) in enumerate(self.NEIGHBORS):
                nr, nc = r + dr, c + dc
                if 0 <= nr < self.rows and 0 <= nc < self.cols:
                    if self.state_matrix[nr, nc] == config.STATE_INTACT:
                        tgt_terrain = self.geogrid.terrain_matrix[nr, nc]
                        tgt_props = config.TERRAIN_PROPERTIES[tgt_terrain]

                        if not tgt_props["flammable"]:
                            if tgt_terrain == config.TYPE_WATER:
                                self.justification_code_matrix[nr, nc] = "BARRIERE_EAU"
                            elif tgt_terrain == config.TYPE_ROAD:
                                self.justification_code_matrix[nr, nc] = "BARRIERE_ROUTE"
                            continue

                        dist_weight = 1.0 / dist_factor
                        slope_weight = self.compute_slope_factor(r, c, nr, nc, dist_factor)
                        wind_weight = self._neighbor_wind_factors[idx_n]
                        tgt_bdforet_mod = float(fuel_mod_mat[nr, nc]) if fuel_mod_mat is not None else 1.0
                        bdforet_pair_mod = math.sqrt(max(0.5, src_bdforet_mod * tgt_bdforet_mod))

                        energy_transmitted = (
                            reaction_intensity
                            * dist_weight
                            * slope_weight
                            * wind_weight
                            * bdforet_pair_mod
                            * self.meteo_multiplier
                            * time_decay
                        )

                        coord = (nr, nc)
                        if coord not in candidate_fluxes:
                            candidate_fluxes[coord] = []
                        candidate_fluxes[coord].append(energy_transmitted)

                        combined_boost = slope_weight * wind_weight
                        if coord not in candidate_source or combined_boost > (
                            candidate_source[coord][3] * candidate_source[coord][4]
                        ):
                            candidate_source[coord] = (r, c, dir_name, slope_weight, wind_weight)

            # Sautes de brandons réalistes sous vent fort (>= 35 km/h) dans le lit du vent
            if self.wind_speed_kmh >= 35.0 and self.precipitation_mm_h < 1.0:
                sr2, sc2 = r + wind_step_r, c + wind_step_c
                if 0 <= sr2 < self.rows and 0 <= sc2 < self.cols and self.state_matrix[sr2, sc2] == config.STATE_INTACT:
                    if config.TERRAIN_PROPERTIES[self.geogrid.terrain_matrix[sr2, sc2]]["flammable"]:
                        p_spot = min(0.18, 0.0028 * (self.wind_speed_kmh - 30.0) * self.meteo_multiplier)
                        spotting_candidates.append((sr2, sc2, p_spot))

        # 3. Évaluation du seuil d'allumage calibré BDIFF
        total_impacted_so_far = int(np.sum((self.state_matrix == config.STATE_BURNING) | (self.state_matrix == config.STATE_BURNED)))
        allow_spared = (self.step_count >= 12) and (total_impacted_so_far >= 18)

        for (nr, nc), fluxes in candidate_fluxes.items():
            max_flux = max(fluxes)
            extra_flux = sum(fluxes) - max_flux
            effective_energy = max_flux + 0.18 * extra_flux

            tgt_terrain = self.geogrid.terrain_matrix[nr, nc]
            tgt_props = config.TERRAIN_PROPERTIES[tgt_terrain]
            threshold = tgt_props["ignition_energy_threshold"]

            self.received_energy_matrix[nr, nc] = max(float(self.received_energy_matrix[nr, nc]), float(effective_energy))
            src_r, src_c, dir_name, slope_w, wind_w = candidate_source[(nr, nc)]
            self.slope_factor_matrix[nr, nc] = float(slope_w)
            self.wind_factor_matrix[nr, nc] = float(wind_w)

            if effective_energy >= threshold:
                # Non-cap précoce pour que le vent fort (50+ km/h) accélère réellement plus que le calme (0 km/h)
                energy_ratio = min(9.5, effective_energy / threshold)
                p_ignition = min(0.86, 1.0 - math.exp(-self._bdiff_step_scale * tgt_props["base_p_burn"] * (energy_ratio ** 1.25)))

                if allow_spared and len(fluxes) == 1 and energy_ratio < 1.65 and self.rng.random() < (self._spared_prob * 0.45):
                    new_state[nr, nc] = config.STATE_SPARED
                    self.justification_code_matrix[nr, nc] = "ILOT_EPARGNE"
                elif self.rng.random() < p_ignition:
                    new_state[nr, nc] = config.STATE_BURNING
                    new_burn_duration[nr, nc] = 0.0
                    self.ignition_step_matrix[nr, nc] = self.step_count
                    self.source_direction_matrix[nr, nc] = f"Depuis le {dir_name}"
                    self.justification_code_matrix[nr, nc] = "EN_COMBUSTION"
                else:
                    self.justification_code_matrix[nr, nc] = "RESISTANCE_COMBUSTIBLE"
            else:
                if self.precipitation_mm_h >= 2.0:
                    self.justification_code_matrix[nr, nc] = "EXTINCTION_PLUIE"
                elif slope_w < 0.35:
                    self.justification_code_matrix[nr, nc] = "CONTRE_PENTE_DESCENDANTE"
                elif wind_w < 0.55:
                    self.justification_code_matrix[nr, nc] = "CONTRE_VENT"
                else:
                    self.justification_code_matrix[nr, nc] = "ENERGIE_INSUFFISANTE"

        # 4. Sautes de brandons sous vent fort
        for sr2, sc2, p_spot in spotting_candidates:
            if new_state[sr2, sc2] == config.STATE_INTACT and self.rng.random() < p_spot:
                new_state[sr2, sc2] = config.STATE_BURNING
                new_burn_duration[sr2, sc2] = 0.0
                self.ignition_step_matrix[sr2, sc2] = self.step_count
                self.source_direction_matrix[sr2, sc2] = "Saute de brandons sous vent fort"
                self.justification_code_matrix[sr2, sc2] = "EN_COMBUSTION"

        self.state_matrix = new_state
        self.burn_duration_matrix = new_burn_duration
        return self.get_metrics()

    def _record_keyframe(self) -> None:
        """Enregistre un keyframe avec l'emprise géographique correspondante."""
        metrics = self.get_metrics()
        overlay_b64 = self.rgba_to_base64_png(self.get_fire_overlay_rgba())
        min_lat, min_lon, max_lat, max_lon = self.geogrid.bbox

        self.keyframes.append({
            "step": self.step_count,
            "elapsed_minutes": metrics.elapsed_time_minutes,
            "elapsed_hours": round(metrics.elapsed_time_minutes / 60.0, 2),
            "elapsed_str": metrics.elapsed_time_str,
            "burned_area_ha": metrics.burned_area_ha,
            "active_front_cells": metrics.active_front_cells,
            "burned_cells": metrics.burned_cells,
            "spared_cells": metrics.spared_cells,
            "contained_cells": metrics.contained_cells,
            "spread_rate_m_h": metrics.spread_rate_m_h,
            "bbox": {
                "min_lat": min_lat,
                "min_lon": min_lon,
                "max_lat": max_lat,
                "max_lon": max_lon,
            },
            "fire_overlay": overlay_b64,
        })

    def run_multi_day_simulation(self, duration_hours: float, max_keyframes: int = 60) -> List[Dict[str, Any]]:
        """
        Exécute la simulation complète sur TOUTE la durée demandée (1h à 240h / 10 jours).
        """
        total_steps = int(math.ceil((duration_hours * 60.0) / self.time_step_minutes))
        keyframe_interval = max(1, total_steps // max_keyframes)

        for step_i in range(1, total_steps + 1):
            metrics = self.step()
            if step_i % keyframe_interval == 0 or step_i == total_steps or metrics.is_extinguished:
                self._record_keyframe()
            if metrics.is_extinguished:
                if self.step_count < total_steps:
                    self.step_count = total_steps
                    self._record_keyframe()
                break

        return self.keyframes

    def inspect_point(self, lat: float, lon: float, at_step: Optional[int] = None) -> Dict[str, Any]:
        """Interroge la chronologie complète et génère la JUSTIFICATION PHYSIQUE DÉTAILLÉE."""
        inside = self.is_inside_grid(lat, lon)
        if not inside:
            return {
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "is_in_grid": False,
                "altitude_m": None,
                "terrain_name": "Inconnu (hors zone)",
                "current_state_name": "Hors zone de calcul",
                "status_badge": "hors_zone",
                "timeline_text": "Ce point est situé en dehors de l'emprise calculée pour cette simulation.",
                "justification_title": "Position hors zone",
                "justification_detail": "Les calculs biophysiques n'ont pas atteint cette coordonnée géographique.",
            }

        r, c = self._find_closest_cell(lat, lon)
        terrain_type = int(self.geogrid.terrain_matrix[r, c])
        terrain_name = config.TERRAIN_NAMES.get(terrain_type, "Inconnu")
        altitude_m = round(float(self.geogrid.elevation_matrix[r, c]), 1)

        ign_step = int(self.ignition_step_matrix[r, c])
        ext_step = int(self.extinction_step_matrix[r, c])
        dt = self.time_step_minutes

        eval_step = self.step_count if at_step is None else at_step
        current_time_min = eval_step * dt

        energy = float(self.received_energy_matrix[r, c])
        slope_factor = float(self.slope_factor_matrix[r, c])
        wind_factor = float(self.wind_factor_matrix[r, c])
        direction = str(self.source_direction_matrix[r, c])
        code = str(self.justification_code_matrix[r, c])

        if code.startswith("INTERVENTION_SECOURS"):
            state_name = "Contenu par les secours SDIS"
            status_badge = "sain"
        elif ign_step < 0 or eval_step < ign_step:
            state_name = "Îlot de végétation préservé" if code == "ILOT_EPARGNE" else "Intact (Non atteint)"
            status_badge = "sain"
        elif ext_step >= 0 and eval_step >= ext_step:
            state_name = "Brûlé / Éteint (Cendres)"
            status_badge = "brule"
        else:
            state_name = "En feu (Front actif)"
            status_badge = "en_feu"

        if code.startswith("INTERVENTION_SECOURS"):
            st_name = code.split(":", 1)[1] if ":" in code else "Secours SDIS"
            timeline_text = f"Zone défendue / ligne d'arrêt hydraulique établie par {st_name}."
        elif ign_step < 0:
            timeline_text = f"Zone restée intacte jusqu'à T+{format_duration_str(current_time_min)}."
        else:
            t_ign_min = ign_step * dt
            t_ign_str = format_duration_str(t_ign_min)
            if ext_step >= 0:
                t_ext_min = ext_step * dt
                t_ext_str = format_duration_str(t_ext_min)
                comb_duration = max(dt, t_ext_min - t_ign_min)
                timeline_text = (
                    f"Intact jusqu'à T+{t_ign_str} ➔ Allumage à T+{t_ign_str} "
                    f"➔ Combustion ({format_duration_str(comb_duration)}) ➔ Éteint à T+{t_ext_str}."
                )
            else:
                timeline_text = f"Intact jusqu'à T+{t_ign_str} ➔ Allumage à T+{t_ign_str} ➔ Actuellement en combustion active."

        if code.startswith("INTERVENTION_SECOURS"):
            st_name = code.split(":", 1)[1] if ":" in code else "les sapeurs-pompiers"
            justif_title = "Zone protégée par l'intervention des secours SDIS"
            justif_detail = (
                f"Les moyens engagés de {st_name} ont établi une ligne d'arrêt hydraulique sur ce secteur, "
                "refroidissant le combustible et stoppant localement l'avancée du front de flammes."
            )
        elif ign_step >= 0 and eval_step >= ign_step:
            slope_pct = int(round((slope_factor - 1.0) * 100))
            slope_info = f"accélération en montée de +{slope_pct}%" if slope_pct > 0 else "effet de pente neutre ou favorable"
            wind_info = (
                f", poussé par un vent de {self.wind_speed_kmh:.0f} km/h (facteur x{wind_factor:.2f})"
                if self.wind_speed_kmh > 1.0
                else ""
            )
            justif_title = "Combustion avérée par dépassement du seuil thermique"
            justif_detail = (
                f"Ce point a pris feu à T+{format_duration_str(ign_step * dt)} {direction}. "
                f"Type de combustible : {terrain_name} (charge {config.TERRAIN_PROPERTIES[terrain_type]['fuel_load_t_ha']} t/ha). "
                f"Le flux radiatif reçu ({energy:.2f} MW/m²) a excédé le seuil d'allumage "
                f"({config.TERRAIN_PROPERTIES[terrain_type]['ignition_energy_threshold']:.2f} MW/m²), "
                f"renforcé par {slope_info}{wind_info}."
            )
        else:
            if terrain_type == config.TYPE_WATER:
                justif_title = "Barrière naturelle aquatique incombustible"
                justif_detail = f"Plan d'eau ou cours d'eau ({terrain_name}) bloquant le front au sol."
            elif terrain_type == config.TYPE_ROAD:
                justif_title = "Coupure minérale incombustible (Route / Pare-feu)"
                justif_detail = f"Infrastructure routière ou barrière minérale ({terrain_name}) stoppant la propagation."
            elif terrain_type == config.TYPE_URBAN:
                justif_title = "Zone bâtie et protégée"
                justif_detail = f"Secteur urbain à seuil d'allumage élevé (3.8 MW/m² ; énergie reçue {energy:.2f} MW/m²)."
            elif code == "EXTINCTION_PLUIE":
                justif_title = "Freinage et extinction par précipitations"
                justif_detail = f"Précipitations ({self.precipitation_mm_h:.1f} mm/h) abaissant le flux thermique sous le seuil."
            elif code == "ILOT_EPARGNE":
                justif_title = "Îlot de végétation préservé"
                justif_detail = f"Secteur ({terrain_name}) préservé par discontinuité locale (conforme BDIFF)."
            elif code == "CONTRE_PENTE_DESCENDANTE":
                justif_title = "Arrêt par contre-pente descendante abrupte"
                justif_detail = f"Pente descendante raide divisant le flux thermique par {1.0 / max(0.1, slope_factor):.1f}."
            elif code == "CONTRE_VENT":
                justif_title = "Freinage en propagation contre le vent"
                justif_detail = f"Vent de {self.wind_speed_kmh:.0f} km/h opposé à l'avancée (facteur x{wind_factor:.2f})."
            elif energy > 0.1:
                justif_title = "Énergie radiative insuffisante"
                justif_detail = (
                    f"Flux reçu ({energy:.2f} MW/m²) inférieur au seuil critique "
                    f"({config.TERRAIN_PROPERTIES[terrain_type]['ignition_energy_threshold']:.2f} MW/m²)."
                )
            else:
                justif_title = "Zone hors d'atteinte du front de flammes"
                justif_detail = f"Front arrêté en amont avant d'atteindre ce secteur en {format_duration_str(current_time_min)}."

        return {
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "row": r,
            "col": c,
            "is_in_grid": True,
            "altitude_m": altitude_m,
            "terrain_type": terrain_type,
            "terrain_name": terrain_name,
            "current_state_name": state_name,
            "status_badge": status_badge,
            "ignition_time_str": format_duration_str(ign_step * dt) if ign_step >= 0 else None,
            "extinction_time_str": format_duration_str(ext_step * dt) if ext_step >= 0 else None,
            "timeline_text": timeline_text,
            "justification_title": justif_title,
            "justification_detail": justif_detail,
            "received_energy": round(energy, 2),
            "slope_factor": round(slope_factor, 2),
            "wind_factor": round(wind_factor, 2),
        }

    def get_metrics(self) -> SimulationMetrics:
        burning_count = int(np.sum(self.state_matrix == config.STATE_BURNING))
        burned_count = int(np.sum(self.state_matrix == config.STATE_BURNED))
        spared_count = int(np.sum(self.state_matrix == config.STATE_SPARED))
        contained_count = int(np.sum(self.state_matrix == config.STATE_CONTAINED))
        intact_count = int(np.sum(self.state_matrix == config.STATE_INTACT))
        total_impacted = burning_count + burned_count

        elapsed_minutes = self.step_count * self.time_step_minutes
        elapsed_hours = max(0.1, elapsed_minutes / 60.0)

        burned_area_m2 = total_impacted * (self.cell_size_m ** 2)
        equivalent_radius_m = math.sqrt(burned_area_m2 / math.pi) if burned_area_m2 > 0 else 0.0
        spread_rate_m_h = equivalent_radius_m / elapsed_hours

        return SimulationMetrics(
            step=self.step_count,
            time_step_minutes=self.time_step_minutes,
            elapsed_time_minutes=elapsed_minutes,
            elapsed_time_str=format_duration_str(elapsed_minutes),
            burned_area_ha=float(total_impacted * self.cell_area_ha),
            active_front_cells=burning_count,
            burned_cells=burned_count,
            spared_cells=spared_count,
            contained_cells=contained_count,
            intact_cells=intact_count,
            is_extinguished=(burning_count == 0 and total_impacted > 0),
            spread_rate_m_h=spread_rate_m_h,
        )

    def get_global_explanation(self) -> Dict[str, Any]:
        """Produit la synthèse globale et la vérification de cohérence face à TOUS les feux BDIFF."""
        metrics = self.get_metrics()
        spared_pct = round((metrics.spared_cells / max(1, metrics.burned_cells + metrics.spared_cells)) * 100.0, 1)

        road_halts = int(np.sum(self.justification_code_matrix == "BARRIERE_ROUTE"))
        water_halts = int(np.sum(self.justification_code_matrix == "BARRIERE_EAU"))
        slope_halts = int(np.sum(self.justification_code_matrix == "CONTRE_PENTE_DESCENDANTE"))
        wind_halts = int(np.sum(self.justification_code_matrix == "CONTRE_VENT"))

        elapsed_h = max(0.5, metrics.elapsed_time_minutes / 60.0)
        bdiff_envelope = predict_bdiff_expected_surface(elapsed_h)
        analogues = find_historical_analogues(metrics.burned_area_ha, elapsed_h, top_k=2)

        if bdiff_envelope["low_ha"] <= metrics.burned_area_ha <= bdiff_envelope["high_ha"]:
            coherence_label = "Cohérent avec l'enveloppe historique BDIFF"
        elif metrics.burned_area_ha < bdiff_envelope["low_ha"]:
            coherence_label = "Inférieur aux grands feux BDIFF (propagation contenue / météo favorable)"
        else:
            coherence_label = "Régime extrême (supérieur aux moyennes BDIFF)"

        bdiff_mean_rate = self.calibration.get("mean_spread_rate_m_h", 400.0)
        rate_ratio = metrics.spread_rate_m_h / max(1.0, bdiff_mean_rate)
        intensity_eval = "très virulente" if rate_ratio > 1.25 else ("modérée" if rate_ratio < 0.70 else "conforme aux régimes moyens")

        meteo_txt = (
            f" Vent {self.wind_speed_kmh:.0f} km/h (prov. {self.wind_direction_deg:.0f}°), "
            f"HR {self.humidity_pct:.0f}%, pluie {self.precipitation_mm_h:.1f} mm/h."
        )
        bf_essence = self.geogrid.bdforet_summary.get("dominant_essence", "Forêt mixte")
        itv_txt = f" Lignes d'arrêt secours SDIS : {metrics.contained_cells} ha traités." if metrics.contained_cells > 0 else ""
        analogue_txt = (
            f" Analogue historique BDIFF : {analogues[0]['name']} ({analogues[0]['burned_surface_ha']:.0f} ha en {analogues[0]['duration_hours']:.0f} h)."
            if analogues
            else ""
        )

        summary_text = (
            f"Simulation de {metrics.elapsed_time_str} : {metrics.burned_area_ha:.1f} ha parcourus "
            f"({metrics.spread_rate_m_h:.0f} m/h, intensité {intensity_eval} — {coherence_label}).{meteo_txt} "
            f"Essence BD Forêt V2 : {bf_essence}. "
            f"Obstacles : {road_halts} routes, {water_halts} plans d'eau, {slope_halts} contre-pentes, {wind_halts} freinages vent. "
            f"{metrics.spared_cells} îlots épargnés ({spared_pct}%).{itv_txt}{analogue_txt}"
        )

        return {
            "summary_text": summary_text,
            "burned_area_ha": metrics.burned_area_ha,
            "spread_rate_m_h": metrics.spread_rate_m_h,
            "intensity_eval": intensity_eval,
            "bdiff_coherence": coherence_label,
            "bdiff_expected_envelope_ha": bdiff_envelope,
            "historical_analogues": analogues,
            "spared_islands_pct": spared_pct,
            "contained_ha": float(metrics.contained_cells),
            "weather_used": {
                "wind_speed_kmh": self.wind_speed_kmh,
                "wind_direction_deg": self.wind_direction_deg,
                "humidity_pct": self.humidity_pct,
                "precipitation_mm_h": self.precipitation_mm_h,
            },
            "bdforet_dominant_essence": bf_essence,
            "barriers_encountered": {
                "roads": road_halts,
                "water_bodies": water_halts,
                "steep_downslopes": slope_halts,
                "headwind_blocks": wind_halts,
            },
        }

    def get_fire_overlay_rgba(self) -> np.ndarray:
        """Génère la nappe visuelle RGBA (flammes, cendres douces, îlots, lignes d'arrêt SDIS bleues)."""
        rgba = np.zeros((self.rows, self.cols, 4), dtype=np.uint8)
        rgba[self.state_matrix == config.STATE_BURNED] = config.COLOR_BURNED_RGBA
        rgba[self.state_matrix == config.STATE_SPARED] = config.COLOR_SPARED_RGBA
        rgba[self.state_matrix == config.STATE_BURNING] = config.COLOR_BURNING_RGBA
        rgba[self.state_matrix == config.STATE_CONTAINED] = config.COLOR_CONTAINED_RGBA
        rgba[self.geogrid.terrain_matrix == config.TYPE_WATER] = config.COLOR_TRANSPARENT_RGBA
        rgba[self.geogrid.terrain_matrix == config.TYPE_ROAD] = config.COLOR_TRANSPARENT_RGBA
        return rgba

    @staticmethod
    def rgba_to_base64_png(rgba_array: np.ndarray) -> str:
        img = Image.fromarray(rgba_array, mode="RGBA")
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{b64}"
