# Bots de Otzo: panel y dashboard

Cien bots que simulan usuarios concurrentes de Otzo. Cada uno es un cliente de la **API REST** y genera operaciones **READ, INSERT, UPDATE y DELETE**. Viven en una máquina virtual; la API y las bases están fuera de ella.

```
Máquina virtual otzo-bots                     PC anfitriona                    Nube
100 bots + panel + dashboard   ── HTTP ──►   API REST de Otzo   ──►   3 clústeres de MongoDB Atlas
  http://localhost:3001                       (puerto 3000)            │ ETL cada 3 minutos
                                                                       ▼
                                                                  PostgreSQL (Neon)
```

## Los bots

| Bot | `X-Cliente` | Qué hace |
|---|---|---|
De cada 10 bots (1-10, 11-20, …), el primero es Cajero, el segundo Almacén, el tercero Supervisor y los otros siete Multitarea. En total: 10 Cajeros, 10 Almacén, 10 Supervisores y 70 Multitarea. Cada uno se identifica con su `X-Cliente` (`bot-1` … `bot-100`).

| Papel | Bots | Qué hace |
|---|---|---|
| Cajero | 1, 11, 21 … 91 | Cobra tickets de 1 a 4 productos (READ e INSERT) |
| Almacén | 2, 12, 22 … 92 | Da de alta productos o resurte uno de los de menor stock (READ, INSERT, UPDATE) |
| Supervisor | 3, 13, 23 … 93 | Cambia precios y da de baja productos de prueba (READ, UPDATE, DELETE) |
| Multitarea | los demás | En cada ciclo eligen una de las tres tareas anteriores |

El número de bots (100) está en `CANTIDAD_DE_BOTS`, en `simulacion/configuracion.py`.

- Los bots no eligen clúster. La API detecta cuántos usuarios hay activos y manda a cada uno al suyo: usuarios 1 a 33 al Cluster Mongo #1, 34 a 66 al #2 y 67 a 100 al #3 (la capacidad la define la API en `aplicacion/configuracion.py`).
- Solo eliminan productos cuyo código empieza con `200` (los que crean ellos).
- Entre ciclos, cada bot en automático espera de 3 a 5 segundos. Al encenderlos en grupo arrancan escalonados, para no saturar los clústeres de Atlas.
- **Un bot a la vez en cada clúster.** Antes de cada ciclo, el bot le avisa a la API que está presente (`POST /api/sesion/presente`), sabe qué clúster le toca y se forma en la **cola de ese clúster**, en orden de llegada. Cuando le toca, hace su ciclo completo (leer, decidir y escribir) y al terminar pasa el turno al siguiente. Así nunca hay dos bots tocando el mismo catálogo a la vez y no hay conflictos de versión.
- Mientras espera su turno, cada bot avisa a la API cada 5 segundos que sigue presente; por eso los 100 siguen contando como usuarios activos y el reparto se mantiene en 33, 33 y 34 aunque solo trabajen 3 a la vez.
- El stock no usa versión: las ventas lo restan y el Almacén lo suma con `PATCH /api/productos/<id>/stock`, en una sola operación atómica de MongoDB.
- Si otro cliente (por ejemplo, un segundo panel encendido a la vez) cambia el mismo producto, la API responde 409 y el bot reintenta hasta 3 veces con la versión nueva.
- En una prueba de 3 minutos con los 100 bots: reparto 33/33/34 en todas las mediciones, nunca más de un bot trabajando a la vez por clúster, los 100 bots tuvieron su turno, 0 conflictos y 0 errores. Como trabajan 3 a la vez, cada bot hace un ciclo cada 1 o 2 minutos.
- Ningún bot sincroniza: el ETL de la API corre solo cada 3 minutos.

## Las dos pantallas

**Panel de bots** (`/`): los mandos.

- «Ejecutar una vez» hace un ciclo y se detiene. El switch «Automático» repite ciclos hasta que lo apagues.
- «Activar los 100 bots» los enciende todos. Los switches «Bots 1 a 33», «Bots 34 a 66» y «Bots 67 a 100» encienden un bloque, para ver cómo entra en uso cada clúster.
- Los 100 bots se ven en una cuadrícula de cuadritos: el punto verde es automático, el amarillo que está trabajando, y la esquina dice a qué clúster lo mandó la API. Al pulsar uno se abre su tarjeta completa (lo que hace, sus pasos, sus cifras y sus botones).
- Cada tarjeta de clúster tiene un cuadrito por lugar (33 o 34), pintado del color del bot que lo ocupa.
- Ya no hay control de velocidad: las animaciones van siempre a la misma velocidad.
- Debajo de los interruptores está el diagrama «Flujo de datos», con la misma animación que en el Dashboard: los bots aparecen en tres bloques y se ven las operaciones viajar a su clúster (hasta 40 a la vez, para que el navegador no se trabe).
- Tres tarjetas muestran cada clúster: estado, usuarios que atiende, peticiones y documentos.

**Dashboard** (`/dashboard`): lo que pide el proyecto.

- Representación gráfica de los bots generando operaciones CRUD.
- Flujo de datos animado: Bot → API → MongoDB → ETL → PostgreSQL.
- Tarjetas de MongoDB: documentos totales, documentos sincronizados, clústeres activos y usuarios conectados.
- Tarjetas de PostgreSQL: registros totales, tablas sincronizadas, errores de carga y última sincronización.
- Indicador de sincronización: Sincronizado, En ejecución o Error, con la cuenta regresiva de la próxima corrida y el botón «Sincronizar ahora».
- **Pendientes por sincronizar:** al pulsar el renglón «Pendientes» se abre una ventana con cada movimiento que falta por copiar, el bot que lo hizo y el clúster donde se guardó. Se puede filtrar por tipo y por clúster.
- **Transformación del ETL:** una venta real como documento JSON junto a las filas que generó en PostgreSQL. Al pulsar un dato, una ficha vuela a la tabla y columna donde se guardó. «Reproducir animación» muestra el proceso completo: extraer, transformar y cargar.
- **Historial de sincronizaciones:** las corridas del ETL agrupadas por hora («Sincronizaciones de las 3 p.m.»). Cada sección se abre para ver cada corrida: origen, duración, lo copiado de cada clúster y el resultado.

Los datos del dashboard salen de la API: `GET /clusters`, `GET /metrics`, `GET /sincronizacion`, `GET /sincronizacion/pendientes`, `GET /sincronizacion/historial` y `GET /transformacion/ejemplo`. El navegador se los pide a este servidor (rutas `/otzo/...`), que los consulta en la API.

## Cómo usarlo con la máquina virtual

1. Doble clic en `Documents\otzo-vm\Iniciar bots.cmd`. Enciende la API de Otzo en la PC y abre la máquina virtual.
2. En el escritorio de la máquina virtual se abre el panel. Desde la PC también: http://localhost:3001 y http://localhost:3001/dashboard.
3. Para terminar: `Documents\otzo-vm\Apagar bots.cmd`.

Detalles:

- Máquina virtual `otzo-bots`: VirtualBox, Ubuntu 24.04 con escritorio XFCE, 2 GB de RAM. Inicia sesión sola; no tiene contraseñas.
- Desde la máquina virtual, la PC anfitriona es `10.0.2.2` (red NAT de VirtualBox). No se abre ningún puerto en el firewall de Windows.
- Dentro, los bots son el servicio `otzo-bots` (arranca al encenderla) y el código está en `/opt/otzo-bots`. No hay contraseñas de bases de datos en la máquina virtual.
- Íconos del escritorio: Panel de bots, Dashboard, Reiniciar bots y Registro de los bots.
- Terminal: `ssh -i %USERPROFILE%\.ssh\otzo_vm -p 2222 otzo@127.0.0.1`.

Para actualizar el código de la máquina virtual después de cambiar esta carpeta, desde Git Bash:

```bash
tar czf - --exclude=__pycache__ iniciar_panel.py simulacion pagina README.md | ssh -i ~/.ssh/otzo_vm -p 2222 otzo@127.0.0.1 'tar xzf - -C /opt/otzo-bots && sudo systemctl restart otzo-bots'
```

## Cómo usarlo sin máquina virtual

Con la API de Otzo encendida (`python iniciar_api.py` en `sistema-distribuido`) y la máquina virtual apagada (usa el mismo puerto 3001):

```
python iniciar_panel.py
```

No hay que instalar nada: solo usa la biblioteca estándar de Python (3.12 o más reciente).

## Archivos

| Archivo | Qué hace |
|---|---|
| `iniciar_panel.py` | Arranca el panel y el dashboard |
| `simulacion/configuracion.py` | Dirección de la API, del panel y cantidad de bots |
| `simulacion/bots.py` | Los 100 bots: papeles, turno en la cola, un ciclo, modo automático y grupos |
| `simulacion/colas_por_cluster.py` | Una cola por clúster: un bot trabaja a la vez y los demás esperan su turno |
| `simulacion/tareas.py` | Las tres tareas: venta, almacén y supervisión |
| `simulacion/acciones_de_bot.py` | Lo que hace un bot en cada paso: pedir a la API, avisar al panel y animar el paquete |
| `simulacion/cliente_api.py` | Peticiones HTTP a la API |
| `simulacion/monitoreo_api.py` | Consulta la API cada segundo y avisa los cambios en la bitácora |
| `simulacion/eventos_en_vivo.py` | Eventos en vivo para los navegadores y la bitácora |
| `simulacion/servidor_panel.py` | Servidor web: página, eventos, órdenes y consultas del dashboard |
| `pagina/panel.html` | La página (HTML, CSS y JavaScript, porque corre en el navegador) |

## Configuración

Variables de entorno opcionales:

| Variable | Por defecto | En la máquina virtual |
|---|---|---|
| `URL_API_OTZO` | `http://127.0.0.1:3000` | `http://10.0.2.2:3000` |
| `PUERTO_PANEL` | `3001` | `3001` |
| `DIRECCION_PANEL` | `127.0.0.1` | `0.0.0.0` |

La cantidad de bots (100) está en `CANTIDAD_DE_BOTS`, en `simulacion/configuracion.py`.
