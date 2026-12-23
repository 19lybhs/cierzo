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


# ESPN usa unas pocas etiquetas que no dicen el puesto de verdad: SW es el pivote por
# delante de la defensa, RCF el segundo punta y, con un 4-3-1-2, M el otro delantero.
ETIQUETAS = {"SW": "DM", "RCF": "CF", "LCF": "CF"}


def posicion(dibujo, puesto, etiqueta):
    if (dibujo, puesto, etiqueta) == ("4-3-1-2", 10, "M"):
        return "CF-L"
    return ETIQUETAS.get(etiqueta, etiqueta)


def once(datos, equipo):
    """Los once titulares, o None si ESPN todavía no los tiene completos."""
    lado = next((r for r in datos.get("rosters", []) if str(r["team"]["id"]) == str(equipo)), {})
    dibujo = str(lado.get("formation") or "")
    jugadores = []
    for fila in lado.get("roster", []):
        if fila.get("starter") is not True:
            continue
        ficha = fila.get("athlete") or {}
        nombre = ficha.get("displayName") or ficha.get("fullName")
        if not nombre or not ficha.get("id"):
            return None
        puesto = str(fila.get("formationPlace", ""))
        puesto = int(puesto) if puesto.isdecimal() else 0
        jugadores.append({
            "id": str(ficha["id"]), "name": nombre, "shortName": ficha.get("shortName") or nombre,
            "place": puesto,
            "jersey": str(fila.get("jersey") or ""),
            "position": posicion(dibujo, puesto, (fila.get("position") or {}).get("abbreviation", "")),
        })
    if len({j["id"] for j in jugadores}) != 11 or len(jugadores) != 11:
        return None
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


def plantilla(liga, equipo):
    fichas = descargar(f"{liga}/teams/{equipo}/roster")["athletes"]
    return {int(f["id"]): f["displayName"] for f in fichas}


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
