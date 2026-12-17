"""The command `shop-report`."""

from __future__ import annotations

import argparse
import os
import re
import sys
import tomllib
from datetime import date
from pathlib import Path

from .orders import ShopError


def read_settings(path: Path) -> str:
    """The currency in the settings file."""
    try:
        settings = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ShopError("INVALID_SETTINGS") from exc
    currency = settings.get("currency")
    if set(settings) != {"currency"} or not re.fullmatch("[A-Z]{3}", str(currency)):
        raise ShopError("INVALID_SETTINGS")
    return str(currency)


def main() -> int:
    parser = argparse.ArgumentParser(prog="shop-report")
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("--title", default="Report")
    parser.add_argument("--quiet", action="store_true")
    given = parser.parse_args()
    try:
        currency = os.environ.get("SHOP_CURRENCY") or read_settings(Path("shop.toml"))
    except ShopError as exc:
        print(f"error: {exc.code}", file=sys.stderr)
        return 1
    path = Path("reports") / f"{given.day}.csv"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"title,currency\n{given.title},{currency}\n", encoding="utf-8")
    if not given.quiet:
        print(f"wrote {path}")
    return 0
