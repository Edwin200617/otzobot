"""Peticiones HTTP a la API REST de Otzo."""
import json
import urllib.error
import urllib.request

from simulacion.configuracion import URL_API_OTZO


class ErrorDeLaApi(Exception):
    """La API respondio con error (o no respondio: codigo 0)."""

    def __init__(self, mensaje, codigo, cuerpo=None):
        super().__init__(mensaje)
        self.codigo = codigo
        self.cuerpo = cuerpo or {}


def pedir(metodo, ruta, cuerpo=None, encabezados=None, segundos_de_espera=15):
    """Devuelve (codigo, datos_json, encabezados_de_respuesta). Lanza ErrorDeLaApi si falla."""
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    peticion = urllib.request.Request(URL_API_OTZO + ruta, data=datos, method=metodo,
                                      headers={"Content-Type": "application/json", **(encabezados or {})})
    try:
        with urllib.request.urlopen(peticion, timeout=segundos_de_espera) as respuesta:
            texto = respuesta.read().decode("utf-8")
            return respuesta.status, (json.loads(texto) if texto else None), respuesta.headers
    except urllib.error.HTTPError as error:
        texto = error.read().decode("utf-8", "replace")
        try:
            cuerpo_error = json.loads(texto) if texto else {}
        except ValueError:
            cuerpo_error = {}
        mensaje = cuerpo_error.get("error") if isinstance(cuerpo_error, dict) else None
        raise ErrorDeLaApi(mensaje or f"Error {error.code}", error.code, cuerpo_error if isinstance(cuerpo_error, dict) else {}) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ErrorDeLaApi(f"La API de Otzo no responde en {URL_API_OTZO}.", 0) from None


def consultar(ruta, segundos_de_espera=8):
    """Consulta en segundo plano: no cuenta como usuario activo en la API."""
    return pedir("GET", ruta, encabezados={"X-Segundo-Plano": "1"}, segundos_de_espera=segundos_de_espera)


def avisar_salida(cliente):
    """El bot deja de ser usuario activo: la API libera su lugar en el cluster."""
    try:
        pedir("POST", "/api/sesion/salir", encabezados={"X-Cliente": cliente}, segundos_de_espera=5)
    except ErrorDeLaApi:
        pass  # si la API no responde, el lugar caduca solo a los 15 segundos
