"""
simulation_history.py - Historique persistant de toutes les simulations réalisées.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Enregistre automatiquement sur disque (`data/simulations_history.json`) chaque simulation
réalisée (métadonnées, météo, télémétrie, synthèse BDIFF, emprise et image finale) afin
de permettre aux opérateurs SDIS de consulter, comparer, recharger sur la carte ou supprimer
les simulations passées.
"""

import os
import json
import uuid
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional

import config

logger = logging.getLogger("simulation_history")

HISTORY_FILE = os.path.join(config.DATA_DIR, "simulations_history.json")
MAX_STORED_SIMULATIONS = 100


class SimulationHistoryManager:
    """Gestionnaire persistant de l'historique des simulations réalisées."""

    def __init__(self, history_file: str = HISTORY_FILE):
        self.history_file = history_file
        self._records: List[Dict[str, Any]] = self._load_from_disk()

    def _load_from_disk(self) -> List[Dict[str, Any]]:
        if not os.path.exists(self.history_file):
            return []
        try:
            with open(self.history_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning(f"Lecture historique simulations impossible ({exc}).")
            return []

    def _save_to_disk(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.history_file), exist_ok=True)
            with open(self.history_file, "w", encoding="utf-8") as f:
                json.dump(self._records[:MAX_STORED_SIMULATIONS], f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.error(f"Sauvegarde historique impossible ({exc}).")

    def record_simulation(
        self,
        lat: float,
        lon: float,
        duration_hours: float,
        weather_used: Dict[str, Any],
        metrics: Dict[str, Any],
        explanation: Dict[str, Any],
        bbox: Dict[str, float],
        final_overlay: str,
        terrain_stats: Dict[str, float],
        elevation_stats: Dict[str, float],
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Enregistre une nouvelle simulation en tête de l'historique et persiste sur disque."""
        sim_id = f"SIM-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{str(uuid.uuid4())[:4].upper()}"
        entry = {
            "id": sim_id,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "label": label or f"Simulation ({lat:.3f}° N, {lon:.3f}° E)",
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "duration_hours": round(float(duration_hours), 1),
            "weather": weather_used,
            "burned_area_ha": round(float(metrics.get("burned_area_ha", 0.0)), 1),
            "spread_rate_m_h": round(float(metrics.get("spread_rate_m_h", 0.0)), 1),
            "active_front_cells": int(metrics.get("active_front_cells", 0)),
            "spared_cells": int(metrics.get("spared_cells", 0)),
            "elapsed_str": metrics.get("elapsed_time_str", f"{int(duration_hours)}h"),
            "bdiff_coherence": explanation.get("bdiff_coherence", ""),
            "bdforet_dominant_essence": explanation.get("bdforet_dominant_essence", "Forêt mixte"),
            "summary_text": explanation.get("summary_text", ""),
            "bbox": bbox,
            "final_overlay": final_overlay,
            "terrain_stats": terrain_stats,
            "elevation_stats": elevation_stats,
        }
        self._records.insert(0, entry)
        if len(self._records) > MAX_STORED_SIMULATIONS:
            self._records = self._records[:MAX_STORED_SIMULATIONS]
        self._save_to_disk()
        return entry

    def list_simulations(self, include_overlays: bool = False) -> List[Dict[str, Any]]:
        """Liste toutes les simulations réalisées (sans l'image base64 lourde par défaut)."""
        if include_overlays:
            return list(self._records)
        return [
            {k: v for k, v in rec.items() if k != "final_overlay"}
            for rec in self._records
        ]

    def get_simulation(self, sim_id: str) -> Optional[Dict[str, Any]]:
        """Récupère une simulation complète (avec son image overlay) par son identifiant."""
        for rec in self._records:
            if rec.get("id") == sim_id:
                return rec
        return None

    def delete_simulation(self, sim_id: str) -> bool:
        """Supprime une simulation de l'historique."""
        before = len(self._records)
        self._records = [r for r in self._records if r.get("id") != sim_id]
        if len(self._records) < before:
            self._save_to_disk()
            return True
        return False

    def clear(self) -> None:
        """Vide l'historique complet."""
        self._records.clear()
        self._save_to_disk()
