"""Fake Hitachi 3100 (AU side): sends ANY, waits for MOR, then sends result texts one by one."""
from __future__ import annotations
import asyncio
from ..protocol.hitachi import FrameParser, build_frame


def sample_info(sample_no: str = "", cup: str = "1", pos: str = "", sid: str = "", cell: str = "") -> str:
    """37 chars: sample no 5, cup 1, position 3, ID 13, cell no 2, spare 13."""
    return f"{sample_no:>5}{cup:1}{pos:>3}{sid:>13}{cell:>2}{'':13}"


def result_data(channel: int, value: str, alarm: str = " ") -> str:
    return f"{channel:>3}{value:>6}{alarm:1}"


def build_result_texts(fu: str, info: str, results: list[tuple[int, str, str]], end_code: str = "etx_bcc",
                       max_ch: int = 20) -> list[bytes]:
    """Result texts for one sample; >max_ch channels are split as '1','2',...,':' (256-byte mode: 20)."""
    chunks = [results[i:i + max_ch] for i in range(0, len(results), max_ch)] or [[]]
    out = []
    for i, ch in enumerate(chunks):
        fc = ":" if i == len(chunks) - 1 else str(i + 1)
        body = f"{fc}{fu:<2}{info}{len(ch):>3}" + "".join(result_data(*r) for r in ch)
        out.append(build_frame(body, end_code))
    return out


ROUTINE = build_result_texts("A", sample_info(sid="SPC0001", pos="1"),
                             [(1, "105", " "), (2, "13.5", " "), (38, "140.2", " "), (3, "9.9", "P")])
NOID = build_result_texts("N", sample_info(sample_no="12", pos="3"), [(1, "88.0", " ")])
CONTROL = build_result_texts("F", sample_info(sample_no="  101"), [(1, "100.2", " ")])


async def _read_reply(reader, parser: FrameParser, timeout: float = 5.0):
    while True:
        frames = parser.feed(await asyncio.wait_for(reader.read(256), timeout))
        if frames:
            return frames[0]


async def run_au(reader, writer, samples: list[list[bytes]], end_code: str = "etx_bcc",
                 corrupt_first: bool = False) -> dict:
    """Returns {'reps': REPs received from HOST, 'moras': MOR/other replies, 'bad': non-MOR replies}."""
    parser = FrameParser(end_code)
    stats = {"reps": 0, "moras": 0, "bad": 0}

    async def send(text: bytes) -> bytes:
        for _ in range(3):
            writer.write(text)
            await writer.drain()
            ok, body, _raw = await _read_reply(reader, parser)
            if ok and body[:1] == b">":
                stats["moras"] += 1
                return body
            if ok and body[:1] == b"?":
                stats["reps"] += 1
                continue
            stats["bad"] += 1
            break
        return b""

    await send(build_frame(">", end_code))                      # ANY
    first = corrupt_first
    for texts in samples:
        for t in texts:
            if first:  # corrupt the text so the HOST must answer REP, then resend the good one
                bad = t[:8] + bytes([t[8] ^ 0x01]) + t[9:]  # corrupt a data byte (only detectable with BCC/CKS end codes)
                writer.write(bad)
                await writer.drain()
                ok, body, _ = await _read_reply(reader, parser)
                stats["reps"] += body[:1] == b"?"
                first = False
            await send(t)
    await send(build_frame(">", end_code))                      # ANY again: nothing left
    writer.close()
    return stats


async def simulate_tcp(host: str, port: int, samples=None, end_code: str = "etx_bcc",
                       corrupt_first: bool = False) -> dict:
    reader, writer = await asyncio.open_connection(host, port)
    return await run_au(reader, writer, samples if samples is not None else [ROUTINE, NOID, CONTROL],
                        end_code, corrupt_first)


if __name__ == "__main__":
    import sys
    print(asyncio.run(simulate_tcp(sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1",
                                   int(sys.argv[2]) if len(sys.argv) > 2 else 5001)))
