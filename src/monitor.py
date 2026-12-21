"""Receive monitor mode: dump incoming bytes as hex + text. Use to verify port settings.
  python -m src.monitor tcp 5000
  python -m src.monitor serial COM3 9600
"""
from __future__ import annotations
import asyncio, sys
from datetime import datetime


def dump(data: bytes) -> str:
    out = []
    for i in range(0, len(data), 16):
        c = data[i:i + 16]
        out.append(f"{i:04X}  {c.hex(' '):<48}  {''.join(chr(b) if 32 <= b < 127 else '.' for b in c)}")
    return "\n".join(out)


def log(fh, data: bytes) -> None:
    s = f"[{datetime.now().isoformat()}] {len(data)} bytes\n{dump(data)}\n"
    print(s, end="")
    fh.write(s)
    fh.flush()


async def tcp_monitor(port: int, logfile: str = "logs/monitor.log") -> None:
    fh = open(logfile, "a", encoding="utf-8")

    async def h(r, w):
        while d := await r.read(1024):
            log(fh, d)
        w.close()
    srv = await asyncio.start_server(h, "0.0.0.0", port)
    async with srv:
        await srv.serve_forever()


def serial_monitor(port: str, baud: int, logfile: str = "logs/monitor.log") -> None:
    import serial  # pyserial
    fh = open(logfile, "a", encoding="utf-8")
    with serial.Serial(port, baud, timeout=1) as s:
        while True:
            if d := s.read(1024):
                log(fh, d)


if __name__ == "__main__":
    if sys.argv[1] == "tcp":
        asyncio.run(tcp_monitor(int(sys.argv[2])))
    else:
        serial_monitor(sys.argv[2], int(sys.argv[3]))
