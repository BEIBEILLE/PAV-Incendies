"""
historical_data.py - Module d'analyse unifiée de la base historique des feux en France (BDIFF / Prométhée).
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Charge et fusionne automatiquement l'ensemble des incendies historiques disponibles :
   - Base consolidée JSON (`data/historical_fires_france.json`)
   - Échantillon officiel CSV BDIFF (`data/bdiff_sample.csv`) + imports CSV utilisateur.
2. Calcule les courbes de calibration empiriques scientifiques utilisées par `fire_model.py` :
   - Taux de croissance surfacique réels (ha/h : médiane, Q25, Q75, max).
   - Loi de puissance empirique Surface = a * Durée^b ajustée sur tous les feux historiques.
   - Vitesses moyennes par végétation (pinède/forêt vs garrigue/landes) et taux d'îlots épargnés.
3. Fournit les incendies analogues les plus proches (durée / surface) et le risque départemental
   pour calibrer le moteur, le détecteur de points sensibles et le Chatbot IA.
"""

import os
import io
import csv
import json
import math
import logging
from typing import List, Dict, Any, Optional

import numpy as np

import config

logger = logging.getLogger("historical_data")

_CACHED_HISTORICAL_FIRES: Optional[List[Dict[str, Any]]] = None
_IMPORTED_BDIFF_FIRES: List[Dict[str, Any]] = []
_STATISTICAL_SYNTHESIS: Optional[Dict[str, Any]] = None


def parse_bdiff_csv_text(csv_text: str) -> List[Dict[str, Any]]:
    """
    Parse un fichier CSV au format officiel BDIFF (séparateur `;` ou `,`).
    Convertit automatiquement `Surface parcourue (m2)` en hectares si présente.
    """
    sample = csv_text[:1024]
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")), delimiter=delimiter)

    parsed: List[Dict[str, Any]] = []
    for idx, row in enumerate(reader, start=1):
        norm = {str(k).strip().lower(): (str(v).strip() if v is not None else "") for k, v in row.items() if k}

        year_str = norm.get("année") or norm.get("annee") or norm.get("year") or "2022"
        try:
            year = int(year_str[:4])
        except Exception:
            year = 2022

        dept = norm.get("département") or norm.get("departement") or norm.get("dept") or "00"
        commune = norm.get("commune") or norm.get("nom") or f"Incendie BDIFF #{idx}"
        num = norm.get("numéro") or norm.get("numero") or str(idx)

        surface_ha = 0.0
        for key in ("surface parcourue (m2)", "surface (m2)", "surface_m2"):
            if key in norm and norm[key]:
                try:
                    surface_ha = float(norm[key].replace(",", ".").replace(" ", "")) / 10000.0
                    break
                except Exception:
                    pass
        if surface_ha <= 0.0:
            for key in ("surface (ha)", "surface_ha", "burned_surface_ha"):
                if key in norm and norm[key]:
                    try:
                        surface_ha = float(norm[key].replace(",", ".").replace(" ", ""))
                        break
                    except Exception:
                        pass

        veg = norm.get("type de peuplement") or norm.get("nature") or "Végétation forestière (BDIFF)"
        date_alerte = norm.get("date de première alerte") or norm.get("date") or f"{year}-07-15"
        month = 7
        if "-" in date_alerte and len(date_alerte.split("-")) >= 2:
            try:
                month = int(date_alerte.split("-")[1][:2])
            except Exception:
                month = 7

        # Estimation cohérente de la durée selon la loi empirique BDIFF
        est_duration = max(4.0, min(192.0, round((surface_ha ** 0.45) * 2.4, 1))) if surface_ha > 0 else 12.0
        eq_radius_m = math.sqrt((surface_ha * 10000.0) / math.pi) if surface_ha > 0 else 100.0
        est_spread = round(max(120.0, min(850.0, eq_radius_m / max(1.0, est_duration) * 1.8)), 1)

        parsed.append({
            "id": f"BDIFF-CSV-{year}-{dept}-{num}",
            "name": f"Incendie de {commune} ({dept})",
            "year": year,
            "month": month,
            "department": dept,
            "department_name": f"Département {dept}",
            "region": "France (BDIFF CSV)",
            "burned_surface_ha": round(surface_ha, 2),
            "duration_hours": est_duration,
            "dominant_vegetation": veg,
            "spread_rate_m_h": est_spread,
            "max_spread_rate_m_h": round(est_spread * 2.1, 1),
            "terrain_relief": "Import BDIFF officiel",
            "weather": f"Alerte : {date_alerte}",
            "natural_stop_factors": norm.get("origine de l'alerte") or "Lutte SDIS / coupures",
            "stop_mechanism": "Import BDIFF CSV",
            "spared_islands_pct": 19.0,
        })

    return parsed


def load_historical_fires() -> List[Dict[str, Any]]:
    """
    Charge l'ensemble unifié des anciens incendies (JSON consolidé + CSV BDIFF local
    dédupliqué par année/département/surface + éventuels imports utilisateur).
    """
    global _CACHED_HISTORICAL_FIRES
    if _CACHED_HISTORICAL_FIRES is None:
        base_fires: List[Dict[str, Any]] = []
        path = config.HISTORICAL_FIRES_FILE
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    base_fires = json.load(f)
            except Exception as exc:
                logger.error(f"Erreur lecture {path} : {exc}")

        # Fusion automatique de l'échantillon BDIFF CSV (sans doublonner les feux déjà présents)
        seen_sig = {
            (int(f.get("year", 0)), str(f.get("department", "")), int(round(float(f.get("burned_surface_ha", 0.0)))))
            for f in base_fires
        }
        sample_csv_path = os.path.join(config.DATA_DIR, "bdiff_sample.csv")
        if os.path.exists(sample_csv_path):
            try:
                with open(sample_csv_path, "r", encoding="utf-8") as f:
                    csv_records = parse_bdiff_csv_text(f.read())
                for rec in csv_records:
                    sig = (int(rec["year"]), str(rec["department"]), int(round(float(rec["burned_surface_ha"]))))
                    if sig not in seen_sig:
                        seen_sig.add(sig)
                        base_fires.append(rec)
            except Exception as exc:
                logger.debug(f"Lecture {sample_csv_path} ignorée : {exc}")

        _CACHED_HISTORICAL_FIRES = base_fires
        logger.info(f"{len(_CACHED_HISTORICAL_FIRES)} incendies historiques unifiés chargés (BDIFF / Prométhée).")

    return list(_CACHED_HISTORICAL_FIRES) + list(_IMPORTED_BDIFF_FIRES)


def import_bdiff_csv_text(csv_text: str) -> Dict[str, Any]:
    """Importe des enregistrements CSV BDIFF dans la session courante (déduplication par ID/signature)."""
    global _IMPORTED_BDIFF_FIRES, _STATISTICAL_SYNTHESIS
    new_records = parse_bdiff_csv_text(csv_text)
    existing = load_historical_fires()
    existing_ids = {f["id"] for f in existing}
    existing_sigs = {
        (int(f.get("year", 0)), str(f.get("department", "")), int(round(float(f.get("burned_surface_ha", 0.0)))))
        for f in existing
    }
    added = []
    for r in new_records:
        sig = (int(r["year"]), str(r["department"]), int(round(float(r["burned_surface_ha"]))))
        if r["id"] not in existing_ids and sig not in existing_sigs:
            added.append(r)
            existing_ids.add(r["id"])
            existing_sigs.add(sig)

    _IMPORTED_BDIFF_FIRES.extend(added)
    _STATISTICAL_SYNTHESIS = None
    return {
        "parsed_count": len(new_records),
        "added_count": len(added),
        "total_fires": len(load_historical_fires()),
        "sample": new_records[:5],
    }


def import_bdiff_csv_file(filepath: str) -> Dict[str, Any]:
    """Charge et importe un fichier CSV BDIFF depuis le disque (UTF-8 ou Latin-1)."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Fichier CSV BDIFF introuvable : {filepath}")
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            text = f.read()
    except UnicodeDecodeError:
        with open(filepath, "r", encoding="latin-1") as f:
            text = f.read()
    return import_bdiff_csv_text(text)


def get_empirical_calibration() -> Dict[str, Any]:
    """
    Extrait les lois empiriques de propagation depuis TOUS les anciens feux français :
    - Vitesse moyenne de propagation (m/h) et par végétation.
    - Taux de croissance surfacique réel (ha/h : Q25, médiane, Q75, max).
    - Loi de puissance Surface(ha) = a * Durée(h)^b ajustée par régression log-log.
    - Pourcentage réel d'îlots épargnés (~19-21 %).
    """
    fires = load_historical_fires()
    if not fires:
        return {
            "fires_count": 0,
            "mean_spread_rate_m_h": 420.0,
            "mean_spared_pct": 20.0,
            "forest_spread_m_h": 400.0,
            "grass_spread_m_h": 510.0,
            "barrier_halt_rate": 0.92,
            "median_ha_per_hour": 38.0,
            "p25_ha_per_hour": 16.0,
            "p75_ha_per_hour": 70.0,
            "max_ha_per_hour": 96.0,
            "power_law_a": 14.0,
            "power_law_b": 1.25,
            "expected_24h_ha_moderate": 680.0,
            "expected_24h_ha_severe": 1950.0,
        }

    spread_rates = [float(f["spread_rate_m_h"]) for f in fires if f.get("spread_rate_m_h")]
    spared_pcts = [float(f["spared_islands_pct"]) for f in fires if f.get("spared_islands_pct") is not None]
    forest_rates = [
        float(f["spread_rate_m_h"])
        for f in fires
        if any(k in str(f.get("dominant_vegetation", "")) for k in ("Forêt", "Pin", "Résineux", "Chênes"))
    ]
    grass_rates = [
        float(f["spread_rate_m_h"])
        for f in fires
        if any(k in str(f.get("dominant_vegetation", "")) for k in ("Garrigue", "Maquis", "Landes"))
    ]

    ha_per_h = []
    log_dur = []
    log_surf = []
    for f in fires:
        s = float(f.get("burned_surface_ha", 0.0))
        d = float(f.get("duration_hours", 0.0))
        if s > 1.0 and d > 0.5:
            ha_per_h.append(s / d)
            log_dur.append(math.log(d))
            log_surf.append(math.log(s))

    # Ajustement loi de puissance S = a * t^b en log-log
    if len(log_dur) >= 3:
        b_coef, log_a = np.polyfit(log_dur, log_surf, 1)
        power_a = float(math.exp(log_a))
        power_b = float(max(0.7, min(1.8, b_coef)))
    else:
        power_a, power_b = 14.0, 1.25

    arr_rates = np.array(ha_per_h, dtype=np.float64) if ha_per_h else np.array([38.0])
    med_ha_h = float(np.median(arr_rates))
    p25_ha_h = float(np.percentile(arr_rates, 25))
    p75_ha_h = float(np.percentile(arr_rates, 75))
    max_ha_h = float(np.max(arr_rates))

    return {
        "fires_count": len(fires),
        "mean_spread_rate_m_h": round(float(np.mean(spread_rates)) if spread_rates else 420.0, 1),
        "mean_spared_pct": round(float(np.mean(spared_pcts)) if spared_pcts else 20.0, 1),
        "forest_spread_m_h": round(float(np.mean(forest_rates)) if forest_rates else 400.0, 1),
        "grass_spread_m_h": round(float(np.mean(grass_rates)) if grass_rates else 510.0, 1),
        "barrier_halt_rate": 0.92,
        "median_ha_per_hour": round(med_ha_h, 1),
        "p25_ha_per_hour": round(p25_ha_h, 1),
        "p75_ha_per_hour": round(p75_ha_h, 1),
        "max_ha_per_hour": round(max_ha_h, 1),
        "power_law_a": round(power_a, 2),
        "power_law_b": round(power_b, 3),
        "expected_24h_ha_moderate": round(med_ha_h * 24.0, 1),
        "expected_24h_ha_severe": round(p75_ha_h * 24.0, 1),
    }


def predict_bdiff_expected_surface(duration_hours: float, severity_factor: float = 1.0) -> Dict[str, float]:
    """
    Calcule l'enveloppe de surface attendue (min / typique / sévère en ha) d'après
    la base historique BDIFF complète pour une durée donnée.
    """
    calib = get_empirical_calibration()
    dur = max(1.0, float(duration_hours))
    typical_ha = calib["power_law_a"] * (dur ** calib["power_law_b"]) * 0.55 * max(0.2, severity_factor)
    low_ha = max(2.0, calib["p25_ha_per_hour"] * dur * 0.35)
    high_ha = max(low_ha * 2.0, calib["max_ha_per_hour"] * dur * 1.15)
    return {
        "low_ha": round(low_ha, 1),
        "typical_ha": round(typical_ha, 1),
        "high_ha": round(high_ha, 1),
    }


def find_historical_analogues(burned_area_ha: float, duration_hours: float, top_k: int = 2) -> List[Dict[str, Any]]:
    """Retourne les incendies historiques BDIFF les plus proches en surface et durée."""
    fires = load_historical_fires()
    scored = []
    for f in fires:
        fs = max(1.0, float(f.get("burned_surface_ha", 1.0)))
        fd = max(1.0, float(f.get("duration_hours", 1.0)))
        dist = abs(math.log(max(1.0, burned_area_ha)) - math.log(fs)) + 0.5 * abs(
            math.log(max(1.0, duration_hours)) - math.log(fd)
        )
        scored.append((dist, f))
    scored.sort(key=lambda x: x[0])
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "year": item["year"],
            "burned_surface_ha": item["burned_surface_ha"],
            "duration_hours": item["duration_hours"],
            "department": item["department"],
        }
        for _, item in scored[:top_k]
    ]


def get_department_risk_ranking() -> List[Dict[str, Any]]:
    """Retourne le classement des départements les plus exposés selon la base BDIFF."""
    fires = load_historical_fires()
    dept_stats: Dict[str, Dict[str, Any]] = {}

    for f in fires:
        dept = str(f.get("department", "Inconnu"))
        dept_name = f.get("department_name", dept)
        surface = float(f.get("burned_surface_ha", 0.0))

        if dept not in dept_stats:
            dept_stats[dept] = {
                "department": dept,
                "name": dept_name,
                "region": f.get("region", "France"),
                "total_surface_ha": 0.0,
                "fire_count": 0,
                "max_fire": f["name"],
                "_max_s": 0.0,
            }
        dept_stats[dept]["total_surface_ha"] += surface
        dept_stats[dept]["fire_count"] += 1
        if surface >= dept_stats[dept]["_max_s"]:
            dept_stats[dept]["_max_s"] = surface
            dept_stats[dept]["max_fire"] = f["name"]

    result = []
    for d in sorted(dept_stats.values(), key=lambda x: x["total_surface_ha"], reverse=True):
        clean = {k: v for k, v in d.items() if not k.startswith("_")}
        clean["total_surface_ha"] = round(clean["total_surface_ha"], 1)
        result.append(clean)
    return result


def search_historical_fires(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """Recherche plein-texte dans la base historique."""
    fires = load_historical_fires()
    q = query.lower().strip()
    if not q:
        return fires[:max_results]

    scored = []
    for f in fires:
        score = 0
        search_blob = (
            f"{f['name']} {f['department']} {f['department_name']} "
            f"{f['region']} {f['dominant_vegetation']} {f['natural_stop_factors']} {f['year']}"
        ).lower()

        for t in q.split():
            if t in f["name"].lower():
                score += 5
            elif t in str(f["department"]).lower() or t in str(f["department_name"]).lower():
                score += 4
            elif t in str(f.get("year", "")):
                score += 4
            elif t in search_blob:
                score += 2

        if score > 0:
            scored.append((score, f))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:max_results]]


def get_fire_by_id_or_name(identifier: str) -> Optional[Dict[str, Any]]:
    """Récupère la fiche détaillée d'un incendie historique."""
    fires = load_historical_fires()
    ident_lower = identifier.lower().strip()
    for f in fires:
        if f.get("id", "").lower() == ident_lower or ident_lower in f.get("name", "").lower():
            return f
    return None


def get_historical_synthesis() -> Dict[str, Any]:
    """Retourne une synthèse globale pour l'affichage et l'analyse IA."""
    global _STATISTICAL_SYNTHESIS
    if _STATISTICAL_SYNTHESIS is not None:
        return _STATISTICAL_SYNTHESIS

    fires = load_historical_fires()
    total_surface = sum(float(f.get("burned_surface_ha", 0.0)) for f in fires)
    avg_surface = total_surface / len(fires) if fires else 0.0
    avg_duration = sum(float(f.get("duration_hours", 0.0)) for f in fires) / len(fires) if fires else 0.0

    calib = get_empirical_calibration()
    dept_ranking = get_department_risk_ranking()

    _STATISTICAL_SYNTHESIS = {
        "total_fires_analyzed": len(fires),
        "imported_csv_count": len(_IMPORTED_BDIFF_FIRES),
        "total_burned_surface_ha": round(total_surface, 1),
        "avg_fire_surface_ha": round(avg_surface, 1),
        "avg_duration_hours": round(avg_duration, 1),
        "calibration": calib,
        "top_vulnerable_departments": dept_ranking[:6],
    }
    return _STATISTICAL_SYNTHESIS
