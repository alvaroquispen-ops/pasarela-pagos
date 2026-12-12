from datetime import datetime

import grpc
from fastapi import FastAPI, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from models import PagoRequest, PagoResponse
from errors import grpc_a_http
from grpc_client import autorizar_pago, emitir_comprobante
from idempotency import (
    bloquear_clave, revisar_idempotencia, reservar_pago,
    guardar_autorizacion, guardar_idempotencia,
)

app = FastAPI(title="Pasarela de Pagos y Cobros")

# Almacenamiento temporal en memoria de la API.
PAGOS = {}


# Convierte los errores de validación de FastAPI (422) en 400
@app.exception_handler(RequestValidationError)
async def validacion_handler(request, exc):
    return JSONResponse(
        status_code=400,
        content={"detail": "Datos inválidos", "errores": jsonable_encoder(exc.errors())},
    )


@app.post("/pagos", response_model=PagoResponse, status_code=201)
def crear_pago(pago: PagoRequest, idempotency_key: str = Header(...)):
    datos = jsonable_encoder(pago)
    with bloquear_clave(idempotency_key):
        anterior = revisar_idempotencia(idempotency_key, datos)
        if anterior is not None:
            return anterior

        registro = reservar_pago(idempotency_key, datos)
        pago_id = registro["pago_id"]
        aprobado = registro["autorizado"]
        try:
            if aprobado is None:
                aprobado = autorizar_pago(pago.monto, pago.moneda, pago.cliente_id)
                guardar_autorizacion(idempotency_key, datos, aprobado)
            comprobante = None
            if aprobado:
                comprobante = emitir_comprobante(pago_id, pago.monto, pago.moneda)
        except grpc.RpcError as error:
            # Conserva el avance para reanudar con la misma clave.
            raise grpc_a_http(error) from error

        resultado = PagoResponse(
            id=pago_id,
            estado="APROBADO" if aprobado else "RECHAZADO",
            monto=pago.monto,
            moneda=pago.moneda,
            cliente_id=pago.cliente_id,
            numero_comprobante=comprobante,
            fecha=datetime.now(),
        )
        PAGOS[pago_id] = resultado
        guardar_idempotencia(idempotency_key, datos, jsonable_encoder(resultado))
        return resultado


@app.get("/pagos/{pago_id}", response_model=PagoResponse)
def obtener_pago(pago_id: str):
    pago = PAGOS.get(pago_id)
    if pago is None:
        raise HTTPException(status_code=404, detail="Pago no encontrado")
    return pago
