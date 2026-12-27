"""Una sola marca ficticia, sin entregas ni cola de trabajo."""

import time
import uuid

from django.db import connection


INTERVALO = 5


def preparar_tabla():
    with connection.cursor() as cursor:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ensayo_t006 (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                marca TEXT NOT NULL,
                instante BIGINT NOT NULL
            )
        """)


def registrar():
    marca = uuid.uuid4().hex
    with connection.cursor() as cursor:
        cursor.execute("""
            INSERT INTO ensayo_t006 (id, marca, instante) VALUES (1, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                marca = excluded.marca, instante = excluded.instante
        """, [marca, int(time.time())])
    return marca


def reciente():
    with connection.cursor() as cursor:
        cursor.execute("SELECT marca, instante FROM ensayo_t006 WHERE id = 1")
        fila = cursor.fetchone()
    if fila and 0 <= time.time() - fila[1] < 3 * INTERVALO:
        return fila[0]
    return None
