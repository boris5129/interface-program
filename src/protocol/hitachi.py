"""Hitachi 3100 host interface (manual chapter 15). Sans-IO, like astm.py.

Text layout:  STX + frame char + data field + end-of-data code.
Frame chars:  '1' FR1, '2' FR2, ':' END (result data, AU->HOST), ';' SPE (test selection),
              '<' RES, '>' ANY (AU) / MOR (HOST), '?' REP.
The HOST (us) only answers: after every valid text from the AU we reply MOR ('>'), after a bad one REP ('?').
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field
from typing import Callable, ClassVar

STX, ETX, CR, LF = b"\x02", b"\x03", b"\r", b"\n"
END_CODES = ("etx_bcc", "cr_lf_etx", "etx", "etx_cr_lf", "etx_cks_cr")
_TAIL_LEN = {"etx_bcc": 1, "cr_lf_etx": 0, "etx": 0, "etx_cr_lf": 2, "etx_cks_cr": 3}
MAX_BAD_IN_A_ROW = 3          # the AU stops communicating after 3 consecutive REPs
DUPLICATE_WINDOW_S = 10.0     # identical complete message re-sent within this window is not stored twice

ANY = b">"
MOR = b">"   # PDF table 15.1.3-1 shares one cell ($3E) between ANY and MOR; configurable via mor_char
REP = b"?"


def bcc(data: bytes) -> int:
    """XOR of every byte after STX up to and including ETX (manual 15.1.1 NOTE 1)."""
    x = 0
    for b in data:
        x ^= b
    return x


def checksum_hex(body: bytes) -> bytes:
    """CKSH/CKSL: low 8 bits of the byte sum from the frame char to the last data char, as 2 hex digits.
    (Verified against the manual's example: 0x30..0x3C -> 'BE'.)"""
    return f"{sum(body) & 0xFF:02X}".encode()


def build_frame(body: bytes | str, end_code: str = "etx_bcc") -> bytes:
    """body = frame char + data field."""
    b = body.encode("ascii") if isinstance(body, str) else body
    if end_code == "etx_bcc":
        return STX + b + ETX + bytes([bcc(b + ETX)])
    if end_code == "cr_lf_etx":
        return STX + b + CR + LF + ETX
    if end_code == "etx":
        return STX + b + ETX
    if end_code == "etx_cr_lf":
        return STX + b + ETX + CR + LF
    if end_code == "etx_cks_cr":
        return STX + b + ETX + checksum_hex(b) + CR
    raise ValueError(f"unknown end_code {end_code!r}; use one of {END_CODES}")


@dataclass
class FrameParser:
    """Cuts a byte stream into frames. feed() -> list of (ok, body, raw); body = frame char + data."""
    end_code: str = "etx_bcc"
    buf: bytearray = field(default_factory=bytearray)

    def __post_init__(self):
        if self.end_code not in END_CODES:
            raise ValueError(f"unknown end_code {self.end_code!r}; use one of {END_CODES}")

    def pending(self) -> bytes:
        return bytes(self.buf)

    def feed(self, data: bytes) -> list[tuple[bool, bytes, bytes]]:
        self.buf += data
        out = []
        while True:
            i = self.buf.find(STX)
            if i < 0:
                self.buf.clear()
                break
            if i > 0:
                del self.buf[:i]  # garbage before STX
            j = self.buf.find(ETX, 1)
            if j < 0:
                break
            end = j + 1 + _TAIL_LEN[self.end_code]
            if len(self.buf) < end:
                break
            raw = bytes(self.buf[:end])
            del self.buf[:end]
            out.append((*self._check(raw, j), raw))
        return out

    def _check(self, raw: bytes, j: int) -> tuple[bool, bytes]:
        body, tail = raw[1:j], raw[j + 1:]
        if STX in body:
            return False, body
        if self.end_code == "etx_bcc":
            return tail[0] == bcc(body + ETX), body
        if self.end_code == "cr_lf_etx":
            if not body.endswith(CR + LF):
                return False, body
            return True, body[:-2]
        if self.end_code == "etx_cr_lf":
            return tail == CR + LF, body
        if self.end_code == "etx_cks_cr":
            return tail[:2] == checksum_hex(body) and tail[2:] == CR, body
        return True, body


@dataclass
class Hitachi3100Receiver:
    """HOST side. feed(bytes) -> bytes to send. Completed result messages (all texts of one sample,
    raw frames joined) land in .messages."""
    end_code: str = "etx_bcc"
    mor_char: str = ">"        # frame char of our MOR reply; manual shows the same char as ANY (see MOR above)
    reply_delay: float = 0.15   # manual: wait >= 100 ms, answer within Retry Time Out (default 2 s)
    clock: Callable[[], float] = time.monotonic
    messages: list[bytes] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unanswered_spe: int = 0
    _frames: list[tuple[bytes, bytes]] = field(default_factory=list)  # (raw, body) of the sample in progress
    _bad_in_a_row: int = 0
    _last_reply: bytes = b""
    _last_msg: tuple[bytes, float] | None = None
    _parser: FrameParser = field(init=False)

    def __post_init__(self):
        self._parser = FrameParser(self.end_code)

    def pending(self) -> bytes:
        return b"".join(r for r, _ in self._frames) + self._parser.pending()

    def feed(self, data: bytes) -> bytes:
        out = bytearray()
        for ok, body, raw in self._parser.feed(data):
            out += self._handle(ok, body, raw)
        return bytes(out)

    def _reply(self, kind: bytes) -> bytes:
        self._last_reply = build_frame(kind, self.end_code)
        return self._last_reply

    def _handle(self, ok: bool, body: bytes, raw: bytes) -> bytes:
        if not ok or not body:
            return self._bad("bad end-of-data code / check character")
        self._bad_in_a_row = 0
        fc = body[:1]
        if fc == b">":                      # ANY: idle, we are idle too
            return self._reply(self.mor_char.encode())
        if fc == b"?":                      # AU asks us to repeat our previous text
            return self._last_reply or self._reply(self.mor_char.encode())
        if fc == b";":                      # SPE: test selection inquiry; we have none to give -> MOR
            self.unanswered_spe += 1
            return self._reply(self.mor_char.encode())
        if fc in (b"1", b"2", b":"):
            key = body[1:40]                # function char + sample information
            if self._frames and self._frames[0][1][1:40] != key:
                self.errors.append("incomplete: new sample started before END frame")
                self.messages.append(b"".join(r for r, _ in self._frames))  # keep what we have; parse will flag it
                self._frames.clear()
            self._frames.append((raw, body))
            if fc == b":":
                self._finish()
            return self._reply(self.mor_char.encode())
        return self._bad(f"unexpected frame character {fc!r}")

    def _finish(self) -> None:
        msg = b"".join(r for r, _ in self._frames)
        self._frames.clear()
        now = self.clock()
        if self._last_msg and self._last_msg[0] == msg and now - self._last_msg[1] < DUPLICATE_WINDOW_S:
            self.errors.append("duplicate retransmission ignored")
            return
        self._last_msg = (msg, now)
        self.messages.append(msg)

    def _bad(self, why: str) -> bytes:
        self._bad_in_a_row += 1
        self.errors.append(why)
        return self._reply(REP)


def hitachi_records(raw: bytes) -> list[str]:
    """Raw joined frames -> one string per text: frame char + data field (STX/end code removed)."""
    out = []
    i = 0
    while True:
        s = raw.find(STX, i)
        if s < 0:
            break
        e = raw.find(ETX, s + 1)
        if e < 0:
            break
        body = raw[s + 1:e]
        if body.endswith(CR + LF):
            body = body[:-2]
        out.append(body.decode("ascii", errors="replace"))
        i = e + 1
    return out
