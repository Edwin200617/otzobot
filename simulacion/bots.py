"""Los 100 bots de Otzo y como se ejecutan.

- Cada bot es un cliente HTTP de la API REST, igual que una persona desde la pagina.
- De cada 10 bots, uno es Cajero, uno Almacen y uno Supervisor (un solo tipo de
  trabajo). Los otros 7 son multitarea: en cada ciclo sortean una tarea.
- Los bots no eligen cluster: se identifican con X-Cliente y la API decide a cual
  va cada uno segun los usuarios activos (1-20 -> #1, 21-40 -> #2, ..., 81-100 -> #5).
- En cada cluster trabaja un solo bot a la vez: antes de cada ciclo el bot se
  forma en la cola de su cluster y espera su turno (ver colas_por_cluster.py).
"""
import random
import threading
import time

from simulacion import monitoreo_api
from simulacion.acciones_de_bot import Bot, avisar_presencia, publicar_estado
from simulacion.cliente_api import ErrorDeLaApi, avisar_salida
from simulacion.colas_por_cluster import cola_del_cluster
from simulacion.configuracion import CANTIDAD_DE_BOTS
from simulacion.eventos_en_vivo import anotar_en_bitacora, publicar
from simulacion.tareas import TAREAS, sortear_tarea

# Pausa entre ciclos en modo automatico: de 3 a 5 segundos, para no saturar los clusteres de Atlas.
PAUSA_ENTRE_CICLOS = (3.0, 5.0)
FALLOS_PARA_APAGAR = 3

# Por la ultima cifra del numero del bot: 1 Cajero, 2 Almacen, 3 Supervisor; las demas, multitarea.
PAPELES_FIJOS = {
    1: ("Cajero", "Cobra tickets en las 5 sucursales (READ e INSERT)", TAREAS["venta"]),
    2: ("Almacén", "Da de alta productos y resurte stock (READ, INSERT y UPDATE)", TAREAS["almacen"]),
    3: ("Supervisor", "Ajusta precios y da de baja productos de prueba (READ, UPDATE y DELETE)", TAREAS["supervisor"]),
}
PASOS_DE_MULTITAREA = ["Leer en MongoDB", "Decidir", "Escribir en MongoDB", "Verificar"]


def crear_bot(numero):
    # Un color distinto para cada bot (angulo aureo sobre el circulo de color).
    color = f"hsl({round(numero * 137.508 % 360)} 62% 45%)"
    if numero % 10 in PAPELES_FIJOS:
        papel, descripcion, tarea = PAPELES_FIJOS[numero % 10]
        return Bot(numero, color, papel, descripcion, tarea["pasos"], tarea)
    return Bot(numero, color, "Multitarea", "En cada ciclo elige: venta, almacén o supervisión (READ, INSERT, UPDATE y DELETE)",
               PASOS_DE_MULTITAREA, None)


BOTS = [crear_bot(numero) for numero in range(1, CANTIDAD_DE_BOTS + 1)]
BOT_POR_ID = {bot.id: bot for bot in BOTS}


def grupos_por_cluster():
    """Un grupo por cluster, del tamano de su capacidad: encenderlos en orden llena los clusteres 1, 2 y 3."""
    grupos, desde = [], 0
    capacidades = monitoreo_api.capacidades_de_clusteres()
    for posicion, capacidad in enumerate(capacidades):
        hasta = len(BOTS) if posicion == len(capacidades) - 1 else desde + capacidad
        grupos.append([bot.id for bot in BOTS[desde:hasta]])
        desde = hasta
    return grupos


def liberar_lugar(bot):
    """Un bot que no esta en automatico, ni en una cola, ni trabajando deja de ser usuario activo."""
    if bot.automatico or bot.en_cola or bot.ocupado or not bot.cluster:
        return
    bot.cluster = None
    threading.Thread(target=avisar_salida, args=(bot.cliente,), daemon=True).start()
    publicar_estado(bot)


def resultado_de_un_error(bot, error):
    if error.codigo in (409, 404):
        return {"resultado": "conflicto", "texto": f"Otro cliente ganó la carrera: {error}"}
    if error.codigo in (0, 503):  # la API o el cluster no responden
        bot.fallos_seguidos += 1
    return {"resultado": "error", "texto": str(error)}


def tomar_turno(bot):
    """Se forma en la cola del cluster que le toca y espera su turno.

    Devuelve la cola cuando le toca, o None si dejo de querer trabajar (se apago).
    Si mientras espera la API lo cambia de cluster, se forma en la cola nueva.
    """
    id_cluster = avisar_presencia(bot, puede_reubicarse=True)
    while True:
        cola = cola_del_cluster(id_cluster)
        cola.formarse(bot)
        publicar_estado(bot)

        def sigue_en_este_cluster():
            if not bot.quiere_trabajar:
                return False
            try:
                return avisar_presencia(bot, puede_reubicarse=False) == id_cluster
            except ErrorDeLaApi:
                return True  # la API no respondio esta vez: sigue esperando en su lugar

        if cola.esperar_turno(bot, sigue_en_este_cluster):
            return cola
        if not bot.quiere_trabajar:
            return None
        id_cluster = bot.cluster


def hacer_la_tarea(bot):
    tarea = bot.tarea_fija
    if not tarea:
        tarea = sortear_tarea()
        bot.tarea_actual = {"id": tarea["id"], "nombre": tarea["nombre"], "pasos": tarea["pasos"]}
        publicar({"tipo": "tarea", "bot": bot.id, **bot.tarea_actual})
    try:
        resultado = tarea["hacer"](bot)
        bot.fallos_seguidos = 0
        return resultado
    except ErrorDeLaApi as error:
        return resultado_de_un_error(bot, error)
    except Exception as error:  # un dato inesperado no debe detener al bot
        return {"resultado": "error", "texto": f"Error inesperado: {error}"}


def anotar_resultado(bot, resultado):
    if resultado["resultado"] == "ok":
        bot.cifras["exitos"] += 1
    elif resultado["resultado"] in ("conflicto", "error"):
        bot.cifras["conflictos" if resultado["resultado"] == "conflicto" else "errores"] += 1
    bot.ultimo_resultado = resultado
    publicar({"tipo": "resultado", "bot": bot.id, **resultado, "stats": dict(bot.cifras)})
    anotar_en_bitacora(bot.id, resultado["resultado"], resultado["texto"])


def ejecutar_ciclo(bot):
    """Un ciclo completo: esperar turno en la cola de su cluster, hacer la tarea y pasar el turno."""
    bot.en_cola = True
    publicar_estado(bot)
    try:
        cola = tomar_turno(bot)
    except ErrorDeLaApi as error:  # la API no respondio al formarse
        bot.en_cola = bot.vuelta_manual = False
        anotar_resultado(bot, resultado_de_un_error(bot, error))
        liberar_lugar(bot)
        publicar_estado(bot)
        return
    bot.en_cola = bot.vuelta_manual = False
    if cola is None:  # se apago mientras esperaba
        liberar_lugar(bot)
        publicar_estado(bot)
        return
    bot.ocupado = True
    bot.cifras["ciclos"] += 1
    publicar_estado(bot)
    try:
        anotar_resultado(bot, hacer_la_tarea(bot))
    finally:
        bot.ocupado = False
        cola.salir(bot)  # le toca al siguiente de la fila
    liberar_lugar(bot)
    publicar_estado(bot)


def trabajar_en_automatico(bot, escalonar):
    """Repite ciclos hasta que se apague el switch. Al apagarlo, termina el ciclo que lleva."""
    if escalonar:  # al encender muchos a la vez, cada uno arranca en un momento distinto
        time.sleep(random.uniform(0, PAUSA_ENTRE_CICLOS[1]))
    while bot.automatico:
        ejecutar_ciclo(bot)
        if bot.fallos_seguidos >= FALLOS_PARA_APAGAR:
            bot.automatico = False
            anotar_en_bitacora(bot.id, "error", "Modo automático apagado tras 3 errores de conexión seguidos.")
            break
        if bot.automatico:
            time.sleep(random.uniform(*PAUSA_ENTRE_CICLOS))
    bot.hilo_automatico = None
    liberar_lugar(bot)
    publicar_estado(bot)


def ejecutar_una_vez(id_bot, escalonar=False):
    """Modo manual: un solo ciclo. Devuelve None si se pudo, o (mensaje, codigo_http) si no."""
    bot = BOT_POR_ID.get(id_bot)
    if not bot:
        return "Bot desconocido.", 404
    if bot.automatico:
        return "Apaga el modo automático para ejecutarlo a mano.", 409
    if bot.ocupado or bot.en_cola or bot.vuelta_manual:
        return "El bot todavía está trabajando o esperando turno.", 409
    bot.vuelta_manual = True

    def correr():
        if escalonar:  # se pidio para muchos bots a la vez: cada uno se forma un poco despues
            time.sleep(random.uniform(0, 2.5))
        ejecutar_ciclo(bot)

    threading.Thread(target=correr, daemon=True).start()
    return None


def poner_automatico(id_bot, encendido, escalonar=False):
    bot = BOT_POR_ID.get(id_bot)
    if not bot:
        return "Bot desconocido.", 404
    bot.automatico = encendido
    if encendido:
        bot.fallos_seguidos = 0
        if not bot.hilo_automatico:
            bot.hilo_automatico = threading.Thread(target=trabajar_en_automatico, args=(bot, escalonar), daemon=True)
            bot.hilo_automatico.start()
    else:
        liberar_lugar(bot)
    publicar_estado(bot)
    return None


def apagar_todos():
    """Al cerrar el panel, los bots avisan a la API que dejan de ser usuarios activos."""
    for bot in BOTS:
        bot.automatico = False
        if bot.cluster:
            avisar_salida(bot.cliente)


def bot_para_el_panel(bot):
    return {
        "id": bot.id, "n": bot.numero, "nombre": bot.nombre, "papel": bot.papel, "cliente": bot.cliente, "color": bot.color,
        "rol": bot.descripcion, "pasos": bot.pasos, "multitarea": bot.tarea_fija is None, "tarea": bot.tarea_actual,
        "auto": bot.automatico, "ocupado": bot.ocupado, "enCola": bot.en_cola, "terminando": bot.terminando, "cluster": bot.cluster,
        "stats": bot.cifras, "crud": bot.crud, "ultimo": bot.ultimo_resultado,
    }
