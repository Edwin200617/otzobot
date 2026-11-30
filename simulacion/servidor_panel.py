"""Servidor del panel de bots y del dashboard (solo biblioteca estandar de Python).

- Sirve la pagina: "/" abre el panel, "/dashboard" el dashboard y "/movimientos" esa pestana.
- Recibe las ordenes: ejecutar una vez, automatico (un bot, un grupo o todos) y sincronizar.
- Pasa a la API las consultas del dashboard (el navegador no la llama directo: dentro
  de la maquina virtual la API tiene otra direccion).
- Envia en vivo (Server-Sent Events) cada paso de los bots y lo que informa la API.
"""
import json
import queue
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from simulacion import bots, cliente_api, monitoreo_api
from simulacion.acciones_de_bot import TOTALES_CRUD
from simulacion.configuracion import PAGINA_DEL_PANEL, URL_API_OTZO
from simulacion.eventos_en_vivo import BITACORA, desuscribir_navegador, suscribir_navegador

RUTAS_DE_LA_PAGINA = {"/", "/index.html", "/dashboard", "/movimientos"}
SEGUNDOS_ENTRE_PINGS = 20
TAMANO_MAXIMO_DEL_CUERPO = 10_000

# Consultas del dashboard que se pasan a la API, con la regla de cada parametro permitido.
CONSULTAS_A_LA_API = {
    "/otzo/pendientes": ("/sincronizacion/pendientes", {}),
    "/otzo/historial": ("/sincronizacion/historial", {"horas": r"\d{1,6}"}),
    "/otzo/transformacion": ("/transformacion/ejemplo", {"n": r"\d{1,6}"}),
    "/otzo/movimientos": ("/movimientos", {"cluster": r"[0-5]", "tipo": r"todo|venta|operacion|producto", "pagina": r"\d{1,3}", "q": r"[^\r\n]{1,60}"}),
}
ORDEN_A_UN_BOT = re.compile(r"/bots/(b\d{1,3})/(ejecutar|auto)")
ORDEN_A_UN_GRUPO = re.compile(r"/(?:grupo/([1-5])|todos)/(ejecutar|auto)")


def estado_completo():
    return {
        "api": URL_API_OTZO, "crudTotales": TOTALES_CRUD, "bitacora": BITACORA, "monitor": monitoreo_api.ESTADO_DE_LA_API,
        "capacidades": monitoreo_api.capacidades_de_clusteres(), "grupos": bots.grupos_por_cluster(),
        "bots": [bots.bot_para_el_panel(bot) for bot in bots.BOTS],
    }


class AtencionDelPanel(BaseHTTPRequestHandler):
    def log_message(self, *_argumentos):
        """Sin una linea por peticion: el panel hace muchas."""

    def responder_json(self, codigo, datos):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def responder_orden(self, problema, datos=None):
        """`problema` es None si todo salio bien, o (mensaje, codigo_http)."""
        if problema:
            mensaje, codigo = problema
            self.responder_json(codigo, {"error": mensaje})
        else:
            self.responder_json(200, {"ok": True, **({"datos": datos} if datos else {})})

    # ---------- GET ----------
    def do_GET(self):
        direccion = urlparse(self.path)
        ruta = direccion.path
        if ruta in RUTAS_DE_LA_PAGINA:
            self.enviar_pagina()
        elif ruta == "/estado":
            self.responder_json(200, estado_completo())
        elif ruta == "/eventos":
            self.enviar_eventos_en_vivo()
        elif ruta in CONSULTAS_A_LA_API:
            self.pasar_consulta_a_la_api(ruta, parse_qs(direccion.query))
        elif ruta == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        else:
            self.responder_json(404, {"error": "No encontrado."})

    def enviar_pagina(self):
        contenido = PAGINA_DEL_PANEL.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(contenido)))
        self.end_headers()
        self.wfile.write(contenido)

    def enviar_eventos_en_vivo(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        cola = suscribir_navegador()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    linea = f"data: {cola.get(timeout=SEGUNDOS_ENTRE_PINGS)}\n\n"
                except queue.Empty:
                    linea = ": ping\n\n"  # mantiene viva la conexion
                self.wfile.write(linea.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # el navegador se cerro
        finally:
            desuscribir_navegador(cola)

    def reenviar_caida_a_la_api(self, cuerpo):
        """Apagar o encender la base principal de Neon lo hace la API (ella tiene la llave de Neon)."""
        apagar = cuerpo.get("apagar") if isinstance(cuerpo, dict) else None
        try:
            _codigo, datos, _encabezados = cliente_api.pedir("POST", "/api/simulacion/caida-principal", {"apagar": apagar}, segundos_de_espera=60)
            self.responder_json(200, datos)
        except cliente_api.ErrorDeLaApi as error:
            self.responder_json(error.codigo or 502, error.cuerpo or {"error": str(error)})

    def pasar_consulta_a_la_api(self, ruta, parametros):
        """Solo pasan los parametros permitidos y que cumplen su regla; lo demas se descarta."""
        ruta_en_la_api, reglas = CONSULTAS_A_LA_API[ruta]
        validos = {}
        for nombre, regla in reglas.items():
            valor = (parametros.get(nombre) or [""])[0]
            if valor and re.fullmatch(regla, valor):
                validos[nombre] = valor
        if validos:
            ruta_en_la_api += "?" + urlencode(validos)
        try:
            codigo, datos, _encabezados = cliente_api.consultar(ruta_en_la_api, segundos_de_espera=20)
            self.responder_json(codigo, datos)
        except cliente_api.ErrorDeLaApi as error:
            if error.codigo:
                self.responder_json(error.codigo, error.cuerpo or {"error": str(error)})
            else:
                self.responder_json(502, {"error": "La API de Otzo no responde."})

    # ---------- POST: ordenes ----------
    def do_POST(self):
        # Solo JSON: un formulario de otra pagina no puede mandar ordenes a los bots.
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self.responder_json(415, {"error": "Se esperaba JSON."})
            return
        tamano = int(self.headers.get("Content-Length") or 0)
        if tamano > TAMANO_MAXIMO_DEL_CUERPO:
            self.responder_json(413, {"error": "Orden demasiado grande."})
            return
        try:
            cuerpo = json.loads(self.rfile.read(tamano) or b"{}")
        except ValueError:
            cuerpo = {}
        encender = isinstance(cuerpo, dict) and cuerpo.get("activo") is True
        ruta = urlparse(self.path).path

        orden = ORDEN_A_UN_BOT.fullmatch(ruta)
        if orden:
            id_bot, accion = orden.groups()
            self.responder_orden(bots.ejecutar_una_vez(id_bot) if accion == "ejecutar" else bots.poner_automatico(id_bot, encender))
            return
        orden = ORDEN_A_UN_GRUPO.fullmatch(ruta)
        if orden:
            self.ordenar_a_varios(orden.group(1), orden.group(2), encender)
            return
        if ruta == "/sincronizar":
            datos, problema = monitoreo_api.sincronizar_ahora()
            self.responder_orden(problema, datos)
            return
        if ruta == "/caida-principal":
            self.reenviar_caida_a_la_api(cuerpo)
            return
        self.responder_json(404, {"error": "No encontrado."})

    def ordenar_a_varios(self, numero_de_grupo, accion, encender):
        """Un grupo por cluster (1 a 20, 21 a 40, ..., 81 a 100) o todos. Cada bot arranca un poco despues que el anterior."""
        if numero_de_grupo:
            grupos = bots.grupos_por_cluster()
            ids = grupos[int(numero_de_grupo) - 1] if int(numero_de_grupo) <= len(grupos) else []
        else:
            ids = list(bots.BOT_POR_ID)
        if not ids:
            self.responder_json(404, {"error": "Grupo vacío."})
            return
        if accion == "ejecutar":
            problemas = [bots.ejecutar_una_vez(id_bot, escalonar=True) for id_bot in ids]
        else:
            problemas = [bots.poner_automatico(id_bot, encender, escalonar=True) for id_bot in ids]
        problemas = [problema for problema in problemas if problema]
        # Solo es error si ningun bot pudo cumplir la orden.
        self.responder_orden(problemas[0] if len(problemas) == len(ids) else None)


def crear_servidor(direccion, puerto):
    servidor = ThreadingHTTPServer((direccion, puerto), AtencionDelPanel)
    servidor.daemon_threads = True
    return servidor
