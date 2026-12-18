/*
 * static/js/app.js - Logique front-end SDIS PyroSim
 * - Sélecteur de fond de carte flottant en haut à droite (style Google Maps)
 * - Mode de clic carte contextuel (fini le bandeau GPS/Départ permanent)
 * - Plan d'intervention multi-casernes : caserne principale + renforts planifiés à T+Xh
 *   avec choix d'où intervenir (tête, flancs, arrière, départ ou clic carte), vrais
 *   itinéraires de conduite IGN et simulation intégrant l'effet d'arrêt des secours !
 * - 4 onglets consolidés : Simulation, Caserne, Opérations, Chatbot IA.
 */

const CFG = window.PYROSIM_CONFIG || {
    osmTileUrl: "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
    osmAttribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    ignPlanUrl: "",
    ignOrthoUrl: "",
    ignDfciUrl: "",
    hillshadeUrl: "",
    franceMinZoom: 6
};

const FRANCE_BOUNDS = [
    [41.0, -5.8],
    [51.5, 10.0]
];

let currentStartLat = 43.531;
let currentStartLon = 5.612;
// Mode de clic carte contextuel : 'fire' (défaut), 'inspect', 'pick_primary', ou 'pick_reinforcement:<id>'
let clickMode = 'fire';
let selectedInspectLat = null;
let selectedInspectLon = null;
let alertModeActive = false;
let alertStationName = "";

// État des interventions multi-casernes
let primaryCustomTarget = null;
let reinforcementCounter = 0;
let reinforcementsState = []; // [{id, station_name, engagement_hour, strategy, target_lat, target_lon}]

// 1. Initialisation Leaflet verrouillée sur la France métropolitaine
//    (scrollWheelZoom désactivé en vue normale pour permettre le défilement fluide vers les graphiques,
//     automatiquement activé en mode Plein Écran ou avec Ctrl + Molette)
let map = L.map('map', {
    zoomControl: false,
    scrollWheelZoom: false,
    maxBounds: FRANCE_BOUNDS,
    maxBoundsViscosity: 1.0,
    minZoom: CFG.franceMinZoom
}).setView([currentStartLat, currentStartLon], 12);

let isMapFullscreen = false;

// Zoom Ctrl+Molette autorisé même hors plein écran
document.getElementById('map').addEventListener('wheel', function(e) {
    if (isMapFullscreen) return;
    if (e.ctrlKey) {
        e.preventDefault();
        if (e.deltaY < 0) map.zoomIn();
        else map.zoomOut();
    }
}, { passive: false });

function toggleMapFullscreen() {
    const hero = document.getElementById('heroMapSection');
    const icon = document.getElementById('fullscreenIcon');
    const lbl = document.getElementById('fullscreenLabel');
    const btn = document.getElementById('btnFullscreenMap');
    isMapFullscreen = !isMapFullscreen;
    hero.classList.toggle('map-fullscreen', isMapFullscreen);
    if (isMapFullscreen) {
        map.scrollWheelZoom.enable();
        if (icon) icon.className = 'fa-solid fa-compress';
        if (lbl) lbl.innerText = 'Réduire';
        if (btn) btn.classList.add('active');
    } else {
        map.scrollWheelZoom.disable();
        if (icon) icon.className = 'fa-solid fa-expand';
        if (lbl) lbl.innerText = 'Agrandir';
        if (btn) btn.classList.remove('active');
    }
    setTimeout(() => map.invalidateSize(), 260);
}

document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && isMapFullscreen) toggleMapFullscreen();
});

function toggleQuickSimDrawer() {
    const wrap = document.getElementById('quickSimWrapper');
    const chev = document.getElementById('quickSimChevron');
    const collapsed = wrap.classList.toggle('collapsed');
    if (chev) chev.className = collapsed ? 'fa-solid fa-chevron-down' : 'fa-solid fa-chevron-up';
}

function scrollToSection(sectionId) {
    if (isMapFullscreen) toggleMapFullscreen();
    const el = document.getElementById(sectionId);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// =====================================================================
// QR CODE SCANNABLE TÉLÉPHONE & ADAPTATION PORTRAIT MOBILE
// =====================================================================
function toggleMobileQrModal(open) {
    const modal = document.getElementById('mobileQrModal');
    if (!modal) return;
    const show = (typeof open === 'boolean') ? open : (modal.style.display === 'none');
    modal.style.display = show ? 'flex' : 'none';
}

function copyMobileUrl() {
    const el = document.getElementById('qrMobileUrlText');
    if (!el) return;
    const url = el.innerText.trim();
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => {
            showNotification(`📱 Lien copié : ${url}`);
        }).catch(() => {});
    }
}

function updateCustomQrUrl() {
    const inp = document.getElementById('qrCustomUrlInput');
    const img = document.getElementById('qrModalImg');
    const txt = document.getElementById('qrMobileUrlText');
    if (!inp || !img) return;
    const val = inp.value.trim();
    if (!val.startsWith('http://') && !val.startsWith('https://')) {
        showNotification("Entrez un lien commençant par http:// ou https://", "error");
        return;
    }
    img.src = `/api/qrcode?url=${encodeURIComponent(val)}&t=${Date.now()}`;
    if (txt) txt.innerText = val;
    showNotification("📱 QR code mis à jour avec votre lien !");
}

function initMobilePortraitDefaults() {
    // Sur téléphone portrait, on replie par défaut le petit onglet "Lancer un feu"
    // pour offrir une grande carte immédiatement lisible dès l'ouverture
    if (window.innerWidth <= 768) {
        const wrap = document.getElementById('quickSimWrapper');
        const chev = document.getElementById('quickSimChevron');
        if (wrap && !wrap.classList.contains('collapsed')) {
            wrap.classList.add('collapsed');
            if (chev) chev.className = 'fa-solid fa-chevron-down';
        }
    }
}

L.control.zoom({ position: 'topright' }).addTo(map);

// Fonds de carte (OSM par défaut + WMTS IGN Plan IGN v2 & BD ORTHO)
const osmLayer = L.tileLayer(CFG.osmTileUrl, {
    attribution: CFG.osmAttribution,
    maxZoom: 19,
    minZoom: CFG.franceMinZoom
}).addTo(map);

const ignPlanLayer = L.tileLayer(CFG.ignPlanUrl, {
    attribution: '&copy; IGN Géoplateforme — Plan IGN v2',
    maxZoom: 19,
    minZoom: CFG.franceMinZoom
});

const ignOrthoLayer = L.tileLayer(CFG.ignOrthoUrl, {
    attribution: '&copy; IGN Géoplateforme — BD ORTHO®',
    maxZoom: 19,
    minZoom: CFG.franceMinZoom
});

let activeBaseLayer = osmLayer;

const hillshadeLayer = L.tileLayer(CFG.hillshadeUrl, {
    opacity: 0.42,
    maxZoom: 19,
    minZoom: CFG.franceMinZoom,
    zIndex: 10
}).addTo(map);

const dfciLayer = L.tileLayer(CFG.ignDfciUrl, {
    opacity: 0.65,
    maxZoom: 19,
    minZoom: CFG.franceMinZoom,
    zIndex: 15
});

// Marqueur départ de feu
let fireMarker = L.marker([currentStartLat, currentStartLon], {
    draggable: true
}).addTo(map);
fireMarker.bindPopup("<b>Départ sélectionné</b><br>Réglez la durée puis cliquez sur « Lancer la simulation ».").openPopup();

// Calques dynamiques
let fireOverlay = null;
let validationRefPolygonLayer = null;

let stationsCluster = L.markerClusterGroup({
    maxClusterRadius: 40,
    disableClusteringAtZoom: 13,
    showCoverageOnHover: false
}).addTo(map);

let inspectMarkersLayer = L.layerGroup().addTo(map);
let waterPointsLayer = L.layerGroup().addTo(map);
let firmsHotspotsLayer = L.layerGroup().addTo(map);
let preventionLayer = L.layerGroup().addTo(map);
let ignitionPointsLayer = L.layerGroup().addTo(map);
let rescueRoutesLayer = L.layerGroup().addTo(map);
let alertStationLayer = L.layerGroup().addTo(map);

// Données Timeline
let keyframes = [];
let currentKeyframeIdx = 0;
let isPlayingTimeline = false;
let timelineInterval = null;

// =====================================================================
// SÉLECTEUR DE FOND DE CARTE EN HAUT À DROITE (GOOGLE MAPS STYLE)
// =====================================================================
function switchBaseMap(mode) {
    if (activeBaseLayer) map.removeLayer(activeBaseLayer);
    document.querySelectorAll('.basemap-pill').forEach(b => {
        if (b.id !== 'bmOverlayToggle') b.classList.remove('active');
    });

    if (mode === 'ign_plan') {
        activeBaseLayer = ignPlanLayer;
        const el = document.getElementById('bmIgnPlan');
        if (el) el.classList.add('active');
    } else if (mode === 'ign_ortho') {
        activeBaseLayer = ignOrthoLayer;
        const el = document.getElementById('bmIgnOrtho');
        if (el) el.classList.add('active');
    } else {
        activeBaseLayer = osmLayer;
        const el = document.getElementById('bmOsm');
        if (el) el.classList.add('active');
    }
    activeBaseLayer.addTo(map);
    activeBaseLayer.bringToBack();
}

function toggleMapOverlaysMenu() {
    const pop = document.getElementById('mapOverlaysPopover');
    const btn = document.getElementById('bmOverlayToggle');
    const open = pop.style.display === 'none';
    pop.style.display = open ? 'flex' : 'none';
    btn.classList.toggle('active', open);
}

function updateLayersVisibility() {
    if (fireOverlay) {
        if (document.getElementById('layerFireCheck').checked) map.addLayer(fireOverlay);
        else map.removeLayer(fireOverlay);
    }
    if (document.getElementById('layerReliefCheck').checked) map.addLayer(hillshadeLayer);
    else map.removeLayer(hillshadeLayer);

    if (document.getElementById('layerDfciCheck').checked) map.addLayer(dfciLayer);
    else map.removeLayer(dfciLayer);

    if (document.getElementById('layerStationsCheck').checked) map.addLayer(stationsCluster);
    else map.removeLayer(stationsCluster);
}

// =====================================================================
// GÉOCODAGE IGN
// =====================================================================
async function searchIGNLocation() {
    const q = document.getElementById('geocodeInput').value.trim();
    const box = document.getElementById('geocodeResults');
    if (q.length < 2) { box.style.display = 'none'; return; }
    try {
        const resp = await fetch(`/api/ign/geocode?q=${encodeURIComponent(q)}`);
        const data = await resp.json();
        if (data.status === 'success' && data.results.length > 0) {
            box.innerHTML = data.results.map(r => `
                <div class="geocode-item" onclick="selectGeocodedLocation(${r.lat}, ${r.lon}, '${r.label.replace(/'/g, "\\'")}')">
                    <b>${r.label}</b> <span style="color:var(--text-muted);">(${r.context || r.postcode})</span>
                </div>
            `).join('');
            box.style.display = 'block';
        } else {
            box.innerHTML = '<div class="geocode-item" style="color:var(--text-muted);">Aucun lieu trouvé en France métropolitaine.</div>';
            box.style.display = 'block';
        }
    } catch (err) {
        console.error(err);
    }
}

function selectGeocodedLocation(lat, lon, label) {
    document.getElementById('geocodeResults').style.display = 'none';
    document.getElementById('geocodeInput').value = label;
    map.setView([lat, lon], 13);
    setNewStartPoint(lat, lon);
    showNotification(`Secteur centré sur : ${label}. Cliquez sur « Lancer la simulation ».`);
}

// =====================================================================
// DURÉE & GESTION CONTEXTUELLE DU CLIC SUR LA CARTE
// =====================================================================
function getSelectedDurationHours() {
    const days = parseInt(document.getElementById('inputDays').value, 10) || 0;
    const hours = parseInt(document.getElementById('inputHours').value, 10) || 0;
    return Math.max(1, Math.min(240, days * 24 + hours));
}

function onDurationInputsChange() {
    const total = getSelectedDurationHours();
    document.getElementById('durationRange').value = total;
    updateDurationLabel(total);
}

function onDurationSliderChange(val) {
    const total = parseInt(val, 10);
    document.getElementById('inputDays').value = Math.floor(total / 24);
    document.getElementById('inputHours').value = total % 24;
    updateDurationLabel(total);
}

function updateDurationLabel(total) {
    const days = Math.floor(total / 24);
    const hours = total % 24;
    document.getElementById('totalDurationLabel').innerText = `${total} h (${days}j ${hours < 10 ? '0' : ''}${hours}h)`;
}

function isInsideFrance(lat, lon) {
    return (lat >= 41.2 && lat <= 51.3 && lon >= -5.5 && lon <= 9.8);
}

function setSpecialClickMode(mode, labelText) {
    clickMode = mode;
    const chip = document.getElementById('activePickModeChip');
    const txt = document.getElementById('activePickModeText');
    if (mode === 'fire') {
        chip.style.display = 'none';
    } else {
        txt.innerHTML = `<i class="fa-solid fa-crosshairs"></i> ${labelText}`;
        chip.style.display = 'flex';
    }
    const gpsBtn = document.getElementById('btnToggleGpsPick');
    if (gpsBtn) {
        gpsBtn.innerHTML = (mode === 'inspect')
            ? '<i class="fa-solid fa-check"></i> Mode Inspection GPS actif (cliquez sur la carte)'
            : '<i class="fa-solid fa-location-crosshairs"></i> Cliquer sur la carte pour inspecter un point';
    }
}

function resetMapClickMode() {
    setSpecialClickMode('fire', '');
}

function toggleGpsInspectPickMode() {
    if (clickMode === 'inspect') resetMapClickMode();
    else setSpecialClickMode('inspect', 'Inspection GPS : cliquez sur un point de la carte');
}

function startPickCustomTarget(targetKey) {
    if (targetKey === 'primary') {
        setSpecialClickMode('pick_primary', 'Cible Caserne Principale : cliquez sur la carte');
    } else {
        setSpecialClickMode(`pick_reinf:${targetKey}`, `Cible Renfort #${targetKey} : cliquez sur la carte`);
    }
}

map.on('click', function(e) {
    const lat = e.latlng.lat;
    const lon = e.latlng.lng;
    if (!isInsideFrance(lat, lon)) {
        showNotification("Action bloquée : ce point se situe hors de la France métropolitaine.", "error");
        return;
    }

    if (clickMode === 'inspect') {
        inspectGPSPoint(lat, lon);
    } else if (clickMode === 'pick_primary') {
        primaryCustomTarget = { lat: lat, lon: lon };
        const lbl = document.getElementById('primaryCustomLabel');
        if (lbl) lbl.innerText = `Cible fixée : ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E`;
        resetMapClickMode();
        showNotification(`Point d'intervention principal fixé à ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E.`);
    } else if (clickMode.startsWith('pick_reinf:')) {
        const rid = parseInt(clickMode.split(':')[1], 10);
        const item = reinforcementsState.find(r => r.id === rid);
        if (item) {
            item.target_lat = lat;
            item.target_lon = lon;
            renderReinforcementsList();
        }
        resetMapClickMode();
        showNotification(`Cible du renfort #${rid} fixée à ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E.`);
    } else {
        setNewStartPoint(lat, lon);
    }
});

fireMarker.on('dragend', function() {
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
    const qc = document.getElementById('quickCoordsLabel');
    if (qc) qc.innerText = `${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E`;

    if (isPlayingTimeline) toggleTimelinePlay();
    if (fireOverlay) { map.removeLayer(fireOverlay); fireOverlay = null; }
    if (validationRefPolygonLayer) { map.removeLayer(validationRefPolygonLayer); validationRefPolygonLayer = null; }
    rescueRoutesLayer.clearLayers();

    keyframes = [];
    currentKeyframeIdx = 0;
    const slider = document.getElementById('timelineSlider');
    slider.max = 0; slider.value = 0; slider.disabled = true;

    document.getElementById('sliderTimeLabel').innerText = "T+00h 00min";
    document.getElementById('btnPlayTimeline').disabled = true;
    document.getElementById('btnStepBack').disabled = true;
    document.getElementById('btnStepForward').disabled = true;

    updateMetricsDisplay({ elapsed_time_str: "00h 00min", burned_area_ha: 0.0, active_front_cells: 0, spared_cells: 0, step: 0 });
    document.getElementById('explanationContainer').style.display = 'none';

    loadFireStations();
    loadRescueArrivalPlan(false);
    loadEnvironmentSummary();
    loadWaterPointsNearFire(document.getElementById('layerWaterCheck') && document.getElementById('layerWaterCheck').checked);
    if (alertModeActive) evaluateStationAlertUI();

    showNotification(`Nouveau départ : ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E. Cliquez sur « Lancer la simulation ».`);
    document.getElementById('btnLaunch').disabled = false;
}

function switchTab(tabId) {
    if (tabId === 'tabChat') {
        togglePavChatbot(true);
        return;
    }
    const mapBtn = { tabSim: 'btnTabSim', tabAlert: 'btnTabAlert', tabOps: 'btnTabOps', tabHistory: 'btnTabHistory' };
    document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
    if (mapBtn[tabId]) {
        const b = document.getElementById(mapBtn[tabId]);
        const p = document.getElementById(tabId);
        if (b) b.classList.add('active');
        if (p) p.classList.add('active');
    }
    if (tabId === 'tabHistory') {
        loadSimulationsHistory();
    }
    // Revenir au mode clic normal quand on quitte Détails & Secours
    if (tabId !== 'tabOps' && clickMode === 'inspect') {
        resetMapClickMode();
    }
}

function togglePavChatbot(forceState) {
    const popup = document.getElementById('pavChatPopup');
    if (!popup) return;
    const isCurrentlyOpen = popup.style.display !== 'none';
    const nextOpen = (typeof forceState === 'boolean') ? forceState : !isCurrentlyOpen;
    popup.style.display = nextOpen ? 'flex' : 'none';
    if (nextOpen) {
        const inp = document.getElementById('chatInput');
        if (inp) setTimeout(() => inp.focus(), 60);
    }
}

// =====================================================================
// BANDEAU HUMORISTIQUE « ACCEPTER LES COOKIES » (0 COOKIE RÉEL)
// =====================================================================
function initCookieBanner() {
    const banner = document.getElementById('pavCookieBanner');
    const reopen = document.getElementById('pavCookieReopen');
    if (!banner || !reopen) return;
    if (sessionStorage.getItem('pav_zero_cookies_ack') === '1') {
        banner.style.display = 'none';
        reopen.style.display = 'inline-flex';
    }
}

function handleCookieChoice(choice) {
    const banner = document.getElementById('pavCookieBanner');
    const reopen = document.getElementById('pavCookieReopen');
    if (banner) banner.style.display = 'none';
    if (reopen) reopen.style.display = 'inline-flex';
    sessionStorage.setItem('pav_zero_cookies_ack', '1');

    if (choice === 'accept') {
        showNotification("🍪 Bravo, vous venez d'accepter exactement 0 cookie ! (Promis, rien n'est enregistré.)");
    } else if (choice === 'refuse') {
        showNotification("🛡️ C'est noté : nous continuerons à ne rien collecter du tout !");
    } else if (choice === 'eat') {
        showNotification("😋 Miam ! Bon, c'était des cookies imaginaires, mais le geste compte.");
    }
}

function reopenCookieBanner() {
    const banner = document.getElementById('pavCookieBanner');
    const reopen = document.getElementById('pavCookieReopen');
    if (banner) banner.style.display = 'flex';
    if (reopen) reopen.style.display = 'none';
}

function showNotification(text, type="info") {
    const banner = document.getElementById('statusBanner');
    document.getElementById('statusText').innerText = text;
    if (type === "error") {
        banner.classList.add('status-error');
    } else {
        banner.classList.remove('status-error');
    }
}

// Afficher le bouton de clic carte si l'utilisateur choisit "Point personnalisé" en stratégie principale
document.getElementById('primaryStrategySelect').addEventListener('change', function() {
    document.getElementById('primaryCustomRow').style.display = (this.value === 'custom') ? 'block' : 'none';
});

// =====================================================================
// PLAN D'INTERVENTION MULTI-CASERNES (PRINCIPALE + RENFORTS À T+Xh)
// =====================================================================
function addReinforcementRow() {
    reinforcementCounter += 1;
    reinforcementsState.push({
        id: reinforcementCounter,
        station_name: "",
        engagement_hour: 3,
        strategy: "head",
        target_lat: null,
        target_lon: null
    });
    renderReinforcementsList();
}

function removeReinforcementRow(id) {
    reinforcementsState = reinforcementsState.filter(r => r.id !== id);
    renderReinforcementsList();
}

function updateReinforcementField(id, field, value) {
    const item = reinforcementsState.find(r => r.id === id);
    if (!item) return;
    item[field] = value;
    if (field === 'strategy') renderReinforcementsList();
}

function renderReinforcementsList() {
    const el = document.getElementById('reinforcementsList');
    if (!el) return;
    if (reinforcementsState.length === 0) {
        el.innerHTML = `<div style="font-size:0.72rem; color:var(--text-muted); text-align:center; padding:6px;">Aucun renfort programmé. Cliquez sur « + Ajouter caserne » pour engager un renfort (ex. à T+3h).</div>`;
        return;
    }

    el.innerHTML = reinforcementsState.map((r, idx) => `
        <div class="reinforcement-row">
            <div style="display:flex; justify-content:space-between; align-items:center;">
                <b style="font-size:0.75rem; color:#3498db;">🚒 Renfort #${idx + 1}</b>
                <button class="btn-delete-point" onclick="removeReinforcementRow(${r.id})" title="Retirer ce renfort"><i class="fa-solid fa-xmark"></i></button>
            </div>
            <input type="text" list="stationsDatalist" class="geocode-input" style="width:100%;"
                placeholder="Choisir la caserne en renfort..." value="${r.station_name.replace(/"/g, '&quot;')}"
                onchange="updateReinforcementField(${r.id}, 'station_name', this.value)">
            <div class="mini-grid-2">
                <label class="mini-field">Intervenir au bout de (h)
                    <input type="number" min="0.5" max="120" step="0.5" value="${r.engagement_hour}"
                        onchange="updateReinforcementField(${r.id}, 'engagement_hour', parseFloat(this.value) || 3)">
                </label>
                <label class="mini-field">Où intervenir
                    <select class="select-input" onchange="updateReinforcementField(${r.id}, 'strategy', this.value)">
                        <option value="head" ${r.strategy === 'head' ? 'selected' : ''}>Tête de feu (à T+Xh)</option>
                        <option value="flank_left" ${r.strategy === 'flank_left' ? 'selected' : ''}>Flanc gauche (à T+Xh)</option>
                        <option value="flank_right" ${r.strategy === 'flank_right' ? 'selected' : ''}>Flanc droit (à T+Xh)</option>
                        <option value="rear" ${r.strategy === 'rear' ? 'selected' : ''}>Arrière / sécurité</option>
                        <option value="start" ${r.strategy === 'start' ? 'selected' : ''}>Point de départ</option>
                        <option value="custom" ${r.strategy === 'custom' ? 'selected' : ''}>Point cliqué sur carte</option>
                    </select>
                </label>
            </div>
            ${r.strategy === 'custom' ? `
                <button class="btn btn-secondary" style="padding:4px 7px; font-size:0.7rem;" onclick="startPickCustomTarget(${r.id})">
                    <i class="fa-solid fa-location-crosshairs"></i> ${r.target_lat ? `Cible : ${r.target_lat.toFixed(4)}°N, ${r.target_lon.toFixed(4)}°E (modifier)` : 'Cliquer sur la carte pour placer la cible'}
                </button>
            ` : ''}
        </div>
    `).join('');
}

async function computeMultiStationPlanUI(applyToSimulation = false) {
    const btn = document.getElementById(applyToSimulation ? 'btnSimWithPlan' : 'btnTracePlan');
    const prevHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Calcul IGN...';

    const primaryName = document.getElementById('alertStationInput').value.trim() || alertStationName || null;
    const primaryStrategy = document.getElementById('primaryStrategySelect').value;

    try {
        const resp = await fetch('/api/rescue/plan', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                lat: currentStartLat,
                lon: currentStartLon,
                primary_station_name: primaryName,
                primary_strategy: primaryStrategy,
                primary_custom_target: primaryCustomTarget,
                reinforcements: reinforcementsState,
                apply_to_simulation: applyToSimulation,
                duration_hours: getSelectedDurationHours(),
                wind_speed_kmh: parseFloat(document.getElementById('inputWindSpeed').value) || 0,
                wind_direction_deg: parseFloat(document.getElementById('inputWindDir').value) || 315,
                humidity_pct: parseFloat(document.getElementById('inputHumidity').value) || 35,
                precipitation_mm_h: parseFloat(document.getElementById('inputRain').value) || 0
            })
        });
        const data = await resp.json();
        if (data.status === 'success' && data.plan) {
            renderMultiStationPlan(data.plan);

            if (applyToSimulation && data.simulation && data.simulation.keyframes) {
                keyframes = data.simulation.keyframes;
                const firstKf = keyframes[0];
                const bounds = [[firstKf.bbox.min_lat, firstKf.bbox.min_lon], [firstKf.bbox.max_lat, firstKf.bbox.max_lon]];
                if (fireOverlay) map.removeLayer(fireOverlay);
                fireOverlay = L.imageOverlay(firstKf.fire_overlay, bounds, { opacity: 0.92, zIndex: 100 });
                if (document.getElementById('layerFireCheck').checked) fireOverlay.addTo(map);

                const slider = document.getElementById('timelineSlider');
                slider.max = keyframes.length - 1;
                slider.value = keyframes.length - 1;
                slider.disabled = false;
                document.getElementById('btnPlayTimeline').disabled = false;
                document.getElementById('btnStepBack').disabled = false;
                document.getElementById('btnStepForward').disabled = false;
                applyKeyframe(keyframes.length - 1);

                if (data.simulation.explanation) {
                    document.getElementById('explanationContainer').style.display = 'block';
                    document.getElementById('explanationText').innerText = data.simulation.explanation.summary_text;
                }
                updatePropagationChart(keyframes);
                if (data.simulation.terrain_stats) updateTerrainChart(data.simulation.terrain_stats, null);
                if (data.simulation.explanation) {
                    updateBdiffComparisonChart(
                        data.simulation.explanation.burned_area_ha,
                        getSelectedDurationHours(),
                        data.simulation.explanation.historical_analogues || []
                    );
                }
                showNotification(`Simulation recalculée avec ${data.plan.dispatches.length} caserne(s) engagée(s) — lignes d'arrêt bleues affichées !`);
            } else {
                showNotification(`Itinéraires de conduite IGN tracés pour ${data.plan.dispatches.length} caserne(s).`);
            }
        }
    } catch (err) {
        console.error(err);
        showNotification("Erreur lors du calcul du plan multi-casernes.", "error");
    } finally {
        btn.disabled = false;
        btn.innerHTML = prevHtml;
    }
}

function renderMultiStationPlan(plan) {
    rescueRoutesLayer.clearLayers();
    const colors = ['#3498db', '#9b59b6', '#1abc9c', '#f39c12', '#e84393'];
    const box = document.getElementById('multiPlanResultsBox');
    box.style.display = 'block';

    let html = '<div class="eta-timeline">';
    (plan.dispatches || []).forEach((d, idx) => {
        const color = colors[idx % colors.length];
        if (d.route_coords && d.route_coords.length >= 2) {
            const line = L.polyline(d.route_coords, {
                color: color,
                weight: idx === 0 ? 5 : 3.5,
                dashArray: idx === 0 ? null : '8, 5',
                opacity: 0.92
            }).bindPopup(`
                <b>🚒 ${d.station_name} — ${d.role}</b><br>
                Cible : <b>${d.strategy_label}</b><br>
                Itinéraire de conduite : <b>${d.road_km} km</b> (${d.driving_min} min en CCF)<br>
                Départ caserne : <b>T+${d.departure_min} min</b> ➔ Arrivée cible : <b>T+${d.arrival_min} min</b><br>
                <i>${d.route_source}</i>
            `);
            line.bindTooltip(`🚒 ${d.station_name} → ${d.strategy_label} (${d.road_km} km, ${d.driving_min} min)`, { sticky: true });
            rescueRoutesLayer.addLayer(line);
        }

        const pinIcon = L.divIcon({
            className: 'custom-target-pin',
            html: `<div class="target-pin-icon" style="background:${color};">${d.order}</div>`,
            iconSize: [24, 24],
            iconAnchor: [12, 12]
        });
        L.marker([d.target_lat, d.target_lon], { icon: pinIcon })
            .bindPopup(`<b>Point d'intervention #${d.order} — ${d.station_name}</b><br>${d.strategy_label}<br>Arrivée prévue : <b>T+${d.arrival_min} min</b>`)
            .addTo(rescueRoutesLayer);

        html += `
            <div class="eta-step">
                <span class="eta-time" style="background:${color}; color:#fff;">#${d.order} T+${d.arrival_min} min</span>
                <b>${d.station_name}</b> (${d.role})<br>
                <span style="color:var(--text-muted);">
                    Cible : <b>${d.strategy_label}</b> | Conduite : <b>${d.road_km} km (${d.driving_min} min)</b> | Départ caserne : T+${d.departure_min} min
                </span>
            </div>
        `;
    });
    html += '</div>';
    box.innerHTML = html;
    updateRescueEtaChart(plan.dispatches || [], true);
}

// =====================================================================
// MÉTÉO OPEN-METEO AROME & FWI
// =====================================================================
async function fetchLiveMeteo() {
    showNotification("Interrogation Open-Meteo AROME (1,3 km) en cours...");
    try {
        const resp = await fetch(`/api/meteo?lat=${currentStartLat}&lon=${currentStartLon}`);
        const data = await resp.json();
        if (data.status === 'success') {
            const w = data.weather;
            document.getElementById('inputWindSpeed').value = w.wind_speed_kmh;
            document.getElementById('inputWindDir').value = w.wind_direction_deg;
            document.getElementById('inputHumidity').value = w.humidity_pct;
            document.getElementById('inputRain').value = w.precipitation_mm;

            const fwi = w.fwi || {};
            document.getElementById('meteoLiveBanner').innerHTML =
                `<b>${w.source}</b> : ${w.temperature_c}°C | Vent ${w.wind_speed_kmh} km/h (${w.wind_compass}) | ` +
                `FWI <b style="color:${fwi.danger_color || '#f39c12'}">${fwi.fwi} (${fwi.danger_level})</b>`;
            renderEnvironmentCards(w, data.air_quality || null);
            showNotification(`Météo en direct & qualité de l'air chargées (risque feu : ${fwi.danger_level}).`);
        }
    } catch (err) {
        showNotification("Erreur lors de la récupération Open-Meteo.", "error");
    }
}

// =====================================================================
// CASERNES SDIS SUR CARTE : RAYON STRICT DE 100 KM AUTOUR DU POINT CHOISI
// =====================================================================
const MAX_DISPLAY_RADIUS_KM = 100.0;
let stationsDatalistLoaded = false;

function haversineKmClient(lat1, lon1, lat2, lon2) {
    const R = 6371.0;
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) * Math.sin(dLon / 2) ** 2;
    return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

async function loadAllStationsDatalistOnce() {
    if (stationsDatalistLoaded) return;
    const datalist = document.getElementById('stationsDatalist');
    if (!datalist) return;
    try {
        const resp = await fetch('/api/stations');
        const data = await resp.json();
        if (data.status === 'success') {
            datalist.innerHTML = (data.stations || []).map(st =>
                `<option value="${st.name}">${st.name} — ${st.dept_name || st.dept} (${st.dept})</option>`
            ).join('');
            stationsDatalistLoaded = true;
        }
    } catch (err) {
        console.debug("Datalist casernes :", err);
    }
}

async function loadFireStations() {
    try {
        loadAllStationsDatalistOnce();
        const resp = await fetch(`/api/stations?fire_lat=${currentStartLat}&fire_lon=${currentStartLon}&radius_km=${MAX_DISPLAY_RADIUS_KM}`);
        const data = await resp.json();
        if (data.status === 'success') {
            stationsCluster.clearLayers();
            (data.stations || []).forEach(st => {
                if (st.distance_km !== null && st.distance_km > MAX_DISPLAY_RADIUS_KM) return;
                const icon = L.divIcon({
                    className: 'custom-station-icon',
                    html: `<div class="station-icon" title="${st.name}"><i class="fa-solid fa-truck-medical"></i></div>`,
                    iconSize: [22, 22], iconAnchor: [11, 11]
                });
                const marker = L.marker([st.lat, st.lon], { icon });
                const distText = st.distance_km !== null ? `<br>Distance au feu : <b>${st.distance_km} km</b>` : '';
                marker.bindPopup(`
                    <div style="font-size:0.85rem; line-height:1.4;">
                        <b style="color:#c0392b;">${st.name}</b><br>
                        <span style="font-size:0.75rem; color:#7f8c8d;">${st.type || 'Caserne SDIS'}</span><br>
                        Département : <b>${st.dept_name || st.dept} (${st.dept})</b>${distText}
                    </div>
                `);
                marker.bindTooltip(`${st.name} (${st.distance_km} km)`, { direction: 'top', offset: [0, -10] });
                stationsCluster.addLayer(marker);
            });
        }
    } catch (err) {
        console.error("Erreur casernes :", err);
    }
}

// =====================================================================
// ARRIVÉE DES POMPIERS (CHRONOLOGIE ETA + TRACÉS DE CONDUITE IGN)
// =====================================================================
async function loadRescueArrivalPlan(drawOnMap = false) {
    try {
        const resp = await fetch('/api/rescue/arrival', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lat: currentStartLat, lon: currentStartLon })
        });
        const data = await resp.json();
        if (data.status === 'success' && data.rescue_arrival) {
            renderRescueArrival(data.rescue_arrival, drawOnMap);
        }
    } catch (err) {
        console.error("Erreur arrivée pompiers :", err);
    }
}

function renderRescueArrival(plan, drawOnMap = false) {
    const box = document.getElementById('rescueArrivalBox');
    if (!box || !plan) return;

    const stepsHtml = (plan.timeline_steps || []).map(st => `
        <div class="eta-step">
            <span class="eta-time">${st.time}</span><b>${st.title}</b><br>
            <span style="color:var(--text-muted);">${st.detail}</span>
        </div>
    `).join('');

    const tableRows = (plan.dispatches || []).slice(0, 3).map(d => `
        <tr>
            <td><b>${d.station_name}</b><br><span style="color:var(--text-muted); font-size:0.68rem;">${d.role}</span></td>
            <td>${d.road_km} km</td>
            <td><b style="color:#2ecc71;">T+${d.eta_min} min</b></td>
        </tr>
    `).join('');

    box.innerHTML = `
        <div class="eta-timeline">${stepsHtml}</div>
        <table class="ops-table" style="margin-top:8px;">
            <thead><tr><th>Caserne mobilisée</th><th>Route</th><th>Arrivée</th></tr></thead>
            <tbody>${tableRows}</tbody>
        </table>
    `;

    if (drawOnMap) {
        rescueRoutesLayer.clearLayers();
        const colors = ['#3498db', '#9b59b6', '#1abc9c'];
        (plan.dispatches || []).slice(0, 3).forEach((d, idx) => {
            if (d.route_coords && d.route_coords.length >= 2) {
                const line = L.polyline(d.route_coords, {
                    color: colors[idx % colors.length],
                    weight: idx === 0 ? 4.5 : 2.5,
                    dashArray: idx === 0 ? null : '6, 6',
                    opacity: 0.9
                }).bindPopup(`
                    <b>🚒 ${d.station_name} (${d.role})</b><br>
                    Conduite : <b>${d.road_km} km</b> | Départ ${d.dispatch_delay_min} min + Transit ${d.transit_min} min<br>
                    <b>Arrivée : T+${d.eta_min} min</b> (1ère lance : T+${d.water_on_fire_min} min)
                `);
                line.bindTooltip(`🚒 ${d.station_name} — ${d.road_km} km (T+${d.eta_min} min)`, { sticky: true });
                rescueRoutesLayer.addLayer(line);
            }
        });
        showNotification(`Itinéraires de conduite pompiers tracés (1er engin à T+${plan.first_arrival_min} min).`);
    }
    updateRescueEtaChart(plan.dispatches || [], false);
}

// =====================================================================
// SIMULATION 2D CALIBRÉE BDIFF
// =====================================================================
async function launchSimulation() {
    const btnLaunch = document.getElementById('btnLaunch');
    btnLaunch.disabled = true;
    btnLaunch.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Calcul biophysique calibré BDIFF...';

    const durationHours = getSelectedDurationHours();
    const windSpeed = parseFloat(document.getElementById('inputWindSpeed').value) || 0.0;
    const windDir = parseFloat(document.getElementById('inputWindDir').value) || 315.0;
    const humidity = parseFloat(document.getElementById('inputHumidity').value) || 38.0;
    const rain = parseFloat(document.getElementById('inputRain').value) || 0.0;

    showNotification(`Simulation calibrée BDIFF sur ${durationHours}h (vent ${windSpeed} km/h, HR ${humidity}%)...`);

    try {
        const resp = await fetch('/api/simulate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                lat: currentStartLat,
                lon: currentStartLon,
                duration_hours: durationHours,
                wind_speed_kmh: windSpeed,
                wind_direction_deg: windDir,
                humidity_pct: humidity,
                precipitation_mm_h: rain
            })
        });

        const data = await resp.json();
        if (data.status === 'success') {
            keyframes = data.keyframes || [];
            if (validationRefPolygonLayer) { map.removeLayer(validationRefPolygonLayer); validationRefPolygonLayer = null; }
            if (keyframes.length > 0) {
                const firstKf = keyframes[0];
                const bounds = [[firstKf.bbox.min_lat, firstKf.bbox.min_lon], [firstKf.bbox.max_lat, firstKf.bbox.max_lon]];
                if (fireOverlay) map.removeLayer(fireOverlay);
                fireOverlay = L.imageOverlay(firstKf.fire_overlay, bounds, { opacity: 0.92, zIndex: 100 });
                if (document.getElementById('layerFireCheck').checked) fireOverlay.addTo(map);
            }

            const slider = document.getElementById('timelineSlider');
            slider.max = keyframes.length - 1;
            slider.value = keyframes.length - 1;
            slider.disabled = false;
            currentKeyframeIdx = keyframes.length - 1;

            document.getElementById('btnPlayTimeline').disabled = false;
            document.getElementById('btnStepBack').disabled = false;
            document.getElementById('btnStepForward').disabled = false;

            applyKeyframe(keyframes.length - 1);

            const bfEssence = (data.bdforet_summary && data.bdforet_summary.dominant_essence) || "Forêt mixte";
            document.getElementById('geoStats').innerHTML =
                `Altitudes : Min <b>${data.elevation_stats.min_altitude}m</b> | Max <b>${data.elevation_stats.max_altitude}m</b> (Dénivelé : <b>${data.elevation_stats.relief_delta}m</b>)<br>` +
                `Sols : Forêt <b>${data.terrain_stats["Forêt / Espace boisé"] || 0}%</b> | Prairies <b>${data.terrain_stats["Champs / Prairies / Garrigue"] || 0}%</b> | BD Forêt V2 : <b>${bfEssence}</b>`;

            if (data.explanation) {
                document.getElementById('explanationContainer').style.display = 'block';
                document.getElementById('explanationText').innerText = data.explanation.summary_text;
                const opsAreaEl = document.getElementById('opsAreaHa');
                if (opsAreaEl) opsAreaEl.value = Math.max(1, Math.round(data.explanation.burned_area_ha || 15));
            }

            if (data.rescue_arrival) renderRescueArrival(data.rescue_arrival, true);
            if (data.station_alert) renderStationAlertEvaluation(data.station_alert);
            loadSimulationsHistory();

            // Mise à jour des 4 graphiques analytiques temps réel
            updatePropagationChart(keyframes);
            updateTerrainChart(data.terrain_stats || {}, data.bdforet_summary || null);
            if (data.explanation) {
                updateBdiffComparisonChart(
                    data.explanation.burned_area_ha,
                    durationHours,
                    data.explanation.historical_analogues || []
                );
            }

            showNotification(`Simulation sur ${durationHours}h enregistrée. 1er secours à T+${data.rescue_arrival ? data.rescue_arrival.first_arrival_min : '--'} min.`);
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
            fireOverlay.setBounds([[kf.bbox.min_lat, kf.bbox.min_lon], [kf.bbox.max_lat, kf.bbox.max_lon]]);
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

function onTimelineSliderChange(val) { applyKeyframe(parseInt(val, 10)); }
function stepTimeline(delta) { applyKeyframe(currentKeyframeIdx + delta); }

function toggleTimelinePlay() {
    isPlayingTimeline = !isPlayingTimeline;
    const btn = document.getElementById('btnPlayTimeline');
    if (isPlayingTimeline) {
        btn.classList.remove('btn-warning'); btn.classList.add('btn-secondary');
        btn.innerHTML = '<i class="fa-solid fa-pause"></i> Pause';
        const getDelay = () => Math.max(50, 550 - parseInt(document.getElementById('speedSlider').value, 10) * 45);
        const loop = () => {
            if (!isPlayingTimeline) return;
            currentKeyframeIdx = (currentKeyframeIdx >= keyframes.length - 1) ? 0 : currentKeyframeIdx + 1;
            applyKeyframe(currentKeyframeIdx);
            timelineInterval = setTimeout(loop, getDelay());
        };
        loop();
    } else {
        btn.classList.remove('btn-secondary'); btn.classList.add('btn-warning');
        btn.innerHTML = '<i class="fa-solid fa-play"></i> Lecture';
        if (timelineInterval) clearTimeout(timelineInterval);
    }
}

function updateMetricsDisplay(metrics) {
    document.getElementById('valTime').innerText = metrics.elapsed_time_str;
    document.getElementById('valArea').innerText = metrics.burned_area_ha.toFixed(1) + " ha";
    document.getElementById('valActive').innerText = metrics.active_front_cells + " foyers";
    document.getElementById('valSpared').innerText = (metrics.spared_cells || 0) + " ha";
    const dockArea = document.getElementById('dockAreaVal');
    if (dockArea) dockArea.innerText = metrics.burned_area_ha.toFixed(1) + " ha";
}

// =====================================================================
// MODE ALERTE CASERNE & POINTS SENSIBLES LIÉS À LA CASERNE
// =====================================================================
async function toggleStationAlertMode(enable) {
    const stationInput = document.getElementById('alertStationInput').value.trim();
    const radiusKm = parseFloat(document.getElementById('alertRadiusSlider').value) || 25;

    if (enable && !stationInput) {
        showNotification("Veuillez choisir votre caserne SDIS avant d'activer le Mode Alerte.", "error");
        return;
    }

    try {
        const resp = await fetch('/api/alert/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ active: enable, station_name: stationInput || null, watch_radius_km: radiusKm })
        });
        const data = await resp.json();
        if (data.status === 'success') {
            alertModeActive = data.active;
            alertStationLayer.clearLayers();
            const badge = document.getElementById('headerAlertBadge');

            if (alertModeActive && data.station) {
                alertStationName = data.station.name;
                badge.innerText = `🚨 ${data.station.name}`;
                badge.style.background = '#e74c3c';

                const beacon = L.divIcon({
                    className: 'custom-alert-beacon',
                    html: '<div class="alert-beacon-icon"><i class="fa-solid fa-bell"></i></div>',
                    iconSize: [28, 28], iconAnchor: [14, 14]
                });
                L.marker([data.station.lat, data.station.lon], { icon: beacon })
                    .bindPopup(`<b>🚨 Caserne en veille : ${data.station.name}</b><br>Rayon : ${data.watch_radius_km} km`)
                    .addTo(alertStationLayer);
                L.circle([data.station.lat, data.station.lon], {
                    radius: data.watch_radius_km * 1000,
                    color: '#e74c3c', weight: 1.5, dashArray: '6, 6', fillColor: '#e74c3c', fillOpacity: 0.05
                }).addTo(alertStationLayer);

                map.setView([data.station.lat, data.station.lon], 11);
                showNotification(`Mode Alerte activé pour ${data.station.name} (rayon ${data.watch_radius_km} km).`);
                evaluateStationAlertUI();
                detectSensitivePointsUI();
            } else {
                badge.innerText = "Sécurité Civile";
                badge.style.background = "rgba(0,0,0,0.4)";
                document.getElementById('alertEvaluationContainer').style.display = 'none';
                ignitionPointsLayer.clearLayers();
                showNotification("Mode Alerte Caserne désactivé.");
            }
        }
    } catch (err) {
        showNotification("Erreur configuration Mode Alerte.", "error");
    }
}

async function evaluateStationAlertUI() {
    const resp = await fetch('/api/alert/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            lat: currentStartLat,
            lon: currentStartLon,
            station_name: alertStationName || document.getElementById('alertStationInput').value.trim(),
            watch_radius_km: parseFloat(document.getElementById('alertRadiusSlider').value) || 25
        })
    });
    const data = await resp.json();
    if (data.status === 'success' && data.alert) renderStationAlertEvaluation(data.alert);
}

function renderStationAlertEvaluation(al) {
    if (!al || !al.configured) return;
    document.getElementById('alertEvaluationContainer').style.display = 'flex';

    const banner = document.getElementById('alertLevelBanner');
    banner.className = `alert-banner-box alert-${al.alert_code || 'orange'}`;
    banner.innerHTML = `
        <div style="font-size:0.86rem;"><i class="fa-solid fa-siren-on"></i> ${al.alert_level}</div>
        <div style="font-size:0.75rem; font-weight:400; margin-top:4px;">
            Caserne : <b>${al.station.name}</b> | Route : <b>${al.distance_road_km} km</b> | ETA : <b>T+${al.eta_min} min</b>
        </div>
    `;

    const ev = al.evolution || {};
    document.getElementById('alertEvolutionCard').innerHTML = `
        <div class="section-title"><i class="fa-solid fa-chart-area"></i> Évolution Prévue du Feu</div>
        <div style="font-size:0.75rem; line-height:1.45;">
            Direction : <b>vers le ${al.spread_toward_compass}</b> (vent ${al.wind_speed_kmh} km/h | FWI <b>${al.fwi.fwi} — ${al.fwi.danger_level}</b>)<br>
            Surface à votre arrivée (T+${al.eta_min} min) : <b>${ev.t_eta_ha} ha</b><br>
            Jalons : T+1h <b>${ev.t_1h_ha} ha</b> | T+3h <b>${ev.t_3h_ha} ha</b> | T+6h <b>${ev.t_6h_ha} ha</b> | Final : <b>${ev.t_final_ha} ha</b>
        </div>
    `;

    const stepsHtml = (al.tactical_steps || []).map(s => `<div class="tactical-step">${formatChatbotMarkdown(s)}</div>`).join('');
    document.getElementById('alertInterventionCard').innerHTML = `
        <div class="section-title"><i class="fa-solid fa-clipboard-check"></i> Plan d'Intervention — Comment Intervenir</div>
        <div style="font-size:0.74rem; color:#2ecc71; font-weight:600; margin-bottom:6px;">
            Train de départ : ${al.train_depart}
        </div>
        <div class="tactical-list">${stepsHtml}</div>
    `;

    if (al.route_coords && al.route_coords.length >= 2) {
        L.polyline(al.route_coords, { color: al.alert_color, weight: 4.5, opacity: 0.9 })
            .bindPopup(`<b>🚨 Trajet Alerte ${al.station.name}</b><br>${al.distance_road_km} km — ETA T+${al.eta_min} min`)
            .addTo(alertStationLayer);
    }
}

async function detectSensitivePointsUI() {
    const stationInput = (alertStationName || document.getElementById('alertStationInput').value || '').trim();
    const radiusKm = parseFloat(document.getElementById('alertRadiusSlider').value) || 25;

    if (!stationInput) {
        showNotification("Choisissez d'abord votre caserne SDIS ci-dessus pour détecter les points sensibles de son secteur.", "error");
        return;
    }

    const btn = document.getElementById('btnDetectIgnition');
    btn.disabled = true;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Scan du secteur de votre caserne...';

    try {
        const resp = await fetch('/api/ignition/detect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lat: currentStartLat, lon: currentStartLon, station_name: stationInput, watch_radius_km: radiusKm })
        });
        const data = await resp.json();
        if (data.status === 'success') {
            ignitionPointsLayer.clearLayers();
            const fwi = (data.weather_context && data.weather_context.fwi) || {};
            const stName = data.station ? data.station.name : "Secteur courant";
            const sumBox = document.getElementById('ignitionSummaryBox');
            sumBox.style.display = 'block';
            sumBox.innerHTML =
                `<b>Secteur ${stName}</b> (rayon ${data.radius_km} km) : <b>${data.local_points_count} point(s) sensible(s)</b> (<b>${data.critical_count} critiques</b>)<br>` +
                `Météo : ${data.weather_context.temperature_c}°C, Vent ${data.weather_context.wind_speed_kmh} km/h (${data.weather_context.wind_compass}), ` +
                `FWI <b style="color:${fwi.danger_color}">${fwi.fwi} (${fwi.danger_level})</b>`;

            const listEl = document.getElementById('ignitionPointsList');
            listEl.innerHTML = (data.local_points || []).map(pt => {
                L.circleMarker([pt.lat, pt.lon], {
                    radius: pt.risk_level === 'Critique' ? 9 : 7,
                    color: '#fff', weight: 2, fillColor: pt.color, fillOpacity: 0.9
                }).bindPopup(`
                    <b>⚠️ ${pt.name} — ISE ${pt.ise_score}/100</b><br>
                    Distance de ${stName} : <b>${pt.distance_center_km} km</b> (ETA <b>T+${pt.eta_from_station_min} min</b>)<br>
                    ${pt.reasons.join('<br>')}
                `).addTo(ignitionPointsLayer);

                return `
                    <div class="point-card" style="border-left-color:${pt.color};" onclick="map.setView([${pt.lat}, ${pt.lon}], 13)">
                        <div class="point-header">
                            <span class="point-title">${pt.name}</span>
                            <span class="score-pill" style="background:${pt.color};">ISE ${pt.ise_score}/100</span>
                        </div>
                        <div style="font-size:0.74rem; color:var(--text-muted);">
                            À <b>${pt.distance_center_km} km</b> de ${stName} — ETA <b style="color:#059669;">T+${pt.eta_from_station_min} min</b> | Pente ${pt.slope_pct}%
                        </div>
                        <div style="font-size:0.74rem; color:var(--text-secondary); line-height:1.4;">${pt.reasons.map(r => `• ${r}`).join('<br>')}</div>
                        <button class="btn btn-primary" style="padding:4px 8px; font-size:0.71rem; align-self:flex-start;" onclick="event.stopPropagation(); simulateFromSensitivePoint(${pt.lat}, ${pt.lon})">
                            <i class="fa-solid fa-fire"></i> Simuler un départ ici
                        </button>
                    </div>
                `;
            }).join('');
            showNotification(`${data.local_points_count} points sensibles détectés autour de ${stName}.`);
        }
    } catch (err) {
        showNotification("Erreur détection points sensibles.", "error");
    } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-radar"></i> Détecter les points sensibles autour de ma caserne';
    }
}

function simulateFromSensitivePoint(lat, lon) {
    map.setView([lat, lon], 12);
    setNewStartPoint(lat, lon);
    switchTab('tabSim');
    showNotification(`Départ positionné sur le point sensible (${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E).`);
}

// =====================================================================
// HISTORIQUE PERSISTANT, VALIDATION, HYDRAULIQUE, WUI, GPS & CHATBOT
// =====================================================================
async function loadSimulationsHistory() {
    try {
        const resp = await fetch('/api/history/list');
        const data = await resp.json();
        if (data.status === 'success') {
            document.getElementById('historyCountBadge').innerText = data.count;
            const listEl = document.getElementById('simulationsHistoryList');
            if (!data.simulations || data.simulations.length === 0) {
                listEl.innerHTML = `<div style="font-size:0.76rem; color:var(--text-muted); text-align:center; padding:8px;">Aucune simulation enregistrée pour l'instant.</div>`;
                return;
            }
            listEl.innerHTML = data.simulations.map(s => {
                const w = s.weather || {};
                return `
                    <div class="point-card state-en_feu" onclick="replayHistorySimulation('${s.id}')">
                        <div class="point-header">
                            <span class="point-title"><i class="fa-solid fa-fire" style="color:#e67e22;"></i> ${s.label}</span>
                            <div style="display:flex; align-items:center; gap:6px;">
                                <span class="point-badge badge-en_feu">${s.burned_area_ha} ha</span>
                                <button class="btn-delete-point" onclick="event.stopPropagation(); deleteHistorySimulation('${s.id}')"><i class="fa-solid fa-xmark"></i></button>
                            </div>
                        </div>
                        <div style="font-size:0.71rem; color:var(--text-muted);">
                            📅 ${s.created_at} | Durée : <b>${s.duration_hours} h</b> | Vent : <b>${w.wind_speed_kmh || 0} km/h</b>
                        </div>
                        <div style="font-size:0.7rem; color:#2ecc71;">${s.bdiff_coherence}</div>
                    </div>
                `;
            }).join('');
        }
    } catch (err) { console.error(err); }
}

async function replayHistorySimulation(simId) {
    const resp = await fetch(`/api/history/${simId}`);
    const data = await resp.json();
    if (data.status === 'success' && data.simulation) {
        const s = data.simulation;
        currentStartLat = s.lat; currentStartLon = s.lon;
        fireMarker.setLatLng([s.lat, s.lon]);
        map.setView([s.lat, s.lon], 12);
        if (fireOverlay) map.removeLayer(fireOverlay);
        if (s.final_overlay && s.bbox) {
            fireOverlay = L.imageOverlay(s.final_overlay, [[s.bbox.min_lat, s.bbox.min_lon], [s.bbox.max_lat, s.bbox.max_lon]], { opacity: 0.9, zIndex: 100 }).addTo(map);
        }
        updateMetricsDisplay({ elapsed_time_str: s.elapsed_str || `${s.duration_hours}h`, burned_area_ha: s.burned_area_ha, active_front_cells: s.active_front_cells || 0, spared_cells: s.spared_cells || 0, step: 0 });
        document.getElementById('explanationContainer').style.display = 'block';
        document.getElementById('explanationText').innerText = s.summary_text || '';
        const qc = document.getElementById('quickCoordsLabel');
        if (qc) qc.innerText = `${s.lat.toFixed(4)}° N, ${s.lon.toFixed(4)}° E`;
        if (s.terrain_stats) updateTerrainChart(s.terrain_stats, null);
        updateBdiffComparisonChart(s.burned_area_ha, s.duration_hours, []);
        loadRescueArrivalPlan(true);
        scrollToSection('heroMapSection');
        showNotification(`Simulation archivée ${s.id} rechargée (${s.burned_area_ha} ha en ${s.duration_hours}h).`);
    }
}

async function deleteHistorySimulation(simId) {
    await fetch('/api/history/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: simId }) });
    loadSimulationsHistory();
}
async function clearSimulationsHistory() {
    await fetch('/api/history/clear', { method: 'POST' });
    loadSimulationsHistory();
}

async function runHistoricalValidationUI() {
    const scenarioId = document.getElementById('validationScenarioSelect').value;
    const btn = document.getElementById('btnRunValidation');
    const box = document.getElementById('validationResultBox');
    btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i>';
    try {
        const resp = await fetch('/api/validation/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenario_id: scenarioId }) });
        const data = await resp.json();
        if (data.status === 'success') {
            const sc = data.scenario, scores = data.scores, era5 = data.era5_weather;
            currentStartLat = sc.start_lat; currentStartLon = sc.start_lon;
            fireMarker.setLatLng([sc.start_lat, sc.start_lon]);
            map.setView([sc.start_lat, sc.start_lon], 11);
            if (fireOverlay) map.removeLayer(fireOverlay);
            fireOverlay = L.imageOverlay(data.final_overlay, [[data.bbox.min_lat, data.bbox.min_lon], [data.bbox.max_lat, data.bbox.max_lon]], { opacity: 0.85, zIndex: 100 }).addTo(map);
            if (validationRefPolygonLayer) map.removeLayer(validationRefPolygonLayer);
            validationRefPolygonLayer = L.polygon(data.reference_polygon, { color: '#00d2d3', weight: 2.5, dashArray: '6, 5', fillColor: '#00d2d3', fillOpacity: 0.14 }).addTo(map);
            box.style.display = 'block';
            box.innerHTML = `<b>${sc.name}</b><br>ERA5 (${era5.start_date}) : ${era5.temperature_max_c}°C, Vent ${era5.wind_speed_kmh} km/h<br>🎯 <b>IoU : ${(scores.iou * 100).toFixed(1)}%</b> | <b>Dice : ${(scores.dice * 100).toFixed(1)}%</b>`;
        }
    } finally {
        btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-scale-balanced"></i> Comparer';
    }
}

async function importBdiffSampleUI() {
    const resp = await fetch('/api/historical/import_bdiff', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ use_sample: true }) });
    const data = await resp.json();
    if (data.status === 'success') showNotification(`Base BDIFF CSV vérifiée : ${data.import_summary.total_fires} incendies actifs.`);
}

async function computeHydraulicsAndOps() {
    const btn = document.getElementById('btnComputeOps');
    btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Calculs & PEI Overpass...';
    try {
        const resp = await fetch('/api/ops/hydraulics', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                lat: currentStartLat, lon: currentStartLon,
                fire_type: document.getElementById('opsFireType').value,
                active_area_ha: parseFloat(document.getElementById('opsAreaHa').value) || 15,
                hose_length_m: parseFloat(document.getElementById('opsHoseLen').value) || 200,
                elevation_delta_m: parseFloat(document.getElementById('opsDeltaZ').value) || 25,
                vehicle_type: document.getElementById('opsVehicleType').value,
                bottle_volume_l: parseFloat(document.getElementById('opsAriVol').value) || 6.8,
                pressure_bar: parseFloat(document.getElementById('opsAriBar').value) || 300,
                consumption_l_min: parseFloat(document.getElementById('opsAriCons').value) || 60,
                intervention_hours: parseFloat(document.getElementById('opsInterHours').value) || 4
            })
        });
        const data = await resp.json();
        if (data.status === 'success') {
            const wpts = (data.water_sources && data.water_sources.water_points) || [];
            lastWaterPointsData = wpts;
            const chkWater = document.getElementById('layerWaterCheck');
            if (chkWater) chkWater.checked = true;
            drawWaterPointsMarkers(wpts);
            const h = data.hydraulic_balance, n = data.noria, a = data.ari;
            document.getElementById('opsResultsContainer').style.display = 'flex';
            document.getElementById('opsHydraulicCard').innerHTML = `<b>Bilan Hydraulique</b><br>Débit : <b>${h.required_flow_l_min} L/min</b> (${h.nozzles_count} lances) | P pompe : <b>${h.pump_pressure_bar} bar</b><br>${h.coverage_status}`;
            document.getElementById('opsNoriaCard').innerHTML = `<b>Plan de Noria (${n.vehicle_label})</b><br>Cycle ${n.cycle_time_min} min ➔ <b style="color:#2ecc71;">${n.vehicles_needed} engins</b>`;
            const rowsHtml = (a.schedule || []).slice(0, 5).map(s => `<tr><td>#${s.rotation}</td><td>${s.start_str}–${s.end_str}</td><td>${s.active_teams.join(', ')}</td></tr>`).join('');
            document.getElementById('opsAriCard').innerHTML = `<b>ARI & Relèves</b> : travail <b>${a.working_time_min} min</b> | <b>${a.firefighters_needed} SP</b><table class="ops-table"><thead><tr><th>Rel.</th><th>Créneau</th><th>Binômes</th></tr></thead><tbody>${rowsHtml}</tbody></table>`;
        }
    } finally {
        btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-calculator"></i> Calculer Bilan, Hydrants OSM & Relèves ARI';
    }
}

async function runPreventionAnalysis() {
    const btn = document.getElementById('btnRunPrevention');
    btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Croisement BD TOPO × BD Forêt...';
    try {
        const resp = await fetch('/api/prevention/analyze', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lat: currentStartLat, lon: currentStartLon }) });
        const data = await resp.json();
        if (data.status === 'success') {
            preventionLayer.clearLayers();
            const wui = data.wui, routes = data.routes;
            (wui.buildings || []).forEach(b => {
                L.circleMarker([b.lat, b.lon], { radius: b.risk_level === 'critique' ? 7 : 5, color: '#fff', weight: 1, fillColor: b.color, fillOpacity: 0.9 })
                    .bindPopup(`<b>${b.usage}</b><br><b style="color:${b.color}">${b.risk_label}</b>`).addTo(preventionLayer);
            });
            const ev = routes.evacuation_route, acc = routes.rescue_access_route;
            if (ev && ev.found && ev.coords.length > 1) L.polyline(ev.coords, { color: '#2ecc71', weight: 4, dashArray: '8, 6' }).addTo(preventionLayer);
            if (acc && acc.found && acc.coords.length > 1) L.polyline(acc.coords, { color: '#3498db', weight: 4 }).addTo(preventionLayer);
            const rc = wui.risk_counts;
            document.getElementById('prevResultsContainer').style.display = 'flex';
            document.getElementById('prevWuiCard').innerHTML = `<b>WUI (${wui.total_buildings} bât.)</b><br>🔴 Critiques : <b>${rc.critique}</b> | 🟠 Élevés : <b>${rc.eleve}</b> | 🟡 Modérés : <b>${rc.modere}</b>`;
            document.getElementById('prevRoutesCard').innerHTML = `🟢 Évacuation A* : <b>${ev.distance_km} km</b> (~${ev.estimated_time_min} min)<br>🔵 Accès secours : <b>${acc.station_name}</b> (${acc.distance_km} km, ${acc.duration_min} min)`;
        }
    } finally {
        btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-route"></i> Analyser WUI & Tracer Évacuation / Secours';
    }
}

async function inspectGPSPoint(lat, lon) {
    selectedInspectLat = lat; selectedInspectLon = lon;
    const currentStep = (keyframes.length > 0 && currentKeyframeIdx < keyframes.length) ? keyframes[currentKeyframeIdx].step : 0;
    const resp = await fetch('/api/inspector/add', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lat, lon, at_step: currentStep }) });
    const data = await resp.json();
    if (data.status === 'success') {
        switchTab('tabOps');
        document.getElementById('gpsAccordion').open = true;
        refreshInspectedPoints(currentStep);
        showNotification(`Point inspecté : ${lat.toFixed(4)}° N, ${lon.toFixed(4)}° E.`);
    }
}

async function refreshInspectedPoints(atStep = null) {
    const url = atStep !== null ? `/api/inspector/points?at_step=${atStep}` : '/api/inspector/points';
    const resp = await fetch(url);
    const data = await resp.json();
    if (data.status === 'success') renderInspectedPointsList(data.points);
}

function renderInspectedPointsList(points) {
    const listEl = document.getElementById('inspectedPointsList');
    document.getElementById('inspectCountBadge').innerText = points.length;
    inspectMarkersLayer.clearLayers();
    if (!points || points.length === 0) {
        listEl.innerHTML = `<div style="font-size:0.78rem; color:var(--text-muted); text-align:center; padding:10px;">Aucun point GPS inspecté.</div>`;
        return;
    }
    let html = '';
    points.forEach((pt, index) => {
        const badgeClass = `badge-${pt.status_badge || 'sain'}`;
        const cardClass = `state-${pt.status_badge || 'sain'}`;
        const isBurned = pt.status_badge === 'brule' || pt.status_badge === 'en_feu';
        html += `
            <div class="point-card ${cardClass}" onclick="map.panTo([${pt.lat}, ${pt.lon}])">
                <div class="point-header">
                    <span class="point-title"><i class="fa-solid fa-location-dot" style="color:var(--blue-accent);"></i> ${pt.name}</span>
                    <div style="display:flex; align-items:center; gap:6px;">
                        <span class="point-badge ${badgeClass}">${pt.current_state_name}</span>
                        <button class="btn-delete-point" onclick="event.stopPropagation(); deleteInspectedPoint('${pt.id}')"><i class="fa-solid fa-xmark"></i></button>
                    </div>
                </div>
                <div style="font-size:0.74rem; color:var(--text-muted);">
                    GPS : <b>${pt.lat.toFixed(4)}° N, ${pt.lon.toFixed(4)}° E</b> | Alt : <b>${pt.altitude_m !== null ? pt.altitude_m + ' m' : '--'}</b> | Sol : <b>${pt.terrain_name}</b>
                </div>
                <div class="timeline-box"><i class="fa-solid fa-clock-rotate-left"></i> ${pt.timeline_text}</div>
                <div class="${isBurned ? 'justif-box justif-burned' : 'justif-box'}">
                    <b><i class="fa-solid fa-circle-question"></i> ${pt.justification_title}</b><br>${pt.justification_detail}
                </div>
                <button class="btn btn-secondary" style="padding:4px 8px; font-size:0.72rem; align-self:flex-start;" onclick="event.stopPropagation(); askChatbotAboutPoint(${pt.lat}, ${pt.lon})">
                    <i class="fa-solid fa-robot"></i> Demander au Chatbot d'expliquer ce point
                </button>
            </div>`;
        const icon = L.divIcon({ className: 'custom-inspect-icon', html: `<div class="inspect-marker-icon">${index + 1}</div>`, iconSize: [24, 24], iconAnchor: [12, 12] });
        L.marker([pt.lat, pt.lon], { icon }).bindPopup(`<b>${pt.name}</b> (${pt.current_state_name})<br>${pt.justification_title}`).addTo(inspectMarkersLayer);
    });
    listEl.innerHTML = html;
}

async function deleteInspectedPoint(id) {
    await fetch('/api/inspector/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) });
    refreshInspectedPoints();
}
async function clearAllInspectedPoints() {
    await fetch('/api/inspector/clear', { method: 'POST' });
    refreshInspectedPoints();
}
function panToInspectedPoint(lat, lon) { map.panTo([lat, lon]); }
function askChatbotAboutPoint(lat, lon) {
    togglePavChatbot(true);
    sendChatPrompt(`Pourquoi le point GPS ${lat.toFixed(4)}, ${lon.toFixed(4)} a-t-il brûlé ou été épargné ?`);
}

function onChatInputKeyDown(e) { if (e.key === 'Enter') sendUserChatMessage(); }
function sendChatPrompt(promptText) { document.getElementById('chatInput').value = promptText; sendUserChatMessage(); }

async function sendUserChatMessage() {
    const input = document.getElementById('chatInput');
    const message = input.value.trim();
    if (!message) return;
    input.value = '';
    const chatMessages = document.getElementById('chatMessages');

    const userBubble = document.createElement('div');
    userBubble.className = 'chat-bubble chat-bubble-user';
    userBubble.innerText = message;
    chatMessages.appendChild(userBubble);

    const botBubble = document.createElement('div');
    botBubble.className = 'chat-bubble chat-bubble-bot';
    botBubble.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Analyse IA en cours...';
    chatMessages.appendChild(botBubble);
    chatMessages.scrollTop = chatMessages.scrollHeight;

    try {
        const currentStep = (keyframes.length > 0 && currentKeyframeIdx < keyframes.length) ? keyframes[currentKeyframeIdx].step : 0;
        const pointPayload = (selectedInspectLat !== null && selectedInspectLon !== null) ? { lat: selectedInspectLat, lon: selectedInspectLon } : null;
        const resp = await fetch('/api/chatbot/query', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message,
                point: pointPayload,
                at_step: currentStep,
                lat: currentStartLat,
                lon: currentStartLon
            })
        });
        const data = await resp.json();
        if (resp.ok && data.status === 'success' && data.response) {
            botBubble.innerHTML = formatChatbotMarkdown(data.response);
            if (data.suggested_questions && data.suggested_questions.length > 0) renderChatPills(data.suggested_questions);
        } else {
            botBubble.innerHTML = formatChatbotMarkdown(data.message || "Je n'ai pas pu traiter votre question pour l'instant. Essayez une autre formulation !");
        }
    } catch (err) {
        console.error("Erreur Chatbot PAV :", err);
        botBubble.innerHTML = "Erreur de connexion avec le serveur Chatbot PAV. Vérifiez que l'application tourne bien.";
    }
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

function formatChatbotMarkdown(text) {
    return text
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/\*\*(.*?)\*\*/g, '<b>$1</b>')
        .replace(/\*(.*?)\*/g, '<i>$1</i>')
        .replace(/`(.*?)`/g, '<code>$1</code>')
        .replace(/^\s*-\s+(.*)$/gm, '<li>$1</li>')
        .replace(/^\s*\d+\.\s+(.*)$/gm, '<li>$1</li>')
        .replace(/\n\n/g, '<br><br>')
        .replace(/\n/g, '<br>');
}

function renderChatPills(pills) {
    document.getElementById('chatPills').innerHTML = pills.slice(0, 4).map(p => {
        const escaped = p.replace(/'/g, "\\'");
        return `<button class="chat-pill" onclick="sendChatPrompt('${escaped}')">${p}</button>`;
    }).join('');
}

// =====================================================================
// GRAPHIQUES ANALYTIQUES INTERACTIFS P.A.V. (CHART.JS)
// =====================================================================
let chartPropagation = null;
let chartTerrain = null;
let chartRescueEta = null;
let chartBdiffCompare = null;
let bdiffBaselineFires = [
    { name: "Sainte-Victoire (1989)", ha: 5000 },
    { name: "Gonfaron / Maures (2021)", ha: 7100 },
    { name: "La Teste-de-Buch (2022)", ha: 7000 },
    { name: "Landiras (2022)", ha: 13800 }
];

function initAnalyticsCharts() {
    if (typeof Chart === 'undefined') return;
    Chart.defaults.font.family = "'Plus Jakarta Sans', 'Segoe UI', sans-serif";
    Chart.defaults.color = '#475569';

    // 1. Courbe dynamique de propagation
    const ctxProp = document.getElementById('chartPropagation');
    if (ctxProp) {
        chartPropagation = new Chart(ctxProp, {
            type: 'line',
            data: {
                labels: ['T+0h'],
                datasets: [
                    {
                        label: 'Surface brûlée (ha)',
                        data: [0],
                        borderColor: '#dc2626',
                        backgroundColor: 'rgba(220, 38, 38, 0.14)',
                        fill: true,
                        tension: 0.32,
                        yAxisID: 'y'
                    },
                    {
                        label: 'Foyers actifs',
                        data: [0],
                        borderColor: '#ea580c',
                        backgroundColor: 'transparent',
                        borderDash: [5, 4],
                        tension: 0.3,
                        yAxisID: 'y1'
                    },
                    {
                        label: 'Lignes d\'arrêt SDIS (ha)',
                        data: [0],
                        borderColor: '#2563eb',
                        backgroundColor: 'rgba(37, 99, 235, 0.12)',
                        fill: true,
                        tension: 0.2,
                        yAxisID: 'y'
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } } },
                scales: {
                    y: { beginAtZero: true, title: { display: true, text: 'Surface (ha)' } },
                    y1: { beginAtZero: true, position: 'right', grid: { drawOnChartArea: false }, title: { display: true, text: 'Foyers' } }
                }
            }
        });
    }

    // 2. Répartition occupation du sol
    const ctxTerr = document.getElementById('chartTerrain');
    if (ctxTerr) {
        chartTerrain = new Chart(ctxTerr, {
            type: 'doughnut',
            data: {
                labels: ['Forêt / Espace boisé', 'Prairies / Garrigue', 'Zone urbaine / Bâti', 'Eau & Routes'],
                datasets: [{
                    data: [55, 30, 8, 7],
                    backgroundColor: ['#15803d', '#eab308', '#64748b', '#0ea5e9'],
                    borderWidth: 2,
                    borderColor: '#ffffff'
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '58%',
                plugins: { legend: { position: 'right', labels: { boxWidth: 12, font: { size: 11 } } } }
            }
        });
    }

    // 3. Chronologie ETA casernes
    const ctxEta = document.getElementById('chartRescueEta');
    if (ctxEta) {
        chartRescueEta = new Chart(ctxEta, {
            type: 'bar',
            data: {
                labels: ['En attente'],
                datasets: [
                    { label: 'Départ caserne (min)', data: [0], backgroundColor: '#f59e0b' },
                    { label: 'Conduite IGN CCF (min)', data: [0], backgroundColor: '#2563eb' },
                    { label: 'Établissement lance (min)', data: [0], backgroundColor: '#059669' }
                ]
            },
            options: {
                indexAxis: 'y',
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 11 } } } },
                scales: {
                    x: { stacked: true, beginAtZero: true, title: { display: true, text: 'Minutes après départ du feu (T+min)' } },
                    y: { stacked: true }
                }
            }
        });
    }

    // 4. Comparaison BDIFF
    const ctxBdiff = document.getElementById('chartBdiffCompare');
    if (ctxBdiff) {
        chartBdiffCompare = new Chart(ctxBdiff, {
            type: 'bar',
            data: {
                labels: bdiffBaselineFires.map(f => f.name),
                datasets: [{
                    label: 'Surface parcourue (ha)',
                    data: bdiffBaselineFires.map(f => f.ha),
                    backgroundColor: ['#94a3b8', '#94a3b8', '#94a3b8', '#94a3b8'],
                    borderRadius: 6
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    y: { beginAtZero: true, title: { display: true, text: 'Hectares (ha)' } }
                }
            }
        });
    }

    // Précharger les références réelles depuis l'API BDIFF
    fetch('/api/historical/synthesis')
        .then(r => r.json())
        .then(data => {
            if (data.status === 'success' && data.synthesis) {
                const badge = document.getElementById('chartBdiffBadge');
                if (badge) badge.innerText = `${data.synthesis.total_fires_analyzed} feux BDIFF`;
                const biggest = data.synthesis.largest_fires || [];
                if (biggest.length >= 3) {
                    bdiffBaselineFires = biggest.slice(0, 4).map(f => ({
                        name: f.name.replace('Incendie de ', '').replace('Incendie du ', '').slice(0, 24),
                        ha: Math.round(f.burned_surface_ha || 0)
                    }));
                    updateBdiffComparisonChart(0, 0, []);
                }
            }
        })
        .catch(() => {});
}

function updatePropagationChart(kfs) {
    if (!chartPropagation || !kfs || kfs.length === 0) return;
    chartPropagation.data.labels = kfs.map(k => `${k.elapsed_hours}h`);
    chartPropagation.data.datasets[0].data = kfs.map(k => k.burned_area_ha);
    chartPropagation.data.datasets[1].data = kfs.map(k => k.active_front_cells);
    chartPropagation.data.datasets[2].data = kfs.map(k => k.contained_cells || 0);
    chartPropagation.update();
    const last = kfs[kfs.length - 1];
    const badge = document.getElementById('chartPropBadge');
    if (badge && last) badge.innerText = `${last.burned_area_ha} ha en ${last.elapsed_hours}h`;
}

function updateTerrainChart(terrainStats, bdforetSummary) {
    if (!chartTerrain || !terrainStats) return;
    const forest = terrainStats["Forêt / Espace boisé"] || 0;
    const grass = terrainStats["Champs / Prairies / Garrigue"] || 0;
    const urban = terrainStats["Zone urbaine / Bâti"] || 0;
    const other = Math.max(0, +(100 - forest - grass - urban).toFixed(1));
    chartTerrain.data.datasets[0].data = [forest, grass, urban, other];
    chartTerrain.update();
    const badge = document.getElementById('chartTerrainBadge');
    if (badge && bdforetSummary && bdforetSummary.dominant_essence) {
        badge.innerText = bdforetSummary.dominant_essence;
    }
}

function updateRescueEtaChart(dispatches, isMultiPlan) {
    if (!chartRescueEta || !dispatches || dispatches.length === 0) return;
    const items = dispatches.slice(0, 5);
    chartRescueEta.data.labels = items.map(d => (d.station_name || 'CIS').slice(0, 22));
    if (isMultiPlan) {
        chartRescueEta.data.datasets[0].label = 'Attente / Départ (min)';
        chartRescueEta.data.datasets[0].data = items.map(d => d.departure_min || 0);
        chartRescueEta.data.datasets[1].data = items.map(d => d.driving_min || 0);
        chartRescueEta.data.datasets[2].data = items.map(() => 5);
        const badge = document.getElementById('chartRescueBadge');
        if (badge) badge.innerText = `${items.length} caserne(s) planifiées`;
    } else {
        chartRescueEta.data.datasets[0].label = 'Départ caserne (min)';
        chartRescueEta.data.datasets[0].data = items.map(d => d.dispatch_delay_min || 0);
        chartRescueEta.data.datasets[1].data = items.map(d => d.transit_min || 0);
        chartRescueEta.data.datasets[2].data = items.map(d => Math.max(0, (d.water_on_fire_min || d.eta_min) - d.eta_min));
        const badge = document.getElementById('chartRescueBadge');
        if (badge && items[0]) badge.innerText = `1er engin T+${items[0].eta_min} min`;
    }
    chartRescueEta.update();
}

function updateBdiffComparisonChart(currentAreaHa, currentDurationH, analogues) {
    if (!chartBdiffCompare) return;
    const refs = (analogues && analogues.length > 0)
        ? analogues.map(a => ({ name: a.name.replace('Incendie de ', '').slice(0, 22), ha: Math.round(a.burned_surface_ha || 0) }))
        : bdiffBaselineFires.slice(0, 3);

    const labels = [];
    const values = [];
    const colors = [];

    if (currentAreaHa > 0) {
        labels.push(`Simulation P.A.V. (${currentDurationH}h)`);
        values.push(Math.round(currentAreaHa));
        colors.push('#dc2626');
    }
    refs.forEach(r => {
        labels.push(r.name);
        values.push(r.ha);
        colors.push('#64748b');
    });

    chartBdiffCompare.data.labels = labels;
    chartBdiffCompare.data.datasets[0].data = values;
    chartBdiffCompare.data.datasets[0].backgroundColor = colors;
    chartBdiffCompare.update();
}

// =====================================================================
// ENVIRONNEMENT EN DIRECT : QUALITÉ DE L'AIR (CAMS), FWI, POINTS D'EAU & NASA
// =====================================================================
let lastWaterPointsData = [];

async function loadEnvironmentSummary(autoApplyWeather = true) {
    try {
        const resp = await fetch(`/api/meteo?lat=${currentStartLat}&lon=${currentStartLon}`);
        const data = await resp.json();
        if (data.status === 'success') {
            const w = data.weather || null;
            if (autoApplyWeather && w) {
                const ws = document.getElementById('inputWindSpeed');
                const wd = document.getElementById('inputWindDir');
                const wh = document.getElementById('inputHumidity');
                const wr = document.getElementById('inputRain');
                if (ws) ws.value = w.wind_speed_kmh;
                if (wd) wd.value = w.wind_direction_deg;
                if (wh) wh.value = w.humidity_pct;
                if (wr) wr.value = w.precipitation_mm;

                const fwi = w.fwi || {};
                const mb = document.getElementById('meteoLiveBanner');
                if (mb) {
                    mb.innerHTML =
                        `<b>Auto (${w.source})</b> : ${w.temperature_c}°C · Vent ${w.wind_speed_kmh} km/h (${w.wind_compass}) · ` +
                        `Risque <b style="color:${fwi.danger_color || '#f39c12'}">${fwi.danger_level}</b>`;
                }
            }
            renderEnvironmentCards(w, data.air_quality || null);
        }
    } catch (err) {
        console.debug("Environnement indisponible :", err);
    }
}

function renderEnvironmentCards(weather, air) {
    // 1. Qualité de l'air & Fumées (Copernicus CAMS)
    const airBadge = document.getElementById('airQualityBadge');
    const airBody = document.getElementById('airQualityBody');
    if (air && airBadge && airBody) {
        const aqi = air.european_aqi ?? '--';
        const qual = air.quality_label || 'Correcte';
        const isBad = air.smoke_alert || (typeof aqi === 'number' && aqi > 60);
        airBadge.innerText = `${qual} (AQI ${aqi})`;
        airBadge.style.background = isBad ? '#fee2e2' : '#dcfce7';
        airBadge.style.color = isBad ? '#991b1b' : '#166534';

        const windDir = parseFloat(document.getElementById('inputWindDir')?.value) || (weather ? weather.wind_direction_deg : 315);
        const plumeDeg = (windDir + 180) % 360;
        const dirs = ['Nord', 'Nord-Est', 'Est', 'Sud-Est', 'Sud', 'Sud-Ouest', 'Ouest', 'Nord-Ouest'];
        const plumeCompass = dirs[Math.round(plumeDeg / 45) % 8];
        const advice = isBad
            ? `⚠️ Fumées ou particules élevées : gardez les fenêtres fermées vers le <b>${plumeCompass}</b>.`
            : `✅ Air respirable actuellement. En cas de feu, la fumée partirait vers le <b>${plumeCompass}</b>.`;

        airBody.innerHTML =
            `Particules fines : <b>PM2.5 = ${air.pm2_5_ug_m3} µg/m³</b> · <b>PM10 = ${air.pm10_ug_m3} µg/m³</b> · CO = ${air.co_ug_m3} µg/m³<br>` +
            `<span style="display:inline-block; margin-top:4px;">${advice}</span>`;
    }

    // 2. Météo Auto & Prévisions potentielles (+3h, +6h, +12h, +24h)
    const fwiBadge = document.getElementById('fwiBadge');
    const fwiBody = document.getElementById('fwiBody');
    const fcStrip = document.getElementById('forecastStrip');
    if (weather && fwiBadge && fwiBody) {
        const fwi = weather.fwi || {};
        fwiBadge.innerText = `${fwi.danger_level || 'Modéré'} (${fwi.fwi ?? '--'})`;
        fwiBadge.style.background = (fwi.danger_color || '#f59e0b') + '22';
        fwiBadge.style.color = fwi.danger_color || '#b45309';
        fwiBody.innerHTML =
            `<b>${weather.temperature_c}°C</b> · Vent <b>${weather.wind_speed_kmh} km/h</b> (${weather.wind_compass}) · Humidité <b>${weather.humidity_pct}%</b> · Pluie ${weather.precipitation_mm} mm<br>` +
            `<span style="color:var(--text-muted); font-size:0.72rem;">Mise à jour auto · ${weather.source}</span>`;

        if (fcStrip && Array.isArray(weather.forecast) && weather.forecast.length > 0) {
            fcStrip.innerHTML = weather.forecast.slice(0, 4).map(s => `
                <div class="forecast-pill" title="Prévision potentielle ${s.label} (${s.hour}) : risque ${s.danger_level}">
                    <b>${s.label}</b>
                    <span>${s.temperature_c}°C · ${s.wind_speed_kmh} km/h</span><br>
                    <span><i class="forecast-dot" style="background:${s.danger_color};"></i>${s.danger_level}</span>
                </div>
            `).join('');
        }
    }
}

async function loadWaterPointsNearFire(drawOnMap = false) {
    try {
        const resp = await fetch(`/api/water_points?lat=${currentStartLat}&lon=${currentStartLon}&radius_m=3000`);
        const data = await resp.json();
        if (data.status === 'success') {
            const raw = data.water_points || data.points || [];
            // Filtrage strict rayon <= 100 km
            lastWaterPointsData = raw.filter(p => (p.distance_km == null || p.distance_km <= MAX_DISPLAY_RADIUS_KM));
            const badge = document.getElementById('waterCountBadge');
            const body = document.getElementById('waterPointsBody');
            if (badge) {
                badge.innerText = `${lastWaterPointsData.length} trouvé(s)`;
                badge.style.background = '#e0f2fe';
                badge.style.color = '#0369a1';
            }
            if (body) {
                if (lastWaterPointsData.length > 0) {
                    const nearest = lastWaterPointsData[0];
                    const distM = Math.round((nearest.distance_km || 0) * 1000);
                    body.innerHTML =
                        `Plus proche : <b>${nearest.label || nearest.kind}</b> à <b>${distM} m</b> (${nearest.flow_l_min || 1000} L/min)<br>` +
                        `<span style="color:var(--text-muted); font-size:0.73rem;">Bornes OpenStreetMap + Plans d'eau IGN (rayon ≤ 100 km)</span>`;
                } else {
                    body.innerText = "Aucun point d'eau répertorié dans un rayon de 3 km — prévoir des camions-citernes.";
                }
            }
            if (drawOnMap) drawWaterPointsMarkers(lastWaterPointsData);
        }
    } catch (err) {
        console.debug("Points d'eau indisponibles :", err);
    }
}

function drawWaterPointsMarkers(points) {
    waterPointsLayer.clearLayers();
    if (!map.hasLayer(waterPointsLayer)) waterPointsLayer.addTo(map);
    const valid = (points || []).filter(pt => {
        if (pt.lat == null || pt.lon == null) return false;
        const dKm = (pt.distance_km != null) ? pt.distance_km : haversineKmClient(currentStartLat, currentStartLon, pt.lat, pt.lon);
        return dKm <= MAX_DISPLAY_RADIUS_KM;
    });

    valid.slice(0, 60).forEach(pt => {
        const isTank = pt.type === 'water_tank';
        const isNatural = pt.type === 'water_body' || pt.type === 'fire_water_pond';
        const pinCls = isTank ? 'water-pin-tank' : (isNatural ? 'water-pin-natural' : 'water-pin-hydrant');
        const faIcon = isTank ? 'fa-cylinder' : (isNatural ? 'fa-water' : 'fa-droplet');
        const safeIcon = isTank ? 'fa-database' : faIcon;
        const icon = L.divIcon({
            className: 'custom-water-pin',
            html: `<div class="water-pin-icon ${pinCls}"><i class="fa-solid ${safeIcon}"></i></div>`,
            iconSize: [26, 26],
            iconAnchor: [13, 13]
        });
        const distM = Math.round((pt.distance_km || 0) * 1000);
        const title = pt.label || pt.kind || "Point d'eau incendie";
        L.marker([pt.lat, pt.lon], { icon })
            .bindPopup(`
                <b>💧 ${title}</b><br>
                Type : ${pt.kind || 'Point d\'eau'}<br>
                Distance au feu : <b>${distM} m</b><br>
                Débit estimé : <b>${pt.flow_l_min || 1000} L/min</b>${pt.capacity_m3 ? `<br>Réserve : <b>${pt.capacity_m3} m³</b>` : ''}<br>
                <span style="font-size:0.75rem; color:#64748b;">${pt.source || 'OSM / IGN'}</span>
            `)
            .bindTooltip(`💧 ${title} (${distM} m)`)
            .addTo(waterPointsLayer);
    });
}

async function onToggleWaterLayer() {
    const chk = document.getElementById('layerWaterCheck');
    if (chk && chk.checked) {
        if (lastWaterPointsData.length > 0) {
            drawWaterPointsMarkers(lastWaterPointsData);
            showNotification(`💧 ${lastWaterPointsData.length} bornes et points d'eau affichés sur la carte.`);
        } else {
            await loadWaterPointsNearFire(true);
            showNotification(`💧 ${lastWaterPointsData.length} bornes et points d'eau affichés sur la carte.`);
        }
    } else {
        waterPointsLayer.clearLayers();
    }
}

async function showWaterPointsOnMap() {
    const chk = document.getElementById('layerWaterCheck');
    if (chk) chk.checked = true;
    await loadWaterPointsNearFire(true);
    scrollToSection('heroMapSection');
    showNotification(`💧 ${lastWaterPointsData.length} bornes et points d'eau affichés autour du feu.`);
}

async function onToggleFirmsLayer() {
    const chk = document.getElementById('layerFirmsCheck');
    firmsHotspotsLayer.clearLayers();
    if (!chk || !chk.checked) return;
    showNotification("🛰️ Recherche des points chauds satellites NASA dans un rayon de 100 km...");
    try {
        const resp = await fetch('/api/satellites/firms?days=2');
        const data = await resp.json();
        const pts = (data.hotspots || []).filter(h =>
            h.lat != null && h.lon != null &&
            haversineKmClient(currentStartLat, currentStartLon, h.lat, h.lon) <= MAX_DISPLAY_RADIUS_KM
        );
        pts.slice(0, 120).forEach(h => {
            const icon = L.divIcon({
                className: 'custom-firms-pin',
                html: '<div class="firms-pin-icon"><i class="fa-solid fa-fire"></i></div>',
                iconSize: [20, 20], iconAnchor: [10, 10]
            });
            L.marker([h.lat, h.lon], { icon })
                .bindPopup(`<b>🛰️ Détection satellite NASA</b><br>Puissance thermique : <b>${h.frp || '--'} MW</b><br>Date : ${h.acq_date || ''} ${h.acq_time || ''}`)
                .addTo(firmsHotspotsLayer);
        });
        showNotification(`🛰️ ${pts.length} point(s) chaud(s) satellite dans un rayon de 100 km.`);
    } catch (err) {
        showNotification("Impossible de charger les détections satellite NASA.", "error");
    }
}

// Initialisation
initMobilePortraitDefaults();
initCookieBanner();
initAnalyticsCharts();
renderReinforcementsList();
loadFireStations();
loadRescueArrivalPlan(false);
loadEnvironmentSummary();
loadWaterPointsNearFire(false);
loadSimulationsHistory();
