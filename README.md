# Pasarela de Pagos y Cobros

Proyecto del curso **Sistemas Distribuidos**. Prototipo de una pasarela de pagos (caso: PagaFácil Perú) que corre en local, con API REST (FastAPI) hacia el cliente y gRPC entre los servicios internos, con timeouts, manejo de errores e idempotencia.

## Integrantes

| Rol | Integrante | Responsabilidad |
|---|---|---|
| 1 | (Alvaro Quispe) | API REST |
| 2 | (Alvaro Gomez) | Contrato gRPC y Servicio de Autorización |
| 3 | (Raymond Peralta) | Servicio de Comprobantes y persistencia |
| 4 | (Marco Tafur) | Timeouts y reintentos |
| 5 | (Frank Gutierrez) | Idempotencia |
| 6 | (Nixon Salazar) | Documentación y pruebas |

## Arquitectura

```
Cliente (Postman)
      │ HTTP/JSON
      ▼
API REST (FastAPI, :8000)
      │ gRPC
      ├──► Servicio de Autorización (:50051)
      └──► Servicio de Comprobantes (:50052)
```

## Estructura del repositorio

```
pasarela-pagos/
├── proto/           contrato gRPC (.proto)
├── api/             API REST (FastAPI)
├── autorizacion/    servicio gRPC de Autorización
├── comprobantes/    servicio gRPC de Comprobantes
├── docs/            documentación, diagramas y Postman
├── requirements.txt
└── README.md
```

## Documentación

- [Caso de negocio](docs/caso-de-negocio.md)
- [Alcance y flujo](docs/alcance-y-flujo.md)
- [API REST](docs/api-rest.md)
- [Servicio de Autorización](docs/autorizacion.md)
- [Servicio de Comprobantes](docs/comprobantes.md)
- [Resiliencia: timeouts y reintentos](docs/resiliencia.md)
- [Idempotencia](docs/idempotencia.md)
- [Diagrama de secuencia](docs/diagrama-secuencia.md)

## Instalación

```
git clone https://github.com/alvaroquispen-ops/pasarela-pagos.git
cd pasarela-pagos
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python -m grpc_tools.protoc -I proto --python_out=. --grpc_python_out=. proto/pagos.proto
```

## Cómo ejecutar

Cada servicio en una terminal distinta (con el entorno virtual activado):

```
# Terminal 1: Autorización
python autorizacion/server.py

# Terminal 2: Comprobantes
python comprobantes/server.py

# Terminal 3: API
cd api
uvicorn main:app --reload --port 8000
```

Documentación interactiva de la API: http://localhost:8000/docs

## Cómo probar

Importar la colección de Postman de `docs/postman/` y ejecutar los escenarios: pago exitoso, pago rechazado, petición duplicada, servicio caído y servicio lento.
