# Idempotencia de pagos

- Responsable: Rol 5
- Código: [api/idempotency.py](../api/idempotency.py)
- Integración: [api/main.py](../api/main.py)
- Pruebas: [tests/test_idempotency.py](../tests/test_idempotency.py)

## 1. Problema y objetivo

En PagaFácil Perú, un cliente puede repetir un POST /pagos por una pérdida de conexión, un timeout o un doble clic. La idempotencia permite reconocer la misma operación lógica y recuperar su resultado sin repetir la autorización ni emitir otro comprobante dentro del alcance del prototipo.

## 2. Clave de idempotencia

El cliente envía la cabecera HTTP `Idempotency-Key` con una clave única por operación (por ejemplo, un UUID). Debe reutilizar exactamente esa clave al reintentar el mismo pago. Para un pago nuevo debe generar una clave nueva.

| Caso | Resultado HTTP |
|---|---|
| Clave nueva y datos válidos, operación finalizada | 201, nueva respuesta |
| Misma clave y mismos datos, operación finalizada | 201, respuesta original (mismo ID, fecha y comprobante) |
| Misma clave y mismos datos, operación pendiente | Reanuda el flujo; 201 al finalizar o error técnico correspondiente |
| Misma clave y datos distintos | 409 Conflict |
| Clave ausente o vacía | 400 Bad Request |
| Clave distinta, mismos datos | Nueva operación |

## 3. Almacenamiento y comparación

El módulo conserva un diccionario en memoria de la API, indexado por la clave. Cada registro guarda:

| Campo | Descripción |
|---|---|
| huella | SHA-256 del JSON canónico de la solicitud validada |
| pago_id | UUID asignado al reservar el pago, estable en los reintentos |
| autorizado | None si está pendiente, True si fue aprobado y False si fue rechazado |
| respuesta | None hasta finalizar; después contiene la respuesta JSON original |

La huella incluye monto, moneda, cliente_id y descripcion. Se genera a partir del modelo validado, ordenando sus campos y eliminando espacios de formato, por lo que el orden de propiedades JSON no afecta la comparación. No es un mecanismo de autenticación ni cifrado.

## 4. Funciones

- `revisar_idempotencia(key, datos) -> dict | None`: recupera una copia de la respuesta final; devuelve None si la clave es nueva o el pago sigue pendiente; lanza HTTPException 409 si los datos son diferentes.
- `guardar_idempotencia(key, datos, respuesta)`: registra la respuesta final y no sobrescribe una respuesta existente. También comprueba que la clave corresponde a los mismos datos.
- `reservar_pago(key, datos)`: reserva un ID y recupera el avance.
- `guardar_autorizacion(key, datos, autorizado)`: registra la decisión antes de llamar a Comprobantes.
- `bloquear_clave(key)`: protege el flujo completo con un bloqueo compartido por la misma clave. Los 64 bloqueos por grupos de claves evitan crear un bloqueo por cada pago; claves distintas pueden coincidir en un grupo y esperar entre sí.

## 5. Integración con REST y gRPC

1. FastAPI valida el cuerpo y la cabecera.
2. Se obtiene el bloqueo y se consulta la idempotencia.
3. Si hay respuesta previa se devuelve inmediatamente; si hay conflicto se responde 409.
4. Se reserva o recupera el ID del pago. Solo si no hay decisión previa se llama a Autorización mediante el cliente del Rol 4.
5. Si se aprueba, se llama a Comprobantes con el mismo pago_id. Si se rechaza, no se emite comprobante.
6. Si ocurre un error gRPC, se traduce a HTTP usando api/errors.py, conservando el avance. Si todo termina, se guarda el pago y su respuesta final.

Si Comprobantes falla después de una autorización exitosa, la misma clave y datos permiten continuar únicamente con la emisión. El mismo pago_id permite aprovechar la idempotencia de Comprobantes. Si Autorización falla sin resultado, se vuelve a intentar: en este prototipo el servicio de autorización es simulado y no realiza cargos reales.

## 6. Demostración en Postman

Primero ejecutar los tres servicios según el README. Enviar POST http://localhost:8000/pagos con las cabeceras:

    Content-Type: application/json
    Idempotency-Key: demo-rol5-001

Cuerpo:

```json
{
  "monto": 100,
  "moneda": "PEN",
  "cliente_id": "cli_001"
}
```

- Primera petición: 201, estado APROBADO si los servicios funcionan normalmente.
- Repetir exactamente: 201 y comparar ID, fecha y comprobante; deben coincidir.
- Cambiar monto a 200 con la misma clave: 409, con detalle "Idempotency-Key ya utilizada con otros datos".
- Cambiar la clave: se obtiene un pago nuevo.
- GET /pagos/{id}: 200 con el pago original.
- Para mostrar recuperación, usar una clave nueva, detener Comprobantes y enviar el pago. Tras 503, levantar Comprobantes y repetir con la misma clave y cuerpo. Debe finalizar sin volver a autorizar (verificable con logs o las pruebas automatizadas).

Los escenarios presuponen que se usan claves nuevas al iniciar cada demostración y que la API no se reinicia entre peticiones.

## 7. Pruebas automatizadas

Desde la raíz, con las dependencias del proyecto instaladas y Python 3.10 o superior:

```bash
python -m pytest -q tests/test_idempotency.py
```

Se cubren nueve escenarios: funciones públicas, repetición idéntica, conflicto 409, clave nueva, clave vacía, concurrencia, recuperación de comprobante, rechazo de negocio y reintento tras error de autorización. Se simulan las llamadas gRPC; estas pruebas no sustituyen la prueba de los servicios reales.

## 8. Límites y mejoras

Se eligió memoria para mantener coherencia con el almacenamiento temporal PAGOS y el alcance local del curso. Usar una sola instancia de la API: los registros se pierden al reiniciar y no se comparten entre workers o réplicas. No hay expiración automática de claves. En producción se necesita almacenamiento persistente y compartido, restricciones únicas, control de concurrencia distribuido, claves asociadas al comercio autenticado y una estrategia de retención. La garantía de no duplicar cobros reales requiere también idempotencia en el procesador de autorización, especialmente ante una respuesta perdida; el contrato gRPC actual no permite transmitir esa clave. No se afirma una garantía de exactamente una vez frente a reinicios o fallos distribuidos.
