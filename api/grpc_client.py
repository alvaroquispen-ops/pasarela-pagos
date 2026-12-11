"""Cliente gRPC de la API hacia los servicios internos (Rol 4).

Expone dos funciones, con timeouts y reintentos:

    autorizar_pago(monto, moneda, cliente_id) -> bool
    emitir_comprobante(pago_id, monto, moneda) -> str

Política (detalle y justificación en docs/resiliencia.md):
- Cada intento tiene un timeout propio (deadline gRPC).
- Solo se reintentan los errores transitorios: UNAVAILABLE y DEADLINE_EXCEEDED.
- Entre intentos se espera con backoff exponencial y jitter.
- Si se agotan los intentos, o el error no es reintentable, se vuelve a lanzar el
  grpc.RpcError original, para que api/errors.py (grpc_a_http) lo convierta en
  400 / 409 / 503 / 504.
"""
import logging
import os
import random
import sys
import threading
import time

import grpc

# Los módulos generados por protoc (pagos_pb2*.py) están en la raíz del repositorio,
# pero la API se ejecuta desde api/ ("cd api; uvicorn main:app"), así que se agrega la raíz.
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import pagos_pb2  # noqa: E402
import pagos_pb2_grpc  # noqa: E402

log = logging.getLogger("grpc_client")

# --- Configuración (se puede ajustar por variables de entorno) ----------------
DIR_AUTORIZACION = os.getenv("AUTH_DIRECCION", "localhost:50051")
DIR_COMPROBANTES = os.getenv("COMPROBANTES_DIRECCION", "localhost:50052")

# Timeout por intento, en segundos. La latencia normal de Autorización es 50-300 ms
# y "cliente_lento" tarda 5 s, así que 2 s corta al lento sin cortar al normal.
TIMEOUT_AUTORIZACION_S = float(os.getenv("TIMEOUT_AUTORIZACION_S", "2"))
TIMEOUT_COMPROBANTES_S = float(os.getenv("TIMEOUT_COMPROBANTES_S", "2"))

MAX_INTENTOS = int(os.getenv("GRPC_MAX_INTENTOS", "3"))  # 1 intento + 2 reintentos
BACKOFF_BASE_S = float(os.getenv("GRPC_BACKOFF_BASE_S", "0.2"))
BACKOFF_FACTOR = 2.0
BACKOFF_MAX_S = float(os.getenv("GRPC_BACKOFF_MAX_S", "2"))

# Errores transitorios: tiene sentido volver a intentar. Los demás (INVALID_ARGUMENT,
# ALREADY_EXISTS, NOT_FOUND...) fallarían igual, así que no se reintentan.
CODIGOS_REINTENTABLES = {
    grpc.StatusCode.UNAVAILABLE,
    grpc.StatusCode.DEADLINE_EXCEEDED,
}

# --- Canales y stubs (uno por servicio, reutilizados entre peticiones) --------
_lock = threading.Lock()
_stubs = {}


def _stub(clave, direccion, clase_stub):
    """Crea el canal la primera vez y lo reutiliza. Los canales gRPC son thread-safe."""
    with _lock:
        if clave not in _stubs:
            _stubs[clave] = clase_stub(grpc.insecure_channel(direccion))
        return _stubs[clave]


def _stub_autorizacion():
    return _stub("auth", DIR_AUTORIZACION, pagos_pb2_grpc.ServicioAutorizacionStub)


def _stub_comprobantes():
    return _stub("comp", DIR_COMPROBANTES, pagos_pb2_grpc.ServicioComprobantesStub)


# --- Reintentos ---------------------------------------------------------------
def _espera_backoff(reintento):
    """Espera antes del reintento n (1, 2, ...): exponencial, con tope y jitter.

    Base 0.2 s -> ~0.2 s, ~0.4 s, ~0.8 s... (tope 2 s). Jitter "equal": entre 50 % y
    100 % del valor, para que varios clientes no reintenten todos en el mismo instante.
    """
    tope = min(BACKOFF_MAX_S, BACKOFF_BASE_S * (BACKOFF_FACTOR ** (reintento - 1)))
    return tope * random.uniform(0.5, 1.0)


def _con_reintentos(nombre, llamada, timeout_s, dormir=time.sleep):
    """Ejecuta llamada(timeout) hasta MAX_INTENTOS veces ante errores transitorios."""
    for intento in range(1, MAX_INTENTOS + 1):
        inicio = time.monotonic()
        try:
            return llamada(timeout_s)
        except grpc.RpcError as error:
            codigo = error.code()
            duracion = time.monotonic() - inicio
            if codigo not in CODIGOS_REINTENTABLES:
                log.warning("%s: error no reintentable %s (intento %d)", nombre, codigo.name, intento)
                raise
            if intento == MAX_INTENTOS:
                log.error(
                    "%s: se agotaron los %d intentos, último error %s",
                    nombre, MAX_INTENTOS, codigo.name,
                )
                raise
            espera = _espera_backoff(intento)
            log.warning(
                "%s: intento %d/%d falló con %s tras %.2f s; reintentando en %.2f s",
                nombre, intento, MAX_INTENTOS, codigo.name, duracion, espera,
            )
            dormir(espera)


# --- API pública --------------------------------------------------------------
def autorizar_pago(monto: float, moneda: str, cliente_id: str) -> bool:
    """Pide autorización del cobro. True = aprobado, False = rechazado por negocio.

    Lanza grpc.RpcError si hay un error técnico (datos inválidos, servicio caído o
    demasiado lento tras los reintentos).
    """
    solicitud = pagos_pb2.AutorizarRequest(monto=monto, moneda=moneda, cliente_id=cliente_id)
    respuesta = _con_reintentos(
        "Autorizar",
        lambda t: _stub_autorizacion().Autorizar(solicitud, timeout=t),
        TIMEOUT_AUTORIZACION_S,
    )
    return respuesta.aprobado


def emitir_comprobante(pago_id: str, monto: float, moneda: str) -> str:
    """Emite el comprobante de un pago aprobado y devuelve su número (ej. "B001-00000123").

    Reintentar es seguro: el servicio es idempotente por pago_id y devuelve el mismo número.
    Lanza grpc.RpcError si hay un error técnico.
    """
    solicitud = pagos_pb2.EmitirRequest(pago_id=pago_id, monto=monto, moneda=moneda)
    respuesta = _con_reintentos(
        "Emitir",
        lambda t: _stub_comprobantes().Emitir(solicitud, timeout=t),
        TIMEOUT_COMPROBANTES_S,
    )
    return respuesta.numero_comprobante
