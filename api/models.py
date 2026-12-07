from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class PagoRequest(BaseModel):
    monto: float = Field(..., gt=0, description="Monto a cobrar, mayor a 0")
    moneda: str = Field(..., pattern="^(PEN|USD)$")
    cliente_id: str = Field(..., min_length=1)
    descripcion: Optional[str] = None


class PagoResponse(BaseModel):
    id: str
    estado: str  # APROBADO o RECHAZADO
    monto: float
    moneda: str
    cliente_id: str
    numero_comprobante: Optional[str] = None
    fecha: datetime
