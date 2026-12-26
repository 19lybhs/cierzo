import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from cierzo import __main__ as tareas, espn

AHORA = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


POSICIONES = "G RB LB CM CD-R CD-L RM LM F RF LF".split()


def resumen(equipo="86", titulares=11, dibujo="4-3-3", posiciones=POSICIONES):
    return {"rosters": [{"team": {"id": equipo}, "formation": dibujo, "roster": [
        {"starter": n <= titulares, "jersey": str(n), "formationPlace": str(n),
         "position": {"abbreviation": (posiciones + ["SUB"] * 7)[n - 1]},
         "athlete": {"id": str(100 + n), "displayName": f"Jugador {n}"}} for n in range(18, 0, -1)]}]}


def evento(i, estado="STATUS_FULL_TIME", local=("86", "2"), fuera=("83", "1"), liga="esp.1", **tipo):
    tipo = {"name": estado, "state": "post", "completed": True, **tipo}
    lado = lambda donde, x: {"homeAway": donde, "score": x[1], "team": {"id": x[0], "displayName": f"Equipo {x[0]}"}}
    return {"id": str(i), "date": f"2026-12-{i:02}T20:00Z", "season": {"year": 2026}, "league": {"slug": liga, "name": liga},
            "competitions": [{"date": f"2026-12-{i:02}T20:00Z", "timeValid": True, "status": {"type": tipo},
                              "competitors": [lado("home", local), lado("away", fuera)]}]}


def partido(i, local, fuera, faltan, estado="scheduled", previa=None, liga="esp.1"):
    return {"id": i, "espn_event_id": 900 + i, "status": estado, "kickoff_at": (AHORA + faltan).isoformat(),
            "home": {"id": local, "espn_id": local + 80, "short_name": f"L{local}"},
            "away": {"id": fuera, "espn_id": fuera + 80, "short_name": f"V{fuera}"},
            "season": {"id": 1, "label": "2026-27", "competition": {"espn_slug": liga}},
            "preview": previa and {"teams": previa}}


class BD:
    simular = False

    def __init__(self, *lecturas):
        self.lecturas, self.guardado, self.llamadas = list(lecturas), {}, []

    def leer(self, tabla, **_):
        if tabla == "seasons":
            return [{"id": 1, "label": "2026-27", "competition": {"espn_slug": "esp.1"}}]
        return self.lecturas.pop(0)

    def guardar(self, tabla, filas, clave):
        self.guardado[tabla] = filas

    def llamar(self, funcion, **parametros):
        self.llamadas.append(parametros)
        return []


class Espn(unittest.TestCase):
    def test_once_ordenado_por_puesto(self):
        once = espn.once(resumen(), 86)
        self.assertEqual([j["place"] for j in once["players"]], list(range(1, 12)))
        self.assertEqual(once["formation"], "4-3-3")

    def test_once_incompleto_o_de_otro_equipo(self):
        self.assertIsNone(espn.once(resumen(titulares=10), 86))
        self.assertIsNone(espn.once(resumen(), 83))
        self.assertIsNone(espn.once({}, 86))

    def test_dibujo_imposible(self):
        once = espn.once(resumen(dibujo="4-4-4"), 86)
        self.assertEqual((once["formation"], len(once["players"])), ("", 11))

    def test_dibujo_que_no_cuadra_con_los_puestos(self):
        self.assertEqual(espn.once(resumen(dibujo="3-4-3"), 86)["formation"], "")

    def test_antes_del_partido_las_etiquetas_no_traen_detalle(self):
        for dibujo, puestos in espn.PUESTOS.items():
            with self.subTest(dibujo):
                simples = {"G": "G", "RB": "D", "LB": "D", "CD": "D"}
                lineas = [simples.get(p.split("-")[0], "M") for p in puestos.split()]
                for etiquetas in (lineas, ["SUB"] * 11):
                    once = espn.once(resumen(dibujo=dibujo, posiciones=etiquetas), 86)
                    self.assertEqual((once["formation"], [j["position"] for j in once["players"]]),
                                     (dibujo, puestos.split()))
        raro = espn.once(resumen(dibujo="2-4-4", posiciones="G D D M M M M F F F F".split()), 86)
        self.assertEqual((raro["formation"], len(raro["players"])), ("", 11))

    def test_etiquetas_que_engañan(self):
        def puestos(dibujo, etiquetas):
            once = espn.once(resumen(dibujo=dibujo, posiciones=etiquetas.split()), 86)
            self.assertEqual(once["formation"], dibujo)
            return " ".join(j["position"] for j in once["players"])

        self.assertEqual(puestos("4-1-3-2", "G RB LB SW CD-R CD-L RM CM CF-R CF-L LM"),
                         "G RB LB DM CD-R CD-L RM CM CF-R CF-L LM")
        self.assertEqual(puestos("4-4-1-1", "G RB LB CM-R CD-R CD-L RM CM-L F RCF LM"),
                         "G RB LB CM-R CD-R CD-L RM CM-L F CF LM")
        self.assertEqual(puestos("4-3-1-2", "G RB LB CM CD-R CD-L RM AM CF-R M LM"),
                         "G RB LB CM CD-R CD-L RM AM CF-R CF-L LM")

    def test_ultimos(self):
        penaltis = evento(9, "STATUS_FINAL_PEN", ("86", "1"), ("83", "1"))
        penaltis["competitions"][0]["competitors"][0]["winner"] = False
        eventos = [evento(1), evento(2, local=("83", "0"), fuera=("86", "0")), evento(3, liga="club.friendly"),
                   evento(4, completed=False), penaltis]
        with patch.object(espn, "_guardado", side_effect=[{"events": eventos}, {"events": []}]):
            ultimos = espn.ultimos(86, 2026)
        self.assertEqual([(p["eventId"], p["outcome"], p["home"]) for p in ultimos],
                         [("9", "D", True), ("2", "E", False), ("1", "V", True)])

    def test_marcadores(self):
        otra = evento(8)
        otra["season"]["year"] = 2025
        eventos = [evento(1), evento(2, state="in", completed=False), evento(3, "STATUS_POSTPONED"),
                   evento(4, "STATUS_SCHEDULED", state="pre", completed=False), evento(5, "STATUS_CANCELED"),
                   evento(6, local=("86", None)), otra]
        with patch.object(espn, "descargar", return_value={"events": eventos}):
            filas = espn.marcadores("esp.1", 2026, ["20261201"])
        self.assertEqual([(f["espn_event_id"], f["status"], f["home_goals"]) for f in filas],
                         [(1, "finished", 2), (2, "live", 2), (3, "postponed", None), (4, "scheduled", None),
                          (5, "canceled", None)])

    def test_hoy_de_madrugada_incluye_ayer(self):
        self.assertEqual(espn.hoy(AHORA), ["20270102"])
        self.assertEqual(espn.hoy(AHORA.replace(hour=1)), ["20270101", "20270102"])


@patch.object(tareas, "ahora", return_value=AHORA)
class Tareas(unittest.TestCase):
    def test_proximos_dos_por_equipo(self, _):
        dias = [partido(n, 1, 2 + n, timedelta(days=n)) for n in range(1, 5)]
        dias.append(partido(9, 1, 2, timedelta(hours=-1)))
        self.assertEqual([p["id"] for p in tareas.proximos(dias, AHORA)], [1, 2, 3, 4])
        solos = [partido(n, 1, 2, timedelta(days=n)) for n in range(1, 5)]
        self.assertEqual([p["id"] for p in tareas.proximos(solos, AHORA)], [1, 2])

    def test_proximos_cuenta_cada_competicion_aparte(self, _):
        dias = [partido(n, 1, 2, timedelta(days=n), liga="esp.1") for n in range(1, 4)]
        dias.append(partido(4, 1, 2, timedelta(days=4), liga="esp.super_cup"))
        self.assertEqual([p["id"] for p in tareas.proximos(dias, AHORA)], [1, 2, 4])

    def test_juntar_conserva_lo_que_falta(self, _):
        p = partido(1, 6, 3, timedelta(hours=1), previa={"6": {"confirmed": "once", "recent": [1]}})
        self.assertEqual(tareas.juntar(p, {"6": {"confirmed": None, "recent": [2]}}, AHORA),
                         {"6": {"confirmed": "once", "recent": [2]}})

    def test_juntar_olvida_el_once_de_un_aplazado(self, _):
        p = partido(1, 6, 3, timedelta(days=9), previa={"6": {"confirmed": "once", "recent": [1]}})
        self.assertEqual(tareas.juntar(p, {"6": {}}, AHORA), {"6": {"recent": [1]}})

    def test_onces_solo_de_los_que_empiezan(self, _):
        bd = BD([partido(1, 6, 3, timedelta(hours=1)), partido(2, 7, 8, timedelta(hours=5))])
        with patch.object(espn, "resumen", return_value=resumen("86")) as pedir:
            self.assertEqual(tareas.onces(bd), 0)
        pedir.assert_called_once_with(901)
        [fila] = bd.guardado["match_previews"]
        self.assertEqual((fila["match_id"], len(fila["teams"]["6"]["confirmed"]["players"])), (1, 11))
        self.assertNotIn("confirmed", fila["teams"]["3"])

    def test_onces_sin_cambios_no_escribe(self, _):
        once = espn.once(resumen("86"), 86)
        bd = BD([partido(1, 6, 3, timedelta(hours=1), previa={"6": {"confirmed": once}, "3": {}})])
        with patch.object(espn, "resumen", return_value=resumen("86")):
            tareas.onces(bd)
        self.assertEqual(bd.guardado["match_previews"], [])

    def test_un_fallo_no_estropea_los_demas(self, _):
        bd = BD([partido(1, 6, 3, timedelta(hours=1)), partido(2, 6, 4, timedelta(hours=1))])
        with patch.object(espn, "resumen", side_effect=lambda i: resumen("86") if i == 902 else 1 / 0), \
                self.assertLogs("cierzo", "WARNING"):
            self.assertEqual(tareas.onces(bd), 1)
        self.assertEqual([f["match_id"] for f in bd.guardado["match_previews"]], [2])

    def test_resultados_sigue_hasta_que_acaba(self, _):
        jugando = partido(1, 6, 3, timedelta(hours=-1), "live")
        manyana = partido(2, 7, 8, timedelta(days=1))
        bd = BD([jugando, manyana], [jugando, manyana], [manyana])
        with patch.object(espn, "marcadores", return_value=[]) as leer, patch.object(tareas.time, "sleep") as dormir:
            self.assertEqual(tareas.resultados(bd), 0)
        self.assertEqual((leer.call_count, dormir.call_count, len(bd.llamadas)), (2, 2, 2))
        leer.assert_called_with("esp.1", 2026, ["20270102"])


if __name__ == "__main__":
    unittest.main()
