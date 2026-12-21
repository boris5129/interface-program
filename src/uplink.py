"""Hospital DB upload interface. Destination/method is undecided; implement this later."""
from __future__ import annotations
from typing import Protocol
from .models import Result


class Uplink(Protocol):
    def send(self, results: list[Result]) -> bool: ...


class NullUplink:
    def send(self, results: list[Result]) -> bool:
        return False
