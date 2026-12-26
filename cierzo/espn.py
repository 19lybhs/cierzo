"""Lectura de ESPN. No es una API documentada: si algo no cuadra, se descarta."""
import json
import re
import time
from datetime import datetime, timedelta
from functools import lru_cache
from http.client import HTTPException
from urllib.request import urlopen

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/"


@lru_cache(maxsize=64)
def _guardado(ruta):
    return descargar(ruta)


def descargar(ruta):
    for espera in (2, 5, None):
        try:
            with urlopen(BASE + ruta, timeout=20) as respuesta:
                return json.load(respuesta)
        except (OSError, HTTPException, ValueError) as error:
            if espera is None or getattr(error, "code", None) in (400, 403, 404):
                raise
            time.sleep(espera)


def resumen(evento):
    datos = descargar(f"all/summary?event={evento}")
    if str(datos["header"]["id"]) != str(evento):
        raise ValueError(f"ESPN devuelve otro partido al pedir {evento}")
    return datos


# Las etiquetas de cada dibujo, del puesto 1 al 11, sacadas de 2.264 onces. Hacen falta
# antes de empezar el partido, cuando ESPN solo dice si alguien es portero, defensa,
# medio o delantero.
PUESTOS = {
    "3-1-4-2": "G RM LM CD CD-R CD-L CM-R DM CF-R CF-L CM-L",
    "3-4-1-2": "G RM LM CD-L CD CD-R CM-R CM-L AM CF-R CF-L",
    "3-4-2-1": "G RM LM CD-L CD CD-R CM-R CM-L F CF-R CF-L",
    "3-4-3": "G RM LM CD-L CD CD-R CM-R CM-L F CF-R CF-L",
    "3-5-1-1": "G RM LM CD-L CD CD-R CM-R CM-L F CF AM",
    "3-5-2": "G RM LM CD-L CD CD-R CM-R CM-L CF-L CF-R AM",
    "4-1-2-1-2": "G RB LB DM CD-R CD-L RM AM CF-L CF-R LM",
    "4-1-3-2": "G RB LB DM CD-R CD-L RM CM CF-R CF-L LM",
    "4-1-4-1": "G RB LB DM CD-R CD-L RM CM-R F CM-L LM",
    "4-2-2-2": "G RB LB CM-R CD-R CD-L AM-R CM-L CF-L CF-R AM-L",
    "4-2-3-1": "G RB LB LM CD-R CD-L AM-R RM F AM AM-L",
    "4-3-1-2": "G RB LB CM CD-R CD-L RM AM CF-R CF-L LM",
    "4-3-2-1": "G RB LB CM CD-R CD-L CM-L CM-R F CF-R CF-L",
    "4-3-3": "G RB LB CM CD-R CD-L RM LM F RF LF",
    "4-4-1-1": "G RB LB CM-R CD-R CD-L RM CM-L F CF LM",
    "4-4-2": "G RB LB CM-R CD-R CD-L RM CM-L CF-L CF-R LM",
    "4-5-1": "G RB LB CM-R CD-R CD-L RM CM-L F AM LM",
    "5-3-2": "G RB LB CD-L CD CD-R CM-R CM CF-L CF-R CM-L",
    "5-4-1": "G RB LB CD-L CD CD-R RM CM-R F CM-L LM",
}
# Con detalle, unas pocas no dicen el puesto de verdad: SW es el pivote por delante de la
# defensa, RCF el segundo punta y M, que solo sale en el 4-3-1-2, el otro delantero.
ETIQUETAS = {"SW": "DM", "RCF": "CF", "LCF": "CF"}


def etiquetar(dibujo, jugadores):
    """Deja en cada jugador una etiqueta que dice su puesto en el campo."""
    tabla = PUESTOS.get(dibujo, "").split()
    sin_detalle = all(len(j["position"]) < 2 for j in jugadores)
    for j in jugadores:
        if tabla and 1 <= j["place"] <= 11 and (sin_detalle or j["position"] == "M"):
            j["position"] = tabla[j["place"] - 1]
        else:
            j["position"] = ETIQUETAS.get(j["position"], j["position"])


def once(datos, equipo):
    """Los once titulares, o None si ESPN todavía no los tiene completos."""
    lado = next((r for r in datos.get("rosters", []) if str(r["team"]["id"]) == str(equipo)), {})
    jugadores = []
    for fila in lado.get("roster", []):
        if fila.get("starter") is not True:
            continue
        ficha = fila.get("athlete") or {}
        nombre = ficha.get("displayName") or ficha.get("fullName")
        if not nombre or not ficha.get("id"):
            return None
        puesto = str(fila.get("formationPlace", ""))
        jugadores.append({
            "id": str(ficha["id"]), "name": nombre, "shortName": ficha.get("shortName") or nombre,
            "place": int(puesto) if puesto.isdecimal() else 0,
            "jersey": str(fila.get("jersey") or ""),
            "position": (fila.get("position") or {}).get("abbreviation", ""),
        })
    if len({j["id"] for j in jugadores}) != 11 or len(jugadores) != 11:
        return None
    dibujo = str(lado.get("formation") or "")
    etiquetar(dibujo, jugadores)
    # Sin un dibujo que cuadre con los puestos no se manda dibujo, y así nadie sale en
    # una línea que no es la suya.
    defensas = sum(j["position"].split("-")[0] in ("RB", "CD", "LB") for j in jugadores)
    if (re.fullmatch(r"[1-9](-[1-9])+", dibujo) and sum(map(int, dibujo.split("-"))) == 10
            and defensas == int(dibujo[0]) and {j["place"] for j in jugadores} == set(range(1, 12))):
        jugadores.sort(key=lambda j: j["place"])
    else:
        dibujo = ""
    return {"formation": dibujo, "players": jugadores}


def _goles(lado):
    marcador = lado.get("score")
    if isinstance(marcador, dict):
        marcador = marcador.get("value", marcador.get("displayValue"))
    texto = str(marcador).removesuffix(".0")
    return int(texto) if texto.isdecimal() else None


def ultimos(equipo, temporada, cuantos=5):
    """Últimos partidos oficiales acabados, el más reciente primero."""
    partidos = {}
    for anyo in (temporada, temporada - 1):
        for evento in _guardado(f"all/teams/{equipo}/schedule?season={anyo}")["events"]:
            juego = evento["competitions"][0]
            estado = juego["status"]["type"]
            liga = evento.get("league") or {}
            if not estado.get("completed") or "friendly" in liga.get("slug", ""):
                continue
            lados = juego["competitors"]
            propio = next((x for x in lados if str(x["team"]["id"]) == str(equipo)), None)
            if propio is None or len(lados) != 2:
                continue
            rival = next(x for x in lados if x is not propio)
            gf, gc = _goles(propio), _goles(rival)
            if gf is None or gc is None:
                continue
            resultado = "V" if gf > gc else "D" if gf < gc else "E"
            if gf == gc and "PEN" in estado.get("name", "") and isinstance(propio.get("winner"), bool):
                resultado = "V" if propio["winner"] else "D"
            partidos[str(evento["id"])] = {
                "eventId": str(evento["id"]), "date": evento["date"], "competition": liga.get("name", ""),
                "home": propio["homeAway"] == "home",
                "opponent": rival["team"]["displayName"], "opponentId": str(rival["team"]["id"]),
                "gf": gf, "ga": gc, "outcome": resultado,
            }
        if len(partidos) >= cuantos:
            break
    return sorted(partidos.values(), key=lambda p: p["date"], reverse=True)[:cuantos]


def _estado(tipo):
    nombre = tipo.get("name", "")
    if "CANCELED" in nombre:
        return "canceled"
    # Ni se está jugando ni ha acabado: hay que esperar a la hora nueva.
    if re.search("POSTPONED|SUSPENDED|ABANDONED|DELAYED", nombre):
        return "postponed"
    if tipo.get("state") == "in":
        return "live"
    if tipo.get("state") == "post" and tipo.get("completed"):
        return "finished"
    return "scheduled"


def _fila(evento):
    juego = evento["competitions"][0]
    lados = {x["homeAway"]: x for x in juego["competitors"]}
    estado = _estado(juego["status"]["type"])
    jugado = estado in ("live", "finished")
    local, visitante = (_goles(lados[x]) if jugado else None for x in ("home", "away"))
    if jugado and (local is None or visitante is None):
        return None  # Un marcador a medias no sirve; llegará bien en otra lectura.
    return {
        "espn_event_id": int(evento["id"]),
        "home_espn_id": int(lados["home"]["team"]["id"]), "away_espn_id": int(lados["away"]["team"]["id"]),
        "kickoff_at": juego["date"], "kickoff_confirmed": juego.get("timeValid") is True,
        "status": estado, "home_goals": local, "away_goals": visitante,
    }


def marcadores(liga, temporada, fechas):
    """Partidos de esas fechas: un año (2026) o un día (20261220)."""
    filas = []
    for fecha in fechas:
        # Un año natural mezcla dos temporadas.
        filas += [_fila(e) for e in descargar(f"{liga}/scoreboard?dates={fecha}&limit=500")["events"]
                  if e["season"]["year"] == temporada]
    return [f for f in filas if f]


def hoy(ahora):
    """De madrugada también ayer, por los partidos que acaban pasada la medianoche."""
    dias = [ahora - timedelta(days=1), ahora] if ahora.hour < 4 else [ahora]
    return [d.strftime("%Y%m%d") for d in dias]


def hora(texto):
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))
