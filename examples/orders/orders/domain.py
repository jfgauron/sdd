from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

APPROVAL_THRESHOLD_CENTS = 100_000  # BR-001
MIN_QUANTITY, MAX_QUANTITY = 1, 10  # BR-002

# The order state machine (spec: states.order).
TRANSITIONS: dict[str, set[str]] = {
    "awaiting_approval": {"pending", "cancelled"},
    "pending": {"paid", "cancelled"},
    "paid": {"shipped", "refunded"},
    "shipped": set(),
    "cancelled": set(),
    "refunded": set(),
}

# Which roles may call which operations (spec: security.authz).
PERMISSIONS: dict[str, set[str]] = {
    "customer": {"place_order", "cancel_order"},
    "support_agent": {"cancel_order"},
}


class OrderError(Exception):
    """A catalog error; `code` matches the spec's error codes."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class InvalidTransition(Exception):
    pass


@dataclass
class Line:
    sku: str
    quantity: int
    unit_price_cents: int


@dataclass
class Order:
    customer_id: str
    lines: list[Line]
    status: str
    total_cents: int = field(init=False)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        self.total_cents = sum(line.quantity * line.unit_price_cents for line in self.lines)

    def transition_to(self, target: str) -> None:
        if target not in TRANSITIONS[self.status]:
            raise InvalidTransition(f"{self.status} -> {target} is not allowed")
        self.status = target


def initial_status(total_cents: int) -> str:
    return "awaiting_approval" if total_cents > APPROVAL_THRESHOLD_CENTS else "pending"
