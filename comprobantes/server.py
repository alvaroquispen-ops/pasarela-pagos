"""Servicio de Comprobantes (gRPC, puerto 50052).

Emite números correlativos (B001-00000001, ...) y los guarda en SQLite.
Es idempotente por pago_id: no emite dos comprobantes para el mismo pago.

Ejecutar desde la raíz del proyecto:
    python comprobantes/server.py

Para simular un servicio lento, definir COMPROBANTES_DEMORA (segundos).
"""
import os
import sqlite3
import sys
import threading
import time
from concurrent import futures
from contextlib import closing
from datetime import datetime
from pathlib import Path

import grpc

# Los archivos generados desde el .proto están en la raíz del proyecto
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pagos_pb2
import pagos_pb2_grpc

PUERTO = 50052
SERIE = "B001"
RUTA_BD = Path(__file__).resolve().parent / "comprobantes.db"
MONEDAS = {"PEN", "USD"}


def conectar():
    return sqlite3.connect(RUTA_BD)


def crear_tabla():
    with closing(conectar()) as bd, bd:
        bd.execute("""
            CREATE TABLE IF NOT EXISTS comprobantes (
                correlativo    INTEGER PRIMARY KEY AUTOINCREMENT,
                pago_id        TEXT    NOT NULL UNIQUE,
                monto_centimos INTEGER NOT NULL,
                moneda         TEXT    NOT NULL,
                emitido_en     TEXT    NOT NULL
            )
        """)


class Comprobantes(pagos_pb2_grpc.ServicioComprobantesServicer):
    def __init__(self):
        self._lock = threading.Lock()
        crear_tabla()

    def Emitir(self, request, context):
        if not request.pago_id:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "pago_id es obligatorio")
        monto_centimos = round(request.monto * 100)
        if monto_centimos <= 0:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "monto debe ser mayor a 0")
        if request.moneda not in MONEDAS:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "moneda debe ser PEN o USD")

        demora = float(os.getenv("COMPROBANTES_DEMORA", "0"))
        if demora > 0:
            time.sleep(demora)
            if not context.is_active():
                print(f"[comprobantes] el cliente ya no espera: {request.pago_id} no se emite")
                return pagos_pb2.EmitirResponse()

        with self._lock, closing(conectar()) as bd, bd:
            consulta = ("SELECT correlativo, monto_centimos, moneda "
                        "FROM comprobantes WHERE pago_id = ?")
            fila = bd.execute(consulta, (request.pago_id,)).fetchone()
            if fila is None:
                cursor = bd.execute(
                    "INSERT INTO comprobantes (pago_id, monto_centimos, moneda, emitido_en) "
                    "VALUES (?, ?, ?, ?)",
                    (request.pago_id, monto_centimos, request.moneda,
                     datetime.now().isoformat(timespec="seconds")),
                )
                correlativo = cursor.lastrowid
            else:
                correlativo = fila[0]
                if (fila[1], fila[2]) != (monto_centimos, request.moneda):
                    context.abort(grpc.StatusCode.ALREADY_EXISTS,
                                  "pago_id ya usado con otros datos")

        numero = f"{SERIE}-{correlativo:08d}"
        print(f"[comprobantes] {request.pago_id} -> {numero}")
        return pagos_pb2.EmitirResponse(numero_comprobante=numero)


def servir():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    pagos_pb2_grpc.add_ServicioComprobantesServicer_to_server(Comprobantes(), server)
    server.add_insecure_port(f"[::]:{PUERTO}")
    server.start()
    print(f"[comprobantes] escuchando en el puerto {PUERTO}")
    server.wait_for_termination()


if __name__ == "__main__":
    servir()
