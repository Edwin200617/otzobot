"""Configuracion del panel de bots. No hay secretos: los bots solo conocen la direccion de la API.

Variables de entorno (opcionales; en la maquina virtual las pone el servicio otzo-bots):
    URL_API_OTZO     direccion de la API REST (en la maquina virtual: http://10.0.2.2:3000)
    DIRECCION_PANEL  donde escucha el panel (en la maquina virtual: 0.0.0.0, para abrirlo desde la PC)
    PUERTO_PANEL     puerto del panel y del dashboard
"""
import os
from pathlib import Path

URL_API_OTZO = (os.getenv("URL_API_OTZO") or "http://127.0.0.1:3000").rstrip("/")
DIRECCION_PANEL = os.getenv("DIRECCION_PANEL") or "127.0.0.1"
PUERTO_PANEL = int(os.getenv("PUERTO_PANEL") or 3001)

CANTIDAD_DE_BOTS = 100
PAGINA_DEL_PANEL = Path(__file__).resolve().parent.parent / "pagina" / "panel.html"
