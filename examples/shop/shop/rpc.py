"""The gRPC server. The messages are built from the .proto file when it starts."""

from __future__ import annotations

import sys
from concurrent import futures
from pathlib import Path
from typing import Any

import grpc

from .orders import Shop, ShopError

sys.path.append(str(Path(__file__).parents[1] / "spec"))  # where shop.proto is
protos, services = grpc.protos_and_services("shop.proto")


def main() -> None:
    shop = Shop(Path())

    def message(order: Any) -> Any:
        return protos.Order(order_id=order.order_id, customer=order.customer, status=order.status)

    class Orders(services.OrdersServicer):
        def GetOrder(self, request: Any, context: grpc.ServicerContext) -> Any:
            try:
                return message(shop.find(request.order_id))
            except ShopError as exc:
                context.set_trailing_metadata([("error-code", exc.code)])
                context.abort(grpc.StatusCode.NOT_FOUND, "no such order")

        def WatchOrders(self, request: Any, context: grpc.ServicerContext) -> Any:
            for order in shop.all():
                if order.customer == request.customer:
                    yield message(order)

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    services.add_OrdersServicer_to_server(Orders(), server)
    server.add_insecure_port(f"127.0.0.1:{sys.argv[1]}")
    server.start()
    server.wait_for_termination()


if __name__ == "__main__":
    main()
