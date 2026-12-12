"""Pruebas del Rol 5 sin levantar los servicios gRPC."""
import importlib.util
import sys
import time
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import grpc
import pytest
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from idempotency import revisar_idempotencia, guardar_idempotencia
from models import PagoRequest

# Se carga la API con un cliente simulado: no requiere generar el .proto.
cliente = types.ModuleType("grpc_client")
cliente.autorizar_pago = Mock(return_value=True)
cliente.emitir_comprobante = Mock(return_value="B001-00000001")
with patch.dict(sys.modules, {"grpc_client": cliente}):
    spec = importlib.util.spec_from_file_location("api_rol5_test", Path(__file__).resolve().parents[1] / "api/main.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)


@pytest.fixture(autouse=True)
def servicios():
    cliente.autorizar_pago.reset_mock(return_value=True, side_effect=True)
    cliente.autorizar_pago.return_value = True
    cliente.emitir_comprobante.reset_mock(return_value=True, side_effect=True)
    cliente.emitir_comprobante.return_value = "B001-00000001"


def clave():
    return str(uuid.uuid4())


def pago(monto=100):
    return PagoRequest(monto=monto, moneda="PEN", cliente_id="cli_001")


def test_funciones_publicas_y_orden_de_campos():
    key = clave()
    datos = {"monto": 100, "moneda": "PEN"}
    assert revisar_idempotencia(key, datos) is None
    guardar_idempotencia(key, datos, {"id": "original"})
    respuesta = revisar_idempotencia(key, {"moneda": "PEN", "monto": 100})
    respuesta["id"] = "modificado"
    assert revisar_idempotencia(key, datos) == {"id": "original"}


def test_repeticion_no_vuelve_a_procesar():
    key = clave()
    primera = jsonable_encoder(api.crear_pago(pago(), key))
    segunda = jsonable_encoder(api.crear_pago(pago(), key))
    assert primera == segunda
    assert jsonable_encoder(api.obtener_pago(primera["id"])) == primera
    cliente.autorizar_pago.assert_called_once()
    cliente.emitir_comprobante.assert_called_once()


def test_conflicto_409():
    key = clave()
    api.crear_pago(pago(), key)
    with pytest.raises(HTTPException) as error:
        api.crear_pago(pago(200), key)
    assert error.value.status_code == 409
    cliente.autorizar_pago.assert_called_once()


def test_clave_nueva_crea_otro_pago():
    assert api.crear_pago(pago(), clave()).id != api.crear_pago(pago(), clave()).id
    assert cliente.autorizar_pago.call_count == 2


def test_clave_vacia_400():
    with pytest.raises(HTTPException) as error:
        api.crear_pago(pago(), " ")
    assert error.value.status_code == 400
    cliente.autorizar_pago.assert_not_called()


def test_solicitudes_concurrentes():
    key = clave()
    def autorizar(*args):
        time.sleep(0.03)
        return True
    cliente.autorizar_pago.side_effect = autorizar
    with ThreadPoolExecutor(max_workers=8) as pool:
        respuestas = list(pool.map(lambda _: jsonable_encoder(api.crear_pago(pago(), key)), range(8)))
    assert all(r == respuestas[0] for r in respuestas)
    cliente.autorizar_pago.assert_called_once()
    cliente.emitir_comprobante.assert_called_once()


class ServicioCaido(grpc.RpcError):
    def code(self):
        return grpc.StatusCode.UNAVAILABLE


def test_reanudar_comprobante_sin_reautorizar():
    key = clave()
    cliente.emitir_comprobante.side_effect = [ServicioCaido(), "B001-00000001"]
    with pytest.raises(HTTPException) as error:
        api.crear_pago(pago(), key)
    assert error.value.status_code == 503
    with pytest.raises(HTTPException) as conflicto:
        api.crear_pago(pago(200), key)
    assert conflicto.value.status_code == 409
    respuesta = api.crear_pago(pago(), key)
    cliente.autorizar_pago.assert_called_once()
    assert cliente.emitir_comprobante.call_count == 2
    assert all(c.args[0] == respuesta.id for c in cliente.emitir_comprobante.call_args_list)


def test_pago_rechazado_tambien_se_recupera():
    cliente.autorizar_pago.return_value = False
    key = clave()
    respuesta = jsonable_encoder(api.crear_pago(pago(), key))
    assert respuesta["estado"] == "RECHAZADO"
    assert respuesta["numero_comprobante"] is None
    assert jsonable_encoder(api.crear_pago(pago(), key)) == respuesta
    cliente.autorizar_pago.assert_called_once()
    cliente.emitir_comprobante.assert_not_called()


def test_error_autorizacion_permite_reintento():
    key = clave()
    cliente.autorizar_pago.side_effect = [ServicioCaido(), True]
    with pytest.raises(HTTPException) as error:
        api.crear_pago(pago(), key)
    assert error.value.status_code == 503
    cliente.emitir_comprobante.assert_not_called()
    assert api.crear_pago(pago(), key).estado == "APROBADO"
    assert cliente.autorizar_pago.call_count == 2
