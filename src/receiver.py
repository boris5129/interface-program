"""Glue: bytes in -> ASTM handler -> raw save -> parse -> store."""
from __future__ import annotations
import asyncio
from .protocol.astm import AstmReceiver, split_records
from .parser.astm_parser import parse_astm
from .store.store import Store


async def handle_astm_connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                                 device_id: str, store: Store, idle_timeout: float = 30.0) -> None:
    rx = AstmReceiver()
    done = 0
    try:
        while True:
            try:
                data = await asyncio.wait_for(reader.read(1024), idle_timeout)
            except asyncio.TimeoutError:
                if rx.text:
                    store.save_raw(device_id, bytes(rx.text), "incomplete")
                break
            if not data:
                break
            reply = rx.feed(data)
            if reply:
                writer.write(reply)
                await writer.drain()
            while done < len(rx.messages):
                raw = rx.messages[done]
                done += 1
                mid = store.save_raw(device_id, raw)
                try:
                    store.save_parsed(mid, device_id, parse_astm(split_records(raw)))
                    store.set_status(mid, "parsed")
                except Exception as e:  # raw is already saved; keep going
                    store.set_status(mid, "error", str(e))
    finally:
        writer.close()


async def run_tcp_server(host: str, port: int, device_id: str, store: Store) -> asyncio.Server:
    return await asyncio.start_server(
        lambda r, w: handle_astm_connection(r, w, device_id, store), host, port)
