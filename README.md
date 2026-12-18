# P.A.V. — Prévention, Alerte & Vigilance Incendies *(SDIS PyroSim)*

Application web Python **100 % gratuite** d'aide à la lutte contre les incendies, conçue par **Corentin Peretti, Clément Vacle & Noémie Alix** dans le cadre de l'**Appel à projets de la Sécurité Civile** (feux de forêt, périurbains et industriels en France métropolitaine).

---

## Interface & Ergonomie P.A.V.
- **Grande carte interactive plein écran** (extensible en `100vh`) avec **sélecteur de fond de carte en haut à droite façon Google Maps** (*Plan OSM / Plan IGN / Satellite BD ORTHO + Calques : Feu, Relief, DFCI, Casernes, 💧 Points d'eau & bornes incendie, 🛰️ Points chauds satellites NASA*).
- **Petit onglet flottant « Lancer un feu »** par-dessus la carte + dock temporel de lecture directe.
- **Tableau de bord analytique défilable** : 4 chiffres clés, **3 cartes Environnement en direct** (*État de l'air & Fumées CAMS*, *Risque Météo Feu FWI*, *Points d'eau & bornes incendie*) et **4 graphiques interactifs Chart.js**.
- **3 onglets simples & clairs** (*Résumé & Historique*, *Pompiers & Renforts*, *Détails & Secours*) + **bouton rond fixe « Chatbot PAV »** en bas à droite.

---

## Fonctionnalités principales

### 1. Cartographie multi-sources IGN & Open-Data
- **Fonds de carte** : OpenStreetMap (défaut) + **IGN Plan IGN v2 (WMTS)** + **IGN BD ORTHO® (WMTS)** + estompage permanent du relief **RGE ALTI®** + surcouche activable **Carroyage DFCI (IGN)**, verrouillés sur la France métropolitaine.
- **Géocodage IGN** : barre de recherche d'adresse, commune ou lieu-dit via `data.geopf.fr/geocodage/search`.
- **Casernes SDIS de France** : 599 centres d'incendie et de secours (SDIS, BSPP, BMPM) en *MarkerCluster* avec distance au foyer.

### 2. Simulation 2D de propagation physique & Validation historique
- **Moteur biophysique 2D** (`fire_model.py`, résolution 100 m / 1 ha, 1 h à 10 jours sans périmètre fixe) couplant :
  - **Vent directionnel** (vitesse + direction) et **humidité / précipitations** via **Open-Meteo (Météo-France AROME 1,3 km / ECMWF)** ;
  - **Pente topographique** via **IGN RGE ALTI®** ;
  - **Essences forestières** via **IGN WFS BD Forêt V2** (`conifères`, `feuillus`, `mixte`, `garrigue/lande`) ;
  - **Calibration empirique BDIFF** et import de fichiers **CSV officiels BDIFF** (`data/bdiff_sample.csv`).
- **Validation quantitative IoU & Sørensen-Dice** (`validation_engine.py`) : rejeu d'incendies historiques réels (Landiras 2022, Gonfaron/Maures 2021, La Teste 2022, Sainte-Victoire 1989) avec météo **Open-Meteo ERA5** et comparaison spatiale aux périmètres **Copernicus EFFIS / BDIFF**.
- **Explicabilité par point GPS** (`gps_inspector.py`) : chronologie complète et justification physique causale (pourquoi un point a brûlé ou a été épargné).

### 3. Détection satellitaire, Qualité de l'air & Risque feu
- **NASA FIRMS** (`firms_loader.py`) : détections thermiques MODIS / VIIRS (puissance radiative FRP, confiance, horodatage) via `NASA_FIRMS_MAP_KEY` dans `.env` (bascule documentée en mode démonstration si la clé est absente).
- **Copernicus EFFIS** (`effis_loader.py`) : surcouches WMS/WFS des surfaces brûlées (`ms:modis.ba.poly`) et de l'indice de danger feu (`ecmwf007.fwi`).
- **Qualité de l'air CAMS & FWI Van Wagner** (`meteo_loader.py`) : PM2.5, PM10, CO, NO2, AQI européen, alerte panache et calcul explicite des 6 sous-indices FWI.

### 4. Moyens engagés SDIS : Hydraulique, Norias & Autonomie ARI
- **Points d'Eau Incendie (PEI)** (`overpass_loader.py`) : hydrants, citernes et bassins **OpenStreetMap Overpass** complétés par les plans d'eau **IGN BD TOPO V3**.
- **Bilan hydraulique, Norias & ARI** (`hydraulics_ops.py`) : débit requis (forêt, périurbain, industriel), pertes de charge linéaires et dénivelé, pression pompe, dimensionnement de norias CCF/CCGC, autonomie ARI et tableau des relèves d'équipes.

### 5. Prévention & Protection (WUI & Évacuation)
- **Interfaces Habitat-Forêt (WUI)** (`prevention_routing.py`) : croisement **IGN BD TOPO V3 bâtiments × BD Forêt V2** (bandes réglementaires OLD 50 m / 200 m).
- **Itinéraires** : évacuation tactique par algorithme **A\*** évitant dynamiquement le front de feu + itinéraire d'accès secours depuis la caserne SDIS la plus proche via **IGN Itinéraire (`bdtopo-osrm`)**.

### 6. Modules opérationnels avancés (Historique, Points sensibles, Arrivée pompiers & Mode Alerte Caserne)
- **Historique complet des simulations** (`simulation_history.py`) : sauvegarde automatique sur disque (`data/simulations_history.json`) de chaque simulation, consultation et réaffichage en 1 clic sur la carte (onglet **Historique**).
- **Détection des points sensibles au départ de feu** (`ignition_risk.py`) : calcul de l'indice **ISE (0–100)** croisant BD Forêt V2, interfaces routes/bâti, pente RGE ALTI et FWI AROME (onglet **Pts Sensibles**).
- **Arrivée claire des pompiers** (`station_alert.py`) : chronologie visuelle étape par étape (*Alerte → Départ caserne → Arrivée 1er engin CCF → 1ère lance en eau → Renforts*), distance routière IGN et surface estimée du feu à l'ETA.
- **Mode Alerte Caserne SDIS** (`station_alert.py`) : sélection par une caserne de son propre centre parmi les 599 casernes de France, rayon de veille sur carte, déclenchement d'alerte (ROUGE / ORANGE / VERT), prévision d'évolution (T+ETA, T+1h, T+3h, T+6h, T+24h) et plan d'intervention concret en 5 étapes (onglet **Alerte Caserne**).

### 7. Assistant Chatbot IA spécialisé
- Moteur local autonome (`chatbot.py`) sans clé API, connecté à l'ensemble des modules (simulation active, justifications GPS, BDIFF, météo/FWI, hydraulique/ARI, WUI, validation IoU/Dice, arrivée pompiers, Mode Alerte et historique).

---

## Installation & Lancement (reproductible)

### Prérequis
- **Python 3.10+** (testé sous Python 3.15)
- `git` et `pip`

### 1. Cloner le dépôt et installer les dépendances

**Windows (PowerShell)** :
```powershell
git clone <URL_DU_DEPOT>
cd "Programmation - FIPMECA3"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS** :
```bash
git clone <URL_DU_DEPOT>
cd "Programmation - FIPMECA3"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Variables d'environnement (`.env`)

```powershell
Copy-Item .env.example .env
```
Renseignez `NASA_FIRMS_MAP_KEY` dans `.env` si vous souhaitez les détections satellitaires temps réel NASA FIRMS (gratuit sur [firms.modaps.eosdis.nasa.gov](https://firms.modaps.eosdis.nasa.gov/api/area/)). **Ne jamais versionner `.env`**. Sans clé, l'application fonctionne intégralement avec un mode démonstration clairement signalé.

### 3. Lancer l'application

```powershell
.\.venv\Scripts\python.exe app.py
```

Ouvrez ensuite [http://127.0.0.1:5000](http://127.0.0.1:5000).

---

## Exécution de la suite de tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## Architecture du dépôt

```text
.
├── app.py                            # Serveur Flask et routes API REST
├── config.py                         # Constantes, endpoints Open-Data et chargement .env
├── ign_connector.py                  # Connecteur IGN Géoplateforme (WFS BD Forêt/BD TOPO, Géocodage, Itinéraire)
├── map_loader.py                     # Grille 2D 100 m, RGE ALTI, BD Forêt V2 et cache persistant
├── meteo_loader.py                   # Open-Meteo (AROME, ECMWF, ERA5, CAMS) & FWI Van Wagner
├── fire_model.py                     # Automate cellulaire 2D (vent, pente, pluie, BD Forêt, explicabilité)
├── effis_loader.py                   # Connecteur Copernicus EFFIS (WFS/WMS) & scénarios de référence
├── validation_engine.py              # Rejeu historique ERA5 + calcul IoU (Jaccard) & Sørensen-Dice
├── firms_loader.py                   # Connecteur NASA FIRMS (MODIS/VIIRS via .env)
├── historical_data.py                # Base historique BDIFF + parseur/importateur CSV BDIFF
├── overpass_loader.py                # Hydrants & points d'eau Overpass OSM + BD TOPO V3
├── hydraulics_ops.py                 # Bilan hydraulique, norias CCF/CCGC, autonomie ARI & relèves
├── prevention_routing.py             # Interfaces WUI (OLD 50 m/200 m) + A* évacuation + accès IGN
├── stations_loader.py                # 599 casernes SDIS de France
├── gps_inspector.py                  # Suivi chronologique et justifications par point GPS
├── chatbot.py                        # Assistant IA conversationnel multi-modules
├── templates/index.html              # Interface web 6 onglets (Leaflet + MarkerCluster)
├── static/css/style.css              # Styles de l'interface
├── static/js/app.js                  # Logique cartographique et appels API
├── data/                             # Données locales (casernes, BDIFF JSON/CSV, cache non versionné)
├── tests/                            # Suite pytest (non-régression + tests unitaires & intégration)
├── DOCS_LIMITES_MODELES.md           # Traçabilité scientifique, équations et limites explicites
├── .env.example                      # Modèle de configuration
├── requirements.txt                  # Dépendances Python
└── .gitignore                        # Exclusions Git (.venv, .env, data/cache, *.npy)
```

---

## Traçabilité scientifique & Limites

Consultez [DOCS_LIMITES_MODELES.md](DOCS_LIMITES_MODELES.md) pour le détail complet des équations, hypothèses et limites de chaque modèle.
