"""Cliente mínimo de la API REST de Supabase.

Los errores nunca incluyen la dirección ni la clave: los registros son públicos.
"""
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class BaseDeDatos:
    def __init__(self, simular=False):
        self.simular = simular
        self.url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/"
        self.clave = os.environ["SUPABASE_SECRET_KEY"]

    def _pedir(self, ruta, datos=None, **cabeceras):
        peticion = Request(self.url + ruta, headers={"apikey": self.clave, **cabeceras})
        if datos is not None:
            peticion.data = json.dumps(datos).encode()
            peticion.add_header("content-type", "application/json")
        try:
            with urlopen(peticion, timeout=30) as respuesta:
                cuerpo = respuesta.read()
        except HTTPError as error:
            raise RuntimeError(f"La base de datos responde {error.code} en {ruta.split('?')[0]}") from None
        return json.loads(cuerpo) if cuerpo else None

    def leer(self, tabla, **filtros):
        return self._pedir(f"{tabla}?{urlencode(filtros)}")

    def guardar(self, tabla, filas, clave):
        """Crea las filas que falten y cambia, en las demás, solo las columnas que se mandan."""
        if filas and not self.simular:
            self._pedir(f"{tabla}?on_conflict={clave}", filas,
                        Prefer="resolution=merge-duplicates,return=minimal")

    def llamar(self, funcion, **parametros):
        return [] if self.simular else self._pedir(f"rpc/{funcion}", parametros)
