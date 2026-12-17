"""The HTTP and GraphQL server: `python -m shop.web <port>`."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .orders import Shop, ShopError

STATUS = {"NOT_ALLOWED": 403, "SOLD_OUT": 409, "ALREADY_PAID": 409, "INVALID_ORDER": 422}


def main() -> None:
    shop = Shop(Path())

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def answer(self, status: int, body: Any = None, **headers: str) -> None:
            data = b"" if body is None else json.dumps(body).encode()
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            if data:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def body(self) -> Any:
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))

        def customer(self) -> str:
            if not self.headers.get("X-Customer"):
                raise ShopError("NOT_ALLOWED")
            return self.headers["X-Customer"]

        def do_POST(self) -> None:
            if self.path == "/graphql":
                return self.graphql()
            try:
                asked = self.body()
                customer = self.customer()
                quantity = asked.get("quantity")
                if not isinstance(quantity, int) or quantity < 1:
                    raise ShopError("INVALID_ORDER")
                order = shop.place(customer, asked["item"], quantity)
            except ShopError as exc:
                return self.answer(STATUS[exc.code], {"code": exc.code})
            self.answer(
                201,
                {"order_id": order.order_id, "status": order.status},
                Location=f"/orders/{order.order_id}",
            )

        def do_DELETE(self) -> None:
            url = urlsplit(self.path)
            try:
                self.customer()
                reason = parse_qs(url.query).get("reason", [""])[0]
                shop.cancel(url.path.rsplit("/", 1)[1], reason)
            except ShopError as exc:
                return self.answer(STATUS[exc.code], {"code": exc.code})
            self.answer(204)

        def graphql(self) -> None:
            """The one query of the app; a real server would use a GraphQL library."""
            try:
                order = shop.find(self.body()["variables"]["id"])
            except ShopError as exc:
                error = {"message": exc.code, "extensions": {"code": exc.code}}
                return self.answer(200, {"data": None, "errors": [error]})
            self.answer(200, {"data": {"order": {"status": order.status}}})

    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()


if __name__ == "__main__":
    main()
