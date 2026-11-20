"""
chatbot.py - Assistant IA expert en incendies de forêt, retour d'expérience BDIFF et simulation SDIS.
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 4 - Chatbot IA).

Responsabilité :
Ce module autonome fournit un moteur conversationnel intelligent capable d'interagir
avec l'utilisateur sur :
1. Les incendies historiques réels en France (base BDIFF / Prométhée).
2. La télémétrie et le comportement physique de la simulation en cours.
3. Les zones à risques en France (massifs, végétations vulnérables, vents régionaux).
4. La justification en langage naturel de l'état d'un point GPS précis (brûlé vs épargné).
5. La doctrine opérationnelle des feux de forêts (DFCI, OLD, physique du feu).
"""

import re
import logging
from typing import Dict, Any, List, Optional, Tuple

import config
from historical_data import (
    load_historical_fires,
    search_historical_fires,
    get_historical_synthesis,
    get_department_risk_ranking,
    get_fire_by_id_or_name
)

logger = logging.getLogger("chatbot")


class FireChatbot:
    """Moteur conversationnel d'intelligence artificielle expert feux de forêt."""

    def __init__(self):
        self.history: List[Dict[str, str]] = []

    def extract_coordinates(self, text: str) -> Optional[Tuple[float, float]]:
        """Extrait d'éventuelles coordonnées GPS (lat, lon) d'un message utilisateur."""
        # Détection de motifs : 43.531, 5.612 ou 43.531 ; 5.612 ou 43.531 5.612
        pattern = r"([4-5]\d[\.,]\d{2,6})[^\d\w\.\-]+([-\+]?[0-1]?\d[\.,]\d{2,6})"
        match = re.search(pattern, text)
        if match:
            try:
                lat = float(match.group(1).replace(",", "."))
                lon = float(match.group(2).replace(",", "."))
                if config.FRANCE_BOUNDS["min_lat"] <= lat <= config.FRANCE_BOUNDS["max_lat"]:
                    return (lat, lon)
            except Exception:
                pass
        return None

    def answer_gps_justification(
        self,
        lat: float,
        lon: float,
        simulation: Any,
        at_step: Optional[int] = None
    ) -> str:
        """Produit une explication détaillée en langage naturel pour un point GPS."""
        if simulation is None:
            return (
                f"📍 **Analyse du point GPS ({lat:.4f}° N, {lon:.4f}° E)** :\n\n"
                f"Aucune simulation n'est actuellement chargée pour ce secteur. "
                f"Veuillez définir le point de départ de l'incendie sur la carte et cliquer sur **« Lancer la simulation »** "
                f"pour calculer les bilans thermiques et la propagation."
            )

        details = simulation.inspect_point(lat, lon, at_step=at_step)
        if not details.get("is_in_grid"):
            return (
                f"📍 **Analyse du point GPS ({lat:.4f}° N, {lon:.4f}° E)** :\n\n"
                f"Ce point se situe en dehors du périmètre calculé pour cette simulation. "
                f"Le front de flammes n'a pas atteint cette distance dans le temps imparti."
            )

        status_name = details.get("current_state_name", "Inconnu")
        terrain_name = details.get("terrain_name", "Inconnu")
        altitude = details.get("altitude_m")
        alt_str = f"{altitude} m" if altitude is not None else "non mesurée"
        timeline = details.get("timeline_text", "")
        justif_title = details.get("justification_title", "")
        justif_detail = details.get("justification_detail", "")
        energy = details.get("received_energy", 0.0)
        slope_factor = details.get("slope_factor", 1.0)

        response = (
            f"📍 **Diagnostic Biophysique du Point GPS ({lat:.4f}° N, {lon:.4f}° E)**\n\n"
            f"- **État au curseur temporel** : **{status_name}**\n"
            f"- **Type de terrain** : {terrain_name}\n"
            f"- **Altitude** : {alt_str}\n"
            f"- **Flux radiatif reçu** : `{energy:.2f} MW/m²` (Facteur de pente : `x{slope_factor:.2f}`)\n\n"
            f"⏱️ **Chronologie observée** :\n{timeline}\n\n"
            f"🧠 **Justification physique ({justif_title})** :\n{justif_detail}"
        )
        return response

    def answer_simulation_query(
        self,
        simulation: Any,
        geogrid: Any,
        stations: List[Dict[str, Any]]
    ) -> str:
        """Répond aux questions sur la simulation active."""
        if simulation is None:
            return (
                "ℹ️ **Aucune simulation active pour le moment.**\n\n"
                "Pour démarrer :\n"
                "1. Cliquez sur la carte pour positionner le départ de feu.\n"
                "2. Réglez la durée souhaitée (de 1h à 10 jours).\n"
                "3. Cliquez sur le bouton vert **« Lancer la simulation »**."
            )

        metrics = simulation.get_metrics()
        explanation = simulation.get_global_explanation()
        terrain_dist = geogrid.get_terrain_distribution() if geogrid else {}
        elev_stats = geogrid.get_elevation_stats() if geogrid else {}

        top_stations = stations[:3] if stations else []
        stations_txt = ""
        for s in top_stations:
            dist = s.get("distance_km")
            dist_txt = f" à **{dist} km**" if dist is not None else ""
            stations_txt += f"\n  - **{s['name']}** ({s.get('dept', '')}){dist_txt}"

        response = (
            f"📊 **Bilan Opérationnel de la Simulation en Cours** :\n\n"
            f"- **Durée simulée** : **{metrics.elapsed_time_str}** ({metrics.step} pas de 10 min)\n"
            f"- **Surface brûlée totale** : **{metrics.burned_area_ha:.1f} hectares** ({metrics.burned_cells} cellules)\n"
            f"- **Foyers actifs en combustion** : **{metrics.active_front_cells} cellules**\n"
            f"- **Îlots de végétation épargnés** : **{metrics.spared_cells} ha** ({explanation.get('spared_islands_pct', 0)}% du périmètre)\n"
            f"- **Vitesse moyenne de propagation** : **{metrics.spread_rate_m_h:.0f} m/h** ({explanation.get('intensity_eval')})\n\n"
            f"🏔️ **Topographie & Végétation locale** :\n"
            f"- Relief : Min {elev_stats.get('min_altitude', '--')}m / Max {elev_stats.get('max_altitude', '--')}m (Dénivelé : {elev_stats.get('relief_delta', '--')}m)\n"
            f"- Occupation des sols : Forêt ({terrain_dist.get('Forêt / Espace boisé', 0)}%), Prairies/Garrigue ({terrain_dist.get('Champs / Prairies / Garrigue', 0)}%)\n\n"
            f"🚒 **Casernes SDIS les plus proches** :{stations_txt}\n\n"
            f"🛡️ **Facteurs d'arrêt et de freinage observés** :\n{explanation.get('summary_text')}"
        )
        return response

    def answer_historical_query(self, query: str) -> str:
        """Interroge la base BDIFF sur les grands incendies français."""
        matches = search_historical_fires(query, max_results=3)
        if not matches:
            synthesis = get_historical_synthesis()
            top_depts = ", ".join([f"{d['name']} ({d['department']})" for d in synthesis['top_vulnerable_departments'][:4]])
            return (
                f"Je n'ai pas trouvé d'incendie historique correspondant exactement à « *{query}* » dans la base BDIFF intégrée.\n\n"
                f"📌 **Aperçu des données nationales BDIFF** :\n"
                f"- **{synthesis['total_fires_analyzed']} grands incendies majeurs** documentés (Landiras, Maures, Sainte-Victoire, Chiberta, etc.).\n"
                f"- **Surface moyenne** par grand sinistre : **{synthesis['avg_fire_surface_ha']:.0f} ha**.\n"
                f"- **Départements les plus touchés** : {top_depts}.\n"
                f"- Essayez par exemple : *« Parle-moi du feu de Landiras »*, *« Incendie des Maures 2021 »*, ou *« Quels sont les feux en Gironde ? »*."
            )

        resp = f"📚 **Données Historiques BDIFF / Prométhée** ({len(matches)} résultat(s) trouvé(s)) :\n\n"
        for f in matches:
            resp += (
                f"🔥 **{f['name']} ({f['year']})** - Réf: `{f['id']}`\n"
                f"- **Département** : {f['department_name']} ({f['department']}), région {f['region']}\n"
                f"- **Surface détruite** : **{f['burned_surface_ha']:,.0f} hectares** en **{f['duration_hours']:.0f} heures**\n"
                f"- **Végétation dominante** : {f['dominant_vegetation']}\n"
                f"- **Vitesse de propagation** : {f['spread_rate_m_h']:.0f} m/h (pointes à {f.get('max_spread_rate_m_h', '--')} m/h)\n"
                f"- **Météo lors du sinistre** : {f.get('weather', 'Non spécifiée')}\n"
                f"- **Facteurs d'arrêt naturel** : {f.get('natural_stop_factors', 'Lutte des pompiers')}\n"
                f"- **Îlots épargnés au cœur du feu** : **{f.get('spared_islands_pct', 0)}%** de végétation préservée\n\n"
            )
        return resp

    def answer_risk_zones_query(self) -> str:
        """Explique les zones à risques majeurs en France métropolitaine."""
        dept_ranking = get_department_risk_ranking()
        top_list = "\n".join([
            f"{i+1}. **{d['name']} ({d['department']})** : {d['total_surface_ha']:,.0f} ha cumulés (Ex: *{d['max_fire']}*)"
            for i, d in enumerate(dept_ranking[:6])
        ])

        return (
            "🗺️ **Cartographie des Zones à Risques d'Incendie en France Métropolitaine** :\n\n"
            "La vulnérabilité aux feux de forêt en France se concentre sur trois grands ensembles biogéographiques :\n\n"
            "1. **L'Arc Méditerranéen & la Corse (Zone Sud)** :\n"
            "   - *Massifs* : Massif des Maures, Esterel, Alpilles, Calanques, Luberon, Nebbio.\n"
            "   - *Vents violents* : Mistral (vallée du Rhône), Tramontane (Languedoc/Roussillon), Libeccio (Corse).\n"
            "   - *Combustible* : Pinède d'Alep, maquis et garrigue calcaire à inflammabilité critique dès que l'hygrométrie descend sous 20%.\n\n"
            "2. **Le Massif des Landes de Gascogne (Nouvelle-Aquitaine)** :\n"
            "   - *Particularités* : Plus grande forêt artificielle d'Europe (pin maritime). Sol sableux très drainant, tourbières fossiles susceptibles de couver en sous-sol (feux de tourbe comme à Landiras en 2022).\n\n"
            "3. **L'Arrière-pays Occitan et Cévenol** :\n"
            "   - *Particularités* : Relief très escarpé (gorges du Tarn, garrigues de l'Hérault et de l'Aude) provoquant une forte accélération convective en montée et compliquant l'engagement des GIFF (Groupes d'Intervention Feux de Forêt).\n\n"
            f"🏆 **Top 6 des Départements les plus impactés historiquement** :\n{top_list}"
        )

    def answer_general_physics_query(self) -> str:
        """Explique la physique des feux et le fonctionnement du modèle."""
        return (
            "🔬 **Physique de Propagation et Règles du Modèle PyroSim** :\n\n"
            "1. **Bilan Thermique Cellulaire (Modèle de Rothermel & Albini)** :\n"
            "   - Une cellule ne s'embrase que si l'énergie thermique radiative et convective cumulée dépasse son **seuil d'inflammation** (`E_threshold`).\n"
            "   - Chaque type de végétation a une teneur en eau et une charge combustible propre (Pinède : 35 t/ha, Garrigue : 8 t/ha, Bâti : 12 t/ha).\n\n"
            "2. **Effet Topographique (Rôle de la Pente)** :\n"
            "   - **En montée** : les flammes s'inclinent vers le combustible amont, augmentant le préchauffage. Vitesse multipliée jusqu'à **x4.2**.\n"
            "   - **En descente** : les flammes s'élèvent verticalement vers le ciel et s'écartent du sol. La propagation est drastiquement freinée (facteur jusqu'à **x0.12**), ce qui crée des points d'arrêt naturels fréquents sur les crêtes.\n\n"
            "3. **Infranchissabilité des Barrières** :\n"
            "   - Les **routes départementales et autoroutes** créent une discontinuité minérale incombustible.\n"
            "   - Les **plans d'eau et cours d'eau** absorbent le flux thermique sans s'enflammer.\n\n"
            "4. **Rétention d'Îlots Préservés (Fin de l'effet 'Tout Noir')** :\n"
            "   - Calibré d'après la base BDIFF, environ **18 à 25%** de la végétation à l'intérieur du périmètre survit grâce aux ruptures locales de combustible et aux abris topographiques."
        )

    def process_message(
        self,
        message: str,
        simulation: Any = None,
        geogrid: Any = None,
        stations: Optional[List[Dict[str, Any]]] = None,
        inspected_point: Optional[Dict[str, Any]] = None,
        at_step: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Point d'entrée principal du Chatbot : route l'intention utilisateur et formule la réponse.
        """
        msg = message.strip()
        msg_lower = msg.lower()

        # 1. Vérification si l'utilisateur demande d'analyser un point GPS explicite
        coords = self.extract_coordinates(msg)
        if coords:
            lat, lon = coords
            answer = self.answer_gps_justification(lat, lon, simulation=simulation, at_step=at_step)
            suggested = [
                "Pourquoi ce point n'a pas brûlé ?",
                "Quelle est la vitesse moyenne du feu ?",
                "Quels sont les feux historiques dans cette région ?"
            ]
            return {"response": answer, "suggested_questions": suggested, "type": "gps_justification"}

        # 2. Demande sur le point inspecté actuel
        if any(w in msg_lower for w in ["ce point", "point sélectionné", "point gps", "pourquoi ce point", "pourquoi ça a brûlé", "pourquoi il n'a pas brûlé"]):
            if inspected_point and "lat" in inspected_point and "lon" in inspected_point:
                lat = inspected_point["lat"]
                lon = inspected_point["lon"]
                answer = self.answer_gps_justification(lat, lon, simulation=simulation, at_step=at_step)
                return {"response": answer, "suggested_questions": ["Bilan de la simulation actuelle", "Quelles casernes sont proches ?"], "type": "gps_justification"}
            else:
                return {
                    "response": (
                        "📍 Aucun point GPS n'est actuellement sélectionné sur la carte.\n\n"
                        "Vous pouvez :\n"
                        "- Cliquer sur le mode **« Inspection GPS »** sur la carte pour choisir un point précis.\n"
                        "- Ou me donner directement des coordonnées GPS dans votre message (ex: *« Pourquoi le point 43.531, 5.612 n'a pas brûlé ? »*)."
                    ),
                    "suggested_questions": ["Bilan de la simulation", "Grands feux historiques en France"],
                    "type": "help"
                }

        # 3. Demande sur la simulation en cours
        if any(w in msg_lower for w in ["simulation", "actuel", "feu actuel", "en cours", "surface brûlée", "combien d'hectares", "vitesse", "front", "caserne", "pompiers", "secours", "arrêt", "pourquoi le feu s'arrête"]):
            answer = self.answer_simulation_query(simulation, geogrid, stations or [])
            suggested = [
                "Quels facteurs ont arrêté la propagation ?",
                "Quelles sont les casernes SDIS les plus proches ?",
                "Compare avec les feux historiques BDIFF"
            ]
            return {"response": answer, "suggested_questions": suggested, "type": "simulation"}

        # 4. Demande sur les zones à risques
        if any(w in msg_lower for w in ["zone à risque", "zones à risques", "départements sensibles", "massif", "maures", "esterel", "alpilles", "vent", "mistral", "tramontane", "danger"]):
            answer = self.answer_risk_zones_query()
            suggested = [
                "Parle-moi du grand feu de Sainte-Victoire",
                "Quels sont les feux majeurs dans le Var ?",
                "Comment la pente influence-t-elle la propagation ?"
            ]
            return {"response": answer, "suggested_questions": suggested, "type": "risk_zones"}

        # 5. Demande sur la physique du feu, DFCI, débroussaillement
        if any(w in msg_lower for w in ["physique", "modèle", "pente", "végétation", "règles", "rothermel", "débroussaillement", "old", "dfci", "bilan thermique"]):
            answer = self.answer_general_physics_query()
            suggested = [
                "Comment fonctionne le freinage en descente ?",
                "Pourquoi certaines zones restent intactes (îlots) ?",
                "Bilan de la simulation en cours"
            ]
            return {"response": answer, "suggested_questions": suggested, "type": "physics"}

        # 6. Demande sur les feux historiques (BDIFF)
        if any(w in msg_lower for w in ["historique", "bdiff", "prométhée", "passé", "landiras", "teste", "chiberta", "rognac", "victoire", "tarn", "mostuéjouls", "vidauban", "banyuls", "gironde", "var"]):
            answer = self.answer_historical_query(msg)
            suggested = [
                "Quels sont les départements les plus exposés ?",
                "Explique les zones à risques en France",
                "Quelle est la vitesse moyenne des feux réels ?"
            ]
            return {"response": answer, "suggested_questions": suggested, "type": "historical"}

        # Réponse d'accueil / aide générale
        synthesis = get_historical_synthesis()
        return {
            "response": (
                f"Bonjour ! Je suis l'assistant IA de **SDIS PyroSim**, calibré sur la doctrine de lutte contre les feux de forêt en France et sur la base historique **BDIFF** ({synthesis['total_fires_analyzed']} grands feux répertoriés).\n\n"
                f"Je peux vous renseigner instantanément sur :\n"
                f"1. **La simulation en cours** : surface brûlée, vitesse de propagation, casernes SDIS d'appui, facteurs d'arrêt.\n"
                f"2. **L'explication détaillée d'un point GPS** : donnez-moi des coordonnées (ex: `43.531, 5.612`) ou sélectionnez un point sur la carte pour savoir *exactement pourquoi il a brûlé ou a été épargné*.\n"
                f"3. **Les incendies historiques en France** : Landiras (13 800 ha), La Teste (7 000 ha), Sainte-Victoire, Gonfaron, etc.\n"
                f"4. **Les zones à risques nationales** : Massif des Maures, Landes de Gascogne, Corse, et conditions de vent (Mistral/Tramontane)."
            ),
            "suggested_questions": [
                "Analyser le feu actuel de la simulation",
                "Quels sont les plus grands feux historiques en France ?",
                "Quelles sont les zones à risques majeurs ?",
                "Comment le relief modifie-t-il la propagation ?"
            ],
            "type": "welcome"
        }
