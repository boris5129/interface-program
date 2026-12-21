"""ASTM E1381 (low level) framing and E1394 record helpers. Sans-IO: no sockets here."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import ClassVar

STX, ETX, EOT, ENQ, ACK, NAK, ETB, CR, LF = (bytes([b]) for b in (2, 3, 4, 5, 6, 0x15, 0x17, 13, 10))
MAX_FRAME_TEXT = 240
MAX_NAK_RETRIES = 6


def checksum(body: bytes) -> bytes:
    """body: frame number through ETX/ETB inclusive."""
    return f"{sum(body) & 0xFF:02X}".encode()


def build_frames(records: list[str], encoding: str = "ascii") -> list[bytes]:
    """Split records (joined with CR) into numbered frames."""
    text = ("\r".join(records) + "\r").encode(encoding)
    chunks = [text[i:i + MAX_FRAME_TEXT] for i in range(0, len(text), MAX_FRAME_TEXT)] or [b""]
    frames = []
    for i, chunk in enumerate(chunks):
        fn = str((i + 1) % 8).encode()
        end = ETX if i == len(chunks) - 1 else ETB
        body = fn + chunk + end
        frames.append(STX + body + checksum(body) + CR + LF)
    return frames


def verify_frame(frame: bytes) -> tuple[bool, bytes, bool]:
    """Return (checksum_ok, text, is_last). Frame is STX..LF."""
    if not (frame.startswith(STX) and frame.endswith(CR + LF)) or len(frame) < 7:
        return False, b"", True
    body, cs = frame[1:-4], frame[-4:-2]
    end = body[-1:]
    ok = end in (ETX, ETB) and checksum(body) == cs.upper()
    return ok, body[1:-1], end == ETX


@dataclass
class AstmReceiver:
    """Receiver state machine. feed(bytes) -> bytes to send back; completed messages in .messages."""
    idle: bool = True
    expected_fn: int = 1
    nak_count: int = 0
    buf: bytearray = field(default_factory=bytearray)
    text: bytearray = field(default_factory=bytearray)
    messages: list[bytes] = field(default_factory=list)  # raw record text (CR separated)
    errors: list[str] = field(default_factory=list)
    aborted: bool = False
    reply_delay: ClassVar[float] = 0.0

    def pending(self) -> bytes:
        return bytes(self.text)

    def feed(self, data: bytes) -> bytes:
        out = bytearray()
        for b in data:
            c = bytes([b])
            if not self.buf:
                if c == ENQ:
                    self.idle, self.expected_fn, self.nak_count = False, 1, 0
                    self.text.clear()
                    out += ACK
                elif c == EOT:
                    if self.text:
                        self.errors.append("incomplete: EOT before final frame")
                        self.text.clear()
                    self.idle = True
                elif c == STX:
                    self.buf += c
                continue
            self.buf += c
            if c == LF and self.buf[-2:-1] == CR and len(self.buf) >= 7:
                out += self._frame(bytes(self.buf))
                self.buf.clear()
        return bytes(out)

    def _frame(self, frame: bytes) -> bytes:
        ok, text, last = verify_frame(frame)
        if not ok:
            self.nak_count += 1
            if self.nak_count >= MAX_NAK_RETRIES:
                self.errors.append("aborted: too many NAKs")
                self.aborted, self.idle = True, True
                self.text.clear()
            return NAK
        fn = frame[1] - 0x30
        if fn == (self.expected_fn - 1) % 8:  # duplicate (our ACK was lost): ack, don't append
            return ACK
        if fn != self.expected_fn % 8:
            self.nak_count += 1
            return NAK
        self.nak_count = 0
        self.expected_fn = (self.expected_fn + 1) % 8
        self.text += text
        if last:
            self.messages.append(bytes(self.text))
            self.text.clear()
        return ACK


def split_records(message: bytes, encoding: str = "ascii") -> list[str]:
    return [r for r in message.decode(encoding, errors="replace").split("\r") if r]
