"""
config.py - Configuration globale et paramètres de simulation du feu de forêt.
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 4 - Réalisme physique, BDIFF & Chatbot).

Ce fichier centralise l'ensemble des constantes, des paramètres biophysiques
des terrains, de la palette de couleurs, du fond unique OpenStreetMap avec ombrage du relief,
du cache local persistant et des paramètres de calibration basés sur BDIFF.
"""

import os
import math
from typing import Dict, Any, List

# ==============================================================================
# 1. RÉPERTOIRES ET FICHIERS LOCAUX
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

STATIONS_CACHE_FILE = os.path.join(DATA_DIR, "fire_stations_france.json")
HISTORICAL_FIRES_FILE = os.path.join(DATA_DIR, "historical_fires_france.json")

# ==============================================================================
# 2. TYPES DE TERRAIN (OCCUPATION DU SOL)
# ==============================================================================
TYPE_WATER: int = 0      # Eau / Lacs / Rivières / Réservoirs
TYPE_ROAD: int = 1       # Routes larges / Voies ferrées / Pare-feux minéraux
TYPE_URBAN: int = 2      # Ville / Bâti / Zones industrielles protégées
TYPE_FOREST: int = 3     # Forêt dense / Bois / Pinède / Végétation arborée
TYPE_GRASS: int = 4      # Champs / Prairies / Broussailles / Garrigue / Friches

TERRAIN_NAMES: Dict[int, str] = {
    TYPE_WATER: "Plan d'eau / Rivière",
    TYPE_ROAD: "Route / Barrière minérale",
    TYPE_URBAN: "Ville / Bâti",
    TYPE_FOREST: "Forêt / Espace boisé",
    TYPE_GRASS: "Champs / Prairies / Garrigue",
}

# ==============================================================================
# 3. ÉTATS DE L'AUTOMATE CELLULAIRE
# ==============================================================================
STATE_INTACT: int = 0         # Combustible intact (non brûlé)
STATE_BURNING: int = 1        # En feu (front actif de flammes intense)
STATE_BURNED: int = 2         # Brûlé / Cendres (incombustible)
STATE_SPARED: int = 3         # Îlot de végétation épargné / préservé dans le périmètre

STATE_NAMES: Dict[int, str] = {
    STATE_INTACT: "Intact",
    STATE_BURNING: "En feu (Actif)",
    STATE_BURNED: "Brûlé / Éteint",
    STATE_SPARED: "Îlot préservé (Épargné)",
}

# ==============================================================================
# 4. PROPRIÉTÉS BIOPHYSIQUES ET CALIBRATION EMPIRIQUE (BDIFF)
# ==============================================================================
# Calibré à partir de l'analyse statistique des feux réels français (BDIFF/Prométhée)
TERRAIN_PROPERTIES: Dict[int, Dict[str, Any]] = {
    TYPE_WATER: {
        "name": "Plan d'eau / Rivière",
        "flammable": False,
        "base_p_burn": 0.0,
        "fuel_load_t_ha": 0.0,
        "ignition_energy_threshold": 9999.0,
        "burn_duration_hours": 0.0,
        "is_barrier": True,
        "color_rgb": [52, 152, 219],
        "color_hex": "#3498db"
    },
    TYPE_ROAD: {
        "name": "Route / Barrière minérale",
        "flammable": False,
        "base_p_burn": 0.0,
        "fuel_load_t_ha": 0.0,
        "ignition_energy_threshold": 9999.0,
        "burn_duration_hours": 0.0,
        "is_barrier": True,
        "color_rgb": [128, 128, 128],
        "color_hex": "#808080"
    },
    TYPE_URBAN: {
        "name": "Ville / Bâti",
        "flammable": True,
        "base_p_burn": 0.08,             # Forte résistance, protection DFCI urbaine
        "fuel_load_t_ha": 12.0,
        "ignition_energy_threshold": 3.8, # Nécessite un apport d'énergie élevé
        "burn_duration_hours": 0.5,
        "is_barrier": False,
        "color_rgb": [214, 137, 163],
        "color_hex": "#d689a3"
    },
    TYPE_FOREST: {
        "name": "Forêt / Espace boisé",
        "flammable": True,
        "base_p_burn": 0.55,             # Calibré BDIFF : pinèdes & chênes méditerranéens
        "fuel_load_t_ha": 35.0,
        "ignition_energy_threshold": 1.1,
        "burn_duration_hours": 1.4,
        "is_barrier": False,
        "color_rgb": [34, 139, 34],
        "color_hex": "#228b22"
    },
    TYPE_GRASS: {
        "name": "Champs / Prairies / Garrigue",
        "flammable": True,
        "base_p_burn": 0.68,             # Propagation rapide en combustible fin
        "fuel_load_t_ha": 8.0,
        "ignition_energy_threshold": 0.75,
        "burn_duration_hours": 0.4,
        "is_barrier": False,
        "color_rgb": [174, 213, 129],
        "color_hex": "#aed581"
    },
}

# ==============================================================================
# 5. COULEURS POUR LA VISUALISATION DU FEU (RGBA) - FIN DE L'EFFET « TOUT NOIR »
# ==============================================================================
# Teintes nuancées avec semi-transparence pour préserver la lisibilité de la carte,
# des routes, des cours d'eau et de l'estompage topographique.
COLOR_BURNING_RGBA: List[int] = [238, 82, 34, 230]      # Rouge incandescent / flammes
COLOR_BURNING_LOW_RGBA: List[int] = [243, 156, 18, 210]  # Combustion modérée / lisières
COLOR_BURNED_RGBA: List[int] = [53, 59, 72, 165]         # Anthracite cendreux semi-transparent (non opaque)
COLOR_SPARED_RGBA: List[int] = [46, 204, 113, 140]       # Îlot épargné (vert forêt préservé)
COLOR_TRANSPARENT_RGBA: List[int] = [0, 0, 0, 0]

# ==============================================================================
# 6. PARAMÈTRES PHYSIQUES DE RELIEF ET PROPAGATION
# ==============================================================================
SLOPE_UPHILL_FACTOR: float = 3.5      # Accélération convective en montée
SLOPE_DOWNHILL_FACTOR: float = 2.0    # Freinage très fort en descente (flammes éloignées du combustible)
MAX_SLOPE_MULTIPLIER: float = 4.2
MIN_SLOPE_MULTIPLIER: float = 0.12    # Réduction drastique sur forte contre-pente descendante

# Seuil de probabilité de rétention d'îlots intacts (calibré BDIFF : ~18-25% d'îlots préservés)
SPARED_ISLAND_PROBABILITY: float = 0.18

# Facteur d'atténuation journalière (cycle d'humidité nocturne et lutte SDIS calibré BDIFF)
DAILY_CONTAINMENT_ATTENUATION: float = 0.76
MAX_GRID_CELLS: int = 380               # Emprise maximale 38 km x 38 km (144 400 ha)

# ==============================================================================
# 7. RÉSOLUTION SPATIALE FIXE (100 m) & GESTION MULTI-JOURS (JUSQU'À 10 JOURS)
# ==============================================================================
FIXED_CELL_SIZE_METERS: float = 100.0   # 1 cellule = 1.0 hectare
FIXED_TIME_STEP_MINUTES: float = 10.0   # 10 minutes par pas de calcul (6 pas / heure)
MAX_SIMULATION_HOURS: float = 240.0     # 10 jours maximum (240 heures)
MIN_SIMULATION_HOURS: float = 1.0       # 1 heure minimum

INITIAL_GRID_CELLS: int = 80            # Grille initiale 80x80 cellules (8 km x 8 km)
GRID_EXPANSION_MARGIN_CELLS: int = 5    # Marge de bord déclenchant l'expansion
GRID_EXPANSION_PADDING_CELLS: int = 35  # Cellules ajoutées dynamiquement (3.5 km)

# ==============================================================================
# 8. CARTE PRINCIPALE OPENSTREETMAP UNIQUE & RELIEF
# ==============================================================================
OSM_TILE_URL: str = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTRIBUTION: str = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

# Surcouche d'ombrage du relief (Hillshade RGE ALTI® IGN) superposée en transparence
IGN_WMTS_HILLSHADE_URL: str = (
    "https://data.geopf.fr/wmts?"
    "SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&"
    "LAYER=IGNF_ELEVATION.ELEVATIONGRIDCOVERAGE.SHADOW&STYLE=normal&"
    "FORMAT=image/png&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}"
)

# Endpoints IGN WMS et Altimétrie
IGN_WMS_URL: str = "https://data.geopf.fr/wms-r/wms"
IGN_WMS_LAYER: str = "GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2"
IGN_ALTI_URL: str = "https://data.geopf.fr/altimetrie/1.0/calcul/alti/rest/elevation.json"
IGN_ALTI_RESOURCE: str = "ign_rge_alti_wld"

# Limites strictes de navigation : France métropolitaine et Corse
FRANCE_BOUNDS = {
    "min_lat": 41.2,
    "min_lon": -5.5,
    "max_lat": 51.3,
    "max_lon": 9.8
}
FRANCE_MAP_BOUNDS = [[41.0, -5.8], [51.5, 10.0]]
FRANCE_MIN_ZOOM: int = 6
DEFAULT_FRANCE_CENTER = [46.5, 2.3]

# ==============================================================================
# 9. CONFIGURATION DU SERVEUR WEB
# ==============================================================================
SERVER_HOST: str = "127.0.0.1"
SERVER_PORT: int = 5000
