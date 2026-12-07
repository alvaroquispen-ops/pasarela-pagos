import grpc
from fastapi import HTTPException

GRPC_A_HTTP = {
    grpc.StatusCode.INVALID_ARGUMENT: 400,
    grpc.StatusCode.NOT_FOUND: 404,
    grpc.StatusCode.ALREADY_EXISTS: 409,
    grpc.StatusCode.UNAVAILABLE: 503,
    grpc.StatusCode.DEADLINE_EXCEEDED: 504,
}


def grpc_a_http(error: grpc.RpcError) -> HTTPException:
    """Convierte un error gRPC en un HTTPException con el código HTTP correcto."""
    codigo = error.code()
    status = GRPC_A_HTTP.get(codigo, 500)
    return HTTPException(
        status_code=status,
        detail=f"Error en servicio interno: {codigo.name}",
    )
