"""Eventos en vivo para los navegadores (Server-Sent Events) y la bitacora del panel.

Cada navegador abierto tiene su propia cola; publicar() deja el evento en todas.
"""
import json
import queue
import threading
from datetime import datetime, timezone

ENTRADAS_EN_BITACORA = 90

_colas_de_navegadores = set()
_candado = threading.Lock()
BITACORA = []  # la mas reciente primero


def publicar(evento):
    linea = json.dumps(evento, ensure_ascii=False)
    with _candado:
        for cola in _colas_de_navegadores:
            cola.put(linea)


def suscribir_navegador():
    cola = queue.Queue()
    with _candado:
        _colas_de_navegadores.add(cola)
    return cola


def desuscribir_navegador(cola):
    with _candado:
        _colas_de_navegadores.discard(cola)


def anotar_en_bitacora(quien, resultado, texto):
    """`quien` es el id de un bot (b7) o "sistema"; `resultado`: ok, conflicto, error o nada."""
    entrada = {"hora": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
               "bot": quien, "resultado": resultado, "texto": texto}
    with _candado:
        BITACORA.insert(0, entrada)
        del BITACORA[ENTRADAS_EN_BITACORA:]
    publicar({"tipo": "bitacora", "entrada": entrada})


def aviso_del_sistema(resultado, texto):
    anotar_en_bitacora("sistema", resultado, texto)
