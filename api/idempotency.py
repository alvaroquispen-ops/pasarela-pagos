"""Idempotencia de pagos REST (Rol 5). Almacenamiento en memoria de la API."""
import hashlib
import json
import uuid
from copy import deepcopy
from threading import RLock

from fastapi import HTTPException

_registros = {}
_guard = RLock()
# Bloqueos por grupos de claves: la misma clave siempre usa el mismo bloqueo.
_bloqueos = [RLock() for _ in range(64)]


def _validar_clave(key: str) -> None:
    if not key or not key.strip():
        raise HTTPException(status_code=400, detail="Idempotency-Key vacía")


def _huella(datos: dict) -> str:
    try:
        canonico = json.dumps(datos, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Datos inválidos para idempotencia") from exc
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def bloquear_clave(key: str):
    """Usar con 'with' para proteger todo el procesamiento de una solicitud."""
    _validar_clave(key)
    return _bloqueos[hash(key) % len(_bloqueos)]


def _buscar(key: str, datos: dict):
    _validar_clave(key)
    huella = _huella(datos)
    registro = _registros.get(key)
    if registro is not None and registro["huella"] != huella:
        raise HTTPException(status_code=409, detail="Idempotency-Key ya utilizada con otros datos")
    return registro, huella


def revisar_idempotencia(key: str, datos: dict) -> dict | None:
    """Devuelve la respuesta original, None si falta terminar, o HTTP 409."""
    with _guard:
        registro, _ = _buscar(key, datos)
        return deepcopy(registro["respuesta"]) if registro else None


def reservar_pago(key: str, datos: dict) -> dict:
    """Reserva un identificador estable y recupera el avance de un pago."""
    with _guard:
        registro, huella = _buscar(key, datos)
        if registro is None:
            registro = {"huella": huella, "pago_id": str(uuid.uuid4()),
                        "autorizado": None, "respuesta": None}
            _registros[key] = registro
        return deepcopy(registro)


def guardar_autorizacion(key: str, datos: dict, autorizado: bool) -> None:
    """Registra el resultado de Autorización antes de solicitar el comprobante."""
    with _guard:
        registro, _ = _buscar(key, datos)
        if registro is None:
            raise RuntimeError("El pago debe reservarse primero")
        registro["autorizado"] = autorizado


def guardar_idempotencia(key: str, datos: dict, respuesta: dict) -> None:
    """Guarda la respuesta final sin sobrescribir una respuesta ya registrada."""
    with _guard:
        registro, huella = _buscar(key, datos)
        if registro is None:
            registro = {"huella": huella, "pago_id": respuesta.get("id"),
                        "autorizado": None, "respuesta": None}
            _registros[key] = registro
        if registro["respuesta"] is None:
            registro["respuesta"] = deepcopy(respuesta)
