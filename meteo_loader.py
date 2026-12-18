"""
meteo_loader.py - Connecteur Open-Meteo (AROME 1,3 km, ECMWF, ERA5, CAMS) & Calcul FWI.
Projet : SDIS PyroSim — Appel à projets Sécurité Civile.

Responsabilité :
1. Prévisions météo temps réel Météo-France AROME (1,3 km) avec repli ECMWF.
2. Archives météo historiques ERA5 (depuis 1940) pour le rejeu d'incendies réels.
3. Qualité de l'air CAMS (PM2.5, PM10, CO, NO2, AQI européen) et estimation du panache.
4. Calcul explicite de l'indice canadien météo-feu FWI (Van Wagner 1987 : FFMC, DMC, DC, ISI, BUI, FWI).
"""

import os
import json
import time
import math
import hashlib
import logging
from typing import Dict, Any, Optional, Tuple

import requests

import config

logger = logging.getLogger("meteo_loader")
USER_AGENT = {"User-Agent": "SDIS-PyroSim/5.0"}


def _cache_path(prefix: str, key: str) -> str:
    digest = hashlib.md5(f"{prefix}_{key}".encode("utf-8")).hexdigest()
    return os.path.join(config.CACHE_DIR, f"{prefix}_{digest}.json")


def _load_cache(path: str, ttl: int) -> Optional[Dict[str, Any]]:
    if not os.path.exists(path):
        return None
    try:
        if (time.time() - os.path.getmtime(path)) <= ttl:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return None
    return None


def _save_cache(path: str, payload: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:
        pass


def compute_fwi_van_wagner(
    temp_c: float,
    rh_pct: float,
    wind_kmh: float,
    rain_mm: float = 0.0,
    month: int = 7,
    ffmc_prev: float = 85.0,
    dmc_prev: float = 45.0,
    dc_prev: float = 250.0,
) -> Dict[str, Any]:
    """
    Calcule les 6 sous-indices du système canadien Fire Weather Index (Van Wagner 1987) :
    - FFMC : Fine Fuel Moisture Code (combustible fin de surface)
    - DMC  : Duff Moisture Code (humus peu profond)
    - DC   : Drought Code (sécheresse profonde)
    - ISI  : Initial Spread Index (vitesse initiale de propagation, couplage FFMC + vent)
    - BUI  : Buildup Index (masse combustible disponible)
    - FWI  : Fire Weather Index (intensité frontale potentielle)
    """
    rh = max(1.0, min(100.0, float(rh_pct)))
    wind = max(0.0, float(wind_kmh))
    rain = max(0.0, float(rain_mm))
    temp = float(temp_c)

    # --- 1. FFMC (Van Wagner 1987) ---
    mo = 147.2 * (101.0 - ffmc_prev) / (59.5 + ffmc_prev)
    if rain > 0.5:
        rf = rain - 0.5
        if mo <= 150.0:
            mr = mo + 42.5 * rf * math.exp(-100.0 / (251.0 - mo)) * (1.0 - math.exp(-6.93 / rf))
        else:
            mr = (
                mo
                + 42.5 * rf * math.exp(-100.0 / (251.0 - mo)) * (1.0 - math.exp(-6.93 / rf))
                + 0.0015 * ((mo - 150.0) ** 2) * math.sqrt(rf)
            )
        mo = min(250.0, mr)

    ed = (
        0.942 * (rh ** 0.679)
        + 11.0 * math.exp((rh - 100.0) / 10.0)
        + 0.18 * (21.1 - temp) * (1.0 - math.exp(-0.115 * rh))
    )
    if mo > ed:
        ko = 0.424 * (1.0 - ((rh / 100.0) ** 1.7)) + 0.0694 * math.sqrt(wind) * (1.0 - ((rh / 100.0) ** 8))
        kd = ko * 0.581 * math.exp(0.0365 * temp)
        m = ed + (mo - ed) * (10.0 ** (-kd))
    else:
        ew = (
            0.618 * (rh ** 0.753)
            + 10.0 * math.exp((rh - 100.0) / 10.0)
            + 0.18 * (21.1 - temp) * (1.0 - math.exp(-0.115 * rh))
        )
        if mo < ew:
            k1 = 0.424 * (1.0 - (((100.0 - rh) / 100.0) ** 1.7)) + 0.0694 * math.sqrt(wind) * (
                1.0 - (((100.0 - rh) / 100.0) ** 8)
            )
            kw = k1 * 0.581 * math.exp(0.0365 * temp)
            m = ew - (ew - mo) * (10.0 ** (-kw))
        else:
            m = mo

    ffmc = max(0.0, min(101.0, 59.5 * (250.0 - m) / (147.2 + m)))

    # --- 2. DMC ---
    el_months = [6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0]
    le = el_months[max(0, min(11, int(month) - 1))]
    po = dmc_prev
    if rain > 1.5:
        re = 0.92 * rain - 1.27
        mo_dmc = 20.0 + math.exp(5.6348 - po / 43.43)
        if po <= 33.0:
            b = 100.0 / (0.5 + 0.3 * po)
        elif po <= 65.0:
            b = 14.0 - 1.3 * math.log(po)
        else:
            b = 6.2 * math.log(po) - 17.2
        mr_dmc = mo_dmc + 1000.0 * re / (48.77 + b * re)
        pr = max(0.0, 244.72 - 43.43 * math.log(max(1.0, mr_dmc - 20.0)))
        po = pr
    k_dmc = 1.894 * (max(-1.1, temp) + 1.1) * (100.0 - rh) * le * 1e-6
    dmc = max(0.0, po + 100.0 * k_dmc)

    # --- 3. DC ---
    lf_months = [-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6]
    lf = lf_months[max(0, min(11, int(month) - 1))]
    do_val = dc_prev
    if rain > 2.8:
        rd = 0.83 * rain - 1.27
        qo = 800.0 * math.exp(-do_val / 400.0)
        qr = qo + 3.937 * rd
        do_val = max(0.0, 400.0 * math.log(800.0 / max(1.0, qr)))
    v_dc = max(0.0, 0.36 * (max(-2.8, temp) + 2.8) + lf)
    dc = max(0.0, do_val + 0.5 * v_dc)

    # --- 4. ISI ---
    f_wind = math.exp(0.05039 * wind)
    f_ffmc = 91.9 * math.exp(-0.1386 * m) * (1.0 + (m ** 5.31) / 4.93e7)
    isi = 0.208 * f_wind * f_ffmc

    # --- 5. BUI ---
    if dmc <= 0.4 * dc:
        bui = 0.8 * dmc * dc / max(0.001, dmc + 0.4 * dc)
    else:
        bui = dmc - (1.0 - 0.8 * dc / max(0.001, dmc + 0.4 * dc)) * (0.92 + (0.0114 * dmc) ** 1.7)
    bui = max(0.0, bui)

    # --- 6. FWI ---
    if bui <= 80.0:
        f_d = 0.626 * (bui ** 0.809) + 2.0
    else:
        f_d = 1000.0 / (25.0 + 108.64 * math.exp(-0.023 * bui))
    b_val = 0.1 * isi * f_d
    if b_val > 1.0:
        fwi = math.exp(2.72 * ((0.434 * math.log(b_val)) ** 0.647))
    else:
        fwi = b_val

    # Échelle EFFIS officielle de danger feu
    if fwi < 5.2:
        danger = "Très faible"
        color = "#2ecc71"
    elif fwi < 11.2:
        danger = "Faible"
        color = "#a3cb38"
    elif fwi < 21.3:
        danger = "Modéré"
        color = "#f1c40f"
    elif fwi < 38.0:
        danger = "Élevé"
        color = "#e67e22"
    elif fwi < 50.0:
        danger = "Très élevé"
        color = "#e74c3c"
    else:
        danger = "Extrême"
        color = "#8e44ad"

    return {
        "ffmc": round(ffmc, 1),
        "dmc": round(dmc, 1),
        "dc": round(dc, 1),
        "isi": round(isi, 1),
        "bui": round(bui, 1),
        "fwi": round(fwi, 1),
        "danger_level": danger,
        "danger_color": color,
    }


def wind_direction_to_compass(deg: float) -> str:
    """Convertit un azimut météo (provenance du vent en degrés) en rose des vents."""
    dirs = ["N", "NE", "E", "SE", "S", "SO", "O", "NO"]
    idx = int(((deg % 360.0) + 22.5) // 45.0) % 8
    return dirs[idx]


def _build_forecast_steps(hourly: Dict[str, Any], cur_time: str, base_temp: float, base_rh: float, base_wind: float, base_rain: float) -> list:
    """Construit des prévisions potentielles simples (+3h, +6h, +12h, +24h) avec indice risque feu."""
    times = hourly.get("time") or []
    temps = hourly.get("temperature_2m") or []
    rhs = hourly.get("relative_humidity_2m") or []
    winds = hourly.get("wind_speed_10m") or []
    dirs = hourly.get("wind_direction_10m") or []
    rains = hourly.get("precipitation") or []

    # Trouver l'index correspondant à l'heure actuelle
    start_idx = 0
    if cur_time and times:
        prefix = cur_time[:13]
        for i, t in enumerate(times):
            if str(t).startswith(prefix):
                start_idx = i
                break

    steps = []
    for offset_h in (3, 6, 12, 24):
        idx = start_idx + offset_h
        if idx < len(temps) and idx < len(winds):
            t_val = float(temps[idx] if temps[idx] is not None else base_temp)
            rh_val = float(rhs[idx] if idx < len(rhs) and rhs[idx] is not None else base_rh)
            w_val = float(winds[idx] if winds[idx] is not None else base_wind)
            d_val = float(dirs[idx] if idx < len(dirs) and dirs[idx] is not None else 315.0)
            r_val = float(rains[idx] if idx < len(rains) and rains[idx] is not None else 0.0)
            hour_str = str(times[idx])[11:16] if idx < len(times) else f"+{offset_h}h"
        else:
            # Tendance synthétique de secours
            t_val = round(base_temp + (2.0 if offset_h == 3 else (-3.0 if offset_h == 12 else 0.5)), 1)
            rh_val = max(15.0, min(90.0, base_rh + (8.0 if offset_h == 12 else -2.0)))
            w_val = max(5.0, base_wind + (4.0 if offset_h == 6 else -2.0))
            d_val = 315.0
            r_val = base_rain
            hour_str = f"+{offset_h}h"

        step_fwi = compute_fwi_van_wagner(t_val, rh_val, w_val, r_val)
        steps.append({
            "label": f"+{offset_h}h",
            "hour": hour_str,
            "temperature_c": round(t_val, 1),
            "humidity_pct": round(rh_val, 0),
            "wind_speed_kmh": round(w_val, 0),
            "wind_compass": wind_direction_to_compass(d_val),
            "precipitation_mm": round(r_val, 1),
            "fwi": step_fwi["fwi"],
            "danger_level": step_fwi["danger_level"],
            "danger_color": step_fwi["danger_color"],
        })
    return steps


def fetch_current_weather(lat: float, lon: float) -> Dict[str, Any]:
    """
    Interroge Open-Meteo Météo-France AROME (1,3 km) avec repli ECMWF.
    Retourne les conditions courantes, les prévisions potentielles (+3h/+6h/+12h/+24h) et l'indice FWI.
    """
    cache_path = _cache_path("om_arome_v2", f"{lat:.3f}_{lon:.3f}")
    cached = _load_cache(cache_path, ttl=min(1800, config.CACHE_TTL_SECONDS))
    if cached is not None and "forecast" in cached:
        return cached

    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "current": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_direction_10m",
        "forecast_days": 2,
        "timezone": "Europe/Paris",
    }

    for model_name, url in [
        ("Météo-France AROME (1,3 km)", config.OPEN_METEO_AROME_URL),
        ("ECMWF IFS", config.OPEN_METEO_ECMWF_URL),
    ]:
        try:
            resp = requests.get(url, params=params, headers=USER_AGENT, timeout=5.0)
            if resp.status_code == 200:
                data = resp.json()
                cur = data.get("current") or {}
                temp = float(cur.get("temperature_2m", 24.0))
                rh = float(cur.get("relative_humidity_2m", 42.0))
                wind_kmh = float(cur.get("wind_speed_10m", 18.0))
                wind_dir = float(cur.get("wind_direction_10m", 315.0))
                gusts = float(cur.get("wind_gusts_10m", wind_kmh * 1.4))
                rain = float(cur.get("precipitation", 0.0))

                fwi = compute_fwi_van_wagner(temp, rh, wind_kmh, rain)
                hourly = data.get("hourly") or {}
                forecast = _build_forecast_steps(hourly, cur.get("time", ""), temp, rh, wind_kmh, rain)
                result = {
                    "live": True,
                    "source": f"Open-Meteo {model_name}",
                    "lat": round(lat, 4),
                    "lon": round(lon, 4),
                    "time": cur.get("time", ""),
                    "temperature_c": round(temp, 1),
                    "humidity_pct": round(rh, 1),
                    "wind_speed_kmh": round(wind_kmh, 1),
                    "wind_gusts_kmh": round(gusts, 1),
                    "wind_direction_deg": round(wind_dir, 0),
                    "wind_compass": wind_direction_to_compass(wind_dir),
                    "precipitation_mm": round(rain, 2),
                    "fwi": fwi,
                    "forecast": forecast,
                    "hourly_preview": {
                        "time": (hourly.get("time") or [])[:24],
                        "wind_speed_10m": (hourly.get("wind_speed_10m") or [])[:24],
                        "temperature_2m": (hourly.get("temperature_2m") or [])[:24],
                        "precipitation": (hourly.get("precipitation") or [])[:24],
                    },
                }
                _save_cache(cache_path, result)
                return result
        except Exception as exc:
            logger.debug(f"Open-Meteo {model_name} indisponible ({exc}).")

    # Fallback calibré hors-ligne
    fwi = compute_fwi_van_wagner(28.0, 32.0, 25.0, 0.0)
    return {
        "live": False,
        "source": "Profil météo standard (repli hors-ligne)",
        "lat": round(lat, 4),
        "lon": round(lon, 4),
        "time": "",
        "temperature_c": 28.0,
        "humidity_pct": 32.0,
        "wind_speed_kmh": 25.0,
        "wind_gusts_kmh": 38.0,
        "wind_direction_deg": 320.0,
        "wind_compass": "NO",
        "precipitation_mm": 0.0,
        "fwi": fwi,
        "forecast": _build_forecast_steps({}, "", 28.0, 32.0, 25.0, 0.0),
        "hourly_preview": {},
    }


def fetch_historical_weather_era5(lat: float, lon: float, start_date: str, end_date: str) -> Dict[str, Any]:
    """
    Récupère les archives météo historiques Open-Meteo ERA5 (depuis 1940) pour une période donnée
    (`YYYY-MM-DD`) afin de rejouer un incendie historique dans ses conditions réelles.
    """
    cache_path = _cache_path("om_era5", f"{lat:.3f}_{lon:.3f}_{start_date}_{end_date}")
    cached = _load_cache(cache_path, ttl=86400 * 30)
    if cached is not None:
        return cached

    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "start_date": start_date,
        "end_date": end_date,
        "hourly": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,wind_direction_10m",
        "timezone": "Europe/Paris",
    }

    try:
        resp = requests.get(config.OPEN_METEO_ERA5_URL, params=params, headers=USER_AGENT, timeout=6.0)
        if resp.status_code == 200:
            data = resp.json()
            h = data.get("hourly") or {}
            temps = [v for v in (h.get("temperature_2m") or []) if v is not None]
            rhs = [v for v in (h.get("relative_humidity_2m") or []) if v is not None]
            winds = [v for v in (h.get("wind_speed_10m") or []) if v is not None]
            wdirs = [v for v in (h.get("wind_direction_10m") or []) if v is not None]
            rains = [v for v in (h.get("precipitation") or []) if v is not None]

            if temps and winds:
                # Moyenne circulaire pour la direction du vent
                sin_sum = sum(math.sin(math.radians(d)) for d in wdirs) if wdirs else 0.0
                cos_sum = sum(math.cos(math.radians(d)) for d in wdirs) if wdirs else 1.0
                mean_dir = (math.degrees(math.atan2(sin_sum, cos_sum)) + 360.0) % 360.0

                t_max = max(temps)
                rh_min = min(rhs) if rhs else 30.0
                w_mean = sum(winds) / len(winds)
                rain_sum = sum(rains) if rains else 0.0
                month = int(start_date.split("-")[1]) if "-" in start_date else 7

                result = {
                    "live": True,
                    "source": "Open-Meteo Archive ERA5 (Copernicus/ECMWF)",
                    "start_date": start_date,
                    "end_date": end_date,
                    "temperature_c": round(sum(temps) / len(temps), 1),
                    "temperature_max_c": round(t_max, 1),
                    "humidity_pct": round(sum(rhs) / len(rhs), 1) if rhs else 30.0,
                    "humidity_min_pct": round(rh_min, 1),
                    "wind_speed_kmh": round(w_mean, 1),
                    "wind_max_kmh": round(max(winds), 1),
                    "wind_direction_deg": round(mean_dir, 0),
                    "wind_compass": wind_direction_to_compass(mean_dir),
                    "precipitation_mm": round(rain_sum, 2),
                    "fwi": compute_fwi_van_wagner(t_max, rh_min, w_mean, rain_sum, month=month),
                }
                _save_cache(cache_path, result)
                return result
    except Exception as exc:
        logger.debug(f"Archive ERA5 indisponible ({exc}).")

    # Fallback historique réaliste (épisode caniculaire estival)
    return {
        "live": False,
        "source": "Profil estival ERA5 de secours",
        "start_date": start_date,
        "end_date": end_date,
        "temperature_c": 34.0,
        "temperature_max_c": 38.5,
        "humidity_pct": 22.0,
        "humidity_min_pct": 16.0,
        "wind_speed_kmh": 32.0,
        "wind_max_kmh": 55.0,
        "wind_direction_deg": 315.0,
        "wind_compass": "NO",
        "precipitation_mm": 0.0,
        "fwi": compute_fwi_van_wagner(38.5, 16.0, 32.0, 0.0, month=7),
    }


def fetch_air_quality_cams(lat: float, lon: float) -> Dict[str, Any]:
    """
    Interroge Open-Meteo CAMS (Copernicus Atmosphere Monitoring Service) :
    PM2.5, PM10, CO, NO2, indice européen AQI et détection d'anomalie fumée.
    """
    cache_path = _cache_path("om_cams", f"{lat:.3f}_{lon:.3f}")
    cached = _load_cache(cache_path, ttl=min(1800, config.CACHE_TTL_SECONDS))
    if cached is not None:
        return cached

    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "current": "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,european_aqi",
        "timezone": "Europe/Paris",
    }

    try:
        resp = requests.get(config.OPEN_METEO_CAMS_URL, params=params, headers=USER_AGENT, timeout=5.0)
        if resp.status_code == 200:
            data = resp.json()
            cur = data.get("current") or {}
            pm25 = float(cur.get("pm2_5") or 8.0)
            pm10 = float(cur.get("pm10") or 14.0)
            co = float(cur.get("carbon_monoxide") or 180.0)
            no2 = float(cur.get("nitrogen_dioxide") or 10.0)
            aqi = int(cur.get("european_aqi") or 25)

            if aqi <= 20:
                qual_label = "Bonne"
            elif aqi <= 40:
                qual_label = "Correcte"
            elif aqi <= 60:
                qual_label = "Modérée"
            elif aqi <= 80:
                qual_label = "Dégradée (fumées possibles)"
            else:
                qual_label = "Mauvaise (alerte panache)"

            result = {
                "live": True,
                "source": "Open-Meteo CAMS (Copernicus)",
                "time": cur.get("time", ""),
                "pm2_5_ug_m3": round(pm25, 1),
                "pm10_ug_m3": round(pm10, 1),
                "co_ug_m3": round(co, 1),
                "no2_ug_m3": round(no2, 1),
                "european_aqi": aqi,
                "quality_label": qual_label,
                "smoke_alert": pm25 >= 35.0 or co >= 600.0,
            }
            _save_cache(cache_path, result)
            return result
    except Exception as exc:
        logger.debug(f"CAMS indisponible ({exc}).")

    return {
        "live": False,
        "source": "CAMS (repli hors-ligne)",
        "time": "",
        "pm2_5_ug_m3": 9.5,
        "pm10_ug_m3": 16.0,
        "co_ug_m3": 210.0,
        "no2_ug_m3": 12.0,
        "european_aqi": 28,
        "quality_label": "Correcte",
        "smoke_alert": False,
    }
