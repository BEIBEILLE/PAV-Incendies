"""
gps_inspector.py - Module d'inspection et d'analyse chronologique de points GPS précis.
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 4 - Explicabilité Physique).

Responsabilité :
Ce module isole la gestion de la liste des points GPS inspectés, leur chronologie
évolutive et leur JUSTIFICATION PHYSIQUE DÉTAILLÉE (pourquoi le point a brûlé ou a été épargné).
"""

import uuid
from typing import Dict, List, Any, Optional
from fire_model import FireSimulation


class GPSInspector:
    """Gestionnaire des points d'inspection GPS avec justification explicite."""

    def __init__(self):
        self._points: Dict[str, Dict[str, Any]] = {}

    def add_point(
        self,
        lat: float,
        lon: float,
        simulation: Optional[FireSimulation] = None,
        custom_name: Optional[str] = None,
        at_step: Optional[int] = None
    ) -> Dict[str, Any]:
        """Ajoute ou analyse un nouveau point GPS avec son bilan biophysique."""
        point_id = str(uuid.uuid4())[:8]
        point_number = len(self._points) + 1
        name = custom_name or f"Point GPS #{point_number}"

        info = {
            "id": point_id,
            "name": name,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
        }

        if simulation is not None:
            details = simulation.inspect_point(lat, lon, at_step=at_step)
            info.update(details)
        else:
            info.update({
                "is_in_grid": False,
                "altitude_m": None,
                "terrain_name": "Non initialisé",
                "current_state_name": "En attente de simulation",
                "status_badge": "attente",
                "timeline_text": "Aucune simulation active sur cette zone. Cliquez sur 'Lancer la simulation'.",
                "justification_title": "En attente de calcul",
                "justification_detail": "Lancez la simulation pour obtenir le bilan thermique et l'explication physique.",
                "received_energy": 0.0,
                "slope_factor": 1.0,
            })

        self._points[point_id] = info
        return info

    def delete_point(self, point_id: str) -> bool:
        """Supprime un point d'inspection de la liste."""
        if point_id in self._points:
            del self._points[point_id]
            return True
        return False

    def clear(self) -> None:
        """Efface tous les points d'inspection."""
        self._points.clear()

    def get_all(
        self,
        simulation: Optional[FireSimulation] = None,
        at_step: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Retourne la liste des points avec leur état et leur justification actualisés au pas indiqué."""
        results = []
        for pid, pt in self._points.items():
            if simulation is not None:
                updated_details = simulation.inspect_point(pt["lat"], pt["lon"], at_step=at_step)
                pt.update(updated_details)
            results.append(pt)
        return results

    def get_point_by_coords(self, lat: float, lon: float, tolerance: float = 0.002) -> Optional[Dict[str, Any]]:
        """Recherche un point existant proche des coordonnées données."""
        for pt in self._points.values():
            if abs(pt["lat"] - lat) < tolerance and abs(pt["lon"] - lon) < tolerance:
                return pt
        return None
