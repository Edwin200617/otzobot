"""Lo que hace un bot en cada paso: pedirle algo a la API, avisar al panel y animar el paquete."""
import threading
import time

from simulacion import cliente_api
from simulacion.eventos_en_vivo import anotar_en_bitacora, publicar

# Lo que tarda la animacion de un paquete bot -> API -> cluster en el panel.
SEGUNDOS_DE_VIAJE = 0.95
OPERACIONES_CRUD = ("READ", "INSERT", "UPDATE", "DELETE")
TOTALES_CRUD = dict.fromkeys(OPERACIONES_CRUD, 0)
_candado_de_totales = threading.Lock()


class Bot:
    def __init__(self, numero, color, papel, descripcion, pasos, tarea_fija):
        self.id = f"b{numero}"
        self.numero = numero
        self.nombre = f"Bot {numero}"
        self.cliente = f"bot-{numero}"  # el encabezado X-Cliente
        self.color = color
        self.papel = papel
        self.descripcion = descripcion
        self.pasos = pasos
        self.tarea_fija = tarea_fija  # None si es multitarea
        self.tarea_actual = None  # la que eligio un multitarea en este ciclo
        self.automatico = False
        self.vuelta_manual = False  # se pidio "Ejecutar una vez" y aun no la hace
        self.en_cola = False  # formado en la cola de su cluster, esperando turno
        self.ocupado = False  # haciendo su ciclo (tiene el turno de su cluster)
        self.hilo_automatico = None
        self.cluster = None
        self.fallos_seguidos = 0
        self.ultimo_resultado = None
        self.cifras = {"ciclos": 0, "exitos": 0, "conflictos": 0, "errores": 0}
        self.crud = dict.fromkeys(OPERACIONES_CRUD, 0)

    @property
    def quiere_trabajar(self):
        return self.automatico or self.vuelta_manual

    @property
    def terminando(self):
        """Se apago el automatico pero todavia termina el ciclo que lleva."""
        return self.ocupado and not self.automatico and self.hilo_automatico is not None


def publicar_estado(bot):
    publicar({"tipo": "estado", "bot": bot.id, "ocupado": bot.ocupado, "enCola": bot.en_cola, "auto": bot.automatico,
              "terminando": bot.terminando, "cluster": bot.cluster})


def anotar_cluster(bot, encabezados_de_respuesta):
    """La API contesta en X-Cluster que cluster atiende al bot."""
    asignado = int(encabezados_de_respuesta.get("X-Cluster") or 0)
    if asignado and asignado != bot.cluster:
        bot.cluster = asignado
        publicar_estado(bot)
    return asignado


def avisar_presencia(bot, puede_reubicarse):
    """El bot le dice a la API "sigo aqui" (sin pedir datos) y sabe que cluster le toca.

    `puede_reubicarse`: al empezar un ciclo, la API puede pasarlo a un cluster anterior con lugar.
    """
    encabezados = {"X-Cliente": bot.cliente, **({"X-Inicio-Ciclo": "1"} if puede_reubicarse else {})}
    _codigo, _datos, respuesta = cliente_api.pedir("POST", "/api/sesion/presente", {}, encabezados)
    return anotar_cluster(bot, respuesta)


def pedir_a_la_api(bot, metodo, ruta, cuerpo=None):
    """Peticion de datos con la identidad del bot (encabezado X-Cliente)."""
    _codigo, datos, respuesta = cliente_api.pedir(metodo, ruta, cuerpo, {"X-Cliente": bot.cliente})
    anotar_cluster(bot, respuesta)
    return datos


def paso(bot, indice, accion, texto, segundos=0.7):
    """Avisa al panel en que paso va el bot y espera un poco para que se alcance a ver."""
    publicar({"tipo": "paso", "bot": bot.id, "indice": indice, "accion": accion, "texto": texto})
    time.sleep(segundos)


def viaje(bot, operacion, hacer_peticion):
    """Hace la peticion mientras el panel anima el paquete bot -> API -> cluster.

    `operacion` es READ, INSERT, UPDATE o DELETE.
    """
    publicar({"tipo": "paquete", "bot": bot.id, "op": operacion, "cluster": bot.cluster, "dur": round(SEGUNDOS_DE_VIAJE * 1000)})
    inicio = time.monotonic()
    respuesta = hacer_peticion()
    time.sleep(max(0.0, SEGUNDOS_DE_VIAJE - (time.monotonic() - inicio)))
    with _candado_de_totales:
        bot.crud[operacion] += 1
        TOTALES_CRUD[operacion] += 1
        totales = dict(TOTALES_CRUD)
    publicar({"tipo": "crud", "bot": bot.id, "op": operacion, "crud": dict(bot.crud), "totales": totales})
    return respuesta


def avisar_conflicto(bot, texto):
    bot.cifras["conflictos"] += 1
    publicar({"tipo": "conflicto", "bot": bot.id, "texto": texto, "stats": dict(bot.cifras)})
    anotar_en_bitacora(bot.id, "conflicto", texto)
