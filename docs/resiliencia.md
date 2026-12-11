# Resiliencia: timeouts y reintentos

En un sistema distribuido las llamadas por red pueden tardar, fallar o perderse. Este documento explica cómo la API se protege cuando llama a los servicios internos de Autorización y Comprobantes.

- Código: [`api/grpc_client.py`](../api/grpc_client.py)
- Errores hacia el cliente: [`api/errors.py`](../api/errors.py)
- Responsable: Rol 4

## 1. Qué ofrece el cliente

| Función | Servicio | Devuelve |
|---|---|---|
| `autorizar_pago(monto, moneda, cliente_id) -> bool` | Autorización (`:50051`) | `True` si se aprobó, `False` si se rechazó por negocio |
| `emitir_comprobante(pago_id, monto, moneda) -> str` | Comprobantes (`:50052`) | Número de comprobante, por ejemplo `B001-00000123` |

Un rechazo de negocio (cliente bloqueado, límite excedido) **no es un error**: `autorizar_pago` devuelve `False` y la API responde con estado `RECHAZADO`. Solo los **errores técnicos** se lanzan como `grpc.RpcError`, y `grpc_a_http` los convierte en un código HTTP.

Cada servicio tiene un canal gRPC que se crea una sola vez y se reutiliza en todas las peticiones.

## 2. Timeouts

Cada intento tiene su propio plazo máximo (*deadline*). Si el servicio no responde a tiempo, gRPC corta la llamada con `DEADLINE_EXCEEDED`. Sin timeout, un servicio colgado dejaría al cliente esperando indefinidamente.

| Llamada | Timeout por intento | Justificación |
|---|---|---|
| `Autorizar` | **2 s** | La latencia normal es de 50 a 300 ms, así que 2 s deja un margen de unas 6 veces sobre el peor caso normal. Además es menor que los 5 s del escenario `cliente_lento`, de modo que ese caso sí se corta. |
| `Emitir` | **2 s** | Solo escribe una fila en SQLite, normalmente tarda milisegundos. Con 2 s se tolera un pico de carga sin dejar esperando al cliente. |

Los valores se pueden cambiar con las variables de entorno `TIMEOUT_AUTORIZACION_S` y `TIMEOUT_COMPROBANTES_S`, sin tocar el código.

## 3. Política de reintentos

### Qué se reintenta

| Código gRPC | ¿Se reintenta? | Motivo |
|---|---|---|
| `UNAVAILABLE` | Sí | El servicio no está disponible. Puede ser un fallo momentáneo o un reinicio. |
| `DEADLINE_EXCEEDED` | Sí | Se agotó el timeout. Puede ser un pico de lentitud pasajero. |
| `INVALID_ARGUMENT` | No | Los datos están mal. Repetir la llamada fallaría igual. |
| `ALREADY_EXISTS` | No | El `pago_id` ya se usó con otros datos. Repetir no lo corrige. |
| Otros | No | Por prudencia, solo se reintenta lo que se sabe que es transitorio. |

### Cuántas veces y con qué espera (backoff)

- **3 intentos en total**: el intento inicial más 2 reintentos (`GRPC_MAX_INTENTOS`).
- **Backoff exponencial**: la espera se duplica en cada reintento, a partir de 0,2 s y con tope de 2 s.
- **Jitter**: la espera real es un valor aleatorio entre el 50 % y el 100 % del cálculo. Así, si muchas peticiones fallan a la vez, no vuelven a golpear al servicio todas en el mismo instante.

| Reintento | Espera calculada | Espera real (con jitter) |
|---|---|---|
| 1.º | 0,2 s | entre 0,1 y 0,2 s |
| 2.º | 0,4 s | entre 0,2 y 0,4 s |

Esperar antes de reintentar le da tiempo al servicio para recuperarse. Reintentar de inmediato y muchas veces solo lo sobrecargaría.

### Tiempo máximo de espera del cliente

| Escenario | Qué pasa | Tiempo total medido |
|---|---|---|
| Servicio sano | Responde en el primer intento | 0,1 a 0,3 s |
| Servicio caído (`UNAVAILABLE`) | Falla de inmediato 3 veces, con 2 esperas cortas | ~0,4 a 0,5 s |
| Servicio lento (`DEADLINE_EXCEEDED`) | 3 timeouts de 2 s más las esperas | ~6,4 s (máximo teórico: 6,6 s) |

Todos los tiempos son por servicio. Si Autorización aprueba y luego Comprobantes se queda lento, el pago completo podría tardar cerca de 13 s en el peor caso.

### Seguridad de los reintentos (idempotencia)

- **Comprobantes**: reintentar es seguro. El servicio es idempotente por `pago_id` y devuelve el mismo número si la llamada se repite, incluso si el primer intento sí llegó a procesarse.
- **Autorización**: en este prototipo reintentar es seguro porque el servicio simulado no tiene efectos. En un procesador real, un `DEADLINE_EXCEEDED` puede significar que el cobro **sí se hizo** pero la respuesta llegó tarde, y reintentar podría cobrar dos veces. La solución real es enviar una clave de idempotencia al procesador. El contrato `.proto` actual no tiene ese campo; es una mejora futura.

## 4. Qué pasa si un servicio cae

| Situación | Comportamiento del cliente | Respuesta de la API |
|---|---|---|
| Autorización caída | 3 intentos fallan con `UNAVAILABLE`, se lanza el error | **503**, y no se emite comprobante porque el pago no fue autorizado |
| Autorización lenta | 3 timeouts, se lanza `DEADLINE_EXCEEDED` | **504** |
| Autorización con fallos intermitentes | Algún reintento tiene éxito y el cliente no se entera | **201** normal |
| Comprobantes caído, con pago ya aprobado | 3 intentos fallan con `UNAVAILABLE`, se lanza el error | **503** |
| Comprobantes lento | 3 timeouts, se lanza `DEADLINE_EXCEEDED` | **504** |
| Datos inválidos | Falla en el primer intento, sin reintentos | **400** |
| `pago_id` repetido con otros datos | Falla en el primer intento, sin reintentos | **409** |

El caso delicado es **Comprobantes caído después de que Autorización aprobó**: el pago quedó autorizado pero sin comprobante. Para no perder ni duplicar el pago, el cliente debe poder repetir la petición con la misma `Idempotency-Key` (Rol 5), de modo que la API no vuelva a autorizar y solo complete la emisión pendiente. Esta coordinación con la idempotencia de la API está pendiente de acordar con el Rol 5.

Los tiempos de espera y los reintentos quedan registrados en el log (`grpc_client`), con el servicio, el número de intento, el código de error y la espera hasta el siguiente intento. Esto permite ver en vivo cómo actúa la política durante la demostración.

## 5. Configuración

| Variable | Valor por defecto | Efecto |
|---|---|---|
| `TIMEOUT_AUTORIZACION_S` | `2` | Timeout por intento de Autorización |
| `TIMEOUT_COMPROBANTES_S` | `2` | Timeout por intento de Comprobantes |
| `GRPC_MAX_INTENTOS` | `3` | Intentos totales (inicial más reintentos) |
| `GRPC_BACKOFF_BASE_S` | `0.2` | Espera base del backoff |
| `GRPC_BACKOFF_MAX_S` | `2` | Tope de espera entre intentos |
| `AUTH_DIRECCION` | `localhost:50051` | Dirección del servicio de Autorización |
| `COMPROBANTES_DIRECCION` | `localhost:50052` | Dirección del servicio de Comprobantes |

## 6. Cómo probarlo

Con los dos servicios levantados, desde la raíz del repositorio:

```python
import sys; sys.path.insert(0, "api")
import grpc_client as c

c.autorizar_pago(100, "PEN", "cli_001")             # True (aprobado)
c.autorizar_pago(9999, "PEN", "cli_001")            # False (LIMITE_EXCEDIDO)
c.autorizar_pago(10, "PEN", "cliente_lento")        # DEADLINE_EXCEEDED tras ~6,4 s
c.autorizar_pago(10, "PEN", "cliente_caido")        # UNAVAILABLE tras ~0,4 s
c.emitir_comprobante("pago-1", 100, "PEN")          # "B001-00000001"
```

Para ver los reintentos en la consola, activar el log antes con `logging.basicConfig(level=logging.WARNING)`. Para simular una caída real, detener un servicio con `Ctrl+C`. Para fallos intermitentes, iniciar Autorización con `AUTH_PROB_FALLO=0.5`.
