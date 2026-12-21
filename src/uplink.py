"""Uplink: forwards stored results to the hospital EMR. EMR target/method is undecided,
so only the interface and the dispatcher live here. Default mode is auto; manual per device/result."""
from __future__ import annotations
from typing import Protocol
from .models import Result
from .store.store import Store


class Uplink(Protocol):
    def send(self, results: list[Result]) -> bool:
        """Send results to the EMR. Return True only when the EMR accepted all of them."""
        ...


class NullUplink:
    """Placeholder until the EMR interface is decided: nothing is sent, results stay pending."""
    def send(self, results: list[Result]) -> bool:
        return False


class Dispatcher:
    def __init__(self, store: Store, uplink: Uplink, mode: str = "auto", max_attempts: int = 5):
        self.store, self.uplink, self.mode, self.max_attempts = store, uplink, mode, max_attempts

    def run_once(self, ids: list[int] | None = None) -> dict:
        """auto mode: send all pending. manual mode: only the given result ids (operator action)."""
        if self.mode == "manual" and ids is None:
            return {"sent": 0, "failed": 0}
        rows = self.store.pending_results(ids, self.max_attempts)
        sent = failed = 0
        for rid, res in rows:
            try:
                ok = self.uplink.send([res])
            except Exception:
                ok = False
            self.store.mark_upload(rid, ok)
            sent, failed = sent + ok, failed + (not ok)
        return {"sent": sent, "failed": failed}
