"""Una cola por cluster: en cada cluster trabaja un solo bot a la vez.

Un bot se forma en la cola del cluster que le asigno la API y espera su turno.
Cuando le toca, hace su ciclo completo (leer, decidir, escribir) y al terminar
pasa el turno al siguiente. Como nadie mas toca ese catalogo mientras tanto, dos
bots no pueden pisarse (no hay conflictos de version).

Mientras espera, el bot avisa a la API cada pocos segundos que sigue presente;
asi sigue contando como usuario activo y conserva su lugar en el cluster.
"""
import threading
from collections import deque

SEGUNDOS_ENTRE_AVISOS_DE_PRESENCIA = 5


class ColaDeCluster:
    """Fila en orden de llegada: el primero que llega es el primero que trabaja."""

    def __init__(self):
        self._fila = deque()
        self._turno = threading.Condition()

    def formarse(self, bot):
        with self._turno:
            self._fila.append(bot)

    def salir(self, bot):
        """El bot termino su ciclo (o dejo de esperar): le toca al siguiente."""
        with self._turno:
            if bot in self._fila:
                self._fila.remove(bot)
            self._turno.notify_all()

    def esperar_turno(self, bot, sigue_en_este_cluster):
        """Espera hasta ser el primero de la fila.

        Cada 5 segundos llama a `sigue_en_este_cluster()`, que avisa a la API que el bot
        sigue presente y dice si debe seguir esperando aqui. Devuelve True cuando le toca,
        o False si debe dejar esta fila (se apago o la API lo movio de cluster).
        """
        while True:
            with self._turno:
                if self._fila[0] is bot:
                    return True
                self._turno.wait(SEGUNDOS_ENTRE_AVISOS_DE_PRESENCIA)
                if self._fila[0] is bot:
                    return True
            if not sigue_en_este_cluster():
                self.salir(bot)
                return False

    def lugar_de(self, bot):
        with self._turno:
            return list(self._fila).index(bot) + 1 if bot in self._fila else None


COLAS = {}  # numero de cluster -> ColaDeCluster
_candado_de_colas = threading.Lock()


def cola_del_cluster(id_cluster):
    with _candado_de_colas:
        return COLAS.setdefault(id_cluster, ColaDeCluster())
