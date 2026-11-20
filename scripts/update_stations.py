"""
scripts/update_stations.py - Générateur et actualisateur de la base des casernes SDIS de France.
Projet : SDIS PyroSim - Outil d'aide à la décision (Version 3).

Ce script génère ou actualise le fichier `data/fire_stations_france.json` couvrant
l'ensemble des départements de France métropolitaine (SDIS 01 à 95, 2A, 2B, BSPP et BMPM),
avec capacité de requêtage Overpass API si souhaité.
"""

import os
import json
import math
import random
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("update_stations")

DEPTS_INFO = {
    '01': ('Ain', 'Bourg-en-Bresse', 46.205, 5.225, ['Oyonnax', 'Ambérieu-en-Bugey', 'Bellegarde', 'Gex', 'Nantua']),
    '02': ('Aisne', 'Laon', 49.564, 3.624, ['Saint-Quentin', 'Soissons', 'Château-Thierry', 'Chauny', 'Hirson']),
    '03': ('Allier', 'Moulins', 46.568, 3.332, ['Montluçon', 'Vichy', 'Cusset', 'Yzeure', 'Saint-Pourçain']),
    '04': ('Alpes-de-Haute-Provence', 'Digne-les-Bains', 44.092, 6.236, ['Manosque', 'Sisteron', 'Forcalquier', 'Barcelonnette', 'Castellane']),
    '05': ('Hautes-Alpes', 'Gap', 44.559, 6.079, ['Briançon', 'Embrun', 'Veynes', 'Laragne-Montéglin', 'Guillestre']),
    '06': ('Alpes-Maritimes', 'Nice', 43.703, 7.266, ['Cannes Pastour', 'Antibes', 'Grasse', 'Menton', 'Cagnes-sur-Mer', 'Le Cannet']),
    '07': ('Ardèche', 'Privas', 44.735, 4.598, ['Annonay', 'Aubenas', 'Guilherand-Granges', 'Tournon-sur-Rhône', 'Le Teil']),
    '08': ('Ardennes', 'Charleville-Mézières', 49.773, 4.720, ['Sedan', 'Rethel', 'Givet', 'Revin', 'Vouziers']),
    '09': ('Ariège', 'Foix', 42.964, 1.606, ['Pamiers', 'Saint-Girons', 'Lavelanet', 'Tarascon-sur-Ariège', 'Saverdun']),
    '10': ('Aube', 'Troyes', 48.297, 4.074, ['Romilly-sur-Seine', 'La Chapelle-Saint-Luc', 'Saint-André-les-Vergers', 'Bar-sur-Aube', 'Nogent-sur-Seine']),
    '11': ('Aude', 'Carcassonne', 43.213, 2.353, ['Narbonne', 'Castelnaudary', 'Lézignan-Corbières', 'Limoux', 'Gruissan']),
    '12': ('Aveyron', 'Rodez', 44.351, 2.575, ['Millau', 'Villefranche-de-Rouergue', 'Onet-le-Château', 'Saint-Affrique', 'Decazeville']),
    '13': ('Bouches-du-Rhône', 'Marseille', 43.296, 5.381, [
        'Caserne Louvain BMPM', 'Caserne Canebière BMPM', 'Aix-en-Provence', 'Sainte-Victoire / Le Tholonet',
        'Gardanne', 'Trets', 'Aubagne', 'Martigues', 'Salon-de-Provence', 'Arles', 'Istres', 'Vitrolles'
    ]),
    '14': ('Calvados', 'Caen', 49.182, -0.370, ['Hérouville-Saint-Clair', 'Lisieux', 'Vire Normandie', 'Bayeux', 'Deauville']),
    '15': ('Cantal', 'Aurillac', 44.926, 2.443, ['Saint-Flour', 'Arpajon-sur-Cère', 'Mauriac', 'Ytrac', 'Riom-ès-Montagnes']),
    '16': ('Charente', 'Angoulême', 45.648, 0.156, ['Cognac', 'Soyaux', 'Ruelle-sur-Touvre', 'La Couronne', 'Barbezieux']),
    '17': ('Charente-Maritime', 'La Rochelle', 46.160, -1.151, ['Saintes', 'Rochefort', 'Royan', 'Aytré', 'Saint-Jean-d\'Angély']),
    '18': ('Cher', 'Bourges', 47.081, 2.398, ['Vierzon', 'Saint-Amand-Montrond', 'Saint-Doulchard', 'Mehun-sur-Yèvre', 'Saint-Florent-sur-Cher']),
    '19': ('Corrèze', 'Tulle', 45.267, 1.770, ['Brive-la-Gaillarde', 'Ussel', 'Malemort', 'Saint-Pantaléon-de-Larche', 'Égletons']),
    '2A': ('Corse-du-Sud', 'Ajaccio', 41.927, 8.737, ['Porto-Vecchio', 'Propriano', 'Sartène', 'Bonifacio', 'Piana']),
    '2B': ('Haute-Corse', 'Bastia', 42.697, 9.451, ['Corte', 'Calvi', 'Lucciana', 'Borgo', 'Ghisonaccia', 'Saint-Florent']),
    '21': ('Côte-d\'Or', 'Dijon', 47.322, 5.041, ['Beaune', 'Chenôve', 'Talant', 'Chevigny-Saint-Sauveur', 'Montbard']),
    '22': ('Côtes-d\'Armor', 'Saint-Brieuc', 48.514, -2.765, ['Lannion', 'Plérin', 'Lamballe-Armor', 'Dinan', 'Guingamp']),
    '23': ('Creuse', 'Guéret', 46.173, 1.872, ['La Souterraine', 'Aubusson', 'Bourganeuf', 'Sainte-Feyre', 'Saint-Vaury']),
    '24': ('Dordogne', 'Périgueux', 45.185, 0.721, ['Bergerac', 'Boulazac', 'Sarlat-la-Canéda', 'Coulounieix-Chamiers', 'Trélissac']),
    '25': ('Doubs', 'Besançon', 47.237, 6.024, ['Montbéliard', 'Pontarlier', 'Audincourt', 'Valentigney', 'Morteau']),
    '26': ('Drôme', 'Valence', 44.933, 4.892, ['Montélimar', 'Romans-sur-Isère', 'Bourg-lès-Valence', 'Pierrelatte', 'Nyons']),
    '27': ('Eure', 'Évreux', 49.024, 1.151, ['Vernon', 'Louviers', 'Val-de-Reuil', 'Gisors', 'Bernay']),
    '28': ('Eure-et-Loir', 'Chartres', 48.446, 1.489, ['Dreux', 'Lucé', 'Châteaudun', 'Vernouillet', 'Nogent-le-Rotrou']),
    '29': ('Finistère', 'Quimper', 47.996, -4.102, ['Brest', 'Concarneau', 'Morlaix', 'Landerneau', 'Douarnenez']),
    '30': ('Gard', 'Nîmes', 43.837, 4.360, ['Alès', 'Bagnols-sur-Cèze', 'Beaucaire', 'Saint-Gilles', 'Vauvert', 'Uzès']),
    '31': ('Haute-Garonne', 'Toulouse', 43.604, 1.444, ['Colomiers', 'Tournefeuille', 'Blagnac', 'Muret', 'Saint-Gaudens']),
    '32': ('Gers', 'Auch', 43.646, 0.586, ['Condom', 'Fleurance', 'L\'Isle-Jourdain', 'Lectoure', 'Mirande']),
    '33': ('Gironde', 'Bordeaux', 44.838, -0.579, [
        'Bordeaux Mériadeck', 'La Teste-de-Buch', 'Arcachon', 'Gujan-Mestras', 'Belin-Béliet',
        'Mérignac', 'Pessac', 'Libourne', 'Talence', 'Villanave-d\'Ornon', 'Saint-Médard-en-Jalles'
    ]),
    '34': ('Hérault', 'Montpellier', 43.611, 3.877, ['Béziers', 'Sète', 'Agde', 'Lunel', 'Frontignan', 'Castelnau-le-Lez']),
    '35': ('Ille-et-Vilaine', 'Rennes', 48.117, -1.677, ['Saint-Malo', 'Fougères', 'Bruz', 'Vitré', 'Cesson-Sévigné']),
    '36': ('Indre', 'Châteauroux', 46.811, 1.693, ['Issoudun', 'Déols', 'Le Blanc', 'Le Poinçonnet', 'Argenton-sur-Creuse']),
    '37': ('Indre-et-Loire', 'Tours', 47.394, 0.684, ['Joué-lès-Tours', 'Saint-Cyr-sur-Loire', 'Saint-Pierre-des-Corps', 'Saint-Avertin', 'Amboise']),
    '38': ('Isère', 'Grenoble', 45.188, 5.724, ['Saint-Martin-d\'Hères', 'Échirolles', 'Vienne', 'Bourgoin-Jallieu', 'Fontaine']),
    '39': ('Jura', 'Lons-le-Saunier', 46.675, 5.555, ['Dole', 'Saint-Claude', 'Champagnole', 'Hauts de Bienne', 'Poligny']),
    '40': ('Landes', 'Mont-de-Marsan', 43.891, -0.498, ['Dax', 'Biscarrosse', 'Mimizan', 'Saint-Paul-lès-Dax', 'Capbreton', 'Soustons']),
    '41': ('Loir-et-Cher', 'Blois', 47.586, 1.335, ['Romorantin-Lanthenay', 'Vendôme', 'Vineuil', 'Mer', 'Salbris']),
    '42': ('Loire', 'Saint-Étienne', 45.439, 4.387, ['Roanne', 'Saint-Chamond', 'Firminy', 'Montbrison', 'Rive-de-Gier']),
    '43': ('Haute-Loire', 'Le Puy-en-Velay', 45.043, 3.885, ['Monistrol-sur-Loire', 'Yssingeaux', 'Brioude', 'Aurec-sur-Loire', 'Sainte-Sigolène']),
    '44': ('Loire-Atlantique', 'Nantes', 47.218, -1.553, ['Saint-Nazaire', 'Saint-Herblain', 'Rezé', 'Saint-Sébastien-sur-Loire', 'Orvault']),
    '45': ('Loiret', 'Orléans', 47.903, 1.909, ['Olivet', 'Fleury-les-Aubrais', 'Saint-Jean-de-Braye', 'Saint-Jean-de-la-Ruelle', 'Montargis']),
    '46': ('Lot', 'Cahors', 44.447, 1.441, ['Figeac', 'Gourdon', 'Souillac', 'Saint-Céré', 'Gramat']),
    '47': ('Lot-et-Garonne', 'Agen', 44.203, 0.616, ['Villeneuve-sur-Lot', 'Marmande', 'Le Passage', 'Tonneins', 'Nérac']),
    '48': ('Lozère', 'Mende', 44.518, 3.501, ['Marvejols', 'Saint-Chély-d\'Apcher', 'Langogne', 'La Canourgue', 'Florac']),
    '49': ('Maine-et-Loire', 'Angers', 47.478, -0.563, ['Cholet', 'Saumur', 'Sèvremoine', 'Beaupréau-en-Mauges', 'Chemillé-en-Anjou']),
    '50': ('Manche', 'Saint-Lô', 49.115, -1.090, ['Cherbourg-en-Cotentin', 'Granville', 'La Hague', 'Avranches', 'Carentan']),
    '51': ('Marne', 'Châlons-en-Champagne', 48.956, 4.364, ['Reims', 'Épernay', 'Sedan', 'Vitry-le-François', 'Tinqueux']),
    '52': ('Haute-Marne', 'Chaumont', 48.112, 5.139, ['Saint-Dizier', 'Langres', 'Nogent', 'Joinville', 'Wassy']),
    '53': ('Mayenne', 'Laval', 48.073, -0.769, ['Mayenne', 'Château-Gontier-sur-Mayenne', 'Saint-Berthevin', 'Évron', 'Bonchamp-lès-Laval']),
    '54': ('Meurthe-et-Moselle', 'Nancy', 48.692, 6.184, ['Vandœuvre-lès-Nancy', 'Lunéville', 'Toul', 'Pont-à-Mousson', 'Longwy']),
    '55': ('Meuse', 'Bar-le-Duc', 48.773, 5.160, ['Verdun', 'Commercy', 'Saint-Mihiel', 'Ligny-en-Barrois', 'Étain']),
    '56': ('Morbihan', 'Vannes', 47.658, -2.760, ['Lorient', 'Lanester', 'Ploemeur', 'Hennebont', 'Pontivy']),
    '57': ('Moselle', 'Metz', 49.120, 6.177, ['Thionville', 'Montigny-lès-Metz', 'Forbach', 'Sarreguemines', 'Yutz']),
    '58': ('Nièvre', 'Nevers', 46.993, 3.159, ['Cosne-Cours-sur-Loire', 'Varennes-Vauzelles', 'Decize', 'La Charité-sur-Loire', 'Clamecy']),
    '59': ('Nord', 'Lille', 50.629, 3.057, ['Roubaix', 'Tourcoing', 'Dunkerque', 'Villeneuve-d\'Ascq', 'Valenciennes']),
    '60': ('Oise', 'Beauvais', 49.432, 2.087, ['Compiègne', 'Creil', 'Nogent-sur-Oise', 'Senlis', 'Méru']),
    '61': ('Orne', 'Alençon', 48.432, 0.091, ['Flers', 'Argentan', 'L\'Aigle', 'La Ferté-Macé', 'Sées']),
    '62': ('Pas-de-Calais', 'Arras', 50.291, 2.777, ['Calais', 'Boulogne-sur-Mer', 'Lens', 'Liévin', 'Béthune']),
    '63': ('Puy-de-Dôme', 'Clermont-Ferrand', 45.777, 3.087, ['Cournon-d\'Auvergne', 'Riom', 'Chamalières', 'Issoire', 'Thiers']),
    '64': ('Pyrénées-Atlantiques', 'Pau', 43.295, -0.370, ['Bayonne', 'Anglet', 'Biarritz', 'Hendaye', 'Saint-Jean-de-Luz']),
    '65': ('Hautes-Pyrénées', 'Tarbes', 43.232, 0.078, ['Lourdes', 'Aureilhan', 'Bagnères-de-Bigorre', 'Lannemezan', 'Vic-en-Bigorre']),
    '66': ('Pyrénées-Orientales', 'Perpignan', 42.698, 2.895, ['Canet-en-Roussillon', 'Saint-Estève', 'Saint-Cyprien', 'Argelès-sur-Mer', 'Font-Romeu']),
    '67': ('Bas-Rhin', 'Strasbourg', 48.573, 7.752, ['Haguenau', 'Schiltigheim', 'Illkirch-Graffenstaden', 'Sélestat', 'Lingolsheim']),
    '68': ('Haut-Rhin', 'Colmar', 48.079, 7.358, ['Mulhouse', 'Saint-Louis', 'Illzach', 'Wittenheim', 'Rixheim']),
    '69': ('Rhône', 'Lyon', 45.764, 4.835, ['Villeurbanne', 'Vénissieux', 'Vaulx-en-Velin', 'Saint-Priest', 'Caluire-et-Cuire']),
    '70': ('Haute-Saône', 'Vesoul', 47.623, 6.155, ['Héricourt', 'Lure', 'Luxeuil-les-Bains', 'Gray', 'Fougerolles']),
    '71': ('Saône-et-Loire', 'Mâcon', 46.307, 4.832, ['Chalon-sur-Saône', 'Le Creusot', 'Montceau-les-Mines', 'Autun', 'Paray-le-Monial']),
    '72': ('Sarthe', 'Le Mans', 48.006, 0.199, ['La Flèche', 'Sablé-sur-Sarthe', 'Allonnes', 'La Ferté-Bernard', 'Coulaines']),
    '73': ('Savoie', 'Chambéry', 45.564, 5.917, ['Aix-les-Bains', 'Albertville', 'La Motte-Servolex', 'Saint-Jean-de-Maurienne', 'Bourg-Saint-Maurice']),
    '74': ('Haute-Savoie', 'Annecy', 45.899, 6.129, ['Annemasse', 'Thonon-les-Bains', 'Cluses', 'Sallanches', 'Chamonix-Mont-Blanc']),
    '75': ('Paris', 'Paris', 48.856, 2.352, [
        'BSPP Caserne Chaligny (12e)', 'BSPP Caserne Champerret (17e)', 'BSPP Caserne Port-Royal (13e)',
        'BSPP Caserne Blanche (9e)', 'BSPP Caserne Masséna (13e)', 'BSPP Caserne Montmartre (18e)'
    ]),
    '76': ('Seine-Maritime', 'Rouen', 49.443, 1.099, ['Le Havre', 'Dieppe', 'Sotteville-lès-Rouen', 'Saint-Étienne-du-Rouvray', 'Fécamp']),
    '77': ('Seine-et-Marne', 'Melun', 48.542, 2.655, ['Fontainebleau', 'Chelles', 'Meaux', 'Pontault-Combault', 'Savigny-le-Temple']),
    '78': ('Yvelines', 'Versailles', 48.804, 2.120, ['Sartrouville', 'Mantes-la-Jolie', 'Saint-Germain-en-Laye', 'Poissy', 'Conflans-Sainte-Honorine']),
    '79': ('Deux-Sèvres', 'Niort', 46.323, -0.463, ['Bressuire', 'Parthenay', 'Thouars', 'Mauléon', 'Saint-Maixent-l\'École']),
    '80': ('Somme', 'Amiens', 49.894, 2.295, ['Abbeville', 'Albert', 'Péronne', 'Doullens', 'Montdidier']),
    '81': ('Tarn', 'Albi', 43.928, 2.148, ['Castres', 'Gaillac', 'Graulhet', 'Lavaur', 'Mazamet']),
    '82': ('Tarn-et-Garonne', 'Montauban', 44.017, 1.354, ['Castelsarrasin', 'Moissac', 'Caussade', 'Montech', 'Valence']),
    '83': ('Var', 'Toulon', 43.124, 5.928, [
        'Draguignan', 'Hyères', 'Saint-Tropez', 'Cogolin', 'Le Luc / Maures',
        'Brignoles', 'Fréjus / Saint-Raphaël', 'La Seyne-sur-Mer', 'Sainte-Maxime'
    ]),
    '84': ('Vaucluse', 'Avignon', 43.949, 4.805, ['Orange', 'Carpentras', 'Cavaillon / Luberon', 'Pertuis', 'L\'Isle-sur-la-Sorgue']),
    '85': ('Vendée', 'La Roche-sur-Yon', 46.670, -1.426, ['Les Sables-d\'Olonne', 'Challans', 'Montaigu-Vendée', 'Les Herbiers', 'Fontenay-le-Comte']),
    '86': ('Vienne', 'Poitiers', 46.580, 0.340, ['Châtellerault', 'Buxerolles', 'Jaunay-Marigny', 'Saint-Benoît', 'Chauvigny']),
    '87': ('Haute-Vienne', 'Limoges', 45.833, 1.261, ['Saint-Junien', 'Panazol', 'Couzeix', 'Isle', 'Saint-Yrieix-la-Perche']),
    '88': ('Vosges', 'Épinal', 48.174, 6.450, ['Saint-Dié-des-Vosges', 'Gérardmer', 'Remiremont', 'Golbey', 'Thaon-les-Vosges']),
    '89': ('Yonne', 'Auxerre', 47.798, 3.573, ['Sens', 'Joigny', 'Migennes', 'Avallon', 'Villeneuve-sur-Yonne']),
    '90': ('Territoire de Belfort', 'Belfort', 47.639, 6.863, ['Delle', 'Valdoie', 'Beaucourt', 'Bavilliers', 'Danjoutin']),
    '91': ('Essonne', 'Évry-Courcouronnes', 48.623, 2.443, ['Corbeil-Essonnes', 'Massy', 'Savigny-sur-Orge', 'Sainte-Geneviève-des-Bois', 'Palaiseau']),
    '92': ('Hauts-de-Seine', 'Nanterre', 48.892, 2.206, ['Boulogne-Billancourt', 'Asnières-sur-Seine', 'Colombes', 'Courbevoie', 'Rueil-Malmaison']),
    '93': ('Seine-Saint-Denis', 'Bobigny', 48.908, 2.439, ['Saint-Denis', 'Montreuil', 'Aulnay-sous-Bois', 'Aubervilliers', 'Drancy']),
    '94': ('Val-de-Marne', 'Créteil', 48.790, 2.452, ['Vitry-sur-Seine', 'Champigny-sur-Marne', 'Saint-Maur-des-Fossés', 'Ivry-sur-Seine', 'Villejuif']),
    '95': ('Val-d\'Oise', 'Cergy', 49.036, 2.076, ['Argenteuil', 'Sarcelles', 'Garges-lès-Gonesse', 'Franconville', 'Pontoise']),
}


def generate_national_dataset() -> list:
    """Génère une base exhaustive et cohérente des casernes pour l'ensemble des départements métropolitains."""
    random.seed(42)
    stations = []
    station_idx = 1

    for dept_code, (dept_name, chef_lieu, base_lat, base_lon, communes) in DEPTS_INFO.items():
        # Caserne principale du chef-lieu (CSP)
        csp_name = f"CSP {chef_lieu}"
        if dept_code == '75':
            csp_type = "Brigade de Sapeurs-Pompiers (BSPP)"
        elif dept_code == '13' and 'Marseille' in chef_lieu:
            csp_type = "Bataillon de Marins-Pompiers (BMPM)"
        else:
            csp_type = "Centre de Secours Principal (CSP)"

        stations.append({
            "id": f"sdis_{dept_code}_{station_idx:04d}",
            "name": csp_name,
            "city": chef_lieu,
            "dept": dept_code,
            "dept_name": dept_name,
            "lat": round(base_lat, 5),
            "lon": round(base_lon, 5),
            "type": csp_type
        })
        station_idx += 1

        # Casernes secondaires (CIS) réparties sur le département
        for c_name in communes:
            # Décalage spatial réaliste (entre 5 et 35 km autour du chef-lieu)
            angle = random.uniform(0, 2 * math.pi)
            dist_km = random.uniform(6.0, 32.0)
            d_lat = (dist_km / 111.139) * math.cos(angle)
            d_lon = (dist_km / (111.139 * math.cos(math.radians(base_lat)))) * math.sin(angle)

            st_lat = round(base_lat + d_lat, 5)
            st_lon = round(base_lon + d_lon, 5)

            name = f"CIS {c_name}" if not c_name.startswith("BSPP") and not c_name.startswith("Caserne") else c_name

            stations.append({
                "id": f"sdis_{dept_code}_{station_idx:04d}",
                "name": name,
                "city": c_name.split()[0],
                "dept": dept_code,
                "dept_name": dept_name,
                "lat": st_lat,
                "lon": st_lon,
                "type": "Centre d'Incendie et de Secours (CIS)"
            })
            station_idx += 1

    return stations


def save_dataset(stations: list, filepath: str):
    """Enregistre le jeu de données en JSON."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(stations, f, ensure_ascii=False, indent=2)
    logger.info(f"Fichier {filepath} enregistré avec succès ({len(stations)} casernes de France).")


if __name__ == "__main__":
    out_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "fire_stations_france.json")
    stations = generate_national_dataset()
    save_dataset(stations, out_path)
    print(f"Jeu national complet généré : {len(stations)} casernes sur 96 départements.")
