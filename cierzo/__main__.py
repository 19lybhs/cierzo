"""python -m cierzo {previas,onces,resultados,calendario} [--simular]"""
import argparse
import logging
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import espn
from .bd import BaseDeDatos

log = logging.getLogger("cierzo")

PARTIDOS_POR_EQUIPO = 2                  # previas: los próximos de cada equipo en cada competición
ANTES = timedelta(minutes=100)           # onces: desde cuándo se buscan
DESPUES = timedelta(minutes=20)          # onces: hasta cuándo, por los cambios de última hora
CADA = 45                                # resultados: segundos entre lecturas
TOPE = timedelta(hours=5, minutes=30)    # resultados: GitHub corta a las seis horas

PARTIDO = ("id,espn_event_id,kickoff_at,status,"
           "home:teams!home_team_id(id,espn_id,short_name),away:teams!away_team_id(id,espn_id,short_name),"
           "season:seasons(id,label,competition:competitions(espn_slug)),preview:match_previews(teams)")


def ahora():
    return datetime.now(timezone.utc)


def pendientes(bd):
    return bd.leer("matches", select=PARTIDO, status="in.(scheduled,live)", order="kickoff_at,id")


def nombre(partido):
    return f"{partido['home']['short_name']}-{partido['away']['short_name']}"


def temporada(partido):
    return int(partido["season"]["label"][:4])


def en_paralelo(tarea, elementos):
    """Un fallo en uno no estropea los demás. Devuelve {elemento: resultado} y cuántos fallaron."""
    def intentar(x):
        try:
            return x, tarea(x), None
        except Exception as error:  # ESPN puede cambiar el formato de mil maneras
            return x, None, error

    with ThreadPoolExecutor(4) as hilos:
        hechos = list(hilos.map(intentar, elementos))
    for x, _, error in hechos:
        if error:
            log.warning("Falla %s: %s: %s", x, type(error).__name__, error)
    return {x: r for x, r, error in hechos if not error}, sum(1 for *_, error in hechos if error)


def proximos(partidos, momento):
    vistos, elegidos = Counter(), []
    for p in partidos:
        liga = p["season"]["competition"]["espn_slug"]
        equipos = (liga, p["home"]["id"]), (liga, p["away"]["id"])
        if p["status"] == "scheduled" and espn.hora(p["kickoff_at"]) > momento:
            if min(vistos[e] for e in equipos) < PARTIDOS_POR_EQUIPO:
                elegidos.append(p)
            vistos.update(equipos)
    return elegidos


def juntar(partido, nuevo, momento):
    """Añade lo nuevo a la previa guardada. Lo que ESPN deja de dar se conserva."""
    antes = (partido["preview"] or {}).get("teams", {})
    if espn.hora(partido["kickoff_at"]) - momento > 2 * ANTES:
        # Partido aplazado: el once que salió para la fecha anterior ya no vale.
        antes = {k: {c: v for c, v in lado.items() if c != "confirmed"} for k, lado in antes.items()}
    juntos = {k: {**antes.get(k, {}), **{c: v for c, v in lado.items() if v}} for k, lado in nuevo.items()}
    return {**antes, **juntos}


def guardar_previas(bd, cambios, momento):
    """cambios: [(partido, {id de equipo: datos})]. Solo escribe lo que cambia."""
    filas = []
    for partido, nuevo in cambios:
        equipos = juntar(partido, nuevo, momento)
        if equipos != (partido["preview"] or {}).get("teams", {}):
            filas.append({"match_id": partido["id"], "teams": equipos, "observed_at": momento.isoformat()})
    bd.guardar("match_previews", filas, "match_id")
    return len(filas)


def previas(bd):
    momento = ahora()
    partidos = proximos(pendientes(bd), momento)
    equipos = {p[lado]["espn_id"]: p for p in partidos for lado in ("home", "away")}

    def forma(equipo):
        recientes = espn.ultimos(equipo, temporada(equipos[equipo]))
        for r in recientes[:3]:  # en copa, ESPN no siempre publica los onces
            anterior = espn.once(espn.resumen(r["eventId"]), equipo)
            if anterior:
                return {"recent": recientes, "previous": {**anterior, "eventId": r["eventId"]}}
        return {"recent": recientes}

    formas, fallos = en_paralelo(forma, equipos)
    cambios = [(p, {str(p[lado]["id"]): formas.get(p[lado]["espn_id"], {}) for lado in ("home", "away")})
               for p in partidos]
    n = guardar_previas(bd, cambios, momento)

    plantillas, fallos_plantilla = en_paralelo(
        lambda e: espn.plantilla(equipos[e]["season"]["competition"]["espn_slug"], e), equipos)
    jugadores = {i: j for plantilla in plantillas.values() for i, j in plantilla.items()}
    bd.guardar("players", [{"espn_id": i, "name": j} for i, j in jugadores.items()], "espn_id")

    log.info("%d partidos, %d previas con cambios, %d equipos con último once, %d jugadores",
             len(partidos), n, sum("previous" in f for f in formas.values()), len(jugadores))
    return fallos + fallos_plantilla


def onces(bd):
    momento = ahora()
    cerca = {p["id"]: p for p in pendientes(bd)
             if momento - DESPUES <= espn.hora(p["kickoff_at"]) <= momento + ANTES}
    if not cerca:
        log.info("Ningún partido a punto de empezar")
        return 0
    resumenes, fallos = en_paralelo(lambda i: espn.resumen(cerca[i]["espn_event_id"]), cerca)
    cambios = []
    for i, datos in resumenes.items():
        p = cerca[i]
        titulares = {str(p[lado]["id"]): {"confirmed": espn.once(datos, p[lado]["espn_id"])}
                     for lado in ("home", "away")}
        log.info("%s: %d de 2 onces", nombre(p), sum(bool(t["confirmed"]) for t in titulares.values()))
        cambios.append((p, titulares))
    log.info("%d partidos con onces nuevos", guardar_previas(bd, cambios, momento))
    return fallos


def leer_marcadores(bd, fechas_de):
    fallos = 0
    for t in bd.leer("seasons", select="id,label,competition:competitions(espn_slug)", is_current="is.true"):
        inicio = int(t["label"][:4])
        try:
            filas = espn.marcadores(t["competition"]["espn_slug"], inicio, fechas_de(inicio))
            desconocidos = bd.llamar("ingest_matches", p_season_id=t["id"], p_events=filas)
        except Exception as error:
            log.warning("Falla la lectura de %s: %s: %s", t["label"], type(error).__name__, error)
            fallos += 1
            continue
        log.info("%s: %s", t["label"], dict(Counter(f["status"] for f in filas)))
        if desconocidos:
            log.warning("Partidos que no están en la base de datos: %s", desconocidos)
    return fallos


def calendario(bd):
    return leer_marcadores(bd, lambda inicio: (inicio, inicio + 1))


def resultados(bd):
    """Sigue los partidos en juego hasta que acaba el último."""
    fin, fallos = ahora() + TOPE, 0
    while True:
        momento = ahora()
        en_juego = [p for p in pendientes(bd) if p["status"] == "live" or
                    momento - timedelta(hours=4) <= espn.hora(p["kickoff_at"]) <= momento + timedelta(minutes=5)]
        if not en_juego:
            log.info("Ningún partido en juego")
            return fallos
        fallos = leer_marcadores(bd, lambda _: espn.hoy(momento))
        if bd.simular or momento > fin:
            return fallos
        time.sleep(CADA)


TAREAS = {f.__name__: f for f in (previas, onces, resultados, calendario)}


def main():
    opciones = argparse.ArgumentParser(description=__doc__)
    opciones.add_argument("tarea", choices=TAREAS)
    opciones.add_argument("--simular", action="store_true", help="lee todo y no guarda nada")
    elegido = opciones.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    fallos = TAREAS[elegido.tarea](BaseDeDatos(elegido.simular))
    if fallos:
        log.error("%d lecturas han fallado; el resto está guardado", fallos)
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
