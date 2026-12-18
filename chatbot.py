"""
chatbot.py - Assistant IA expert en incendies de forêt, retour d'expérience BDIFF et simulation SDIS.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
Moteur conversationnel autonome (sans clé API) connecté à l'ensemble des modules :
1. Incendies historiques réels en France (base BDIFF / Prométhée + imports CSV).
2. Simulation 2D en cours (vent, pente, humidité, BD Forêt V2, surface, casernes proches).
3. Météo temps réel Open-Meteo (AROME, FWI Van Wagner, qualité de l'air CAMS).
4. Détections satellitaires NASA FIRMS & validation historique IoU / Sørensen-Dice.
5. Opérationnel SDIS (hydraulique, norias, autonomie ARI) & prévention (WUI / OLD 50 m).
6. Justification biophysique causale par point GPS.
"""

import re
import unicodedata
import logging
from typing import Dict, Any, List, Optional, Tuple

import config
from historical_data import (
    search_historical_fires,
    get_historical_synthesis,
    get_department_risk_ranking,
)

logger = logging.getLogger("chatbot")


class FireChatbot:
    """Moteur conversationnel d'intelligence artificielle expert feux de forêt et Sécurité Civile."""

    def __init__(self):
        self.history: List[Dict[str, str]] = []

    def extract_coordinates(self, text: str) -> Optional[Tuple[float, float]]:
        """Extrait d'éventuelles coordonnées GPS (lat, lon) d'un message utilisateur."""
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
        at_step: Optional[int] = None,
    ) -> str:
        """Produit une explication détaillée en langage naturel pour un point GPS."""
        if simulation is None:
            return (
                f"📍 **Analyse du point GPS ({lat:.4f}° N, {lon:.4f}° E)** :\n\n"
                "Aucune simulation n'est actuellement chargée pour ce secteur. "
                "Définissez le départ sur la carte et cliquez sur **« Lancer la simulation »** "
                "pour calculer les bilans thermiques."
            )

        details = simulation.inspect_point(lat, lon, at_step=at_step)
        if not details.get("is_in_grid"):
            return (
                f"📍 **Analyse du point GPS ({lat:.4f}° N, {lon:.4f}° E)** :\n\n"
                "Ce point se situe en dehors du périmètre calculé pour cette simulation."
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
        wind_factor = details.get("wind_factor", 1.0)

        return (
            f"📍 **Diagnostic Biophysique du Point GPS ({lat:.4f}° N, {lon:.4f}° E)**\n\n"
            f"- **État au curseur temporel** : **{status_name}**\n"
            f"- **Type de terrain** : {terrain_name}\n"
            f"- **Altitude** : {alt_str}\n"
            f"- **Flux radiatif reçu** : `{energy:.2f} MW/m²` (Pente : `x{slope_factor:.2f}` | Vent : `x{wind_factor:.2f}`)\n\n"
            f"⏱️ **Chronologie observée** :\n{timeline}\n\n"
            f"🧠 **Justification physique ({justif_title})** :\n{justif_detail}"
        )

    def answer_simulation_query(
        self,
        simulation: Any,
        geogrid: Any,
        stations: List[Dict[str, Any]],
    ) -> str:
        """Répond aux questions sur la simulation active."""
        if simulation is None:
            return (
                "ℹ️ **Aucune simulation active pour le moment.**\n\n"
                "1. Cliquez sur la carte (ou recherchez une commune) pour placer le départ.\n"
                "2. Réglez la durée (1 h à 10 j) et la météo (AROME automatique ou manuelle).\n"
                "3. Cliquez sur **« Lancer la simulation »**."
            )

        metrics = simulation.get_metrics()
        explanation = simulation.get_global_explanation()
        terrain_dist = geogrid.get_terrain_distribution() if geogrid else {}
        elev_stats = geogrid.get_elevation_stats() if geogrid else {}
        weather = explanation.get("weather_used", {})

        stations_txt = ""
        for s in (stations or [])[:3]:
            dist = s.get("distance_km")
            dist_txt = f" à **{dist} km**" if dist is not None else ""
            stations_txt += f"\n  - **{s['name']}** ({s.get('dept', '')}){dist_txt}"

        return (
            f"📊 **Bilan Opérationnel de la Simulation en Cours** :\n\n"
            f"- **Durée simulée** : **{metrics.elapsed_time_str}** ({metrics.step} pas de 10 min)\n"
            f"- **Surface brûlée totale** : **{metrics.burned_area_ha:.1f} hectares** ({metrics.burned_cells} cellules)\n"
            f"- **Foyers actifs en combustion** : **{metrics.active_front_cells} cellules**\n"
            f"- **Îlots préservés** : **{metrics.spared_cells} ha** ({explanation.get('spared_islands_pct', 0)}%)\n"
            f"- **Vitesse moyenne** : **{metrics.spread_rate_m_h:.0f} m/h** ({explanation.get('intensity_eval')})\n"
            f"- **Météo appliquée** : Vent `{weather.get('wind_speed_kmh', 0):.0f} km/h` (prov. {weather.get('wind_direction_deg', 0):.0f}°), "
            f"HR `{weather.get('humidity_pct', 38):.0f}%`, Pluie `{weather.get('precipitation_mm_h', 0):.1f} mm/h`\n"
            f"- **Essence BD Forêt V2** : {explanation.get('bdforet_dominant_essence', 'Forêt mixte')}\n\n"
            f"🏔️ **Topographie & Sols** :\n"
            f"- Relief : Min {elev_stats.get('min_altitude', '--')} m / Max {elev_stats.get('max_altitude', '--')} m "
            f"(Dénivelé : {elev_stats.get('relief_delta', '--')} m)\n"
            f"- Sols : Forêt ({terrain_dist.get('Forêt / Espace boisé', 0)}%), Prairies/Garrigue ({terrain_dist.get('Champs / Prairies / Garrigue', 0)}%)\n\n"
            f"🚒 **Casernes SDIS les plus proches** :{stations_txt}\n\n"
            f"🛡️ **Synthèse des facteurs d'arrêt** :\n{explanation.get('summary_text')}"
        )

    def answer_historical_query(self, query: str) -> str:
        """Interroge la base BDIFF sur les grands incendies français."""
        matches = search_historical_fires(query, max_results=3)
        if not matches:
            synthesis = get_historical_synthesis()
            top_depts = ", ".join([f"{d['name']} ({d['department']})" for d in synthesis["top_vulnerable_departments"][:4]])
            return (
                f"Je n'ai pas trouvé d'incendie historique correspondant exactement à « *{query}* » dans la base BDIFF.\n\n"
                f"📌 **Aperçu national BDIFF** :\n"
                f"- **{synthesis['total_fires_analyzed']} incendies** documentés (surface moyenne : **{synthesis['avg_fire_surface_ha']:.0f} ha**).\n"
                f"- **Départements les plus touchés** : {top_depts}."
            )

        resp = f"📚 **Données Historiques BDIFF / Prométhée** ({len(matches)} résultat(s)) :\n\n"
        for f in matches:
            resp += (
                f"🔥 **{f['name']} ({f['year']})** - Réf : `{f['id']}`\n"
                f"- **Département** : {f['department_name']} ({f['department']}), {f['region']}\n"
                f"- **Surface** : **{f['burned_surface_ha']:,.0f} ha** en **{f['duration_hours']:.0f} h**\n"
                f"- **Végétation** : {f['dominant_vegetation']}\n"
                f"- **Vitesse** : {f['spread_rate_m_h']:.0f} m/h (pointes {f.get('max_spread_rate_m_h', '--')} m/h)\n"
                f"- **Facteurs d'arrêt** : {f.get('natural_stop_factors', 'Lutte SDIS')}\n\n"
            )
        return resp

    def answer_risk_zones_query(self) -> str:
        """Explique les zones à risques majeurs en France métropolitaine."""
        dept_ranking = get_department_risk_ranking()
        top_list = "\n".join([
            f"{i+1}. **{d['name']} ({d['department']})** : {d['total_surface_ha']:,.0f} ha cumulés (Ex : *{d['max_fire']}*)"
            for i, d in enumerate(dept_ranking[:6])
        ])
        return (
            "🗺️ **Cartographie des Zones à Risques d'Incendie en France Métropolitaine** :\n\n"
            "1. **L'Arc Méditerranéen & la Corse** : Maures, Esterel, Alpilles, Calanques, Nebbio — vents violents (Mistral, Tramontane, Libeccio) et pinède d'Alep / maquis.\n"
            "2. **Le Massif des Landes de Gascogne (Nouvelle-Aquitaine)** : plus grande forêt artificielle d'Europe (pin maritime), sols sableux et feux de tourbe souterrains.\n"
            "3. **L'Arrière-pays Occitan & Cévenol** : relief encaissé (gorges du Tarn, garrigues), fortes accélérations en montée.\n\n"
            f"🏆 **Top 6 des Départements les plus impactés (BDIFF)** :\n{top_list}"
        )

    def answer_general_physics_query(self) -> str:
        """Explique la physique des feux et le fonctionnement du modèle."""
        return (
            "🔬 **Physique de Propagation & Équations de SDIS PyroSim** :\n\n"
            "1. **Bilan Thermique Cellulaire** : embrasement si le flux radiatif cumulé $E_{in}$ excède le seuil d'allumage $E_{th}$ du combustible (Garrigue 0,75 ; Forêt 1,1 ; Bâti 3,8 MW/m²).\n"
            "2. **Vent directionnel (Open-Meteo AROME/ERA5)** : accélération exponentielle dans le lit du vent (jusqu'à **x3,5**) et freinage en feu de recul (**x0,28**).\n"
            "3. **Pente (RGE ALTI IGN)** : accélération convective en montée (jusqu'à **x4,2**) et freinage en descente (**x0,12**).\n"
            "4. **Essences BD Forêt V2 & Précipitations** : conifères **x1,32**, garrigue **x1,22**, feuillus **x0,85** ; atténuation exponentielle par la pluie ($e^{-0,45 P}$).\n"
            "5. **Validation spatiale** : comparaison avec les périmètres EFFIS/BDIFF via **IoU (Jaccard)** et **indice de Sørensen-Dice**."
        )

    def answer_ops_context_query(self, extra_context: Dict[str, Any]) -> str:
        """Synthétise les derniers résultats météo/FWI, satellites, hydraulique/ARI ou WUI."""
        parts = []
        if extra_context.get("meteo"):
            m = extra_context["meteo"]
            fwi = m.get("fwi", {})
            parts.append(
                f"🌦️ **Météo & Indice FWI ({m.get('source')})** : {m.get('temperature_c')}°C, HR {m.get('humidity_pct')}%, "
                f"Vent {m.get('wind_speed_kmh')} km/h ({m.get('wind_compass')}), Pluie {m.get('precipitation_mm')} mm. "
                f"**FWI = {fwi.get('fwi')} ({fwi.get('danger_level')})**."
            )
        if extra_context.get("hydraulics"):
            h = extra_context["hydraulics"].get("hydraulic_balance", {})
            n = extra_context["hydraulics"].get("noria", {})
            a = extra_context["hydraulics"].get("ari", {})
            parts.append(
                f"🚒 **Moyens & Hydraulique** : Débit requis **{h.get('required_flow_l_min')} L/min** ({h.get('nozzles_count')} lances, "
                f"P pompe {h.get('pump_pressure_bar')} bar). Noria : **{n.get('vehicles_needed')} × {n.get('vehicle_label')}** "
                f"(cycle {n.get('cycle_time_min')} min). ARI : autonomie utile **{a.get('working_time_min')} min** "
                f"({a.get('firefighters_needed')} sapeurs-pompiers pour les relèves)."
            )
        if extra_context.get("wui"):
            w = extra_context["wui"]
            rc = w.get("risk_counts", {})
            parts.append(
                f"🏘️ **Interfaces Habitat-Forêt (WUI)** : {w.get('total_buildings')} bâtiments analysés "
                f"(**{rc.get('critique', 0)} critiques OLD < 50 m**, {rc.get('eleve', 0)} élevés 50–200 m)."
            )
        if extra_context.get("validation"):
            v = extra_context["validation"]
            sc = v.get("scores", {})
            parts.append(
                f"🎯 **Dernière Validation Historique ({v.get('scenario', {}).get('name')})** : "
                f"**IoU = {sc.get('iou')}**, **Sørensen-Dice = {sc.get('dice')}** ({sc.get('verdict')})."
            )
        if extra_context.get("rescue_arrival"):
            ra = extra_context["rescue_arrival"]
            if ra.get("dispatches"):
                d1 = ra["dispatches"][0]
                parts.append(
                    f"🚒 **Arrivée des Pompiers** : 1er appel **{d1['station_name']}** ({d1['road_km']} km), "
                    f"ETA **T+{d1['eta_min']} min** (1ère lance en eau à T+{d1['water_on_fire_min']} min)."
                )
        if extra_context.get("station_alert") and extra_context["station_alert"].get("configured"):
            al = extra_context["station_alert"]
            parts.append(
                f"🚨 **Mode Alerte Caserne ({al['station']['name']})** : **{al['alert_level']}** "
                f"— Distance {al['distance_road_km']} km, ETA **T+{al['eta_min']} min**, propagation vers **{al['spread_toward_compass']}**, "
                f"train de départ : {al['train_depart']}."
            )
        if extra_context.get("ignition_points"):
            ig = extra_context["ignition_points"]
            parts.append(
                f"🔥 **Points Sensibles au Départ de Feu** : **{ig.get('local_points_count', 0)} points** détectés "
                f"dont **{ig.get('critical_count', 0)} critiques** (FWI {(ig.get('weather_context', {}).get('fwi') or {}).get('fwi', '--')})."
            )
        if extra_context.get("history_count") is not None:
            parts.append(f"🗂️ **Historique des simulations** : **{extra_context['history_count']} simulation(s)** enregistrée(s).")

        if not parts:
            return (
                "🛠️ **Modules Opérationnels Disponibles** :\n\n"
                "- **Onglet Satellites & Air** : NASA FIRMS (FRP), Copernicus EFFIS (FWI & surfaces brûlées) et CAMS.\n"
                "- **Onglet Moyens & Eau** : hydrants Overpass/BD TOPO, bilan hydraulique, norias CCF/CCGC et autonomie ARI.\n"
                "- **Onglet Prévention WUI** : interfaces habitat-forêt OLD 50 m/200 m et itinéraires d'évacuation A* + accès secours IGN.\n\n"
                "Lancez l'un de ces calculs pour que je puisse en faire la synthèse opérationnelle !"
            )
        return "\n\n".join(parts)

    @staticmethod
    def _normalize(text: str) -> str:
        """Supprime les accents et passe en minuscules pour comprendre toutes les formulations."""
        nfkd = unicodedata.normalize("NFKD", text or "")
        return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower().strip()

    def answer_weather_and_air_query(self, extra_context: Dict[str, Any]) -> str:
        """Répond sur la météo en direct, les prévisions potentielles (+3h/+6h/+12h/+24h) et l'état de l'air."""
        parts = []
        m = extra_context.get("meteo")
        if m:
            fwi = m.get("fwi") or {}
            parts.append(
                f"🌦️ **Météo actuelle sur le lieu sélectionné ({m.get('source', 'Open-Meteo')})** :\n"
                f"- Température : **{m.get('temperature_c')}°C** | Humidité : **{m.get('humidity_pct')}%**\n"
                f"- Vent : **{m.get('wind_speed_kmh')} km/h** (provenance {m.get('wind_compass', '--')}) | Pluie : **{m.get('precipitation_mm', 0)} mm**\n"
                f"- Risque feu (FWI) : **{fwi.get('danger_level', 'Modéré')}** (indice {fwi.get('fwi', '--')})"
            )
            fc = m.get("forecast") or []
            if fc:
                fc_lines = [
                    f"  - **{s['label']}** ({s.get('hour', '')}) : {s['temperature_c']}°C, vent {s['wind_speed_kmh']:.0f} km/h ({s['wind_compass']}), pluie {s['precipitation_mm']} mm → risque **{s['danger_level']}**"
                    for s in fc[:4]
                ]
                parts.append("📅 **Prévisions potentielles** :\n" + "\n".join(fc_lines))

        air = extra_context.get("cams")
        if air:
            parts.append(
                f"💨 **Qualité de l'air & Fumées ({air.get('source', 'Copernicus CAMS')})** :\n"
                f"- État de l'air : **{air.get('quality_label', 'Correcte')}** (indice AQI : **{air.get('european_aqi', '--')}**)\n"
                f"- Particules fines : `PM2.5 = {air.get('pm2_5_ug_m3')} µg/m³` · `PM10 = {air.get('pm10_ug_m3')} µg/m³` · `CO = {air.get('co_ug_m3')} µg/m³`"
            )

        if not parts:
            return (
                "🌦️ **Météo & Qualité de l'air** :\n\n"
                "Cliquez sur un endroit de la carte : la météo en direct, les **prévisions à +3h/+6h/+12h/+24h** "
                "et l'**état de l'air (CAMS)** se chargent automatiquement !"
            )
        return "\n\n".join(parts)

    def answer_water_points_query(self, extra_context: Dict[str, Any]) -> str:
        """Répond sur les bornes incendie et points d'eau proches."""
        wp = extra_context.get("water_points") or {}
        pts = wp.get("water_points") or wp.get("points") or []
        if pts:
            lines = []
            for p in pts[:5]:
                dist_m = int(round(float(p.get("distance_km", 0)) * 1000))
                lines.append(
                    f"- **{p.get('label') or p.get('kind')}** à **{dist_m} m** "
                    f"(débit estimé : {p.get('flow_l_min', 1000):.0f} L/min — {p.get('source', 'OSM/IGN')})"
                )
            return (
                f"💧 **Bornes incendie & Points d'eau autour du feu** ({len(pts)} trouvé(s) dans le secteur) :\n\n"
                + "\n".join(lines)
                + "\n\n💡 Activez la case **« 💧 Points d'eau & bornes incendie »** dans le menu **Calques** en haut à droite de la carte pour les voir."
            )
        return (
            "💧 **Points d'eau & Bornes incendie** :\n\n"
            "Cliquez sur **« Afficher les points d'eau sur la carte »** (ou cochez **💧 Points d'eau** dans **Calques** en haut à droite) "
            "pour repérer les bornes OpenStreetMap et plans d'eau IGN autour de votre point."
        )

    def answer_safety_advice_query(self) -> str:
        """Donne les consignes officielles simples de la Sécurité Civile en cas d'incendie."""
        return (
            "🚨 **Consignes de Sécurité Civile en cas de feu de forêt** :\n\n"
            "1. **Alertez immédiatement les secours** : composez le **18** (Pompiers) ou le **112** (Urgence Europe) en donnant votre localisation précise.\n"
            "2. **Ne prenez pas votre voiture au dernier moment** : une maison fermée (volets, portes, linges humides sous les portes, ventilation coupée) protège bien mieux qu'une voiture dans la fumée.\n"
            "3. **Évacuez uniquement sur ordre des autorités** (ou très tôt avant l'arrivée des fumées, en empruntant une route opposée au vent).\n"
            "4. **Prévention avant l'été** : débroussaillez autour des habitations sur **50 mètres** (Obligation Légale de Débroussaillement — OLD)."
        )

    def answer_help_pav_query(self) -> str:
        """Présente le site P.A.V., son équipe et le mode d'emploi simple."""
        return (
            "🔥 **Bienvenue sur P.A.V. — Prévention, Alerte & Vigilance** !\n\n"
            "Conçu gratuitement pour aider tout le monde par **Corentin Peretti, Clément Vacle & Noémie Alix**.\n\n"
            "🧭 **Comment utiliser le site en 3 étapes simples** :\n"
            "1. **Cliquez sur la carte** (en France) pour placer le départ du feu : la météo, les prévisions, l'état de l'air, les casernes (rayon 100 km) et les bornes incendie se mettent à jour automatiquement.\n"
            "2. Ouvrez le petit onglet **« Lancer un feu »** en haut à gauche, choisissez la durée (1h à 10 jours) et cliquez sur **« Lancer la simulation »**.\n"
            "3. **Descendez sur la page** pour voir les 4 graphiques, planifier des **casernes en renfort** (ex. à T+3h), analyser un point GPS ou consulter votre **Historique**.\n"
            "📱 Astuce : cliquez sur **« Téléphone »** en haut pour scanner le **QR code** et utiliser P.A.V. sur votre smartphone !"
        )

    def process_message(
        self,
        message: str,
        simulation: Any = None,
        geogrid: Any = None,
        stations: Optional[List[Dict[str, Any]]] = None,
        inspected_point: Optional[Dict[str, Any]] = None,
        at_step: Optional[int] = None,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Route l'intention utilisateur (insensible aux accents) et formule une réponse utile."""
        msg = message.strip()
        msg_norm = self._normalize(msg)
        ctx = extra_context or {}

        # 1. Coordonnées GPS explicites dans le message
        coords = self.extract_coordinates(msg)
        if coords:
            lat, lon = coords
            answer = self.answer_gps_justification(lat, lon, simulation=simulation, at_step=at_step)
            return {
                "response": answer,
                "suggested_questions": [
                    "Bilan complet de la simulation en cours",
                    "Quelle est la météo et la qualité de l'air ici ?",
                    "Où sont les bornes incendie autour ?",
                ],
                "type": "gps_justification",
            }

        # 2. Point GPS sélectionné
        if any(w in msg_norm for w in ["ce point", "point selectionne", "point gps", "pourquoi ce point", "pourquoi ca a brule", "pourquoi il n'a pas brule"]):
            if inspected_point and "lat" in inspected_point and "lon" in inspected_point:
                answer = self.answer_gps_justification(inspected_point["lat"], inspected_point["lon"], simulation=simulation, at_step=at_step)
                return {
                    "response": answer,
                    "suggested_questions": ["Bilan de la simulation actuelle", "Où sont les bornes incendie autour ?"],
                    "type": "gps_justification",
                }
            return {
                "response": (
                    "📍 Aucun point GPS n'est encore sélectionné. Ouvrez l'onglet **Détails & Secours → Analyse GPS** "
                    "pour cliquer sur un point de la carte, ou tapez directement des coordonnées ici (ex : `43.531, 5.612`)."
                ),
                "suggested_questions": ["Bilan de la simulation", "Grands feux historiques en France"],
                "type": "help",
            }

        # 3. Bornes incendie & points d'eau
        if any(w in msg_norm for w in ["borne", "hydrant", "point d'eau", "points d'eau", "citerne", "reservoir", "ou est l'eau", "source d'eau"]):
            return {
                "response": self.answer_water_points_query(ctx),
                "suggested_questions": [
                    "Bilan hydraulique, norias et bouteilles d'air",
                    "Quelle est la météo et la qualité de l'air ?",
                    "Bilan complet de la simulation en cours",
                ],
                "type": "water_points",
            }

        # 4. Météo, prévisions & qualité de l'air / fumées
        if (
            any(w in msg_norm for w in ["meteo", "prevision", "quel temps", "temperature", "chaleur", "humidite", "pluie", "qualite de l'air", "etat de l'air", "cams", "pm2", "fumee", "fumees"])
            or re.search(r"\bair\b", msg_norm)
        ):
            return {
                "response": self.answer_weather_and_air_query(ctx),
                "suggested_questions": [
                    "Bilan complet de la simulation en cours",
                    "Où sont les bornes incendie autour ?",
                    "Que faire en cas d'incendie ?",
                ],
                "type": "weather_air",
            }

        # 5. Consignes de sécurité / Urgence / Que faire ?
        if any(w in msg_norm for w in ["que faire", "urgence", "18", "112", "proteger", "consigne", "securite", "eteindre", "sauver", "evacuer", "danger immediat"]):
            return {
                "response": self.answer_safety_advice_query(),
                "suggested_questions": [
                    "Où sont les bornes incendie autour ?",
                    "Quelle est la météo et la qualité de l'air ?",
                    "Quelles sont les zones à risques en France ?",
                ],
                "type": "safety_advice",
            }

        # 6. Aide / Mode d'emploi / Équipe P.A.V. / QR Code
        if any(w in msg_norm for w in ["comment utiliser", "mode d'emploi", "aide", "tuto", "qui a cree", "equipe", "peretti", "vacle", "alix", "gratuit", "qr code", "telephone", "c'est quoi pav", "que signifie pav"]):
            return {
                "response": self.answer_help_pav_query(),
                "suggested_questions": [
                    "Bilan complet de la simulation en cours",
                    "Quelle est la météo et la qualité de l'air ?",
                    "Que faire en cas d'incendie ?",
                ],
                "type": "help_pav",
            }

        # 7. Moyens opérationnels SDIS (hydraulique, norias, ARI, WUI, alerte, ETA, IoU)
        if any(w in msg_norm for w in ["hydraulique", "debit", "noria", "ari", "releve", "bouteille", "fwi", "firms", "satellite", "effis", "wui", "evacuation", "iou", "dice", "alerte", "arrivee", "eta", "sensible", "eclosion", "renfort", "trajet", "itineraire", "historique des simulations"]):
            answer = self.answer_ops_context_query(ctx)
            return {
                "response": answer,
                "suggested_questions": [
                    "Bilan de la simulation en cours",
                    "Où sont les bornes incendie autour ?",
                    "Comment fonctionne la physique du modèle ?",
                ],
                "type": "ops_context",
            }

        # 8. Simulation en cours / Casernes / Pompiers
        if any(w in msg_norm for w in ["simulation", "actuel", "feu actuel", "en cours", "bilan", "resume", "surface", "hectare", "vitesse", "front", "caserne", "pompier", "secours", "arret", "feu"]):
            answer = self.answer_simulation_query(simulation, geogrid, stations or [])
            return {
                "response": answer,
                "suggested_questions": [
                    "Quelle est la météo et la qualité de l'air ?",
                    "Où sont les bornes incendie autour ?",
                    "Quels sont les plus grands feux historiques en France ?",
                ],
                "type": "simulation",
            }

        # 9. Zones à risques en France
        if any(w in msg_norm for w in ["zone a risque", "zones a risques", "departement", "massif", "maures", "esterel", "alpilles", "mistral", "tramontane", "corse", "landes", "region", "risque"]):
            answer = self.answer_risk_zones_query()
            return {
                "response": answer,
                "suggested_questions": [
                    "Parle-moi du grand feu de Landiras",
                    "Parle-moi de Sainte-Victoire",
                    "Comment fonctionne la physique du modèle ?",
                ],
                "type": "risk_zones",
            }

        # 10. Physique & fonctionnement du modèle
        if any(w in msg_norm for w in ["physique", "modele", "pente", "vegetation", "regle", "rothermel", "debroussaillement", "old", "dfci", "bilan thermique", "vent", "marche", "calcul", "propagation"]):
            answer = self.answer_general_physics_query()
            return {
                "response": answer,
                "suggested_questions": [
                    "Bilan de la simulation en cours",
                    "Quelle est la météo et la qualité de l'air ?",
                ],
                "type": "physics",
            }

        # 11. Historique BDIFF (recherche sur mots-clés ou nom d'incendie)
        if any(w in msg_norm for w in ["historique", "bdiff", "promethee", "passe", "ancien", "grand", "landiras", "teste", "chiberta", "rognac", "victoire", "tarn", "mostuejouls", "vidauban", "banyuls", "gironde", "var", "gonfaron"]):
            answer = self.answer_historical_query(msg)
            return {
                "response": answer,
                "suggested_questions": [
                    "Quelles sont les zones à risques en France ?",
                    "Bilan de la simulation en cours",
                ],
                "type": "historical",
            }

        # 12. Salutations / remerciements
        if any(w in msg_norm for w in ["bonjour", "salut", "coucou", "hello", "bonsoir", "merci"]):
            synthesis = get_historical_synthesis()
            return {
                "response": (
                    f"👋 Bonjour ! Je suis le **Chatbot PAV** (assistant IA connecté à IGN, Open-Meteo, CAMS et **{synthesis['total_fires_analyzed']} feux historiques BDIFF**).\n\n"
                    "Demandez-moi par exemple :\n"
                    "- *« Quelle est la météo et la qualité de l'air ici ? »*\n"
                    "- *« Où sont les bornes incendie autour ? »*\n"
                    "- *« Bilan de la simulation en cours »*\n"
                    "- *« Que faire en cas d'incendie ? »*"
                ),
                "suggested_questions": [
                    "Quelle est la météo et la qualité de l'air ?",
                    "Où sont les bornes incendie autour ?",
                    "Bilan complet de la simulation en cours",
                    "Que faire en cas d'incendie ?",
                ],
                "type": "welcome",
            }

        # 13. Repli intelligent (répond toujours avec le contexte réel au lieu de répéter Bonjour)
        # Essayer d'abord une recherche dans BDIFF avec le message libre
        bdiff_hits = search_historical_fires(msg, max_results=2)
        if bdiff_hits:
            return {
                "response": self.answer_historical_query(msg),
                "suggested_questions": [
                    "Bilan complet de la simulation en cours",
                    "Quelles sont les zones à risques en France ?",
                ],
                "type": "historical",
            }

        # Sinon fournir un instantané utile adapté à la situation actuelle
        snippets = [f"🤖 Voici les informations en direct sur votre secteur concernant « *{msg}* » :"]
        if ctx.get("meteo"):
            m = ctx["meteo"]
            fwi = m.get("fwi") or {}
            snippets.append(f"- 🌦️ **Météo** : {m.get('temperature_c')}°C, vent {m.get('wind_speed_kmh')} km/h, risque feu **{fwi.get('danger_level', '--')}**.")
        if ctx.get("cams"):
            air = ctx["cams"]
            snippets.append(f"- 💨 **Air** : **{air.get('quality_label', '--')}** (PM2.5 = {air.get('pm2_5_ug_m3')} µg/m³).")
        if simulation is not None:
            met = simulation.get_metrics()
            snippets.append(f"- 🔥 **Simulation active** : **{met.burned_area_ha:.1f} ha** en {met.elapsed_time_str}.")
        elif stations:
            s0 = stations[0]
            snippets.append(f"- 🚒 **Caserne la plus proche** : **{s0['name']}** ({s0.get('distance_km', '--')} km).")
        snippets.append("\n💡 Vous pouvez me poser une question précise sur la **météo/prévisions**, l'**état de l'air**, les **bornes d'eau**, les **pompiers**, un **point GPS (`lat, lon`)** ou les **consignes de sécurité**.")
        return {
            "response": "\n".join(snippets),
            "suggested_questions": [
                "Quelle est la météo et la qualité de l'air ?",
                "Où sont les bornes incendie autour ?",
                "Bilan complet de la simulation en cours",
                "Que faire en cas d'incendie ?",
            ],
            "type": "contextual_fallback",
        }
