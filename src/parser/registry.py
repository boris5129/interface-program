"""Device parser registry. To add a device: write src/parser/<name>.py with a function
(records: list[str]) -> ParsedMessage, then register it with @register("<name>") and
reference it in config/devices.yaml (parser: <name>)."""
from __future__ import annotations
from typing import Callable
from ..models import ParsedMessage

PARSERS: dict[str, Callable[[list[str]], ParsedMessage]] = {}


def register(name: str):
    def deco(fn):
        PARSERS[name] = fn
        return fn
    return deco


def get_parser(name: str):
    if name not in PARSERS:
        raise KeyError(f"unknown parser '{name}'. Registered: {sorted(PARSERS)}")
    return PARSERS[name]
