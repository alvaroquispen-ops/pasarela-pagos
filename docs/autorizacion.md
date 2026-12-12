# Servicio de Autorización

Servicio gRPC interno que decide si un cobro se **aprueba** o se **rechaza**. Escucha en el puerto **50051** y lo invoca únicamente la API REST (a través del cliente gRPC del Rol 4). Nunca se expone al cliente externo.

- Código: [`autorizacion/server.py`](../autorizacion/server.py)
- Contrato: [`proto/pagos.proto`](../proto/pagos.proto)
- Responsable: Rol 2

## 1. El contrato `.proto`

Es el **único** archivo `.proto` del proyecto. Lo mantiene el Rol 2 y los demás roles solo lo consumen, de modo que ambos servicios y la API comparten exactamente los mismos tipos.

```proto
service ServicioAutorizacion {
  rpc Autorizar(AutorizarRequest) returns (AutorizarResponse);
}

message AutorizarRequest {
  double monto = 1;
  string moneda = 2;
  string cliente_id = 3;
  string operation_id = 4;   // opcional: evita el doble cobro al reintentar
}

message AutorizarResponse {
  bool aprobado = 1;
  string codigo_autorizacion = 2;
  string motivo = 3;
}
```

También define `ServicioComprobantes.Emitir` (puerto 50052, implementado por el Rol 3) con `EmitirRequest { pago_id, monto, moneda }` y `EmitirResponse { numero_comprobante }`.

### Decisiones de diseño

| Decisión | Justificación |
|---|---|
| Numeración de campos fija (1, 2, 3) | En Protocol Buffers el número identifica al campo en el cable. Se pueden agregar campos nuevos con números nuevos sin romper a los clientes antiguos (evolución del contrato). |
| Rechazo de negocio dentro de la respuesta (`aprobado = false` + `motivo`) | Un cobro rechazado es un resultado válido del servicio, no una falla. Así la API puede responder 200 con el estado `RECHAZADO` sin tratarlo como excepción. |
| Errores técnicos con códigos de estado gRPC | `INVALID_ARGUMENT` para datos inválidos y `UNAVAILABLE` para servicio caído. El cliente decide si reintenta: `UNAVAILABLE` y `DEADLINE_EXCEEDED` son reintentables, `INVALID_ARGUMENT` no. |
| `operation_id` opcional (campo 4) | Permite que Autorización sea idempotente. Es un campo nuevo con número nuevo, así que los clientes que no lo envían siguen funcionando igual (compatibilidad hacia atrás). |
| `monto` como `double` | Coincide con la firma acordada `autorizar_pago(monto, moneda, cliente_id)`. En un sistema real se usaría un entero en céntimos para evitar errores de redondeo de punto flotante. |

### Generar el código Python

Desde la raíz del repositorio:

```
python -m grpc_tools.protoc -I proto --python_out=. --grpc_python_out=. proto/pagos.proto
```

Esto crea `pagos_pb2.py` y `pagos_pb2_grpc.py` en la raíz.

## 2. Reglas de aprobación

El servicio evalúa en este orden:

| Orden | Regla | Resultado |
|---|---|---|
| 1 | `monto <= 0` | Error gRPC `INVALID_ARGUMENT` |
| 2 | `moneda` distinta de `PEN` o `USD` | Error gRPC `INVALID_ARGUMENT` |
| 3 | `cliente_id` vacío | Error gRPC `INVALID_ARGUMENT` |
| 4 | Cliente `cliente_bloqueado` | `aprobado = false`, motivo `CLIENTE_BLOQUEADO` |
| 5 | `monto` mayor que el límite (5000 PEN o 1500 USD) | `aprobado = false`, motivo `LIMITE_EXCEDIDO` |
| 6 | Cualquier otro caso | `aprobado = true`, motivo `OK`, código `AUT-XXXXXXXX` |

El código de autorización se genera con un UUID, por lo que es único en cada aprobación.

### Idempotencia por `operation_id`

El problema: el cliente envía un cobro, Autorización lo aprueba, pero la respuesta se pierde o llega después del timeout. Si el cliente reintenta a ciegas y el servicio vuelve a procesar, el cobro se duplica.

La solución: cada cobro lleva un `operation_id` (la API usa el `pago_id`, el mismo que envía a Comprobantes). El servicio guarda el resultado de cada `operation_id` en memoria:

- **Primera llamada:** aplica las reglas, guarda el resultado y lo devuelve.
- **Llamada repetida con el mismo `operation_id`:** devuelve el resultado guardado, con el mismo código `AUT-...`, sin volver a cobrar (el registro del servicio dice `REPETIDO ... NO se cobra`).
- **Sin `operation_id`:** el servicio no deduplica.

Limitación consciente: los resultados viven en memoria, así que se pierden si se reinicia el servicio. Para el prototipo es suficiente; en un sistema real irían en una base de datos.

## 3. Cómo simular fallos

El servicio permite reproducir en vivo los escenarios de resiliencia (Hito 3) sin modificar el código.

### Escenarios deterministas (según el `cliente_id`)

| `cliente_id` | Comportamiento | Escenario que demuestra |
|---|---|---|
| `cliente_bloqueado` | Responde rechazado | Pago rechazado |
| `cliente_lento` | Espera 5 segundos antes de decidir | Timeout (el cliente debe cortar antes) |
| `cliente_perdida` | Cobra y guarda el resultado, pero la respuesta tarda 5 s en las primeras 3 llamadas | Respuesta perdida: la API responde 504 y, al reintentar, se devuelve el resultado guardado sin cobrar de nuevo (requiere `operation_id`) |
| `cliente_caido` | Responde `UNAVAILABLE` | Servicio caído y reintentos |
| cualquier otro | Responde en 50-300 ms | Pago exitoso |

### Variables de entorno (opcionales)

| Variable | Valor por defecto | Efecto |
|---|---|---|
| `AUTH_PUERTO` | `50051` | Puerto de escucha |
| `AUTH_LATENCIA_MIN_MS` / `AUTH_LATENCIA_MAX_MS` | `50` / `300` | Rango de latencia normal |
| `AUTH_LATENCIA_LENTA_S` | `5` | Segundos de espera para `cliente_lento` |
| `AUTH_PERDIDAS` | `3` | Cuántas respuestas seguidas se pierden por operación con `cliente_perdida` |
| `AUTH_PROB_FALLO` | `0` | Probabilidad (0 a 1) de devolver `UNAVAILABLE` aleatoriamente |

Ejemplo con 50 % de fallos aleatorios (PowerShell):

```
$env:AUTH_PROB_FALLO="0.5"; python autorizacion/server.py
```

También se puede **apagar el servicio** con `Ctrl+C` para demostrar que la API reacciona ante un servicio caído.

## 4. Cómo ejecutar y probar

```
python autorizacion/server.py
```

Prueba rápida sin la API (en otra terminal):

```python
import grpc, pagos_pb2, pagos_pb2_grpc

canal = grpc.insecure_channel("localhost:50051")
stub = pagos_pb2_grpc.ServicioAutorizacionStub(canal)
print(stub.Autorizar(pagos_pb2.AutorizarRequest(monto=100, moneda="PEN", cliente_id="cli_001"), timeout=2))
```

Resultado esperado: `aprobado: true`, `codigo_autorizacion: "AUT-..."` y `motivo: "OK"`.

Prueba de idempotencia: repite la llamada con el mismo `operation_id` y comprueba que el código no cambia.

```python
peticion = pagos_pb2.AutorizarRequest(monto=100, moneda="PEN", cliente_id="cli_001", operation_id="op-1")
print(stub.Autorizar(peticion, timeout=2).codigo_autorizacion)
print(stub.Autorizar(peticion, timeout=2).codigo_autorizacion)  # mismo código
```