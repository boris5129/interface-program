"""Glue: bytes in -> protocol handler (astm / hitachi3100) -> raw save -> parse -> store."""
from __future__ import annotations
import asyncio
from .protocol.registry import make_protocol
from .store.store import Store
from .parser import astm_parser, hitachi3100  # noqa: F401  (registers parsers)
from .parser.registry import get_parser


async def handle_connection(reader, writer, device_id: str, store: Store, idle_timeout: float = 30.0,
                            parser: str = "astm_generic", protocol: str = "astm",
                            protocol_options: dict | None = None) -> None:
    rx, to_records = make_protocol(protocol, protocol_options)
    done = 0
    store.set_device_state(device_id, "connected")
    try:
        while True:
            try:
                data = await asyncio.wait_for(reader.read(1024), idle_timeout)
            except asyncio.TimeoutError:
                if rx.pending():
                    store.save_raw(device_id, rx.pending(), "incomplete")
                break
            if not data:
                break
            reply = rx.feed(data)
            if reply:
                if rx.reply_delay:
                    await asyncio.sleep(rx.reply_delay)
                writer.write(reply)
                await writer.drain()
            while done < len(rx.messages):
                raw = rx.messages[done]
                done += 1
                mid = store.save_raw(device_id, raw)
                try:
                    store.save_parsed(mid, device_id, get_parser(parser)(to_records(raw)))
                    store.set_status(mid, "parsed")
                except Exception as e:  # raw is already saved; keep going
                    store.set_status(mid, "error", str(e))
    finally:
        writer.close()
        store.set_device_state(device_id, "disconnected")


handle_astm_connection = handle_connection  # old name


async def run_tcp_server(host: str, port: int, device_id: str, store: Store, parser: str = "astm_generic",
                         protocol: str = "astm", protocol_options: dict | None = None) -> asyncio.Server:
    store.set_device_state(device_id, "disconnected", f"listening on {host}:{port}")
    return await asyncio.start_server(
        lambda r, w: handle_connection(r, w, device_id, store, parser=parser, protocol=protocol,
                                       protocol_options=protocol_options), host, port)


class _SerialRW:
    """Adapts pyserial to the reader/writer shape used by handle_astm_connection."""
    def __init__(self, ser):
        self.ser, self.loop = ser, asyncio.get_running_loop()

    async def read(self, n: int) -> bytes:
        while True:  # pyserial returns b"" on timeout; b"" must only mean 'closed' for the handler
            data = await self.loop.run_in_executor(None, lambda: self.ser.read(n))
            if data:
                return data

    def write(self, data: bytes) -> None:
        self.ser.write(data)

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        self.ser.close()


async def run_serial(cfg: dict, device_id: str, store: Store, parser: str, retry_s: float = 5.0,
                     protocol: str = "astm", protocol_options: dict | None = None) -> None:
    """Open the port, receive until it disappears, then retry every retry_s seconds."""
    import serial
    store.set_device_state(device_id, "disconnected", f"waiting for {cfg['port']}")
    while True:
        try:
            ser = serial.Serial(cfg["port"], cfg.get("baudrate", 9600), bytesize=cfg.get("bytesize", 8),
                                parity=cfg.get("parity", "N"), stopbits=cfg.get("stopbits", 1), timeout=1,
                                rtscts=cfg.get("rtscts", False))
        except (serial.SerialException, OSError) as e:
            store.set_device_state(device_id, "reconnecting", f"{cfg['port']}: {e}")
            await asyncio.sleep(retry_s)
            continue
        rw = _SerialRW(ser)
        try:
            await handle_connection(rw, rw, device_id, store, parser=parser, idle_timeout=3600,
                                    protocol=protocol, protocol_options=protocol_options)
        except (serial.SerialException, OSError):
            pass
        store.set_device_state(device_id, "reconnecting", f"{cfg['port']} lost")
        await asyncio.sleep(retry_s)
