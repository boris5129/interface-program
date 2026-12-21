"""Fake ASTM instrument: replays a sample over TCP (or serial) following ENQ/ACK/EOT."""
from __future__ import annotations
import asyncio
from ..protocol.astm import ENQ, EOT, ACK, NAK, build_frames

SAMPLE = [
    "H|\\^&|||Analyzer^1.0|||||||P|1|20261221103000",
    "P|1||PID12345||Hong^Gildong||19800101|M",
    "O|1|SPC0001||^^^GLU\\^^^HGB|R||20261221102500",
    "R|1|^^^GLU|105|mg/dL|70-110|N||F||||20261221102900",
    "R|2|^^^HGB|13.5|g/dL|12.0-16.0|N||F||||20261221102900",
    "L|1|N",
]


async def send_records(host: str, port: int, records: list[str] = SAMPLE, corrupt_first: bool = False) -> int:
    """Returns count of NAKs received."""
    reader, writer = await asyncio.open_connection(host, port)
    naks = 0

    async def expect() -> bytes:
        return await asyncio.wait_for(reader.readexactly(1), 15)

    writer.write(ENQ)
    await writer.drain()
    if await expect() != ACK:
        raise RuntimeError("no ACK for ENQ")
    for i, frame in enumerate(build_frames(records)):
        out = frame
        if corrupt_first and i == 0:
            out = frame[:-4] + b"00" + frame[-2:]
        for _ in range(6):
            writer.write(out)
            await writer.drain()
            if await expect() == ACK:
                break
            naks += 1
            out = frame
    writer.write(EOT)
    await writer.drain()
    writer.close()
    return naks


if __name__ == "__main__":
    import sys
    print("NAKs:", asyncio.run(send_records(sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1",
                                             int(sys.argv[2]) if len(sys.argv) > 2 else 5000)))
