"""Lo que el dashboard muestra de la API: una sola consulta por segundo para todos los navegadores.

Consulta GET /clusters, GET /metrics y GET /sincronizacion, avisa en la bitacora
cuando cambia algo (un cluster entra en uso, la API pasa a la base de respaldo,
termina una sincronizacion) y manda todo al panel en vivo.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from simulacion import cliente_api
from simulacion.configuracion import URL_API_OTZO
from simulacion.eventos_en_vivo import aviso_del_sistema, publicar

CAPACIDADES_POR_OMISION = [20, 20, 20, 20, 20]
ESTADO_DE_LA_API = {"conectada": None, "clusters": None, "metrics": None, "sincronizacion": None}

_estado_previo_de_clusteres = {}
_base_previa = None
_ultima_corrida_vista = None
_sincronizando = threading.Lock()


def capacidades_de_clusteres():
    """La capacidad de cada cluster la informa la API; mientras tanto 20 en cada uno."""
    clusteres = ESTADO_DE_LA_API["clusters"]
    return (clusteres or {}).get("capacidadPorCluster") or CAPACIDADES_POR_OMISION


def avisar_cambios_de_cluster(clusteres):
    for cluster in clusteres["clusters"]:
        antes = _estado_previo_de_clusteres.get(cluster["id"])
        ahora = cluster["estado"]
        _estado_previo_de_clusteres[cluster["id"]] = ahora
        if antes is None or antes == ahora:
            continue
        if ahora == "activo":
            aviso_del_sistema("ok", f"{cluster['nombre']} entra en uso: hay {clusteres['usuariosActivos']} usuarios activos "
                                    f"(atiende a los usuarios {cluster['rango']}).")
        elif ahora == "en_espera" and antes == "activo":
            aviso_del_sistema("nada", f"{cluster['nombre']} se quedó sin usuarios: pasa a espera.")
        elif ahora == "error":
            aviso_del_sistema("error", f"{cluster['nombre']}: {cluster['error']}")


def avisar_cambio_de_base(metricas):
    """La API usa la base principal de Neon y pasa al respaldo si se cae."""
    global _base_previa
    postgresql = metricas["postgresql"]
    fase = "al_dia" if postgresql.get("principalPoniendoseAlDia") else postgresql.get("activa")
    if _base_previa and fase != _base_previa:
        if fase == "respaldo":
            aviso_del_sistema("error", "La base principal de PostgreSQL no responde: la API pasó a la base de respaldo (copia espejo).")
        elif fase == "al_dia":
            aviso_del_sistema("nada", "La base principal de PostgreSQL volvió: el ETL la está poniendo al día; mientras, atiende el respaldo.")
        else:
            aviso_del_sistema("ok", "La base principal de PostgreSQL ya está al día: la API regresó a ella.")
    _base_previa = fase


def avisar_fin_de_sincronizacion(sincronizacion):
    global _ultima_corrida_vista
    ultima = sincronizacion["historial"][0] if sincronizacion["historial"] else None
    corrida = ultima["inicio"] if ultima else ""
    if _ultima_corrida_vista is not None and corrida and corrida != _ultima_corrida_vista:
        publicar({"tipo": "sync", "fase": "fin", "resultado": ultima["resultado"], "ventas": ultima["ventas"], "productos": ultima["productos"],
                  "operaciones": ultima["operaciones"], "detalle": ultima["detalle"], "error": ultima["error"]})
        if ultima["resultado"] == "OK":
            aviso_del_sistema("ok", f"Sincronización ETL: {ultima['ventas']} ventas, {ultima['productos']} productos y "
                                    f"{ultima['operaciones']} operaciones copiados a PostgreSQL.")
        else:
            aviso_del_sistema("error", f"La sincronización ETL falló: {ultima['error']}")
    _ultima_corrida_vista = corrida


def consultar_la_api(hilos):
    try:
        clusteres, metricas, sincronizacion = hilos.map(lambda ruta: cliente_api.consultar(ruta)[1], ["/clusters", "/metrics", "/sincronizacion"])
    except cliente_api.ErrorDeLaApi:
        if ESTADO_DE_LA_API["conectada"] is not False:
            ESTADO_DE_LA_API["conectada"] = False
            aviso_del_sistema("error", f"No hay conexión con la API REST de Otzo ({URL_API_OTZO}). Arráncala con «Iniciar bots» "
                                       "o con python iniciar_api.py en sistema-distribuido.")
            publicar({"tipo": "monitor", **ESTADO_DE_LA_API})
        return
    if ESTADO_DE_LA_API["conectada"] is not True:
        ESTADO_DE_LA_API["conectada"] = True
        aviso_del_sistema("ok", f"Conectado con la API REST de Otzo ({URL_API_OTZO}).")
    avisar_cambios_de_cluster(clusteres)
    avisar_cambio_de_base(metricas)
    avisar_fin_de_sincronizacion(sincronizacion)
    ESTADO_DE_LA_API.update(clusters=clusteres, metrics=metricas, sincronizacion=sincronizacion)
    publicar({"tipo": "monitor", **ESTADO_DE_LA_API})


def _vigilar_cada_segundo():
    with ThreadPoolExecutor(3) as hilos:
        while True:
            inicio = time.monotonic()
            consultar_la_api(hilos)
            time.sleep(max(0.0, 1 - (time.monotonic() - inicio)))


def iniciar_monitoreo():
    threading.Thread(target=_vigilar_cada_segundo, daemon=True).start()


def sincronizar_ahora():
    """Sincronizacion manual desde el dashboard (los bots nunca la piden).

    Devuelve (datos, None) o (None, (mensaje, codigo_http)).
    """
    if not _sincronizando.acquire(blocking=False):
        return None, ("Ya hay una sincronización en curso.", 409)
    try:
        _codigo, datos, _encabezados = cliente_api.pedir("POST", "/api/sync", {}, segundos_de_espera=90)
        return datos, None
    except cliente_api.ErrorDeLaApi as error:
        return None, (str(error) if error.codigo else "La API de Otzo no responde.", 502)
    finally:
        _sincronizando.release()
