"""Servicio gRPC de Autorización (puerto 50051).

Simula un procesador de pagos: aprueba o rechaza cobros según reglas simples,
con latencia artificial y fallos configurables para probar timeouts y reintentos.

Idempotencia: si la solicitud trae operation_id, el resultado se guarda en memoria.
Repetir la llamada con el mismo operation_id devuelve el resultado original y NO
vuelve a cobrar (un cobro = un código de autorización).

Ejecutar desde la raíz del repositorio:
    python autorizacion/server.py
"""
import logging
import os
import random
import sys
import threading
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
CLIENTE_LENTO = "cliente_lento"          # -> demora LATENCIA_LENTA_S antes de decidir
CLIENTE_CAIDO = "cliente_caido"          # -> UNAVAILABLE
CLIENTE_PERDIDA = "cliente_perdida"      # -> cobra y guarda, pero la respuesta "se pierde"
LATENCIA_LENTA_S = float(os.getenv("AUTH_LATENCIA_LENTA_S", "5"))
# Cuántas respuestas seguidas se pierden por operation_id con cliente_perdida.
# Por defecto 3 = los intentos del cliente gRPC: la API responde 504 y el reintento
# de la API recupera el resultado guardado, sin cobrar de nuevo.
PERDIDAS = int(os.getenv("AUTH_PERDIDAS", "3"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [autorizacion] %(message)s")
log = logging.getLogger("autorizacion")


class ServicioAutorizacion(pagos_pb2_grpc.ServicioAutorizacionServicer):
    def __init__(self):
        self._lock = threading.Lock()
        self._resultados = {}  # operation_id -> AutorizarResponse (se pierde al reiniciar)
        self._llamadas = {}    # operation_id -> cantidad de llamadas recibidas

    def Autorizar(self, request, context):
        log.info(
            "Autorizar monto=%s moneda=%s cliente_id=%s operation_id=%s",
            request.monto, request.moneda, request.cliente_id, request.operation_id or "-",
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

        # 2) Idempotencia: ¿ya se procesó esta operación?
        op = request.operation_id
        previo = None
        llamada_n = 1
        if op:
            with self._lock:
                llamada_n = self._llamadas.get(op, 0) + 1
                self._llamadas[op] = llamada_n
                previo = self._resultados.get(op)

        if previo is not None:
            log.info("operation_id %s REPETIDO: se devuelve el resultado guardado, NO se cobra", op)
            respuesta = previo
        else:
            respuesta = self._procesar(request, context)
            if op:
                with self._lock:
                    # Si dos llamadas con la misma operación llegaron a la vez, gana la primera.
                    respuesta = self._resultados.setdefault(op, respuesta)

        # 3) Respuesta perdida: el cobro YA quedó guardado, pero el cliente no la recibe a tiempo.
        if request.cliente_id == CLIENTE_PERDIDA and llamada_n <= PERDIDAS:
            log.warning("Respuesta perdida simulada (llamada %d/%d)", llamada_n, PERDIDAS)
            time.sleep(LATENCIA_LENTA_S)

        return respuesta

    def _procesar(self, request, context):
        """Aplica fallos simulados, latencia y reglas de aprobación (el 'cobro')."""
        # Fallos simulados.
        if request.cliente_id == CLIENTE_CAIDO or random.random() < PROB_FALLO:
            log.warning("Fallo simulado: UNAVAILABLE")
            context.abort(grpc.StatusCode.UNAVAILABLE, "Servicio de autorización no disponible")

        # Latencia simulada.
        if request.cliente_id == CLIENTE_LENTO:
            time.sleep(LATENCIA_LENTA_S)
        else:
            time.sleep(random.uniform(LATENCIA_MIN_MS, LATENCIA_MAX_MS) / 1000)

        # Reglas de aprobación: rechazos de negocio.
        if request.cliente_id == CLIENTE_BLOQUEADO:
            return pagos_pb2.AutorizarResponse(
                aprobado=False, codigo_autorizacion="", motivo="CLIENTE_BLOQUEADO"
            )
        if request.monto > LIMITE_POR_MONEDA[request.moneda]:
            return pagos_pb2.AutorizarResponse(
                aprobado=False, codigo_autorizacion="", motivo="LIMITE_EXCEDIDO"
            )

        # Aprobado.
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