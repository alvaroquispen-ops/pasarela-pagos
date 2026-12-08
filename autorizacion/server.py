"""Servicio gRPC de Autorización (puerto 50051).

Simula un procesador de pagos: aprueba o rechaza cobros según reglas simples,
con latencia artificial y fallos configurables para probar timeouts y reintentos.

Ejecutar desde la raíz del repositorio:
    python autorizacion/server.py
"""
import logging
import os
import random
import sys
import time
import uuid
from concurrent import futures

import grpc

# Los módulos generados por protoc (pagos_pb2*.py) están en la raíz del repositorio.
# Al ejecutar "python autorizacion/server.py", Python solo ve la carpeta autorizacion/,
# por eso se agrega la raíz al path.
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import pagos_pb2  # noqa: E402
import pagos_pb2_grpc  # noqa: E402

PUERTO = int(os.getenv("AUTH_PUERTO", "50051"))

# --- Reglas de negocio -------------------------------------------------------
MONEDAS_VALIDAS = {"PEN", "USD"}
LIMITE_POR_MONEDA = {"PEN": 5000.0, "USD": 1500.0}

# --- Simulación de latencia y fallos -----------------------------------------
LATENCIA_MIN_MS = int(os.getenv("AUTH_LATENCIA_MIN_MS", "50"))
LATENCIA_MAX_MS = int(os.getenv("AUTH_LATENCIA_MAX_MS", "300"))
PROB_FALLO = float(os.getenv("AUTH_PROB_FALLO", "0"))  # 0.0 a 1.0 (fallo aleatorio)

# Clientes especiales para probar escenarios de forma determinista (Postman).
CLIENTE_BLOQUEADO = "cliente_bloqueado"  # -> rechazado
CLIENTE_LENTO = "cliente_lento"          # -> responde tras LATENCIA_LENTA_S segundos
CLIENTE_CAIDO = "cliente_caido"          # -> UNAVAILABLE
LATENCIA_LENTA_S = float(os.getenv("AUTH_LATENCIA_LENTA_S", "5"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [autorizacion] %(message)s")
log = logging.getLogger("autorizacion")


class ServicioAutorizacion(pagos_pb2_grpc.ServicioAutorizacionServicer):
    def Autorizar(self, request, context):
        log.info(
            "Autorizar monto=%s moneda=%s cliente_id=%s",
            request.monto, request.moneda, request.cliente_id,
        )

        # 1) Validación del contrato: error técnico, no rechazo de negocio.
        if request.monto <= 0:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "El monto debe ser mayor que 0")
        if request.moneda not in MONEDAS_VALIDAS:
            context.abort(
                grpc.StatusCode.INVALID_ARGUMENT,
                f"Moneda no soportada: {request.moneda!r}. Use PEN o USD",
            )
        if not request.cliente_id.strip():
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "cliente_id es obligatorio")

        # 2) Fallos simulados.
        if request.cliente_id == CLIENTE_CAIDO or random.random() < PROB_FALLO:
            log.warning("Fallo simulado: UNAVAILABLE")
            context.abort(grpc.StatusCode.UNAVAILABLE, "Servicio de autorización no disponible")

        # 3) Latencia simulada.
        if request.cliente_id == CLIENTE_LENTO:
            time.sleep(LATENCIA_LENTA_S)
        else:
            time.sleep(random.uniform(LATENCIA_MIN_MS, LATENCIA_MAX_MS) / 1000)

        # 4) Reglas de aprobación: rechazos de negocio.
        if request.cliente_id == CLIENTE_BLOQUEADO:
            return pagos_pb2.AutorizarResponse(
                aprobado=False, codigo_autorizacion="", motivo="CLIENTE_BLOQUEADO"
            )
        if request.monto > LIMITE_POR_MONEDA[request.moneda]:
            return pagos_pb2.AutorizarResponse(
                aprobado=False, codigo_autorizacion="", motivo="LIMITE_EXCEDIDO"
            )

        # 5) Aprobado.
        return pagos_pb2.AutorizarResponse(
            aprobado=True,
            codigo_autorizacion=f"AUT-{uuid.uuid4().hex[:8].upper()}",
            motivo="OK",
        )


def servir():
    servidor = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    pagos_pb2_grpc.add_ServicioAutorizacionServicer_to_server(ServicioAutorizacion(), servidor)
    servidor.add_insecure_port(f"[::]:{PUERTO}")
    servidor.start()
    log.info("Servicio de Autorización escuchando en el puerto %s", PUERTO)
    try:
        servidor.wait_for_termination()
    except KeyboardInterrupt:
        log.info("Deteniendo servicio...")
        servidor.stop(grace=2)


if __name__ == "__main__":
    servir()
