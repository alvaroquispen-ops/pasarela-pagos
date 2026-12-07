# Servicio de Comprobantes

Servicio gRPC que emite el número de comprobante de un pago. Puerto `50052`.

## Operación

`Emitir(pago_id, monto, moneda)` devuelve `numero_comprobante`, por ejemplo `B001-00000001`.

| Campo | Descripción |
|---|---|
| `pago_id` | Identificador del pago, obligatorio |
| `monto` | Mayor a 0 |
| `moneda` | `PEN` o `USD` |

## Datos del comprobante

El número se forma con la serie `B001` y un correlativo de 8 dígitos.

## Base de datos

SQLite en `comprobantes/comprobantes.db`. Se crea al iniciar el servicio. Tabla `comprobantes`:

| Columna | Tipo | Descripción |
|---|---|---|
| `correlativo` | INTEGER, clave primaria | Número secuencial |
| `pago_id` | TEXT, único | Pago al que pertenece |
| `monto_centimos` | INTEGER | Monto en céntimos |
| `moneda` | TEXT | `PEN` o `USD` |
| `emitido_en` | TEXT | Fecha y hora ISO 8601 |

## Idempotencia

Si llega otra vez el mismo `pago_id` con los mismos datos, se devuelve el mismo número, incluso tras reiniciar el servicio.

## Errores

| Código gRPC | Caso | HTTP en la API |
|---|---|---|
| `INVALID_ARGUMENT` | Datos inválidos | 400 |
| `ALREADY_EXISTS` | Mismo `pago_id` con otros datos | 409 |

## Ejecución y fallos

Desde la raíz del proyecto: `python comprobantes/server.py`

- **Servicio caído:** detener el proceso.
- **Servicio lento:** en Windows (CMD), `set COMPROBANTES_DEMORA=5` antes de iniciarlo. Para quitarlo, `set COMPROBANTES_DEMORA=`.
