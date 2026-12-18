# Documentation Scientifique & Limites des Modèles — SDIS PyroSim

Ce document recense l'architecture logicielle, les sources de données Open-Data, les **équations mathématiques/physiques exactes** et les **limites explicites** de chaque module de SDIS PyroSim pour la fiche technique et la soutenance devant le jury de la Sécurité Civile.

---

## 1. Architecture logicielle & sources Open-Data

| Module | Rôle métier | Sources Open-Data connectées |
| :--- | :--- | :--- |
| `ign_connector.py` | WFS végétation/bâti/routes/eau, géocodage, itinéraires | **IGN Géoplateforme** (`data.geopf.fr`, sans clé) : WMTS Plan IGN v2, BD ORTHO®, Carroyage DFCI, Hillshade RGE ALTI® ; WFS `LANDCOVER.FORESTINVENTORY.V2:formation_vegetale`, `BDTOPO_V3:batiment`, `troncon_de_route`, `surface_hydrographique` ; Géocodage ; Itinéraire `bdtopo-osrm`. |
| `map_loader.py` | Grille 2D 100 m (1 ha/cellule) + cache persistant | WMS Plan IGN v2 + API Altimétrie `ign_rge_alti_wld` + modificateurs BD Forêt V2. |
| `meteo_loader.py` | Météo temps réel, archives, qualité air & FWI | **Open-Meteo** (sans clé) : Météo-France **AROME (1,3 km)**, **ECMWF IFS**, archives **ERA5** (depuis 1940), qualité de l'air **CAMS** (PM2.5, PM10, CO, NO2, AQI). |
| `fire_model.py` | Moteur 2D de propagation & explicabilité GPS | Couplage Vent × Pente × Essences BD Forêt V2 × Humidité/Précipitations + calibration BDIFF. |
| `effis_loader.py` & `validation_engine.py` | Périmètres satellitaires & benchmark IoU/Dice | **Copernicus EFFIS** (`maps.effis.emergency.copernicus.eu`, WFS/WMS `ms:modis.ba.poly`, WMS `ecmwf007.fwi`) + **ERA5**. |
| `firms_loader.py` | Détections thermiques satellitaires | **NASA FIRMS** (MODIS / VIIRS SNPP & NOAA-20 : FRP, confiance, horodatage) via `NASA_FIRMS_MAP_KEY` en `.env`. |
| `historical_data.py` | Base nationale & import CSV | **BDIFF** (`bdiff.agriculture.gouv.fr`) + base consolidée 12 grands feux + import CSV officiel. |
| `overpass_loader.py` & `hydraulics_ops.py` | Moyens SDIS : PEI, hydraulique, norias, ARI | **OpenStreetMap Overpass** (hydrants, citernes, bassins) + **BD TOPO V3** (plans d'eau). |
| `prevention_routing.py` | Interfaces WUI (OLD) & évacuation/secours | **BD TOPO V3** × **BD Forêt V2** + algorithme **A\*** local + **IGN Itinéraire**. |
| `chatbot.py` | Assistant IA opérationnel | Interrogation unifiée de tous les modules ci-dessus (autonome, sans clé API). |

---

## 2. Module SIG & Occupation du sol (`ign_connector.py`, `map_loader.py`)

### Méthodologie
- **Résolution spatiale** : grille régulière de **100 m × 100 m** (1 cellule = 1,0 hectare).
- **Altimétrie** : échantillonnage API RGE ALTI IGN interpolé par spline bicubique (`scipy.ndimage.zoom(..., order=3)`).
- **Essences forestières BD Forêt V2** : classification des attributs `tfv` / `essence` en multiplicateurs physiques de combustibilité : Conifères/Résineux ($\times 1{,}32$), Landes/Garrigue ($\times 1{,}22$), Mixte ($\times 1{,}12$), Feuillus ($\times 0{,}85$).
- **Cache** : cache disque persistant (`data/cache/*.npy` et `*.json` à TTL configurable) + cache RAM.

### Limites explicites
1. **Résolution 100 m** : les coupures fines (pistes DFCI de 6 m, fossés, murets, débroussaillements parcellaires) sont lissées à l'échelle de l'hectare.
2. **Classification hybride** : le fond d'occupation du sol reste initialisé par classification radiométrique WMS Plan IGN v2 puis modulé par les centroïdes/peuplements WFS BD Forêt V2 (fenêtre 4×4 km pour éviter les timeouts WFS). *Piste V2* : rastérisation vectorielle complète en local via PostGIS / GeoPandas.
3. **Extension dynamique** : au-delà de la fenêtre initiale, `expand_geogrid` prolonge par continuité de bord (`mode='edge'`) afin de rester instantané (< 1 ms) et sans blocage réseau.
4. **Dépendance réseau** : des replis déterministes documentés sont activés en cas d'indisponibilité des serveurs publics.

---

## 3. Météo Open-Meteo & Indice FWI (`meteo_loader.py`)

### Équations (Système canadien Fire Weather Index — Van Wagner, 1987)
À partir de la température $T$ (°C), de l'humidité relative $RH$ (%), du vent $W$ (km/h) et des précipitations $P$ (mm) issus d'AROME/ECMWF/ERA5 :
- **FFMC** (*Fine Fuel Moisture Code*) : humidité du combustible fin de surface (échelles 0–101), intégrant mouillage par la pluie ($P > 0{,}5\text{ mm}$) et séchage exponentiel selon $T, RH, W$.
- **DMC** (*Duff Moisture Code*) & **DC** (*Drought Code*) : dessiccation de l'humus et des couches profondes selon la durée du jour mensuelle.
- **ISI** (*Initial Spread Index*) : $ISI = 0{,}208 \cdot e^{0{,}05039 W} \cdot f(FFMC)$.
- **BUI** (*Buildup Index*) : combinaison non linéaire de DMC et DC (masse combustible disponible).
- **FWI** : combinaison de ISI et BUI, classée sur l'échelle officielle EFFIS (*Très faible* < 5,2 jusqu'à *Extrême* $\ge 50$).

### Limites explicites
1. **Initialisation mono-pas** : l'indice FWI complet suppose idéalement une intégration journalière continue depuis le printemps ; en mode instantané, des valeurs d'amorce saisonnières (`ffmc_prev=85, dmc_prev=45, dc_prev=250`) sont utilisées. *Piste V2* : intégration séquentielle sur 30 jours via ERA5.
2. **Météo spatialement uniforme sur la grille** : le vent et l'humidité issus d'AROME (maille 1,3 km) sont appliqués au centroïde du sinistre sans couplage aérodynamique local (effets de vallée / effet Venturi sur crête).
3. **CAMS** : maille régionale (~10–40 km) ne captant pas un panache ponctuel de quelques centaines de mètres avant dispersion.

---

## 4. Moteur 2D de propagation (`fire_model.py`) & Validation (`validation_engine.py`)

### Équations physiques explicites
Automate cellulaire sur voisinage de Moore (8 voisins $k \in \{1..8\}$, distance $d_k \in \{1, \sqrt{2}\}$, pas $\Delta t = 10\text{ min}$, maille $\Delta x = 100\text{ m}$) :

1. **Intensité de réaction source** :
   $$I_R(i) = p_{\text{base}}(i) \cdot \sqrt{\max(1,\ L_f(i))} \cdot 1{,}8 \cdot m_{\text{BDForêt}}(i)$$
2. **Facteur de pente (RGE ALTI)** avec $s_{ij} = (z_j - z_i) / (\Delta x \cdot d_{ij})$ :
   $$f_{\text{pente}}(s_{ij}) = \begin{cases} \min(4{,}2,\ e^{3{,}5 s_{ij}}) & s_{ij} \ge 0 \\ \max(0{,}12,\ e^{2{,}0 s_{ij}}) & s_{ij} < 0 \end{cases}$$
3. **Facteur directionnel de vent** (vecteur $\vec{w}_{\text{to}}$ dans le sens vers lequel souffle le vent, alignement $\cos\phi = \vec{u}_{ij} \cdot \vec{w}_{\text{to}}$) :
   $$f_{\text{vent}}(\phi, v) = \begin{cases} \min(3{,}5,\ e^{0{,}042\, v \cos\phi}) & \cos\phi \ge 0 \text{ (dans le lit du vent)} \\ \max(0{,}28,\ e^{0{,}022\, v \cos\phi}) & \cos\phi < 0 \text{ (feu de recul)} \end{cases}$$
4. **Facteur humidité & précipitations** :
   $$f_{\text{météo}} = \text{clip}(1{,}35 - 0{,}009 \cdot RH,\ 0{,}35,\ 1{,}25) \cdot e^{-0{,}45\, P_{\text{mm/h}}}$$
5. **Bilan énergétique reçu et embrasement** :
   $$E_{\text{in}}(j) = \sum_{i \in \mathcal{N}_8(j)\text{ actif}} I_R(i) \cdot \frac{1}{d_{ij}} \cdot f_{\text{pente}} \cdot f_{\text{vent}} \cdot m_{\text{BDForêt}}(j) \cdot f_{\text{météo}} \cdot \alpha(t)$$
   Embrasement stochastique si $E_{\text{in}}(j) \ge E_{\text{th}}(j)$ (avec rétention d'îlots préservés calibrée BDIFF).
6. **Métriques de validation historique (`validation_engine.py`)** entre surface simulée $A$ et périmètre satellitaire EFFIS/BDIFF $B$ :
   $$\text{IoU (Jaccard)} = \frac{|A \cap B|}{|A \cup B|}, \qquad \text{Sørensen-Dice} = \frac{2 |A \cap B|}{|A| + |B|}$$

### Limites explicites
1. **Phénomènes non modélisés** : sautes de feu par brandons (*spotting*), passage en feu de cimes (*crowning*), feux de tourbe souterrains (ex. Landiras), rétroaction pyro-convective (vent induit par le feu).
2. **Action des secours non intégrée dans la simulation libre** : les écarts IoU/Dice face aux incendies historiques s'expliquent notamment par l'action des moyens aériens (Canadair/Dash) et des pare-feux créés par les engins lourds qui ont stoppé les fronts réels.
3. **Météo constante sur la durée du run** : lors d'une simulation standard, le vent et l'humidité sont fixés à leur valeur initiale (ou moyenne ERA5 pour le rejeu) sans bascule horaire de direction du vent. *Piste V2* : forçage horaire dynamique pas à pas.
4. **Périmètres EFFIS de secours** : lorsque le WFS EFFIS temps réel ne contient plus les archives multi-annuelles, le validateur utilise des polygones elliptiques orientés de référence documentés pour garantir la reproductibilité.

---

## 5. Détection satellitaire (`firms_loader.py`, `effis_loader.py`)

### Fonctionnement & limites explicites
- **NASA FIRMS** : interroge les produits VIIRS (375 m) et MODIS (1 km) avec puissance radiative **FRP (MW)** et confiance, en lisant `NASA_FIRMS_MAP_KEY` depuis `.env`. En l'absence de clé dans `.env`, un jeu de démonstration clairement identifié (`mode="demo"`) est servi.
- **Limites satellitaires** : couverture nuageuse opaque aux capteurs infrarouges, latence de passage polaire (2 à 4 passages/jour par satellite), faux positifs industriels (torchères, aciéries) non filtrés automatiquement.

---

## 6. Dimensionnement Opérationnel SDIS (`overpass_loader.py`, `hydraulics_ops.py`)

### Équations explicites
1. **Bilan hydraulique** (doctrine sapeurs-pompiers) :
   - Débit requis $Q_{\text{req}}$ selon le profil (`foret`, `periurbain`, `industriel`) et la surface active, arrondi au palier de 250 L/min.
   - Pertes de charge linéaires quadratiques : $J = J_{\text{ref}} \cdot \frac{L}{100} \cdot \left(\frac{Q_{\text{lance}}}{500}\right)^2$ (bar), avec $J_{\text{ref}} = 1{,}5\text{ bar/100 m}$ en Ø70 mm et $0{,}35\text{ bar/100 m}$ en Ø110 mm.
   - Perte hydrostatique : $\Delta P_z = \Delta Z / 10$ (bar, soit 1 bar / 10 mCE).
   - Pression pompe : $P_{\text{pompe}} = P_{\text{lance}} + J + \Delta P_z$ (alerte engin relais si $P_{\text{pompe}} > 15\text{ bar}$).
2. **Norias d'alimentation** :
   - Volume utile : $V_u = V_{\text{citerne}} \cdot r_{\text{utile}}$ (15 % réservés autoprotection cabine sur CCF).
   - Temps de cycle : $T_c = \frac{2 d}{v}\cdot 60 + \frac{V_u}{Q_{\text{rempl}}} + \frac{V_u}{Q_{\text{vid}}} + t_{\text{manoeuvre}}$ (min).
   - Nombre d'engins : $N = \lceil Q_{\text{req}} / (V_u / T_c) \rceil$.
3. **Autonomie ARI & Relèves** :
   - Air utilisable avant sifflet de réserve : $V_{\text{utile}} = V_{\text{bouteille}} \cdot (P_{\text{init}} - P_{\text{réserve}})$ (L).
   - Temps de travail effectif : $T_{\text{travail}} = V_{\text{utile}} / C$ (min) ; marge de repli : $T_{\text{repli}} = (V_{\text{bouteille}} \cdot P_{\text{réserve}}) / C$.
   - Effectif total incluant récupération et 1 binôme de sécurité (RIT) obligatoire.

### Limites explicites
1. **Incomplétude des PEI OpenStreetMap** : tous les poteaux incendie et citernes DFCI ne sont pas référencés dans OSM ; les débits affichés (1 000 L/min norme NFS 62-200) sont théoriques et ne remplacent pas les mesures de débit/pression réelles du SDIS.
2. **Hydraulique simplifiée** : les pertes de charge singulières (divisions, coudes, collecteurs) et les effets de cavitation à l'aspiration ne sont pas calculés.
3. **Norias** : la distance utilisée vers le point d'eau le plus proche est orthodromique (Haversine) et ne tient pas compte de la sinuosité ni du gabarit des pistes forestières pour un CCGC 12 000 L.
4. **ARI** : la consommation d'air $C$ varie fortement selon le stress, la chaleur et l'effort physique individuel (de 40 à > 100 L/min).

---

## 7. Prévention WUI & Itinéraires (`prevention_routing.py`)

### Algorithmes
1. **Interfaces Habitat-Forêt (WUI)** : croisement spatial entre les bâtiments WFS **BD TOPO V3** et la végétation **BD Forêt V2 / GeoGrid**, classés selon les bandes réglementaires **OLD (Obligations Légales de Débroussaillement)** : *Critique* (< 50 m de la forêt ou < 250 m du front), *Élevé* (50–200 m), *Modéré* (> 200 m).
2. **Évacuation tactique** : algorithme **A\*** (file de priorité `heapq`, heuristique euclidienne admissible) sur la grille pondérée (priorité routes $\times 0{,}4$, évitement strict des cellules en flammes et de l'eau, forte pénalité de proximité feu).
3. **Accès secours** : interrogation de l'API **IGN Itinéraire** (`bdtopo-osrm`) depuis la caserne SDIS la plus proche.

### Limites explicites
1. **Évacuation sur grille 100 m** : l'itinéraire A\* évitant le feu opère à la résolution 100 m (et non sur un graphe filaire rue par rue avec sens uniques et largeur de chaussée). *Piste V2* : graphe NetworkX issu des tronçons `BDTOPO_V3:troncon_de_route` avec coupure dynamique des arêtes intersectant le front de feu.
2. **Accès secours IGN** : l'API `bdtopo-osrm` calcule le temps de trajet standard VL sans intégrer en temps réel les routes coupées par l'incendie ni la vitesse réduite d'un camion-citerne (CCF/CCGC) en côte.
3. **WUI** : la vulnérabilité intrinsèque du bâti (matériaux de toiture, état réel du débroussaillement OLD, présence de piscines/haies) n'est pas connue dans BD TOPO V3.

---

## 8. Recalibration BDIFF, Points Sensibles (ISE), Arrivée Pompiers, Mode Alerte & Historique

### Modèles ajoutés (`historical_data.py`, `fire_model.py`, `ignition_risk.py`, `station_alert.py`, `simulation_history.py`)
1. **Recalibration physique sur l'ensemble unifié BDIFF** :
   - Fusion automatique de `data/historical_fires_france.json` et `data/bdiff_sample.csv` (15 incendies majeurs dédupliqués + tout import CSV supplémentaire), ajustement d'une loi de puissance empirique $S(t) = a \cdot t^b$ et extraction des quantiles de croissance (`ha/h`).
   - Remplacement de la somme linéaire non bornée des flux voisins par un **flux thermique saturé** ($E_{\text{eff}} = \max_k E_k + 0{,}22 \sum_{j \ne k} E_j$) et horloge diurne calée sur les éclosions réelles de l'après-midi (`14h00`). Résultat : progression cohérente entre régime calme (~800 ha/24h, ~20 % d'îlots préservés), modéré (~1 100 ha/24h), Mistral extrême (~1 850 ha/24h) et pluie forte (~1 ha).
2. **Indice de Susceptibilité d'Éclosion (`ignition_risk.py`, score ISE sur 100)** :
   $$\text{ISE} = \min\!\big(100,\ S_{\text{végétation (30)}} + S_{\text{interface humaine route/bâti (25)}} + S_{\text{pente (15)}} + S_{\text{météo FWI (30)}}\big)$$
3. **Arrivée des Pompiers & Mode Alerte Caserne (`station_alert.py`)** :
   - Temps d'arrivée total $\text{ETA} = t_{\text{départ caserne}} + t_{\text{transit}}$ (avec $t_{\text{départ}} = 2\text{ min}$ en CSP/BSPP/BMPM et $4{,}5\text{ min}$ en CIS mixte ; $t_{\text{transit}}$ issu d'IGN `bdtopo-osrm` majoré de +15 % pour poids lourds CCF/FPT, puis +5 min d'établissement pour la 1ère lance en eau).
   - Mode Alerte : classification par distance par rapport au rayon de veille choisi par la caserne (*ALERTE ROUGE* $\le 55\%$ du rayon, *PRÉ-ALERTE* $\le 100\%$, *VEILLE* au-delà) + plan d'intervention tactique en 5 étapes.
   - **Planification multi-casernes & renforts programmés (`compute_multi_station_intervention_plan`)** : choix d'une caserne principale et de $N$ casernes de renfort paramétrées par **heure d'engagement** (ex. $T+3\text{h}$) et **secteur cible** (*point de départ*, *tête de feu*, *flanc gauche*, *flanc droit*, *arrière* ou *point personnalisé cliqué sur la carte*). La position GPS du secteur à l'heure cible est extraite directement de la simulation en cours (`FireSimulation.get_front_target_at_hour`) et un itinéraire routier réel (`bdtopo-osrm`) est tracé pour chaque caserne.
   - **Action hydraulique sur le front (`STATE_CONTAINED`)** : lorsque les secours sont injectés dans la simulation (`apply_to_simulation=True`), chaque unité déploie à son heure d'arrivée une ligne d'appui / barrière humide perpendiculaire à l'axe de propagation, enregistrée comme cause d'arrêt (`INTERVENTION_SECOURS:<caserne>`) dans l'inspecteur GPS.
4. **Physique de propagation améliorée (`fire_model.py`)** :
   - Calibration BDIFF monotone vis-à-vis du vent : taux de base calme ajusté (`0.058`) et amplification directionnelle sous le vent jusqu'à $\times 5{,}8$, complétée par un mécanisme de **sautes de feu / brandons** (+2 cellules sous le vent lorsque $v_{\text{vent}} \ge 35\text{ km/h}$).
5. **Environnement en direct : Points d'eau (`GET /api/water_points`) & Qualité de l'air CAMS (`GET /api/meteo`)** :
   - Affichage direct sur la carte (calque dédié) des bornes incendie, citernes DFCI et points d'aspiration **OpenStreetMap Overpass** fusionnés aux plans d'eau **IGN BD TOPO V3** dans un rayon de 3 km.
   - Affichage continu sur le tableau de bord de la qualité de l'air **Copernicus CAMS** (PM2.5, PM10, CO, indice européen AQI), de la direction estimée du panache de fumée sous le vent et du niveau de danger **FWI Van Wagner**.
6. **Historique persistant (`simulation_history.py`)** : archivage JSON local (`data/simulations_history.json`, exclu de Git) des simulations réalisées avec rechargement instantané sur la carte.

### Limites explicites
- **Points d'eau & Qualité de l'air** : l'exhaustivité des bornes incendie dépend de la contribution OpenStreetMap locale (complétée par les surfaces en eau IGN BD TOPO V3) ; les concentrations CAMS sont issues du modèle atmosphérique européen à maille régionale (~10 km) et ne remplacent pas un capteur local de fumées sur le terrain.
- **ISE (Points sensibles)** : modèle multicritères déterministe ; ne prend pas encore en compte la fréquentation touristique instantanée, les travaux agricoles ou les impacts de foudre temps réel.
- **ETA Pompiers, Mode Alerte & Renforts** : les temps d'alerte supposent des engins immédiatement disponibles en caserne (sans prise en compte de la sollicitation opérationnelle simultanée ni du trafic routier temps réel). La barrière humide simulée (`STATE_CONTAINED`) modélise un appui tactique simplifié (segment perpendiculaire de largeur finie) et ne modélise pas les pertes de charge hydrauliques par tuyau ni le franchissement par fortes sautes aériennes de longue portée. Les consignes tactiques sont une aide à la décision et ne se substituent jamais à l'appréciation du Commandant des Opérations de Secours (COS).


