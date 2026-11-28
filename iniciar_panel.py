"""Arranca el panel de bots y el dashboard: python iniciar_panel.py

No necesita instalar nada: solo usa la biblioteca estandar de Python.
"""
import signal
import sys
import threading

from simulacion.bots import BOTS, apagar_todos
from simulacion.configuracion import DIRECCION_PANEL, PUERTO_PANEL, URL_API_OTZO
from simulacion.monitoreo_api import iniciar_monitoreo
from simulacion.servidor_panel import crear_servidor


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    servidor = crear_servidor(DIRECCION_PANEL, PUERTO_PANEL)
    # systemd detiene el servicio con SIGTERM: se cierra igual que con Ctrl+C.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=servidor.shutdown).start())
    print(f"Panel de bots:  http://localhost:{PUERTO_PANEL}")
    print(f"Dashboard:      http://localhost:{PUERTO_PANEL}/dashboard")
    print(f"Los {len(BOTS)} bots consumen la API REST de Otzo en {URL_API_OTZO}.", flush=True)
    iniciar_monitoreo()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Al cerrar, los bots avisan a la API que dejan de ser usuarios activos.
        apagar_todos()
        servidor.server_close()


if __name__ == "__main__":
    main()
