import uuid
from datetime import datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from models import PagoRequest, PagoResponse

app = FastAPI(title="Pasarela de Pagos y Cobros")

# Almacenamiento temporal en memoria (el Rol 3 pondrá la persistencia real)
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
    # TODO Rol 5: revisar si la Idempotency-Key ya fue usada
    # TODO Rol 4: llamar a Autorización y Comprobantes por gRPC (con timeouts y reintentos)
    # Simulación temporal mientras no existen los servicios gRPC:
    pago_id = str(uuid.uuid4())
    resultado = PagoResponse(
        id=pago_id,
        estado="APROBADO",
        monto=pago.monto,
        moneda=pago.moneda,
        cliente_id=pago.cliente_id,
        numero_comprobante=f"COMP-{pago_id[:8].upper()}",
        fecha=datetime.now(),
    )
    PAGOS[pago_id] = resultado
    return resultado


@app.get("/pagos/{pago_id}", response_model=PagoResponse)
def obtener_pago(pago_id: str):
    pago = PAGOS.get(pago_id)
    if pago is None:
        raise HTTPException(status_code=404, detail="Pago no encontrado")
    return pago
