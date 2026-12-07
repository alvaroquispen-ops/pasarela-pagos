# Caso de negocio

## 1. La empresa

**PagaFácil Perú** es una empresa ficticia de tecnología financiera (fintech) con sede en Lima. Ofrece una **pasarela de pagos** que permite a tiendas online (bodegas, restaurantes, tiendas de ropa y emprendimientos digitales) cobrar a sus clientes de forma simple y segura, sin tener que integrarse por separado con cada banco o procesador.

El comercio se conecta una sola vez a la API de PagaFácil Perú. La empresa se encarga de autorizar el cobro y de emitir el comprobante correspondiente.

## 2. El problema

Hoy, los comercios pequeños que venden por internet enfrentan estos problemas al cobrar:

| Problema | Consecuencia |
|---|---|
| **Cobros duplicados:** el cliente hace doble clic o su internet falla y reintenta el pago | Se le cobra dos veces, genera reclamos y pérdida de confianza |
| **Caída de un servicio a mitad del pago:** el banco o el sistema de comprobantes deja de responder | El cliente y el comercio no saben si el pago se realizó o no |
| **Respuestas lentas sin control:** un servicio tarda demasiado y no hay tiempo máximo de espera | El cliente espera indefinidamente o abandona la compra |
| **Errores poco claros:** cuando algo falla, el comercio recibe mensajes técnicos que no puede interpretar | No sabe si debe reintentar, corregir datos o contactar a soporte |
| **Integración costosa:** cada banco o procesador exige una integración distinta | Los comercios pequeños no pueden asumir ese costo |

En un sistema distribuido, donde varios servicios independientes se comunican por red, estas fallas son normales y no excepcionales. La pasarela debe estar diseñada para **tolerarlas** y no para ignorarlas.

## 3. Objetivos del sistema

### Objetivo general

Construir un prototipo de pasarela de pagos que procese cobros de forma **confiable**, aun cuando los servicios internos fallen, tarden o reciban la misma petición más de una vez.

### Objetivos específicos

1. **Procesar pagos de punta a punta:** recibir la solicitud del comercio, autorizarla y emitir el comprobante.
2. **Evitar el doble cobro (idempotencia):** si el cliente reintenta con la misma `Idempotency-Key`, el sistema devuelve la respuesta original sin volver a cobrar.
3. **Controlar los tiempos de espera (timeouts):** ninguna llamada entre servicios espera indefinidamente.
4. **Reintentar ante fallas temporales:** repetir la llamada con espera entre intentos antes de rendirse.
5. **Responder errores de forma clara:** traducir los fallos internos a códigos HTTP entendibles (400, 404, 409, 503, 504).
6. **Separar responsabilidades:** una API REST para el cliente y servicios internos independientes comunicados por gRPC, definidos mediante un contrato `.proto`.
7. **Funcionar en local:** el prototipo se ejecuta completo en una sola computadora, y sus escenarios se demuestran con Postman.
