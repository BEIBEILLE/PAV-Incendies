"""
app.py - Serveur Web Flask et API REST (SDIS PyroSim — Appel à projets Sécurité Civile).

Responsabilité :
Expose l'interface web interactive (templates/index.html, static/) et l'ensemble des routes API :
- Socle V4 préservé à 100 % : /, /api/stations, /api/simulate, /api/inspector/*, /api/chatbot/query, /api/historical/synthesis.
- IGN Géoplateforme : /api/ign/geocode, WMTS Plan IGN V2 / BD ORTHO / Carroyage DFCI, WFS BD Forêt V2 & BD TOPO V3.
- Météo & Air : /api/meteo (Open-Meteo AROME 1,3 km / ECMWF + CAMS + FWI Van Wagner).
- Validation & BDIFF : /api/validation/scenarios, /api/validation/run (ERA5 + EFFIS + IoU/Dice), /api/historical/import_bdiff.
- Satellites : /api/satellites/firms (NASA FIRMS MODIS/VIIRS via .env), /api/satellites/effis (EFFIS WFS).
- Moyens SDIS : /api/ops/hydraulics (Overpass hydrants + BD TOPO eau + bilan hydraulique + norias + ARI/relèves).
- Prévention : /api/prevention/analyze (WUI BD TOPO × BD Forêt V2 + évacuation A* + accès secours IGN).
- Historique des simulations : /api/history/list, /api/history/<sim_id>, /api/history/delete, /api/history/clear.
- Points sensibles au départ de feu : /api/ignition/detect.
- Arrivée claire des pompiers : /api/rescue/arrival.
- Mode Alerte Caserne SDIS : /api/alert/config, /api/alert/evaluate.
"""

import io
import os
import random
import socket
import logging
from typing import Dict, Any, Optional

import segno
from flask import Flask, jsonify, request, render_template, Response

import config
from map_loader import create_initial_geogrid, GeoGrid
from fire_model import FireSimulation
from stations_loader import get_fire_stations
from gps_inspector import GPSInspector
from historical_data import (
    get_historical_synthesis,
    import_bdiff_csv_text,
    import_bdiff_csv_file,
)
from chatbot import FireChatbot
from ign_connector import geocode_address
from meteo_loader import fetch_current_weather, fetch_air_quality_cams
from effis_loader import fetch_effis_burnt_areas, list_validation_scenarios
from firms_loader import fetch_firms_hotspots
from overpass_loader import fetch_water_points
from validation_engine import run_historical_validation
from hydraulics_ops import (
    compute_hydraulic_balance,
    compute_noria_plan,
    compute_ari_and_rotations,
)
from prevention_routing import (
    analyze_wui_interfaces,
    compute_evacuation_and_access_routes,
)
from simulation_history import SimulationHistoryManager
from ignition_risk import detect_sensitive_ignition_points
from station_alert import (
    compute_rescue_arrival_plan,
    compute_multi_station_intervention_plan,
    StationAlertManager,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("app")

app = Flask(__name__)

# État global de session locale
current_geogrid: Optional[GeoGrid] = None
current_simulation: Optional[FireSimulation] = None
current_keyframes: list = []
current_explanation: Optional[Dict[str, Any]] = None
last_ops_context: Dict[str, Any] = {}
inspector: GPSInspector = GPSInspector()
chatbot: FireChatbot = FireChatbot()
history_manager: SimulationHistoryManager = SimulationHistoryManager()
alert_manager: StationAlertManager = StationAlertManager()


def _is_in_france(lat: float, lon: float) -> bool:
    return (
        config.FRANCE_BOUNDS["min_lat"] <= lat <= config.FRANCE_BOUNDS["max_lat"]
        and config.FRANCE_BOUNDS["min_lon"] <= lon <= config.FRANCE_BOUNDS["max_lon"]
    )


def _get_local_lan_ip() -> str:
    """Détecte l'adresse IPv4 locale (Wi-Fi / Ethernet) pour permettre le scan QR depuis un téléphone."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.5)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _get_mobile_url(custom_url: Optional[str] = None) -> str:
    """Construit l'URL scannable pour ouvrir P.A.V. sur téléphone (Wi-Fi local ou URL publique)."""
    if custom_url:
        cleaned = custom_url.strip()
        if cleaned.startswith("http://") or cleaned.startswith("https://"):
            return cleaned[:240]
    env_public = os.getenv("PAV_PUBLIC_URL", "").strip()
    if env_public.startswith("http://") or env_public.startswith("https://"):
        return env_public
    lan_ip = _get_local_lan_ip()
    return f"http://{lan_ip}:{config.SERVER_PORT}"


# ==============================================================================
# PAGE PRINCIPALE
# ==============================================================================
@app.route("/")
def index():
    """Page principale de l'application P.A.V. (SDIS PyroSim)."""
    return render_template(
        "index.html",
        osm_tile_url=config.OSM_TILE_URL,
        osm_attribution=config.OSM_ATTRIBUTION,
        ign_plan_url=config.IGN_WMTS_PLAN_URL,
        ign_ortho_url=config.IGN_WMTS_ORTHO_URL,
        ign_dfci_url=config.IGN_WMTS_DFCI_URL,
        hillshade_url=config.IGN_WMTS_HILLSHADE_URL,
        effis_ows_url=config.EFFIS_OWS_URL,
        effis_fwi_layer=config.EFFIS_WMS_FWI_LAYER,
        effis_ba_layer=config.EFFIS_WFS_BURNT_LAYER,
        france_min_zoom=config.FRANCE_MIN_ZOOM,
        mobile_url=_get_mobile_url(),
    )


@app.route("/api/mobile_info", methods=["GET"])
def api_mobile_info():
    """Retourne l'adresse IP locale et l'URL d'accès téléphone."""
    lan_ip = _get_local_lan_ip()
    return jsonify({
        "status": "success",
        "lan_ip": lan_ip,
        "port": config.SERVER_PORT,
        "mobile_url": _get_mobile_url(),
    })


@app.route("/api/qrcode", methods=["GET"])
def api_qrcode():
    """Génère un QR code SVG haute précision, 100 % scannable par tout téléphone (iOS / Android)."""
    custom = request.args.get("url", default=None, type=str)
    target_url = _get_mobile_url(custom)
    qr = segno.make(target_url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=7, border=3, dark="#0f172a", light="#ffffff", xmldecl=False)
    return Response(buf.getvalue(), mimetype="image/svg+xml", headers={"Cache-Control": "no-store"})


MEME_POOLS = {
    "youtube": {
        "subtitle": "On n'a pas le temps de faire des vidéos YouTube : on est occupés à créer un site pour sauver des gens !",
        "memes": [
            {
                "title": "Priorités : Sauver des gens > YouTube",
                "emoji": "🎬🚒",
                "img_url": "https://i.imgflip.com/30b1gx.jpg",
                "top_text": "Tourner un vlog « N'oubliez pas la cloche » ❌",
                "bottom_text": "Créer un simulateur gratuit pour sauver des vies ✅",
            },
            {
                "title": "Distracted Boyfriend (Version YouTube)",
                "emoji": "👀🎥",
                "img_url": "https://i.imgflip.com/1ur9b0.jpg",
                "top_text": "Monter des vidéos YouTube pendant 8 heures",
                "bottom_text": "Coder P.A.V. pour anticiper les feux de forêt",
            },
            {
                "title": "One Does Not Simply",
                "emoji": "🧙‍♂️🎥",
                "img_url": "https://i.imgflip.com/1bij.jpg",
                "top_text": "On ne devient pas YouTubeur...",
                "bottom_text": "...quand on a toute la France à protéger des incendies !",
            },
        ],
    },
    "tiktok": {
        "subtitle": "Corentin, Clément et Noémie n'ont pas le temps de faire des danses TikTok : on a des incendies à anticiper !",
        "memes": [
            {
                "title": "Pas le temps pour les danses TikTok",
                "emoji": "💃🔥",
                "img_url": "https://i.imgflip.com/1g8my4.jpg",
                "top_text": "Faire une chorégraphie TikTok ? Ou sauver des forêts ?",
                "bottom_text": "Le choix a été très rapide : P.A.V. !",
            },
            {
                "title": "Hide the Pain Harold",
                "emoji": "😅📱",
                "img_url": "https://i.imgflip.com/gk5el.jpg",
                "top_text": "Quand on nous demande pourquoi on n'a pas de TikTok",
                "bottom_text": "On préfère coder des cartes de secours que des trends",
            },
        ],
    },
    "instagram": {
        "subtitle": "Pas de compte Instagram pour l'instant : nos seules stories, ce sont des panaches de fumée simulés en direct !",
        "memes": [
            {
                "title": "Change My Mind (Zéro filtre)",
                "emoji": "📸🔥",
                "img_url": "https://i.imgflip.com/24y43o.jpg",
                "top_text": "Une vraie carte de secours est plus utile que 100 selfies",
                "bottom_text": "Change my mind",
            },
            {
                "title": "Is This A Pigeon?",
                "emoji": "🦋📷",
                "img_url": "https://i.imgflip.com/1o00in.jpg",
                "top_text": "Un nuage de fumée sur la carte IGN...",
                "bottom_text": "« Est-ce que ça fait une belle photo Instagram ? »",
            },
        ],
    },
    "facebook": {
        "subtitle": "Pas de page Facebook : on passe plutôt notre temps à aider les pompiers qu'à scroller le fil d'actualité !",
        "memes": [
            {
                "title": "Waiting Skeleton",
                "emoji": "💀📱",
                "img_url": "https://i.imgflip.com/2fm6x.jpg",
                "top_text": "En train d'attendre qu'on crée une page Facebook...",
                "bottom_text": "...pendant qu'on améliore encore le simulateur P.A.V.",
            },
            {
                "title": "Roll Safe (Malin)",
                "emoji": "🧠👉",
                "img_url": "https://i.imgflip.com/1h7in3.jpg",
                "top_text": "Pas besoin de page Facebook...",
                "bottom_text": "...quand tout le monde peut utiliser P.A.V. directement !",
            },
        ],
    },
    "linkedin": {
        "subtitle": "Pas le temps de poster « Ravi de vous annoncer… » sur LinkedIn : on construit P.A.V. pour protéger nos forêts !",
        "memes": [
            {
                "title": "Stonks de la Sécurité Civile",
                "emoji": "📈🚒",
                "img_url": "https://i.imgflip.com/2wifvo.jpg",
                "top_text": "0 post LinkedIn prétentieux · 100 % de code utile",
                "bottom_text": "Entraide citoyenne STONKS 📈",
            },
            {
                "title": "Leonardo DiCaprio Cheers",
                "emoji": "🥂💼",
                "img_url": "https://i.imgflip.com/39t1o.jpg",
                "top_text": "À tous les recruteurs qui ont cliqué sur LinkedIn",
                "bottom_text": "Corentin, Clément & Noémie assurent !",
            },
        ],
    },
    "twitter": {
        "subtitle": "Pas besoin de débattre en 280 caractères sur X : ici on agit gratuitement pour la sécurité de tous !",
        "memes": [
            {
                "title": "Woman Yelling at a Cat",
                "emoji": "🗣️🐱",
                "img_url": "https://i.imgflip.com/345v97.jpg",
                "top_text": "Les gens qui débattent toute la journée sur X",
                "bottom_text": "P.A.V. : tranquillement en train d'aider les secours",
            },
            {
                "title": "Always Has Been",
                "emoji": "👨‍🚀🔫",
                "img_url": "https://i.imgflip.com/46e43q.png",
                "top_text": "« Attends, vous n'avez même pas de compte X ? »",
                "bottom_text": "« Jamais eu besoin, on préfère aider en vrai. »",
            },
        ],
    },
    "pinterest": {
        "subtitle": "On n'a pas d'épingles déco sur Pinterest… juste des épingles de départ de feu sur la carte de France !",
        "memes": [
            {
                "title": "Futurama Fry (Méfiant)",
                "emoji": "😑📌",
                "img_url": "https://i.imgflip.com/1bgw.jpg",
                "top_text": "Je ne sais pas si vous cherchiez des idées déco...",
                "bottom_text": "...ou une épingle rouge sur une carte d'incendie",
            },
        ],
    },
    "cookies": {
        "subtitle": "Spoiler : il n'y a AUCUN cookie sur P.A.V. ! Zéro traqueur, zéro pub, juste des biscuits imaginaires.",
        "memes": [
            {
                "title": "Surprised Pikachu (Zéro Cookie)",
                "emoji": "🍪😮",
                "img_url": "https://i.imgflip.com/2kbn1e.jpg",
                "top_text": "Quand tu cherches les cookies à désactiver sur P.A.V.",
                "bottom_text": "Et que tu découvres qu'il y en a exactement ZERO",
            },
            {
                "title": "Success Kid",
                "emoji": "✊🍪",
                "img_url": "https://i.imgflip.com/1bhk.jpg",
                "top_text": "Ouvre un site web en 2026",
                "bottom_text": "Zéro cookie publicitaire et 100 % gratuit !",
            },
            {
                "title": "Roll Safe (Cookies)",
                "emoji": "🧠🍪",
                "img_url": "https://i.imgflip.com/1h7in3.jpg",
                "top_text": "Impossible de revendre vos cookies...",
                "bottom_text": "...si on n'en a même pas mis dans le four !",
            },
        ],
    },
    "fraude": {
        "subtitle": "Bonne nouvelle : comme on ne demande ni carte bancaire ni compte client, personne ne peut rien vous voler ici !",
        "memes": [
            {
                "title": "Roll Safe (0 € = 0 Fraude)",
                "emoji": "🛡️😎",
                "img_url": "https://i.imgflip.com/1h7in3.jpg",
                "top_text": "Pas besoin de paiement 100 % sécurisé...",
                "bottom_text": "...quand le site coûte exactement 0 € !",
            },
            {
                "title": "Surprised Pikachu (Fraude impossible)",
                "emoji": "⚡😮",
                "img_url": "https://i.imgflip.com/2kbn1e.jpg",
                "top_text": "Un pirate essaie de voler nos données bancaires clients",
                "bottom_text": "La base de données est vide : tout est gratuit !",
            },
        ],
    },
    "equipe": {
        "subtitle": "Corentin Peretti, Clément Vacle et Noémie Alix vous saluent ! Merci d'utiliser P.A.V., notre outil 100 % gratuit pour aider tout le monde.",
        "memes": [
            {
                "title": "Epic Handshake (L'équipe P.A.V.)",
                "emoji": "🤝🔥",
                "img_url": "https://i.imgflip.com/22bdq6.jpg",
                "top_text": "Corentin Peretti · Clément Vacle · Noémie Alix",
                "bottom_text": "Unis pour un outil incendie 100 % gratuit et utile",
            },
            {
                "title": "Bernie Sanders (Message de l'équipe)",
                "emoji": "🧤❤️",
                "img_url": "https://i.imgflip.com/3oevdk.jpg",
                "top_text": "Nous vous demandons encore une fois...",
                "bottom_text": "...de faire attention aux feux de forêt cet été !",
            },
        ],
    },
    "legal": {
        "subtitle": "Soyons honnêtes : personne ne lit jamais les 42 pages de conditions générales ! Comme P.A.V. est 100 % gratuit et créé pour aider, voici un mème à la place.",
        "memes": [
            {
                "title": "This Is Fine (Classique Incendie 🔥)",
                "emoji": "🐶☕🔥",
                "img_url": "https://i.imgflip.com/wxica.jpg",
                "top_text": "Moi qui clique sur « Conditions générales »",
                "bottom_text": "Alors que tout le site P.A.V. est 100 % gratuit",
            },
            {
                "title": "Disaster Girl",
                "emoji": "😏🔥",
                "img_url": "https://i.imgflip.com/23ls.jpg",
                "top_text": "Quand tu lances une simulation à 80 km/h de Mistral",
                "bottom_text": "Mais que tu appelles 4 casernes en renfort à T+3h",
            },
            {
                "title": "Drake approuve",
                "emoji": "😎👉",
                "img_url": "https://i.imgflip.com/30b1gx.jpg",
                "top_text": "Lire 42 pages de mentions légales ❌",
                "bottom_text": "Utiliser P.A.V. gratuitement pour protéger la forêt ✅",
            },
            {
                "title": "Expanding Brain (Niveau Légende)",
                "emoji": "🧠✨",
                "img_url": "https://i.imgflip.com/1jwhww.jpg",
                "top_text": "Mettre un pavé juridique illisible ❌",
                "bottom_text": "Offrir un mème aléatoire pour faire sourire ✅",
            },
            {
                "title": "One Does Not Simply (Lire les CGU)",
                "emoji": "🧙‍♂️📜",
                "img_url": "https://i.imgflip.com/1bij.jpg",
                "top_text": "On ne lit pas simplement...",
                "bottom_text": "...les conditions générales d'un site gratuit !",
            },
            {
                "title": "Mocking SpongeBob",
                "emoji": "🧽😂",
                "img_url": "https://i.imgflip.com/1otk96.jpg",
                "top_text": "« j'Ai Lu Et J'aCcEpTe LeS cOnDiTiOnS gÉnÉrAlEs »",
                "bottom_text": "Ne vous inquiétez pas, ici il n'y a aucun piège !",
            },
            {
                "title": "Waiting Skeleton (CGU)",
                "emoji": "💀📄",
                "img_url": "https://i.imgflip.com/2fm6x.jpg",
                "top_text": "Quelqu'un qui a essayé de lire toutes les mentions légales d'Internet",
                "bottom_text": "Sur P.A.V., on vous fait gagner du temps !",
            },
            {
                "title": "Hide the Pain Harold (Juridique)",
                "emoji": "😬⚖️",
                "img_url": "https://i.imgflip.com/gk5el.jpg",
                "top_text": "Quand quelqu'un clique vraiment sur « Mentions légales »",
                "bottom_text": "Et tombe sur un mème fait maison",
            },
            {
                "title": "Always Has Been (Gratuit)",
                "emoji": "👨‍🚀🌍",
                "img_url": "https://i.imgflip.com/46e43q.png",
                "top_text": "« Attends, tout le site P.A.V. est vraiment gratuit ? »",
                "bottom_text": "« Toujours l'a été. »",
            },
            {
                "title": "Two Buttons",
                "emoji": "😰🔴",
                "img_url": "https://i.imgflip.com/1g8my4.jpg",
                "top_text": "Lire du texte ennuyeux ou lancer une simulation sur la carte ?",
                "bottom_text": "Profiter d'un outil gratuit par Peretti, Vacle & Alix",
            },
            {
                "title": "Stonks de la Prévention",
                "emoji": "📈🔥",
                "img_url": "https://i.imgflip.com/2wifvo.jpg",
                "top_text": "Prix du logiciel : 0 € | Utilité pour la prévention : 100 %",
                "bottom_text": "Sécurité Civile STONKS 📈",
            },
            {
                "title": "Success Kid (Site simple)",
                "emoji": "✊🔥",
                "img_url": "https://i.imgflip.com/1bhk.jpg",
                "top_text": "Clique sur les conditions générales par curiosité",
                "bottom_text": "Débloque un mème secret de l'équipe P.A.V. !",
            },
        ],
    },
}


def _resolve_meme_category(ref_label: str) -> str:
    """Choisit la catégorie de phrase & de mèmes adaptée au bouton cliqué."""
    low = ref_label.lower()
    if "youtube" in low:
        return "youtube"
    if "tiktok" in low:
        return "tiktok"
    if "instagram" in low:
        return "instagram"
    if "facebook" in low:
        return "facebook"
    if "linkedin" in low:
        return "linkedin"
    if "twitter" in low or low.startswith("x ") or " x " in low:
        return "twitter"
    if "pinterest" in low:
        return "pinterest"
    if "cookie" in low:
        return "cookies"
    if "fraude" in low or "incident" in low:
        return "fraude"
    if "équipe" in low or "equipe" in low or "contacter" in low or "charte" in low or "peretti" in low:
        return "equipe"
    return "legal"


@app.route("/meme")
def random_meme_page():
    """Ouvre un mème Internet au hasard avec un message adapté au bouton cliqué."""
    ref_label = request.args.get("ref", "Conditions générales")[:80]
    cat = _resolve_meme_category(ref_label)
    pool = MEME_POOLS[cat]
    # Permet d'éviter de retomber 2 fois de suite sur le même mème si l'utilisateur clique "Un autre mème"
    last_title = request.args.get("prev", "")
    candidates = [m for m in pool["memes"] if m["title"] != last_title] or pool["memes"]
    # Si la catégorie sociale n'a que 1-2 mèmes et qu'on demande un autre mème, on peut aussi piocher dans le pool général
    if last_title and len(pool["memes"]) <= 2:
        extra = [m for m in MEME_POOLS["legal"]["memes"] if m["title"] != last_title]
        candidates = candidates + extra
    meme = random.choice(candidates)
    return render_template(
        "meme.html",
        meme=meme,
        ref_label=ref_label,
        custom_subtitle=pool["subtitle"],
        rand_token=random.randint(1000, 999999),
    )


# ==============================================================================
# ROUTES SOCLE V4 (CONSERVÉES À 100 %)
# ==============================================================================
@app.route("/api/stations", methods=["GET"])
def api_stations():
    """Retourne les casernes de pompiers SDIS (optionnellement filtrées dans un rayon en km)."""
    fire_lat = request.args.get("fire_lat", type=float)
    fire_lon = request.args.get("fire_lon", type=float)
    radius_km = request.args.get("radius_km", type=float)
    stations = get_fire_stations(fire_lat=fire_lat, fire_lon=fire_lon)
    if radius_km is not None and fire_lat is not None and fire_lon is not None:
        max_r = max(1.0, min(500.0, float(radius_km)))
        stations = [s for s in stations if (s.get("distance_km") is not None and s["distance_km"] <= max_r)]
    return jsonify({"status": "success", "stations": stations, "radius_km": radius_km})


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    """
    Exécute une simulation complète multi-jours (1 h à 240 h) calibrée sur tous
    les incendies BDIFF, enregistre dans l'historique et calcule l'arrivée des pompiers
    + l'alerte caserne si activée.
    """
    global current_geogrid, current_simulation, current_keyframes, current_explanation

    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    duration_hours = float(data.get("duration_hours", 24.0))
    duration_hours = max(config.MIN_SIMULATION_HOURS, min(config.MAX_SIMULATION_HOURS, duration_hours))

    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées en dehors de la France métropolitaine"}), 400

    use_live_meteo = bool(data.get("use_live_meteo", False))
    use_bdforet = bool(data.get("use_bdforet", True))
    save_history = bool(data.get("save_history", True))

    wind_speed_kmh = float(data.get("wind_speed_kmh", 0.0))
    wind_direction_deg = float(data.get("wind_direction_deg", 315.0))
    humidity_pct = float(data.get("humidity_pct", 38.0))
    precipitation_mm_h = float(data.get("precipitation_mm_h", 0.0))
    meteo_info = None

    if use_live_meteo:
        meteo_info = fetch_current_weather(lat, lon)
        last_ops_context["meteo"] = meteo_info
        wind_speed_kmh = float(meteo_info["wind_speed_kmh"])
        wind_direction_deg = float(meteo_info["wind_direction_deg"])
        humidity_pct = float(meteo_info["humidity_pct"])
        precipitation_mm_h = float(meteo_info["precipitation_mm"])

    logger.info(
        f"Lancement simulation ({duration_hours}h) à ({lat}, {lon}) | "
        f"Vent={wind_speed_kmh} km/h ({wind_direction_deg}°), HR={humidity_pct}%, Pluie={precipitation_mm_h} mm/h"
    )

    try:
        current_geogrid = create_initial_geogrid(lat, lon, duration_hours, use_bdforet=use_bdforet)

        interventions = data.get("interventions") or []
        current_simulation = FireSimulation(
            geogrid=current_geogrid,
            start_lat=lat,
            start_lon=lon,
            time_step_minutes=config.FIXED_TIME_STEP_MINUTES,
            wind_speed_kmh=wind_speed_kmh,
            wind_direction_deg=wind_direction_deg,
            humidity_pct=humidity_pct,
            precipitation_mm_h=precipitation_mm_h,
            interventions=interventions,
        )

        current_keyframes = current_simulation.run_multi_day_simulation(duration_hours, max_keyframes=60)
        current_explanation = current_simulation.get_global_explanation()
        metrics_dict = current_simulation.get_metrics().to_dict()

        min_lat, min_lon, max_lat, max_lon = current_geogrid.bbox
        bbox_dict = {
            "min_lat": min_lat,
            "min_lon": min_lon,
            "max_lat": max_lat,
            "max_lon": max_lon,
        }
        terrain_stats = current_geogrid.get_terrain_distribution()
        elevation_stats = current_geogrid.get_elevation_stats()

        # Enregistrement automatique dans l'historique persistant des simulations
        history_entry = None
        if save_history:
            history_entry = history_manager.record_simulation(
                lat=lat,
                lon=lon,
                duration_hours=duration_hours,
                weather_used=current_explanation.get("weather_used", {}),
                metrics=metrics_dict,
                explanation=current_explanation,
                bbox=bbox_dict,
                final_overlay=current_keyframes[-1]["fire_overlay"] if current_keyframes else "",
                terrain_stats=terrain_stats,
                elevation_stats=elevation_stats,
                label=data.get("label"),
            )
            last_ops_context["history_count"] = len(history_manager.list_simulations())

        # Calcul automatique de l'arrivée claire des pompiers (ETA)
        rescue_arrival = compute_rescue_arrival_plan(lat, lon, keyframes=current_keyframes, max_stations=4)
        last_ops_context["rescue_arrival"] = rescue_arrival

        # Évaluation automatique du Mode Alerte Caserne si activé
        station_alert = None
        if alert_manager.active and alert_manager.selected_station:
            station_alert = alert_manager.evaluate_alert(
                fire_lat=lat,
                fire_lon=lon,
                simulation=current_simulation,
                geogrid=current_geogrid,
                keyframes=current_keyframes,
            )
            last_ops_context["station_alert"] = station_alert

        return jsonify({
            "status": "success",
            "simulation_id": history_entry["id"] if history_entry else None,
            "bbox": bbox_dict,
            "keyframes": current_keyframes,
            "terrain_stats": terrain_stats,
            "elevation_stats": elevation_stats,
            "bdforet_summary": current_geogrid.bdforet_summary,
            "meteo_used": meteo_info,
            "explanation": current_explanation,
            "rescue_arrival": rescue_arrival,
            "station_alert": station_alert,
        })
    except Exception as exc:
        logger.error(f"Erreur simulation : {exc}", exc_info=True)
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/inspector/add", methods=["POST"])
def api_inspector_add():
    """Ajoute et inspecte un point GPS."""
    global current_simulation, inspector
    data = request.get_json() or {}
    lat = float(data.get("lat", 0.0))
    lon = float(data.get("lon", 0.0))
    name = data.get("name")
    at_step = data.get("at_step")

    point = inspector.add_point(lat, lon, simulation=current_simulation, custom_name=name, at_step=at_step)
    return jsonify({"status": "success", "point": point})


@app.route("/api/inspector/points", methods=["GET"])
def api_inspector_points():
    """Retourne la liste des points inspectés actualisés au pas indiqué."""
    global current_simulation, inspector
    at_step = request.args.get("at_step", type=int)
    points = inspector.get_all(simulation=current_simulation, at_step=at_step)
    return jsonify({"status": "success", "points": points})


@app.route("/api/inspector/delete", methods=["POST"])
def api_inspector_delete():
    """Supprime un point de la liste d'inspection."""
    global inspector
    data = request.get_json() or {}
    deleted = inspector.delete_point(data.get("id"))
    return jsonify({"status": "success", "deleted": deleted})


@app.route("/api/inspector/clear", methods=["POST"])
def api_inspector_clear():
    """Efface tous les points d'inspection."""
    global inspector
    inspector.clear()
    return jsonify({"status": "success"})


@app.route("/api/chatbot/query", methods=["POST"])
def api_chatbot_query():
    """Interroge le Chatbot PAV (assistant IA incendies)."""
    global current_simulation, current_geogrid, chatbot
    try:
        data = request.get_json(silent=True) or {}
        message = str(data.get("message", "")).strip()
        point = data.get("point")
        at_step = data.get("at_step")
        ctx_lat = data.get("lat")
        ctx_lon = data.get("lon")

        stations = []
        if current_simulation is not None:
            stations = get_fire_stations(
                fire_lat=current_simulation.start_lat,
                fire_lon=current_simulation.start_lon,
            )
        elif ctx_lat is not None and ctx_lon is not None:
            try:
                stations = get_fire_stations(fire_lat=float(ctx_lat), fire_lon=float(ctx_lon), max_stations=5)
            except Exception:
                stations = []

        last_ops_context["history_count"] = len(history_manager.list_simulations())
        result = chatbot.process_message(
            message=message,
            simulation=current_simulation,
            geogrid=current_geogrid,
            stations=stations,
            inspected_point=point,
            at_step=at_step,
            extra_context=last_ops_context,
        )
        return jsonify({"status": "success", **result})
    except Exception as exc:
        logger.error(f"Erreur Chatbot PAV : {exc}", exc_info=True)
        return jsonify({
            "status": "success",
            "response": "Désolé, j'ai rencontré un petit souci technique pour répondre. Réessayez avec une question simple (ex : météo, bornes d'eau, bilan simulation).",
            "suggested_questions": ["Quelle est la météo ici ?", "Où sont les bornes incendie ?", "Que faire en cas d'incendie ?"],
            "type": "error_fallback",
        })


@app.route("/api/historical/synthesis", methods=["GET"])
def api_historical_synthesis():
    """Retourne la synthèse statistique de la base historique BDIFF."""
    return jsonify({"status": "success", "synthesis": get_historical_synthesis()})


# ==============================================================================
# ROUTES OPEN-DATA, VALIDATION, HYDRAULIQUE & PRÉVENTION
# ==============================================================================
@app.route("/api/ign/geocode", methods=["GET"])
def api_ign_geocode():
    """Géocodage Géoplateforme IGN (commune, adresse, lieu-dit en France métropolitaine)."""
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify({"status": "success", "results": []})
    return jsonify({"status": "success", "results": geocode_address(q, limit=5)})


@app.route("/api/meteo", methods=["GET"])
def api_meteo():
    """Météo temps réel Open-Meteo (AROME 1,3 km / ECMWF), FWI Van Wagner et qualité de l'air CAMS."""
    lat = request.args.get("lat", default=43.531, type=float)
    lon = request.args.get("lon", default=5.612, type=float)
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    weather = fetch_current_weather(lat, lon)
    cams = fetch_air_quality_cams(lat, lon)
    last_ops_context["meteo"] = weather
    last_ops_context["cams"] = cams
    return jsonify({"status": "success", "weather": weather, "air_quality": cams})


@app.route("/api/satellites/firms", methods=["GET"])
def api_satellites_firms():
    """Détections thermiques satellitaires NASA FIRMS (MODIS / VIIRS) via clé .env."""
    source = request.args.get("source", default="VIIRS_SNPP_NRT", type=str)
    days = request.args.get("days", default=2, type=int)
    data = fetch_firms_hotspots(source=source, day_range=days)
    last_ops_context["firms"] = data
    return jsonify({"status": "success", **data})


@app.route("/api/satellites/effis", methods=["GET"])
def api_satellites_effis():
    """Périmètres satellitaires des surfaces brûlées Copernicus EFFIS (`modis.ba.poly`)."""
    return jsonify({"status": "success", **fetch_effis_burnt_areas(max_features=20)})


@app.route("/api/water_points", methods=["GET"])
def api_water_points():
    """Retourne les bornes incendie, citernes et plans d'eau (OSM + IGN BD TOPO) dans un rayon <= 100 km."""
    lat = request.args.get("lat", default=43.531, type=float)
    lon = request.args.get("lon", default=5.612, type=float)
    radius_m = min(100000, max(500, request.args.get("radius_m", default=3000, type=int)))
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400
    data = fetch_water_points(lat, lon, radius_m=radius_m)
    # Sécurité stricte : aucun point au-delà de 100 km
    filtered = [p for p in data.get("water_points", []) if float(p.get("distance_km", 0.0)) <= 100.0]
    data = {**data, "water_points": filtered, "count": len(filtered)}
    last_ops_context["water_points"] = data
    return jsonify({"status": "success", "points": filtered, **data})


@app.route("/api/validation/scenarios", methods=["GET"])
def api_validation_scenarios():
    """Liste les incendies historiques de référence disponibles pour le benchmark IoU/Dice."""
    return jsonify({"status": "success", "scenarios": list_validation_scenarios()})


@app.route("/api/validation/run", methods=["POST"])
def api_validation_run():
    """Rejoue un incendie historique réel (ERA5 + EFFIS/BDIFF) et calcule IoU & Sørensen-Dice."""
    data = request.get_json() or {}
    scenario_id = str(data.get("scenario_id", "BDIFF-2021-83-01"))
    try:
        result = run_historical_validation(scenario_id)
        last_ops_context["validation"] = result
        return jsonify({"status": "success", **result})
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        logger.error(f"Erreur validation historique : {exc}", exc_info=True)
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/historical/import_bdiff", methods=["POST"])
def api_import_bdiff():
    """Importe un export CSV BDIFF (soit transmis en texte, soit depuis data/bdiff_sample.csv)."""
    data = request.get_json() or {}
    csv_text = data.get("csv_text")
    use_sample = bool(data.get("use_sample", False))

    try:
        if csv_text:
            summary = import_bdiff_csv_text(str(csv_text))
        elif use_sample:
            sample_path = os.path.join(config.DATA_DIR, "bdiff_sample.csv")
            summary = import_bdiff_csv_file(sample_path)
        else:
            return jsonify({"status": "error", "message": "Fournissez csv_text ou use_sample=true"}), 400
        return jsonify({"status": "success", "import_summary": summary, "synthesis": get_historical_synthesis()})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/ops/hydraulics", methods=["POST"])
def api_ops_hydraulics():
    """Dimensionnement opérationnel complet (PEI OSM+BD TOPO, bilan hydraulique, norias, ARI)."""
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    fire_type = str(data.get("fire_type", "foret"))
    default_area = 15.0
    if current_simulation is not None:
        default_area = max(1.0, current_simulation.get_metrics().burned_area_ha)
    active_area_ha = float(data.get("active_area_ha", default_area))
    elevation_delta_m = float(data.get("elevation_delta_m", 25.0))
    hose_length_m = float(data.get("hose_length_m", 200.0))
    vehicle_type = str(data.get("vehicle_type", "CCGC_12000"))
    bottle_volume_l = float(data.get("bottle_volume_l", 6.8))
    pressure_bar = float(data.get("pressure_bar", 300.0))
    consumption_l_min = float(data.get("consumption_l_min", 60.0))
    intervention_hours = float(data.get("intervention_hours", 4.0))
    binomes_on_line = int(data.get("binomes_on_line", 2))

    water_data = fetch_water_points(lat, lon, radius_m=3000)
    water_points = water_data.get("water_points", [])
    nearest_dist_km = water_points[0]["distance_km"] if water_points else 2.5

    hydraulic = compute_hydraulic_balance(
        fire_type=fire_type,
        active_area_ha=active_area_ha,
        elevation_delta_m=elevation_delta_m,
        hose_length_m=hose_length_m,
        water_points=water_points,
    )
    noria = compute_noria_plan(
        required_flow_l_min=hydraulic["required_flow_l_min"],
        distance_km=max(0.5, nearest_dist_km),
        vehicle_type=vehicle_type,
    )
    ari = compute_ari_and_rotations(
        bottle_volume_l=bottle_volume_l,
        pressure_bar=pressure_bar,
        consumption_l_min=consumption_l_min,
        intervention_hours=intervention_hours,
        binomes_on_line=binomes_on_line,
    )

    payload = {
        "water_sources": water_data,
        "hydraulic_balance": hydraulic,
        "noria": noria,
        "ari": ari,
    }
    last_ops_context["hydraulics"] = payload
    return jsonify({"status": "success", **payload})


@app.route("/api/prevention/analyze", methods=["POST"])
def api_prevention_analyze():
    """Cartographie WUI (BD TOPO × BD Forêt V2) + itinéraires A* évacuation & accès secours IGN."""
    global current_geogrid, current_simulation
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    grid = current_geogrid
    if grid is None or not (grid.bbox[0] <= lat <= grid.bbox[2] and grid.bbox[1] <= lon <= grid.bbox[3]):
        grid = create_initial_geogrid(lat, lon, duration_hours=12.0, use_bdforet=True)

    wui = analyze_wui_interfaces(lat, lon, geogrid=grid, simulation=current_simulation)
    stations = get_fire_stations(fire_lat=lat, fire_lon=lon, max_stations=5)
    routes = compute_evacuation_and_access_routes(
        origin_lat=lat,
        origin_lon=lon,
        geogrid=grid,
        simulation=current_simulation,
        stations=stations,
    )

    last_ops_context["wui"] = wui
    return jsonify({"status": "success", "wui": wui, "routes": routes})


# ==============================================================================
# NOUVELLES ROUTES : HISTORIQUE SIMULATIONS, POINTS SENSIBLES, ARRIVÉE & ALERTE
# ==============================================================================
@app.route("/api/history/list", methods=["GET"])
def api_history_list():
    """Retourne l'historique complet de toutes les simulations réalisées."""
    sims = history_manager.list_simulations(include_overlays=False)
    return jsonify({"status": "success", "count": len(sims), "simulations": sims})


@app.route("/api/history/<sim_id>", methods=["GET"])
def api_history_get(sim_id: str):
    """Récupère une simulation passée complète (y compris son overlay) pour l'afficher sur la carte."""
    rec = history_manager.get_simulation(sim_id)
    if rec is None:
        return jsonify({"status": "error", "message": "Simulation introuvable dans l'historique"}), 404
    return jsonify({"status": "success", "simulation": rec})


@app.route("/api/history/delete", methods=["POST"])
def api_history_delete():
    """Supprime une simulation de l'historique."""
    data = request.get_json() or {}
    deleted = history_manager.delete_simulation(str(data.get("id", "")))
    return jsonify({"status": "success", "deleted": deleted})


@app.route("/api/history/clear", methods=["POST"])
def api_history_clear():
    """Efface tout l'historique des simulations."""
    history_manager.clear()
    return jsonify({"status": "success"})


@app.route("/api/ignition/detect", methods=["POST"])
def api_ignition_detect():
    """
    Détecte les points sensibles au départ de feu (Indice ISE 0–100) dans le secteur
    de la caserne SDIS sélectionnée (ou autour des coordonnées fournies si aucune caserne).
    """
    global current_geogrid
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    station_name = data.get("station_name")
    radius_km = float(data.get("watch_radius_km", alert_manager.watch_radius_km or 20.0))

    station = alert_manager.selected_station
    if station_name:
        cfg = alert_manager.configure(active=alert_manager.active, station_name=station_name, watch_radius_km=radius_km)
        station = cfg.get("station")

    if station is None and not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    res = detect_sensitive_ignition_points(
        lat=lat,
        lon=lon,
        geogrid=None if station else current_geogrid,
        max_points=10,
        station=station,
        radius_km=radius_km,
    )
    last_ops_context["ignition_points"] = res
    return jsonify({"status": "success", **res})


@app.route("/api/rescue/arrival", methods=["POST"])
def api_rescue_arrival():
    """Calcule la chronologie claire d'arrivée des pompiers (ETA, distances routières, renforts)."""
    global current_keyframes
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    plan = compute_rescue_arrival_plan(lat, lon, keyframes=current_keyframes, max_stations=4)
    last_ops_context["rescue_arrival"] = plan
    return jsonify({"status": "success", "rescue_arrival": plan})


@app.route("/api/rescue/plan", methods=["POST"])
def api_rescue_plan():
    """
    Calcule le plan d'intervention multi-casernes avec itinéraires routiers IGN réels :
    - Caserne principale (1er appel) + stratégie (départ, tête, flanc gauche/droit, arrière, point carte)
    - Renforts planifiés à T+Xh (ex. T+3h) sur cible dynamique du front ou point personnalisé.
    Si `apply_to_simulation=true`, relance également la simulation avec les lignes d'arrêt SDIS !
    """
    global current_geogrid, current_simulation, current_keyframes, current_explanation
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    primary_station_name = data.get("primary_station_name")
    primary_strategy = str(data.get("primary_strategy", "start"))
    primary_custom = data.get("primary_custom_target")
    reinforcements = data.get("reinforcements") or []
    apply_to_sim = bool(data.get("apply_to_simulation", False))

    plan = compute_multi_station_intervention_plan(
        fire_lat=lat,
        fire_lon=lon,
        primary_station_name=primary_station_name,
        primary_strategy=primary_strategy,
        primary_custom_target=primary_custom,
        reinforcements=reinforcements,
        simulation=current_simulation,
        keyframes=current_keyframes,
    )

    sim_payload = None
    if apply_to_sim:
        duration_hours = float(data.get("duration_hours", 24.0))
        duration_hours = max(config.MIN_SIMULATION_HOURS, min(config.MAX_SIMULATION_HOURS, duration_hours))
        wind_speed_kmh = float(data.get("wind_speed_kmh", current_simulation.wind_speed_kmh if current_simulation else 20.0))
        wind_direction_deg = float(data.get("wind_direction_deg", current_simulation.wind_direction_deg if current_simulation else 315.0))
        humidity_pct = float(data.get("humidity_pct", current_simulation.humidity_pct if current_simulation else 35.0))
        precipitation_mm_h = float(data.get("precipitation_mm_h", current_simulation.precipitation_mm_h if current_simulation else 0.0))

        if current_geogrid is None or not (
            current_geogrid.bbox[0] <= lat <= current_geogrid.bbox[2]
            and current_geogrid.bbox[1] <= lon <= current_geogrid.bbox[3]
        ):
            current_geogrid = create_initial_geogrid(lat, lon, duration_hours, use_bdforet=True)

        current_simulation = FireSimulation(
            geogrid=current_geogrid,
            start_lat=lat,
            start_lon=lon,
            time_step_minutes=config.FIXED_TIME_STEP_MINUTES,
            wind_speed_kmh=wind_speed_kmh,
            wind_direction_deg=wind_direction_deg,
            humidity_pct=humidity_pct,
            precipitation_mm_h=precipitation_mm_h,
            interventions=plan["engine_interventions"],
        )
        current_keyframes = current_simulation.run_multi_day_simulation(duration_hours, max_keyframes=60)
        current_explanation = current_simulation.get_global_explanation()
        min_lat, min_lon, max_lat, max_lon = current_geogrid.bbox
        sim_payload = {
            "bbox": {"min_lat": min_lat, "min_lon": min_lon, "max_lat": max_lat, "max_lon": max_lon},
            "keyframes": current_keyframes,
            "explanation": current_explanation,
            "terrain_stats": current_geogrid.get_terrain_distribution(),
            "elevation_stats": current_geogrid.get_elevation_stats(),
        }

    return jsonify({"status": "success", "plan": plan, "simulation": sim_payload})


@app.route("/api/alert/config", methods=["GET", "POST"])
def api_alert_config():
    """Configure ou consulte le Mode Alerte Caserne SDIS."""
    if request.method == "GET":
        return jsonify({"status": "success", **alert_manager.get_status()})

    data = request.get_json() or {}
    active = bool(data.get("active", True))
    station_name = data.get("station_name")
    watch_radius_km = float(data.get("watch_radius_km", 30.0))
    status = alert_manager.configure(active=active, station_name=station_name, watch_radius_km=watch_radius_km)
    return jsonify({"status": "success", **status})


@app.route("/api/alert/evaluate", methods=["POST"])
def api_alert_evaluate():
    """Évalue le plan d'alerte et d'intervention concret pour la caserne choisie face à un départ de feu."""
    global current_simulation, current_geogrid, current_keyframes
    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    station_name = data.get("station_name")
    watch_radius_km = data.get("watch_radius_km")

    if not _is_in_france(lat, lon):
        return jsonify({"status": "error", "message": "Coordonnées hors France métropolitaine"}), 400

    if station_name:
        alert_manager.configure(
            active=True,
            station_name=station_name,
            watch_radius_km=float(watch_radius_km) if watch_radius_km is not None else alert_manager.watch_radius_km,
        )

    evaluation = alert_manager.evaluate_alert(
        fire_lat=lat,
        fire_lon=lon,
        simulation=current_simulation,
        geogrid=current_geogrid,
        keyframes=current_keyframes,
    )
    last_ops_context["station_alert"] = evaluation
    return jsonify({"status": "success", "alert": evaluation})


# ==============================================================================
# POINT D'ENTRÉE PRINCIPAL
# ==============================================================================
if __name__ == "__main__":
    mobile_url = _get_mobile_url()
    print("=" * 72)
    print("  P.A.V. (SDIS PyroSim) — Prévention, Alerte & Vigilance Incendies")
    print(f"  Accès ordinateur : http://127.0.0.1:{config.SERVER_PORT}")
    print(f"  Accès téléphone (Wi-Fi / QR Code) : {mobile_url}")
    print("  Sources Open-Data : IGN Géoplateforme, Open-Meteo, EFFIS, FIRMS, OSM")
    print("=" * 72)
    app.run(host=config.SERVER_HOST, port=config.SERVER_PORT, debug=config.FLASK_DEBUG)
