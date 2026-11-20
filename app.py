"""
app.py - Serveur Web et Interface Utilisateur (SDIS PyroSim Version 4).
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 4 - Réalisme physique, BDIFF & Chatbot).

Responsabilité :
Ce module orchestre l'interface web opérationnelle :
1. Fond cartographique OpenStreetMap + Estompage permanent du relief (Hillshade RGE ALTI®).
2. Verrouillage strict de la navigation sur la France métropolitaine.
3. Casernes SDIS de France consolidées en MarkerCluster.
4. Moteur physique biophysique sans périmètre fixe, éliminant la sur-combustion « tout noir ».
5. Timeline interactive jusqu'à 10 jours (240 h) avec résolution fixe 100 m / 1 ha.
6. Onglet d'inspection GPS avec justification biophysique causale complète (pourquoi ça brûle ou non).
7. Onglet Chatbot IA expert connecté aux données réelles BDIFF, à la télémétrie active et aux points GPS.
"""

import os
import logging
from typing import Dict, Any, Optional

from flask import Flask, jsonify, request, render_template_string

import config
from map_loader import create_initial_geogrid, GeoGrid
from fire_model import FireSimulation, format_duration_str
from stations_loader import get_fire_stations
from gps_inspector import GPSInspector
from historical_data import get_historical_synthesis, get_fire_by_id_or_name
from chatbot import FireChatbot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("app")

app = Flask(__name__)

# État global de session
current_geogrid: Optional[GeoGrid] = None
current_simulation: Optional[FireSimulation] = None
current_keyframes: list = []
current_explanation: Optional[Dict[str, Any]] = None
inspector: GPSInspector = GPSInspector()
chatbot: FireChatbot = FireChatbot()

# ==============================================================================
# TEMPLATE HTML / CSS / JAVASCRIPT (INTERFACE SDIS VERSION 4)
# ==============================================================================
INDEX_HTML = """<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>SDIS PyroSim - Version 4 (BDIFF & Chatbot IA)</title>
    <!-- Leaflet CSS -->
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
    <!-- Leaflet MarkerCluster CSS -->
    <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css" />
    <link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css" />
    <!-- FontAwesome -->
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css" />
    <style>
        :root {
            --sdis-red: #c0392b;
            --sdis-dark-red: #962d22;
            --fire-orange: #e67e22;
            --dark-navy: #1e272e;
            --panel-bg: rgba(30, 39, 46, 0.96);
            --border-color: rgba(255, 255, 255, 0.15);
            --text-light: #f5f6fa;
            --text-muted: #d2dae2;
            --blue-accent: #2980b9;
            --green-accent: #27ae60;
            --purple-accent: #8e44ad;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        }

        body, html {
            height: 100%;
            width: 100%;
            overflow: hidden;
            background: #000;
        }

        #map {
            height: 100vh;
            width: 100vw;
            z-index: 1;
        }

        /* Panneau latéral SDIS */
        .sidebar {
            position: absolute;
            top: 18px;
            left: 18px;
            width: 460px;
            max-height: calc(100vh - 36px);
            background: var(--panel-bg);
            backdrop-filter: blur(14px);
            -webkit-backdrop-filter: blur(14px);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            z-index: 1000;
            color: var(--text-light);
            display: flex;
            flex-direction: column;
            box-shadow: 0 14px 40px rgba(0,0,0,0.65);
            overflow: hidden;
        }

        .header {
            padding: 14px 18px;
            background: linear-gradient(135deg, var(--sdis-dark-red), var(--sdis-red));
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .header h1 {
            font-size: 1.15rem;
            font-weight: 700;
            display: flex;
            align-items: center;
            gap: 10px;
        }

        .header .badge {
            background: rgba(0, 0, 0, 0.4);
            padding: 4px 10px;
            border-radius: 20px;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.5px;
        }

        /* Barre d'onglets (3 Onglets) */
        .tab-bar {
            display: flex;
            background: rgba(0, 0, 0, 0.45);
            border-bottom: 1px solid var(--border-color);
        }

        .tab-btn {
            flex: 1;
            padding: 11px 8px;
            font-size: 0.8rem;
            font-weight: 600;
            color: var(--text-muted);
            background: none;
            border: none;
            cursor: pointer;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            transition: all 0.2s ease;
            border-bottom: 3px solid transparent;
        }

        .tab-btn:hover { color: #fff; background: rgba(255, 255, 255, 0.05); }
        .tab-btn.active {
            color: #fff;
            border-bottom-color: var(--sdis-red);
            background: rgba(255, 255, 255, 0.08);
        }

        /* Mode de clic */
        .click-mode-selector {
            display: flex;
            background: rgba(0, 0, 0, 0.35);
            padding: 3px;
            border-radius: 8px;
            border: 1px solid var(--border-color);
            margin-bottom: 10px;
        }

        .mode-btn {
            flex: 1;
            padding: 7px;
            font-size: 0.76rem;
            font-weight: 600;
            background: none;
            border: none;
            color: var(--text-muted);
            cursor: pointer;
            border-radius: 6px;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
            transition: all 0.2s;
        }

        .mode-btn.active { background: var(--sdis-red); color: #fff; }
        .mode-btn.mode-inspect.active { background: var(--blue-accent); }

        .content {
            padding: 16px;
            display: flex;
            flex-direction: column;
            gap: 14px;
            overflow-y: auto;
            max-height: calc(100vh - 165px);
        }

        .tab-pane { display: none; flex-direction: column; gap: 12px; }
        .tab-pane.active { display: flex; }

        .section-title {
            font-size: 0.78rem;
            font-weight: 700;
            color: var(--text-muted);
            text-transform: uppercase;
            letter-spacing: 0.8px;
            margin-bottom: 8px;
            display: flex;
            align-items: center;
            gap: 7px;
        }

        .card {
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 12px 14px;
        }

        /* Télémétrie */
        .metrics-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 8px;
        }

        .metric-box {
            background: rgba(0, 0, 0, 0.35);
            border-radius: 6px;
            padding: 9px;
            text-align: center;
            border-left: 3px solid var(--sdis-red);
        }

        .metric-value {
            font-size: 1.25rem;
            font-weight: 800;
            color: #fff;
            margin-top: 2px;
        }

        .metric-label {
            font-size: 0.7rem;
            color: var(--text-muted);
            text-transform: uppercase;
        }

        /* Boutons */
        .btn {
            border: none;
            border-radius: 6px;
            padding: 10px;
            font-size: 0.84rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s ease;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            color: #fff;
        }

        .btn-primary { background: #27ae60; }
        .btn-primary:hover { background: #2ecc71; }
        .btn-warning { background: #d35400; }
        .btn-warning:hover { background: #e67e22; }
        .btn-secondary { background: #4b6584; }
        .btn-secondary:hover { background: #778ca3; }
        .btn:disabled { opacity: 0.45; cursor: not-allowed; }

        .form-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 6px;
            font-size: 0.82rem;
        }

        input[type="number"], input[type="range"] {
            background: rgba(0, 0, 0, 0.45);
            border: 1px solid var(--border-color);
            color: #fff;
            padding: 5px 8px;
            border-radius: 6px;
            outline: none;
        }

        /* Timeline Player */
        .timeline-controls {
            display: flex;
            align-items: center;
            gap: 6px;
            margin-top: 8px;
        }

        .timeline-slider {
            width: 100%;
            cursor: pointer;
        }

        /* Cartes d'inspection */
        .point-card {
            background: rgba(0, 0, 0, 0.35);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 11px;
            margin-bottom: 10px;
            border-left: 4px solid var(--blue-accent);
            display: flex;
            flex-direction: column;
            gap: 6px;
            cursor: pointer;
        }

        .point-card.state-sain { border-left-color: #27ae60; }
        .point-card.state-en_feu { border-left-color: #e74c3c; }
        .point-card.state-brule { border-left-color: #7f8c8d; }

        .point-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .point-title { font-weight: 700; font-size: 0.86rem; color: #fff; }

        .point-badge {
            font-size: 0.7rem;
            padding: 2px 7px;
            border-radius: 12px;
            font-weight: 600;
            text-transform: uppercase;
        }

        .badge-sain { background: rgba(39, 174, 96, 0.25); color: #2ecc71; border: 1px solid #27ae60; }
        .badge-en_feu { background: rgba(231, 76, 60, 0.25); color: #e74c3c; border: 1px solid #e74c3c; }
        .badge-brule { background: rgba(127, 140, 141, 0.25); color: #bdc3c7; border: 1px solid #7f8c8d; }
        .badge-hors_zone { background: rgba(243, 156, 18, 0.25); color: #f39c12; border: 1px solid #f39c12; }

        .timeline-box {
            background: rgba(255, 255, 255, 0.04);
            border-radius: 6px;
            padding: 7px 9px;
            font-size: 0.76rem;
            line-height: 1.35;
            color: #ecf0f1;
            border: 1px dashed var(--border-color);
        }

        .justif-box {
            background: rgba(41, 128, 185, 0.12);
            border-left: 3px solid var(--blue-accent);
            border-radius: 4px;
            padding: 7px 9px;
            font-size: 0.75rem;
            line-height: 1.4;
            color: #dff9fb;
        }

        .justif-box.justif-burned {
            background: rgba(231, 76, 60, 0.12);
            border-left-color: var(--sdis-red);
            color: #ffcccc;
        }

        .btn-delete-point {
            background: none;
            border: none;
            color: #e74c3c;
            cursor: pointer;
            font-size: 0.8rem;
        }

        /* Bannière d'état */
        .status-banner {
            padding: 8px 11px;
            border-radius: 6px;
            font-size: 0.78rem;
            display: flex;
            align-items: center;
            gap: 8px;
            background: rgba(230, 126, 34, 0.15);
            border: 1px solid var(--fire-orange);
            color: #f39c12;
        }

        /* Icônes de carte */
        .station-icon {
            background: #c0392b;
            color: white;
            border-radius: 50%;
            width: 22px;
            height: 22px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 11px;
            box-shadow: 0 2px 6px rgba(0,0,0,0.5);
            border: 2px solid #ffffff;
        }

        .inspect-marker-icon {
            background: #2980b9;
            color: white;
            border-radius: 50%;
            width: 24px;
            height: 24px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 11px;
            font-weight: bold;
            box-shadow: 0 2px 6px rgba(0,0,0,0.5);
            border: 2px solid #ffffff;
        }

        .marker-cluster-small, .marker-cluster-medium, .marker-cluster-large {
            background-color: rgba(192, 57, 43, 0.4) !important;
        }
        .marker-cluster-small div, .marker-cluster-medium div, .marker-cluster-large div {
            background-color: rgba(192, 57, 43, 0.85) !important;
            color: #fff !important;
            font-weight: 700 !important;
        }

        /* ========================================================= */
        /* INTERFACE CHATBOT IA (NOUVEAU DANS VERSION 4)             */
        /* ========================================================= */
        .chat-container {
            display: flex;
            flex-direction: column;
            height: 520px;
            gap: 10px;
        }

        .chat-messages {
            flex: 1;
            overflow-y: auto;
            display: flex;
            flex-direction: column;
            gap: 10px;
            padding-right: 4px;
        }

        .chat-bubble {
            padding: 10px 12px;
            border-radius: 10px;
            font-size: 0.81rem;
            line-height: 1.45;
            max-width: 90%;
            word-wrap: break-word;
        }

        .chat-bubble-user {
            align-self: flex-end;
            background: #2980b9;
            color: #fff;
            border-bottom-right-radius: 2px;
        }

        .chat-bubble-bot {
            align-self: flex-start;
            background: rgba(255, 255, 255, 0.08);
            border: 1px solid var(--border-color);
            color: #f5f6fa;
            border-bottom-left-radius: 2px;
        }

        .chat-bubble-bot strong { color: #f39c12; }
        .chat-bubble-bot code { background: rgba(0,0,0,0.4); padding: 1px 4px; border-radius: 3px; font-family: monospace; }
        .chat-bubble-bot ul { margin-left: 16px; margin-top: 4px; }

        .chat-pills {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
        }

        .chat-pill {
            background: rgba(255, 255, 255, 0.08);
            border: 1px solid var(--border-color);
            color: var(--text-muted);
            border-radius: 14px;
            padding: 4px 10px;
            font-size: 0.72rem;
            cursor: pointer;
            transition: all 0.2s;
        }

        .chat-pill:hover {
            background: var(--sdis-red);
            color: #fff;
            border-color: var(--sdis-red);
        }

        .chat-input-row {
            display: flex;
            gap: 6px;
        }

        .chat-input {
            flex: 1;
            background: rgba(0, 0, 0, 0.45);
            border: 1px solid var(--border-color);
            color: #fff;
            padding: 8px 12px;
            border-radius: 6px;
            outline: none;
            font-size: 0.82rem;
        }

        .chat-send-btn {
            background: var(--sdis-red);
            color: white;
            border: none;
            border-radius: 6px;
            padding: 0 14px;
            cursor: pointer;
            transition: background 0.2s;
        }
        .chat-send-btn:hover { background: var(--sdis-dark-red); }

        /* Carte d'explication globale */
        .explanation-card {
            background: rgba(230, 126, 34, 0.12);
            border: 1px solid var(--fire-orange);
            border-radius: 8px;
            padding: 10px 12px;
            font-size: 0.78rem;
            line-height: 1.45;
            color: #f8c291;
        }
    </style>
</head>
<body>

    <div id="map"></div>

    <div class="sidebar">
        <div class="header">
            <h1><i class="fa-solid fa-fire-flame-curved"></i> SDIS PyroSim</h1>
            <span class="badge">V4 BDIFF & IA</span>
        </div>

        <!-- Barre d'onglets (3 Onglets) -->
        <div class="tab-bar">
            <button class="tab-btn active" id="btnTabSim" onclick="switchTab('tabSim')">
                <i class="fa-solid fa-gamepad"></i> Simulation
            </button>
            <button class="tab-btn" id="btnTabInspect" onclick="switchTab('tabInspect')">
                <i class="fa-solid fa-crosshairs"></i> Analyse GPS (<span id="inspectCountBadge">0</span>)
            </button>
            <button class="tab-btn" id="btnTabChat" onclick="switchTab('tabChat')">
                <i class="fa-solid fa-robot"></i> Chatbot IA
            </button>
        </div>

        <div class="content">
            <!-- Sélecteur de mode de clic -->
            <div class="click-mode-selector">
                <button id="modeFireBtn" class="mode-btn active" onclick="setClickMode('fire')">
                    <i class="fa-solid fa-fire"></i> Mode Départ Feu
                </button>
                <button id="modeInspectBtn" class="mode-btn mode-inspect" onclick="setClickMode('inspect')">
                    <i class="fa-solid fa-location-crosshairs"></i> Mode Inspection GPS
                </button>
            </div>

            <div id="statusBanner" class="status-banner">
                <i class="fa-solid fa-info-circle"></i>
                <span id="statusText">Placez le départ sur la carte, réglez la durée (jusqu'à 10 jours) et cliquez sur « Lancer la simulation ».</span>
            </div>

            <!-- ======================================================= -->
            <!-- ONGLET 1 : SIMULATION & CONTRÔLES                       -->
            <!-- ======================================================= -->
            <div id="tabSim" class="tab-pane active">
                <div class="card">
                    <div class="section-title"><i class="fa-solid fa-stopwatch"></i> Durée de la Simulation (Option B)</div>
                    <div class="form-row">
                        <span>Jours (0 à 10) :</span>
                        <input type="number" id="inputDays" min="0" max="10" value="1" style="width:70px;" onchange="onDurationInputsChange()">
                    </div>
                    <div class="form-row">
                        <span>Heures (0 à 23) :</span>
                        <input type="number" id="inputHours" min="0" max="23" value="0" style="width:70px;" onchange="onDurationInputsChange()">
                    </div>
                    <div class="form-row" style="margin-top:4px;">
                        <span>Curseur continu (1h - 240h) :</span>
                        <span id="totalDurationLabel" style="font-weight:700; color:#e67e22;">24 h (1j 00h)</span>
                    </div>
                    <input type="range" id="durationRange" min="1" max="240" value="24" style="width:100%;" oninput="onDurationSliderChange(this.value)">
                    <div style="font-size:0.72rem; color:var(--text-muted); margin-top:4px;">
                        Résolution fixe : <b>100 m / cellule (1 ha)</b>. Calibré sur les vitesses réelles BDIFF.
                    </div>
                </div>

                <div class="card">
                    <div class="section-title"><i class="fa-solid fa-play"></i> Lancement du Calcul</div>
                    <!-- Bouton explicite : la simulation ne démarre jamais automatiquement -->
                    <button id="btnLaunch" class="btn btn-primary" style="width:100%;" onclick="launchSimulation()">
                        <i class="fa-solid fa-fire-burner"></i> Lancer la simulation
                    </button>

                    <!-- Curseur temporel (Timeline interactive Option A) -->
                    <div class="timeline-slider-container" style="margin-top:12px;">
                        <div class="form-row" style="margin-bottom:4px;">
                            <span style="font-weight:600;"><i class="fa-solid fa-timeline"></i> Curseur Temporel :</span>
                            <span id="sliderTimeLabel" style="font-weight:700; color:#e67e22;">T+00h 00min</span>
                        </div>
                        <input type="range" id="timelineSlider" class="timeline-slider" min="0" max="0" value="0" disabled oninput="onTimelineSliderChange(this.value)">
                    </div>

                    <div class="timeline-controls">
                        <button id="btnPlayTimeline" class="btn btn-warning" style="flex:1;" disabled onclick="toggleTimelinePlay()">
                            <i class="fa-solid fa-play"></i> <span id="playTimelineText">Lecture</span>
                        </button>
                        <button id="btnStepBack" class="btn btn-secondary" style="padding:9px 12px;" disabled onclick="stepTimeline(-1)">
                            <i class="fa-solid fa-backward-step"></i>
                        </button>
                        <button id="btnStepForward" class="btn btn-secondary" style="padding:9px 12px;" disabled onclick="stepTimeline(1)">
                            <i class="fa-solid fa-forward-step"></i>
                        </button>
                    </div>

                    <div class="form-row" style="margin-top:10px;">
                        <span>Vitesse de lecture :</span>
                        <input type="range" id="speedSlider" min="1" max="10" value="5" style="width:120px;">
                    </div>
                </div>

                <!-- Télémétrie SDIS -->
                <div class="card">
                    <div class="section-title"><i class="fa-solid fa-chart-line"></i> Télémétrie SDIS (au curseur T)</div>
                    <div class="metrics-grid">
                        <div class="metric-box">
                            <div class="metric-label">Temps Écoulé</div>
                            <div class="metric-value" id="valTime">00h 00min</div>
                        </div>
                        <div class="metric-box" style="border-left-color: #e74c3c;">
                            <div class="metric-label">Surface Brûlée</div>
                            <div class="metric-value" id="valArea">0.0 ha</div>
                        </div>
                        <div class="metric-box" style="border-left-color: #f39c12;">
                            <div class="metric-label">Front Actif</div>
                            <div class="metric-value" id="valActive">0 foyers</div>
                        </div>
                        <div class="metric-box" style="border-left-color: #27ae60;">
                            <div class="metric-label">Îlots Préservés</div>
                            <div class="metric-value" id="valSpared">0 ha</div>
                        </div>
                    </div>
                    <div id="geoStats" style="margin-top:8px; font-size:0.73rem; color:var(--text-muted); line-height: 1.35;">
                        Altimétrie : -- | Relief : --
                    </div>
                </div>

                <!-- Résumé Explicatif Biophysique (Nouveau V4) -->
                <div id="explanationContainer" style="display:none;">
                    <div class="explanation-card">
                        <div style="font-weight:700; margin-bottom:4px;"><i class="fa-solid fa-brain"></i> Synthèse Biophysique de la Propagation :</div>
                        <div id="explanationText">--</div>
                    </div>
                </div>

                <div class="card">
                    <div class="section-title"><i class="fa-solid fa-layer-group"></i> Couches Cartographiques</div>
                    <div class="form-row">
                        <label><input type="checkbox" id="layerFireCheck" checked onchange="updateLayersVisibility()"> Nappe de propagation du feu</label>
                    </div>
                    <div class="form-row">
                        <label><input type="checkbox" id="layerReliefCheck" checked onchange="updateLayersVisibility()"> Estompage du relief IGN (Hillshade)</label>
                    </div>
                    <div class="form-row">
                        <label><input type="checkbox" id="layerStationsCheck" checked onchange="updateLayersVisibility()"> Casernes SDIS de France</label>
                    </div>
                </div>
            </div>

            <!-- ======================================================= -->
            <!-- ONGLET 2 : ANALYSE GPS & JUSTIFICATION DÉTAILLÉE       -->
            <!-- ======================================================= -->
            <div id="tabInspect" class="tab-pane">
                <div class="card" style="border-left: 3px solid var(--blue-accent);">
                    <div class="section-title"><i class="fa-solid fa-crosshairs"></i> Justification Biophysique par Point</div>
                    <div style="font-size:0.78rem; color:var(--text-muted); line-height:1.4;">
                        1. Activez <b>Mode Inspection GPS</b> ci-dessus.<br>
                        2. Cliquez sur n'importe quel point (habitation, colline, route, lac).<br>
                        3. Le système explique <b>pourquoi ce point a brûlé ou a été épargné</b> (bilan thermique, effet de la pente, seuil d'allumage ou barrières).
                    </div>
                </div>

                <div class="card">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                        <div class="section-title" style="margin:0;"><i class="fa-solid fa-list-ul"></i> Points Suivis</div>
                        <button class="btn btn-secondary" style="padding:4px 8px; font-size:0.75rem;" onclick="clearAllInspectedPoints()">
                            <i class="fa-solid fa-trash"></i> Tout effacer
                        </button>
                    </div>
                    <div id="inspectedPointsList">
                        <div style="font-size:0.8rem; color:var(--text-muted); text-align:center; padding:15px;">
                            Aucun point GPS inspecté.<br>Passez en mode inspection et cliquez sur la carte.
                        </div>
                    </div>
                </div>
            </div>

            <!-- ======================================================= -->
            <!-- ONGLET 3 : CHATBOT IA EXPERT INCENDIES (NOUVEAU V4)    -->
            <!-- ======================================================= -->
            <div id="tabChat" class="tab-pane">
                <div class="chat-container">
                    <!-- Fil de discussion -->
                    <div class="chat-messages" id="chatMessages">
                        <div class="chat-bubble chat-bubble-bot">
                            👋 <b>Bonjour ! Je suis l'assistant IA de SDIS PyroSim.</b><br>
                            Je suis connecté à la base historique <b>BDIFF</b> (grands feux français), à la télémétrie de la simulation en cours et aux bilans thermiques de vos points GPS.<br><br>
                            Posez-moi vos questions ou cliquez sur une suggestion ci-dessous :
                        </div>
                    </div>

                    <!-- Pilules de questions suggérées -->
                    <div class="chat-pills" id="chatPills">
                        <button class="chat-pill" onclick="sendChatPrompt('Bilan complet de la simulation en cours')">📊 Bilan de la simulation</button>
                        <button class="chat-pill" onclick="sendChatPrompt('Quels sont les plus grands feux historiques en France ?')">🔥 Feux historiques BDIFF</button>
                        <button class="chat-pill" onclick="sendChatPrompt('Quelles sont les zones à risques majeurs en France ?')">🗺️ Zones à risques</button>
                        <button class="chat-pill" onclick="sendChatPrompt('Pourquoi certaines zones ne brûlent pas ?')">🔬 Explication physique</button>
                    </div>

                    <!-- Champ de saisie -->
                    <div class="chat-input-row">
                        <input type="text" id="chatInput" class="chat-input" placeholder="Posez une question ou tapez un point lat, lon..." onkeydown="onChatInputKeyDown(event)">
                        <button class="chat-send-btn" onclick="sendUserChatMessage()">
                            <i class="fa-solid fa-paper-plane"></i>
                        </button>
                    </div>
                </div>
            </div>

        </div>
    </div>

    <!-- Leaflet JS & MarkerCluster -->
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"></script>
    <script>
        const FRANCE_BOUNDS = [
            [41.0, -5.8],
            [51.5, 10.0]
        ];

        let currentStartLat = 43.531;
        let currentStartLon = 5.612;
        let clickMode = 'fire'; // 'fire' ou 'inspect'
        let selectedInspectLat = null;
        let selectedInspectLon = null;

        // 1. Initialisation Leaflet verrouillée sur la France
        let map = L.map('map', {
            zoomControl: false,
            maxBounds: FRANCE_BOUNDS,
            maxBoundsViscosity: 1.0,
            minZoom: {{ france_min_zoom }}
        }).setView([currentStartLat, currentStartLon], 12);

        L.control.zoom({ position: 'topright' }).addTo(map);

        // Fond cartographique unique OpenStreetMap
        const osmLayer = L.tileLayer('{{ osm_tile_url }}', {
            attribution: '{{ osm_attribution }}',
            maxZoom: 19,
            minZoom: {{ france_min_zoom }}
        }).addTo(map);

        // Surcouche permanente d'ombrage du relief IGN (Hillshade)
        const hillshadeLayer = L.tileLayer('{{ hillshade_url }}', {
            opacity: 0.42,
            maxZoom: 19,
            minZoom: {{ france_min_zoom }},
            zIndex: 10
        }).addTo(map);

        // Marqueur départ de feu
        let fireMarker = L.marker([currentStartLat, currentStartLon], {
            draggable: true
        }).addTo(map);
        fireMarker.bindPopup("<b>Départ sélectionné</b><br>Réglez la durée puis cliquez sur « Lancer la simulation ».").openPopup();

        // Calque nappe de feu (sans aucun cadre d'emprise)
        let fireOverlay = null;

        // Casernes SDIS de France en MarkerCluster
        let stationsCluster = L.markerClusterGroup({
            maxClusterRadius: 40,
            disableClusteringAtZoom: 13,
            showCoverageOnHover: false
        }).addTo(map);

        // Marqueurs d'inspection GPS
        let inspectMarkersLayer = L.layerGroup().addTo(map);

        // Données d'animation et Timeline
        let keyframes = [];
        let currentKeyframeIdx = 0;
        let isPlayingTimeline = false;
        let timelineInterval = null;

        // =====================================================================
        // SÉLECTEUR FLEXIBLE DE DURÉE
        // =====================================================================
        function getSelectedDurationHours() {
            const days = parseInt(document.getElementById('inputDays').value) || 0;
            const hours = parseInt(document.getElementById('inputHours').value) || 0;
            let total = days * 24 + hours;
            if (total < 1) total = 1;
            if (total > 240) total = 240;
            return total;
        }

        function onDurationInputsChange() {
            const total = getSelectedDurationHours();
            document.getElementById('durationRange').value = total;
            updateDurationLabel(total);
        }

        function onDurationSliderChange(val) {
            const total = parseInt(val);
            const days = Math.floor(total / 24);
            const hours = total % 24;
            document.getElementById('inputDays').value = days;
            document.getElementById('inputHours').value = hours;
            updateDurationLabel(total);
        }

        function updateDurationLabel(total) {
            const days = Math.floor(total / 24);
            const hours = total % 24;
            document.getElementById('totalDurationLabel').innerText = `${total} h (${days}j ${hours < 10 ? '0' : ''}${hours}h)`;
        }

        // =====================================================================
        // RESTRICTION FRANCE & INTERACTION CLIC
        // =====================================================================
        function isInsideFrance(lat, lon) {
            return (lat >= 41.2 && lat <= 51.3 && lon >= -5.5 && lon <= 9.8);
        }

        map.on('click', function(e) {
            const lat = e.latlng.lat;
            const lon = e.latlng.lng;

            if (!isInsideFrance(lat, lon)) {
                showNotification("Action bloquée : ce point se situe hors de la France métropolitaine.", "error");
                return;
            }

            if (clickMode === 'fire') {
                setNewStartPoint(lat, lon);
            } else if (clickMode === 'inspect') {
                inspectGPSPoint(lat, lon);
            }
        });

        fireMarker.on('dragend', function(e) {
            const latlng = fireMarker.getLatLng();
            if (!isInsideFrance(latlng.lat, latlng.lng)) {
                showNotification("Départ de feu hors de France refusé.", "error");
                fireMarker.setLatLng([currentStartLat, currentStartLon]);
                return;
            }
            setNewStartPoint(latlng.lat, latlng.lng);
        });

        function setNewStartPoint(lat, lon) {
            currentStartLat = lat;
            currentStartLon = lon;
            fireMarker.setLatLng([lat, lon]);

            if (isPlayingTimeline) toggleTimelinePlay();

            if (fireOverlay) {
                map.removeLayer(fireOverlay);
                fireOverlay = null;
            }

            keyframes = [];
            currentKeyframeIdx = 0;
            const slider = document.getElementById('timelineSlider');
            slider.max = 0;
            slider.value = 0;
            slider.disabled = true;

            document.getElementById('sliderTimeLabel').innerText = "T+00h 00min";
            document.getElementById('btnPlayTimeline').disabled = true;
            document.getElementById('btnStepBack').disabled = true;
            document.getElementById('btnStepForward').disabled = true;

            updateMetricsDisplay({
                elapsed_time_str: "00h 00min",
                burned_area_ha: 0.0,
                active_front_cells: 0,
                spared_cells: 0,
                step: 0
            });

            document.getElementById('explanationContainer').style.display = 'none';

            loadFireStations();
            showNotification(`Nouveau départ : ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E. Cliquez sur « Lancer la simulation » pour démarrer.`);
            document.getElementById('btnLaunch').disabled = false;
        }

        function setClickMode(mode) {
            clickMode = mode;
            document.getElementById('modeFireBtn').classList.toggle('active', mode === 'fire');
            document.getElementById('modeInspectBtn').classList.toggle('active', mode === 'inspect');

            if (mode === 'fire') {
                showNotification("Mode actif : Cliquez sur la carte pour définir le départ de feu.");
            } else {
                showNotification("Mode actif : Cliquez sur un point précis pour inspecter sa justification biophysique.");
            }
        }

        function switchTab(tabId) {
            document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
            document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));

            if (tabId === 'tabSim') {
                document.getElementById('btnTabSim').classList.add('active');
                document.getElementById('tabSim').classList.add('active');
            } else if (tabId === 'tabInspect') {
                document.getElementById('btnTabInspect').classList.add('active');
                document.getElementById('tabInspect').classList.add('active');
            } else if (tabId === 'tabChat') {
                document.getElementById('btnTabChat').classList.add('active');
                document.getElementById('tabChat').classList.add('active');
            }
        }

        function showNotification(text, type="info") {
            const banner = document.getElementById('statusBanner');
            const statusText = document.getElementById('statusText');
            statusText.innerText = text;

            if (type === "error") {
                banner.style.borderColor = "#e74c3c";
                banner.style.color = "#e74c3c";
                banner.style.background = "rgba(231, 76, 60, 0.2)";
            } else {
                banner.style.borderColor = "var(--fire-orange)";
                banner.style.color = "#f39c12";
                banner.style.background = "rgba(230, 126, 34, 0.15)";
            }
        }

        // =====================================================================
        // CHARGEMENT DES CASERNES SDIS
        // =====================================================================
        async function loadFireStations() {
            try {
                const resp = await fetch(`/api/stations?fire_lat=${currentStartLat}&fire_lon=${currentStartLon}`);
                const data = await resp.json();
                if (data.status === 'success') {
                    stationsCluster.clearLayers();

                    data.stations.forEach(st => {
                        const icon = L.divIcon({
                            className: 'custom-station-icon',
                            html: `<div class="station-icon" title="${st.name}"><i class="fa-solid fa-truck-medical"></i></div>`,
                            iconSize: [22, 22],
                            iconAnchor: [11, 11]
                        });

                        const marker = L.marker([st.lat, st.lon], { icon: icon });
                        const distText = st.distance_km !== null ? `<br>Distance au feu : <b>${st.distance_km} km</b>` : '';

                        marker.bindPopup(`
                            <div style="font-size:0.85rem; line-height:1.4;">
                                <b style="color:#c0392b;">${st.name}</b><br>
                                <span style="font-size:0.75rem; color:#7f8c8d;">${st.type || 'Caserne SDIS'}</span><br>
                                Département : <b>${st.dept_name || st.dept} (${st.dept})</b>
                                ${distText}
                            </div>
                        `);
                        marker.bindTooltip(st.name, { direction: 'top', offset: [0, -10] });
                        stationsCluster.addLayer(marker);
                    });
                }
            } catch (err) {
                console.error("Erreur casernes :", err);
            }
        }

        // =====================================================================
        // CALCUL GLOBAL SANS PÉRIMÈTRE FIXE AVEC EXPLICABILITÉ
        // =====================================================================
        async function launchSimulation() {
            const btnLaunch = document.getElementById('btnLaunch');
            btnLaunch.disabled = true;
            btnLaunch.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Calcul biophysique vectorisé...';

            const durationHours = getSelectedDurationHours();
            showNotification(`Calcul de la propagation physique sur ${durationHours}h (résolution 100 m / 1 ha)...`);

            try {
                const resp = await fetch('/api/simulate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        lat: currentStartLat,
                        lon: currentStartLon,
                        duration_hours: durationHours
                    })
                });

                const data = await resp.json();
                if (data.status === 'success') {
                    keyframes = data.keyframes || [];

                    if (keyframes.length > 0) {
                        const firstKf = keyframes[0];
                        const bounds = [
                            [firstKf.bbox.min_lat, firstKf.bbox.min_lon],
                            [firstKf.bbox.max_lat, firstKf.bbox.max_lon]
                        ];

                        if (fireOverlay) map.removeLayer(fireOverlay);
                        fireOverlay = L.imageOverlay(firstKf.fire_overlay, bounds, { opacity: 0.92, zIndex: 100 });
                        if (document.getElementById('layerFireCheck').checked) fireOverlay.addTo(map);
                    }

                    // Configurer le curseur temporel
                    const slider = document.getElementById('timelineSlider');
                    slider.max = keyframes.length - 1;
                    slider.value = 0;
                    slider.disabled = false;
                    currentKeyframeIdx = 0;

                    document.getElementById('btnPlayTimeline').disabled = false;
                    document.getElementById('btnStepBack').disabled = false;
                    document.getElementById('btnStepForward').disabled = false;

                    applyKeyframe(0);

                    document.getElementById('geoStats').innerHTML = 
                        `Altitudes : Min <b>${data.elevation_stats.min_altitude}m</b> | Max <b>${data.elevation_stats.max_altitude}m</b> (Dénivelé: <b>${data.elevation_stats.relief_delta}m</b>)<br>` +
                        `Végétation : Forêt <b>${data.terrain_stats["Forêt / Espace boisé"] || 0}%</b> | Prairies/Garrigue <b>${data.terrain_stats["Champs / Prairies / Garrigue"] || 0}%</b>`;

                    if (data.explanation) {
                        document.getElementById('explanationContainer').style.display = 'block';
                        document.getElementById('explanationText').innerText = data.explanation.summary_text;
                    }

                    showNotification(`Simulation biophysique calculée sur ${durationHours}h. Explorez avec le curseur temporel ou interrogez le Chatbot IA.`);
                } else {
                    alert("Erreur : " + data.message);
                }
            } catch (err) {
                console.error(err);
                alert("Erreur lors de la simulation.");
            } finally {
                btnLaunch.disabled = false;
                btnLaunch.innerHTML = '<i class="fa-solid fa-fire-burner"></i> Lancer la simulation';
            }
        }

        function applyKeyframe(idx) {
            if (!keyframes || keyframes.length === 0) return;
            idx = Math.max(0, Math.min(idx, keyframes.length - 1));
            currentKeyframeIdx = idx;

            const kf = keyframes[idx];
            document.getElementById('timelineSlider').value = idx;
            document.getElementById('sliderTimeLabel').innerText = `T+${kf.elapsed_str}`;

            if (fireOverlay && kf.fire_overlay) {
                fireOverlay.setUrl(kf.fire_overlay);
                if (kf.bbox) {
                    const bounds = [
                        [kf.bbox.min_lat, kf.bbox.min_lon],
                        [kf.bbox.max_lat, kf.bbox.max_lon]
                    ];
                    fireOverlay.setBounds(bounds);
                }
            }

            updateMetricsDisplay({
                elapsed_time_str: kf.elapsed_str,
                burned_area_ha: kf.burned_area_ha,
                active_front_cells: kf.active_front_cells,
                spared_cells: kf.spared_cells || 0,
                step: kf.step
            });

            refreshInspectedPoints(kf.step);
        }

        function onTimelineSliderChange(val) {
            applyKeyframe(parseInt(val));
        }

        function stepTimeline(delta) {
            applyKeyframe(currentKeyframeIdx + delta);
        }

        function toggleTimelinePlay() {
            isPlayingTimeline = !isPlayingTimeline;
            const btn = document.getElementById('btnPlayTimeline');
            const btnText = document.getElementById('playTimelineText');

            if (isPlayingTimeline) {
                btn.classList.remove('btn-warning');
                btn.classList.add('btn-secondary');
                btnText.innerText = "Pause";
                btn.innerHTML = '<i class="fa-solid fa-pause"></i> Pause';

                const getDelay = () => {
                    const spd = parseInt(document.getElementById('speedSlider').value);
                    return Math.max(50, 550 - spd * 45);
                };

                const loop = () => {
                    if (!isPlayingTimeline) return;
                    if (currentKeyframeIdx >= keyframes.length - 1) {
                        currentKeyframeIdx = 0;
                    } else {
                        currentKeyframeIdx++;
                    }
                    applyKeyframe(currentKeyframeIdx);
                    timelineInterval = setTimeout(loop, getDelay());
                };
                loop();
            } else {
                btn.classList.remove('btn-secondary');
                btn.classList.add('btn-warning');
                btn.innerHTML = '<i class="fa-solid fa-play"></i> Lecture';
                if (timelineInterval) clearTimeout(timelineInterval);
            }
        }

        function updateMetricsDisplay(metrics) {
            document.getElementById('valTime').innerText = metrics.elapsed_time_str;
            document.getElementById('valArea').innerText = metrics.burned_area_ha.toFixed(1) + " ha";
            document.getElementById('valActive').innerText = metrics.active_front_cells + " foyers";
            document.getElementById('valSpared').innerText = (metrics.spared_cells || 0) + " ha";
        }

        function updateLayersVisibility() {
            if (fireOverlay) {
                if (document.getElementById('layerFireCheck').checked) map.addLayer(fireOverlay);
                else map.removeLayer(fireOverlay);
            }
            if (document.getElementById('layerReliefCheck').checked) map.addLayer(hillshadeLayer);
            else map.removeLayer(hillshadeLayer);

            if (document.getElementById('layerStationsCheck').checked) map.addLayer(stationsCluster);
            else map.removeLayer(stationsCluster);
        }

        // =====================================================================
        // INSPECTION GPS & JUSTIFICATION DÉTAILLÉE
        // =====================================================================
        async function inspectGPSPoint(lat, lon) {
            try {
                selectedInspectLat = lat;
                selectedInspectLon = lon;
                const currentStep = (keyframes.length > 0 && currentKeyframeIdx < keyframes.length) ? keyframes[currentKeyframeIdx].step : 0;
                const resp = await fetch('/api/inspector/add', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ lat: lat, lon: lon, at_step: currentStep })
                });
                const data = await resp.json();
                if (data.status === 'success') {
                    switchTab('tabInspect');
                    refreshInspectedPoints(currentStep);
                    showNotification(`Point inspecté : ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E.`);
                }
            } catch (err) {
                console.error("Erreur inspection :", err);
            }
        }

        async function refreshInspectedPoints(atStep = null) {
            try {
                const url = atStep !== null ? `/api/inspector/points?at_step=${atStep}` : '/api/inspector/points';
                const resp = await fetch(url);
                const data = await resp.json();
                if (data.status === 'success') {
                    renderInspectedPointsList(data.points);
                }
            } catch (err) {
                console.error(err);
            }
        }

        function renderInspectedPointsList(points) {
            const listEl = document.getElementById('inspectedPointsList');
            document.getElementById('inspectCountBadge').innerText = points.length;

            inspectMarkersLayer.clearLayers();

            if (!points || points.length === 0) {
                listEl.innerHTML = `
                    <div style="font-size:0.8rem; color:var(--text-muted); text-align:center; padding:15px;">
                        Aucun point GPS inspecté.<br>Passez en mode inspection et cliquez sur la carte.
                    </div>
                `;
                return;
            }

            let html = '';
            points.forEach((pt, index) => {
                const badgeClass = `badge-${pt.status_badge || 'sain'}`;
                const cardClass = `state-${pt.status_badge || 'sain'}`;
                const isBurned = pt.status_badge === 'brule' || pt.status_badge === 'en_feu';
                const justifClass = isBurned ? 'justif-box justif-burned' : 'justif-box';

                html += `
                    <div class="point-card ${cardClass}" onclick="panToInspectedPoint(${pt.lat}, ${pt.lon})">
                        <div class="point-header">
                            <span class="point-title"><i class="fa-solid fa-location-dot" style="color:var(--blue-accent);"></i> ${pt.name}</span>
                            <div style="display:flex; align-items:center; gap:6px;">
                                <span class="point-badge ${badgeClass}">${pt.current_state_name}</span>
                                <button class="btn-delete-point" title="Supprimer ce point" onclick="event.stopPropagation(); deleteInspectedPoint('${pt.id}')">
                                    <i class="fa-solid fa-xmark"></i>
                                </button>
                            </div>
                        </div>
                        <div style="font-size:0.74rem; color:var(--text-muted);">
                            GPS : <b>${pt.lat.toFixed(4)}° N, ${pt.lon.toFixed(4)}° E</b> | Alt : <b>${pt.altitude_m !== null ? pt.altitude_m + ' m' : '--'}</b><br>
                            Nature du sol : <b>${pt.terrain_name}</b>
                        </div>
                        <div class="timeline-box">
                            <i class="fa-solid fa-clock-rotate-left"></i> ${pt.timeline_text}
                        </div>
                        <div class="${justifClass}">
                            <b><i class="fa-solid fa-circle-question"></i> ${pt.justification_title}</b><br>
                            ${pt.justification_detail}
                        </div>
                        <button class="btn btn-secondary" style="padding:4px 8px; font-size:0.72rem; align-self:flex-start; margin-top:2px;" onclick="event.stopPropagation(); askChatbotAboutPoint(${pt.lat}, ${pt.lon})">
                            <i class="fa-solid fa-robot"></i> Demander au Chatbot d'expliquer ce point
                        </button>
                    </div>
                `;

                const icon = L.divIcon({
                    className: 'custom-inspect-icon',
                    html: `<div class="inspect-marker-icon">${index + 1}</div>`,
                    iconSize: [24, 24],
                    iconAnchor: [12, 12]
                });

                const m = L.marker([pt.lat, pt.lon], { icon: icon });
                m.bindPopup(`
                    <div style="font-size:0.82rem; line-height:1.4;">
                        <b>${pt.name}</b> (${pt.current_state_name})<br>
                        Altitude : ${pt.altitude_m || '--'} m | Sol : ${pt.terrain_name}<br>
                        <div style="margin-top:6px; font-size:0.75rem; background:#f1f2f6; padding:6px; border-radius:4px; color:#2c3e50;">
                            <b>${pt.justification_title}</b><br>${pt.justification_detail}
                        </div>
                    </div>
                `);
                inspectMarkersLayer.addLayer(m);
            });

            listEl.innerHTML = html;
        }

        async function deleteInspectedPoint(id) {
            try {
                await fetch('/api/inspector/delete', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ id: id })
                });
                refreshInspectedPoints();
            } catch (err) {
                console.error(err);
            }
        }

        async function clearAllInspectedPoints() {
            try {
                await fetch('/api/inspector/clear', { method: 'POST' });
                refreshInspectedPoints();
            } catch (err) {
                console.error(err);
            }
        }

        function panToInspectedPoint(lat, lon) {
            map.panTo([lat, lon]);
        }

        function askChatbotAboutPoint(lat, lon) {
            switchTab('tabChat');
            sendChatPrompt(`Pourquoi le point GPS ${lat.toFixed(4)}, ${lon.toFixed(4)} a-t-il brûlé ou été épargné ?`);
        }

        // =====================================================================
        // CHATBOT IA EXPERT INCENDIES
        // =====================================================================
        function onChatInputKeyDown(e) {
            if (e.key === 'Enter') {
                sendUserChatMessage();
            }
        }

        function sendChatPrompt(promptText) {
            document.getElementById('chatInput').value = promptText;
            sendUserChatMessage();
        }

        async function sendUserChatMessage() {
            const input = document.getElementById('chatInput');
            const message = input.value.trim();
            if (!message) return;

            input.value = '';

            const chatMessages = document.getElementById('chatMessages');

            // 1. Bulle utilisateur
            const userBubble = document.createElement('div');
            userBubble.className = 'chat-bubble chat-bubble-user';
            userBubble.innerText = message;
            chatMessages.appendChild(userBubble);
            chatMessages.scrollTop = chatMessages.scrollHeight;

            // 2. Bulle de chargement bot
            const botBubble = document.createElement('div');
            botBubble.className = 'chat-bubble chat-bubble-bot';
            botBubble.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Analyse IA en cours...';
            chatMessages.appendChild(botBubble);
            chatMessages.scrollTop = chatMessages.scrollHeight;

            try {
                const currentStep = (keyframes.length > 0 && currentKeyframeIdx < keyframes.length) ? keyframes[currentKeyframeIdx].step : 0;
                const pointPayload = (selectedInspectLat !== null && selectedInspectLon !== null) ? { lat: selectedInspectLat, lon: selectedInspectLon } : null;

                const resp = await fetch('/api/chatbot/query', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        message: message,
                        point: pointPayload,
                        at_step: currentStep
                    })
                });

                const data = await resp.json();
                if (data.status === 'success') {
                    // Formatter markdown simple
                    let htmlContent = formatChatbotMarkdown(data.response);
                    botBubble.innerHTML = htmlContent;

                    // Mettre à jour les suggestions de questions
                    if (data.suggested_questions && data.suggested_questions.length > 0) {
                        renderChatPills(data.suggested_questions);
                    }
                } else {
                    botBubble.innerHTML = "Désolé, une erreur s'est produite lors de la génération de la réponse.";
                }
            } catch (err) {
                console.error(err);
                botBubble.innerHTML = "Erreur de connexion avec le serveur IA.";
            }

            chatMessages.scrollTop = chatMessages.scrollHeight;
        }

        function formatChatbotMarkdown(text) {
            // Conversion basique et sûre de Markdown en HTML
            let html = text
                .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
                .replace(/\\*\\*(.*?)\\*\\*/g, '<b>$1</b>')
                .replace(/\\*(.*?)\\*/g, '<i>$1</i>')
                .replace(/`(.*?)`/g, '<code>$1</code>')
                .replace(/^\\s*-\\s+(.*)$/gm, '<li>$1</li>')
                .replace(/^\\s*\\d+\\.\\s+(.*)$/gm, '<li>$1</li>')
                .replace(/\\n\\n/g, '<br><br>')
                .replace(/\\n/g, '<br>');
            return html;
        }

        function renderChatPills(pills) {
            const container = document.getElementById('chatPills');
            let html = '';
            pills.slice(0, 4).forEach(p => {
                html += `<button class="chat-pill" onclick="sendChatPrompt('${p.replace(/'/g, "\\'")}')">${p}</button>`;
            });
            container.innerHTML = html;
        }

        // Chargement initial des casernes SDIS
        loadFireStations();
    </script>
</body>
</html>
"""

# ==============================================================================
# ROUTES FLASK
# ==============================================================================
@app.route("/")
def index():
    """Page principale de l'application SDIS PyroSim Version 4."""
    return render_template_string(
        INDEX_HTML,
        osm_tile_url=config.OSM_TILE_URL,
        osm_attribution=config.OSM_ATTRIBUTION,
        hillshade_url=config.IGN_WMTS_HILLSHADE_URL,
        france_min_zoom=config.FRANCE_MIN_ZOOM
    )


@app.route("/api/stations", methods=["GET"])
def api_stations():
    """Retourne l'intégralité des casernes de pompiers SDIS de France."""
    fire_lat = request.args.get("fire_lat", type=float)
    fire_lon = request.args.get("fire_lon", type=float)
    stations = get_fire_stations(fire_lat=fire_lat, fire_lon=fire_lon)
    return jsonify({"status": "success", "stations": stations})


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    """
    Exécute une simulation complète multi-jours (jusqu'à 10 jours / 240 heures)
    avec le moteur physique vectorisé calibré BDIFF et explicabilité complète.
    """
    global current_geogrid, current_simulation, current_keyframes, current_explanation

    data = request.get_json() or {}
    lat = float(data.get("lat", 43.531))
    lon = float(data.get("lon", 5.612))
    duration_hours = float(data.get("duration_hours", 24.0))
    duration_hours = max(config.MIN_SIMULATION_HOURS, min(config.MAX_SIMULATION_HOURS, duration_hours))

    if not (config.FRANCE_BOUNDS["min_lat"] <= lat <= config.FRANCE_BOUNDS["max_lat"] and
            config.FRANCE_BOUNDS["min_lon"] <= lon <= config.FRANCE_BOUNDS["max_lon"]):
        return jsonify({"status": "error", "message": "Coordonnées en dehors de la France métropolitaine"}), 400

    logger.info(f"Lancement simulation V4 ({duration_hours}h) à ({lat}, {lon})")

    try:
        # 1. Grille initiale à 100m (avec cache persistant sur disque et mémoire)
        current_geogrid = create_initial_geogrid(lat, lon, duration_hours)

        # 2. Moteur physique biophysique calibré BDIFF
        current_simulation = FireSimulation(
            geogrid=current_geogrid,
            start_lat=lat,
            start_lon=lon,
            time_step_minutes=config.FIXED_TIME_STEP_MINUTES
        )

        # 3. Calcul complet et génération des keyframes
        current_keyframes = current_simulation.run_multi_day_simulation(duration_hours, max_keyframes=60)
        current_explanation = current_simulation.get_global_explanation()

        min_lat, min_lon, max_lat, max_lon = current_geogrid.bbox

        return jsonify({
            "status": "success",
            "bbox": {
                "min_lat": min_lat,
                "min_lon": min_lon,
                "max_lat": max_lat,
                "max_lon": max_lon
            },
            "keyframes": current_keyframes,
            "terrain_stats": current_geogrid.get_terrain_distribution(),
            "elevation_stats": current_geogrid.get_elevation_stats(),
            "explanation": current_explanation,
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
    point_id = data.get("id")
    deleted = inspector.delete_point(point_id)
    return jsonify({"status": "success", "deleted": deleted})


@app.route("/api/inspector/clear", methods=["POST"])
def api_inspector_clear():
    """Efface tous les points d'inspection."""
    global inspector
    inspector.clear()
    return jsonify({"status": "success"})


@app.route("/api/chatbot/query", methods=["POST"])
def api_chatbot_query():
    """Interroge le Chatbot IA expert incendies."""
    global current_simulation, current_geogrid, chatbot
    data = request.get_json() or {}
    message = str(data.get("message", "")).strip()
    point = data.get("point")
    at_step = data.get("at_step")

    stations = []
    if current_simulation is not None:
        stations = get_fire_stations(fire_lat=current_simulation.start_lat, fire_lon=current_simulation.start_lon)

    result = chatbot.process_message(
        message=message,
        simulation=current_simulation,
        geogrid=current_geogrid,
        stations=stations,
        inspected_point=point,
        at_step=at_step
    )
    return jsonify({"status": "success", **result})


@app.route("/api/historical/synthesis", methods=["GET"])
def api_historical_synthesis():
    """Retourne la synthèse statistique de la base historique BDIFF."""
    synthesis = get_historical_synthesis()
    return jsonify({"status": "success", "synthesis": synthesis})


# ==============================================================================
# POINT D'ENTRÉE PRINCIPAL
# ==============================================================================
if __name__ == "__main__":
    print("=" * 70)
    print("  SDIS PyroSim - Simulateur de Propagation de Feux de Forêt (Version 4)")
    print(f"  Serveur local démarré sur : http://{config.SERVER_HOST}:{config.SERVER_PORT}")
    print("  Fond cartographique : OpenStreetMap + Estompage Relief RGE ALTI®")
    print("  Calibration physique BDIFF & Chatbot IA spécialisé")
    print("=" * 70)
    app.run(host=config.SERVER_HOST, port=config.SERVER_PORT, debug=True)
