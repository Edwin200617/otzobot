"""Las tres tareas que hacen los bots en cada ciclo: venta, almacen y supervision.

Los bots no se pisan: en cada cluster trabaja uno a la vez (colas_por_cluster.py)
y el stock se suma o resta directo en la API, sin version. Si aun asi otro cliente
(por ejemplo, un segundo panel) cambia el mismo producto, la API responde 409 y
el bot reintenta hasta 3 veces tras una espera al azar.
Ningun bot sincroniza: de eso se encarga el ETL de la API cada 3 minutos.
"""
import math
import random
import re
import time

from simulacion.acciones_de_bot import avisar_conflicto, paso, pedir_a_la_api, viaje
from simulacion.cliente_api import ErrorDeLaApi
from simulacion.eventos_en_vivo import publicar

CODIGO_VALIDO = re.compile(r"\d{13}")
# Los codigos que empiezan con 20-29 son de uso interno (GS1). Los bots usan el
# prefijo 200 para reconocer los productos que ellos crearon: solo esos se eliminan.
PREFIJO_DE_BOTS = "200"
MAXIMO_DE_PRODUCTOS_DE_BOTS = 25
MAXIMO_DE_REINTENTOS = 3

CAJEROS = ["Robot Ana", "Robot Beto", "Robot Carla", "Robot Dani", "Robot Elena"]
# Telefonos inventados de clientes frecuentes (en PostgreSQL acaban en la tabla clientes).
TELEFONOS = [f"99855501{numero}" for numero in range(10, 22)]
PRODUCTOS_NUEVOS = [
    ("Jugo de mango 500 ml", 15, 22), ("Agua mineral 1.5 L", 16, 24), ("Yogur de fresa 1 kg", 38, 52),
    ("Tortillas de harina 10 pzas", 28, 36), ("Cacahuates salados 100 g", 14, 20), ("Té verde 20 sobres", 30, 45),
    ("Gomitas de frutas 90 g", 12, 18), ("Café molido 250 g", 65, 95), ("Galletas de avena 6 pzas", 18, 26),
    ("Paleta de hielo de limón", 10, 15), ("Pan integral 680 g", 45, 58), ("Jabón de manos 250 ml", 25, 40),
]

_sucursales_de_la_api = None


def dinero(cantidad):
    return f"${float(cantidad):,.2f}"


def a_medio_peso(cantidad):
    """Redondea al medio peso mas cercano (12.30 -> 12.50)."""
    return math.floor(cantidad * 2 + 0.5) / 2


def codigo_de_bot():
    return PREFIJO_DE_BOTS + "".join(random.choice("0123456789") for _ in range(10))


def tras_conflictos(cantidad):
    if not cantidad:
        return ""
    plural = "" if cantidad == 1 else "s"
    return f" (tras {cantidad} conflicto{plural} resuelto{plural})"


def esperar_antes_de_reintentar(intento):
    """Espera al azar que crece, para que dos bots que chocaron no vuelvan a chocar a la vez."""
    time.sleep(random.randint(150, 450) * intento / 1000)


def leer_productos(bot):
    return viaje(bot, "READ", lambda: pedir_a_la_api(bot, "GET", "/api/productos"))


def guardar_con_reintentos(bot, producto, nuevos_datos):
    """Guarda codigo, nombre y precio con su version. Si otro bot lo cambio, reintenta con la version nueva."""
    actual = producto
    for intento in range(MAXIMO_DE_REINTENTOS + 1):
        cuerpo = {"codigo": actual["codigo"], "nombre": actual["nombre"], "precio": f"{float(actual['precio']):.2f}",
                  **nuevos_datos(actual), "version": actual["version"]}
        try:
            guardado = viaje(bot, "UPDATE", lambda: pedir_a_la_api(bot, "PUT", f"/api/productos/{actual['id']}", cuerpo))
            return guardado, intento
        except ErrorDeLaApi as error:
            if error.codigo != 409 or "actual" not in error.cuerpo or intento >= MAXIMO_DE_REINTENTOS:
                raise
            mas_nuevo = error.cuerpo["actual"]
            avisar_conflicto(bot, f"Conflicto de versión en {actual['nombre']}: el bot tenía la v{actual['version']} y en MongoDB ya va en "
                                  f"la v{mas_nuevo['version']}. Reintento {intento + 1} de {MAXIMO_DE_REINTENTOS} con los datos nuevos.")
            paso(bot, 2, "conflicto", f"Otro cliente cambió el producto. Reintento {intento + 1} de {MAXIMO_DE_REINTENTOS}…", 0.3)
            esperar_antes_de_reintentar(intento + 1)
            actual = mas_nuevo


# ---------- Venta (READ + INSERT) ----------
def tarea_venta(bot):
    global _sucursales_de_la_api
    paso(bot, 0, "leer", "READ: consultando el catálogo…", 0.25)
    con_stock = [p for p in leer_productos(bot) if p["stock"] > 0]
    if not con_stock:
        return {"resultado": "nada", "texto": "No hay productos con stock para vender."}

    paso(bot, 1, "ticket", "Armando el ticket…", 0.4)
    elegidos = random.sample(con_stock, random.randint(1, min(4, len(con_stock))))
    renglones = [{"productoId": p["id"], "cantidad": random.randint(1, min(3, p["stock"])), "nombre": p["nombre"], "precio": p["precio"]} for p in elegidos]
    total = sum(r["precio"] * r["cantidad"] for r in renglones)
    publicar({"tipo": "detalle", "bot": bot.id, "lineas": [f"{r['cantidad']} × {r['nombre']}" for r in renglones], "total": dinero(total)})
    time.sleep(0.7)

    if _sucursales_de_la_api is None:
        _sucursales_de_la_api = pedir_a_la_api(bot, "GET", "/api/sucursales")
    sucursal = random.choice(_sucursales_de_la_api["sucursales"])
    caja = random.randint(1, _sucursales_de_la_api["cajas"])
    metodo_de_pago = "efectivo" if random.random() < 0.6 else "tarjeta"
    venta = {"sucursalId": sucursal["id"], "caja": caja, "cajero": random.choice(CAJEROS), "metodoPago": metodo_de_pago,
             "items": [{"productoId": r["productoId"], "cantidad": r["cantidad"]} for r in renglones]}
    if metodo_de_pago == "efectivo":
        # Paga con billetes de 50 y un margen, por si otro bot subio un precio mientras tanto.
        venta["recibido"] = str(math.ceil(total * 1.15 / 50) * 50)
    if random.random() < 0.4:
        venta["telefono"] = random.choice(TELEFONOS)

    paso(bot, 2, "cobrar", f"INSERT: cobrando {dinero(total)} en {sucursal['nombre']}, caja {caja} ({metodo_de_pago})…", 0.3)
    guardada = viaje(bot, "INSERT", lambda: pedir_a_la_api(bot, "POST", "/api/ventas", venta))
    paso(bot, 3, "verificar", "Venta guardada y stock descontado en MongoDB.", 0.45)
    return {"resultado": "ok", "texto": f"INSERT · Venta {guardada['folio']}: {dinero(guardada['total'])} en {guardada['sucursal']}, "
                                         f"caja {guardada['caja']} ({guardada['articulos']} artículos)."}


# ---------- Almacen (READ + INSERT o UPDATE) ----------
def dar_de_alta(bot):
    nombre, precio_minimo, precio_maximo = random.choice(PRODUCTOS_NUEVOS)
    paso(bot, 1, "pensar", f"Decidió dar de alta un producto nuevo: {nombre}.", 0.8)
    datos = {"codigo": codigo_de_bot(), "nombre": nombre,
             "precio": f"{a_medio_peso(random.uniform(precio_minimo, precio_maximo)):.2f}", "stock": str(random.randint(20, 80))}
    paso(bot, 2, "escribir", f"INSERT: dando de alta {nombre}…", 0.2)
    try:
        creado = viaje(bot, "INSERT", lambda: pedir_a_la_api(bot, "POST", "/api/productos", datos))
    except ErrorDeLaApi as error:
        if error.codigo != 409:
            raise
        datos["codigo"] = codigo_de_bot()  # codigo repetido: se genera otro
        creado = viaje(bot, "INSERT", lambda: pedir_a_la_api(bot, "POST", "/api/productos", datos))
    paso(bot, 3, "verificar", "Alta registrada en la bitácora de operaciones.", 0.45)
    return {"resultado": "ok", "texto": f"INSERT · Alta: {creado['nombre']} ({creado['codigo']}) a {dinero(creado['precio'])}, stock {creado['stock']}."}


def resurtir(bot, resurtibles):
    # Uno de los 3 con menos stock, para que los almacenistas no resurtan todos el mismo.
    producto = random.choice(sorted(resurtibles, key=lambda p: p["stock"])[:3])
    extra = random.randint(15, 60)
    paso(bot, 1, "pensar", f"Decidió resurtir {producto['nombre']}: solo quedan {producto['stock']}.", 0.8)
    paso(bot, 2, "escribir", f"UPDATE: sumando {extra} piezas…", 0.2)
    try:
        # MongoDB hace la suma en una sola operacion: no hay version ni conflicto.
        resultado = viaje(bot, "UPDATE", lambda: pedir_a_la_api(bot, "PATCH", f"/api/productos/{producto['id']}/stock", {"cantidad": extra}))
    except ErrorDeLaApi as error:
        if error.codigo == 404:
            return {"resultado": "nada", "texto": f"{producto['nombre']} ya lo había eliminado otro cliente."}
        if error.codigo == 422:
            return {"resultado": "nada", "texto": f"{producto['nombre']} ya no cabe en el almacén (máximo 99999 piezas)."}
        raise
    paso(bot, 3, "verificar", f"Suma atómica aplicada: ahora hay {resultado['stock']} piezas.", 0.45)
    return {"resultado": "ok", "texto": f"UPDATE · Resurtido: {resultado['nombre']} +{extra} piezas, ahora tiene {resultado['stock']}."}


def tarea_almacen(bot):
    paso(bot, 0, "leer", "READ: revisando el inventario…", 0.25)
    editables = [p for p in leer_productos(bot) if CODIGO_VALIDO.fullmatch(p["codigo"])]
    de_bots = [p for p in editables if p["codigo"].startswith(PREFIJO_DE_BOTS)]
    resurtibles = [p for p in editables if p["stock"] <= 99900]
    crear = len(de_bots) < MAXIMO_DE_PRODUCTOS_DE_BOTS and (len(de_bots) < 4 or not resurtibles or random.random() < 0.45)
    if crear:
        return dar_de_alta(bot)
    if not resurtibles:
        return {"resultado": "nada", "texto": "No hay productos que resurtir."}
    return resurtir(bot, resurtibles)


# ---------- Supervision (READ + UPDATE o DELETE) ----------
def dar_de_baja(bot, de_bots):
    producto = random.choice(de_bots)
    nombre, codigo = producto["nombre"], producto["codigo"]
    paso(bot, 1, "pensar", f"Revisando {nombre}: lo creó un bot y se dará de baja.", 0.5)
    paso(bot, 2, "escribir", "DELETE: eliminando el producto (borrado lógico)…", 0.2)
    reintentos = 0
    while True:
        try:
            viaje(bot, "DELETE", lambda: pedir_a_la_api(bot, "DELETE", f"/api/productos/{producto['id']}?version={producto['version']}"))
            break
        except ErrorDeLaApi as error:
            if error.codigo == 404:
                return {"resultado": "nada", "texto": f"{nombre} ya lo había eliminado otro cliente."}
            if error.codigo != 409 or "actual" not in error.cuerpo or reintentos >= MAXIMO_DE_REINTENTOS:
                raise
            reintentos += 1
            avisar_conflicto(bot, f"Conflicto de versión al eliminar {nombre}: tenía la v{producto['version']} y ya va en la "
                                  f"v{error.cuerpo['actual']['version']}. Reintento {reintentos} de {MAXIMO_DE_REINTENTOS}.")
            paso(bot, 2, "conflicto", f"Reintentando la baja con la versión nueva ({reintentos} de {MAXIMO_DE_REINTENTOS})…", 0.3)
            esperar_antes_de_reintentar(reintentos)
            producto = error.cuerpo["actual"]
    paso(bot, 3, "verificar", "Baja registrada en la bitácora de operaciones.", 0.45)
    return {"resultado": "ok", "texto": f"DELETE · Baja: {nombre} ({codigo}){tras_conflictos(reintentos)}."}


def cambiar_precio(bot, editables):
    producto = random.choice(editables)
    factor = 1 + random.choice((-1, 1)) * random.randint(3, 12) / 100
    paso(bot, 1, "pensar", f"Revisando el precio de {producto['nombre']} ({dinero(producto['precio'])})…", 0.5)
    paso(bot, 2, "escribir", "UPDATE: guardando el nuevo precio…", 0.2)
    guardado, reintentos = guardar_con_reintentos(
        bot, producto, lambda actual: {"precio": f"{min(99999.99, max(1, a_medio_peso(float(actual['precio']) * factor))):.2f}"})
    paso(bot, 3, "verificar", f"Versión verificada: v{guardado['version']}.", 0.45)
    return {"resultado": "ok", "texto": f"UPDATE · Precio de {guardado['nombre']}: {dinero(producto['precio'])} → "
                                         f"{dinero(guardado['precio'])}{tras_conflictos(reintentos)}."}


def tarea_supervisor(bot):
    paso(bot, 0, "leer", "READ: leyendo el inventario…", 0.25)
    editables = [p for p in leer_productos(bot) if CODIGO_VALIDO.fullmatch(p["codigo"])]
    if not editables:
        return {"resultado": "nada", "texto": "No hay productos que pueda modificar."}
    de_bots = [p for p in editables if p["codigo"].startswith(PREFIJO_DE_BOTS)]
    # Baja: solo de productos creados por bots, y dejando siempre algunos.
    if len(de_bots) >= 5 and random.random() < 0.35:
        return dar_de_baja(bot, de_bots)
    return cambiar_precio(bot, editables)


TAREAS = {
    "venta": {"id": "venta", "nombre": "Venta", "peso": 45, "hacer": tarea_venta,
              "pasos": ["Leer catálogo", "Armar ticket", "Cobrar venta", "Descontar stock"]},
    "almacen": {"id": "almacen", "nombre": "Almacén", "peso": 30, "hacer": tarea_almacen,
                "pasos": ["Leer inventario", "Decidir tarea", "Escribir en MongoDB", "Registrar operación"]},
    "supervisor": {"id": "supervisor", "nombre": "Supervisor", "peso": 25, "hacer": tarea_supervisor,
                   "pasos": ["Leer inventario", "Revisar producto", "Guardar cambio", "Verificar versión"]},
}


def sortear_tarea():
    """Los multitarea eligen en cada ciclo: venta 45 %, almacen 30 %, supervision 25 %."""
    tareas = list(TAREAS.values())
    return random.choices(tareas, weights=[t["peso"] for t in tareas])[0]
