"""Protocol registry: name -> (receiver, function turning one raw message into parser records)."""
from __future__ import annotations


def make_protocol(name: str, options: dict | None = None):
    options = dict(options or {})
    if name == "astm":
        from .astm import AstmReceiver, split_records
        return AstmReceiver(), split_records
    if name == "hitachi3100":
        from .hitachi import Hitachi3100Receiver, hitachi_records
        return Hitachi3100Receiver(**options), hitachi_records
    raise ValueError(f"unknown protocol '{name}' (astm, hitachi3100)")
