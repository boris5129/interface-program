"""Start receivers for every device in config/devices.yaml.  python -m src.main [config]"""
from __future__ import annotations
import asyncio, sys
import yaml
from .receiver import run_serial, run_tcp_server
from .store.store import Store


async def start(cfg_path: str = "config/devices.yaml", store: Store | None = None) -> list:
    cfg = yaml.safe_load(open(cfg_path, encoding="utf-8"))
    store = store or Store()
    handles = []
    for d in cfg.get("devices", []):
        store.register_device(d["id"], d.get("name", ""), d.get("category", "chemistry"),
                             d.get("hold_flagged_results", False))
        t, parser = d["transport"], d.get("parser", "astm_generic")
        if t["type"] == "tcp_server":
            handles.append(await run_tcp_server(t.get("host", "0.0.0.0"), t["port"], d["id"], store, parser,
                                                d.get("protocol", "astm"), d.get("protocol_options")))
        elif t["type"] == "serial":
            handles.append(asyncio.create_task(run_serial(t, d["id"], store, parser, protocol=d.get("protocol", "astm"),
                                                          protocol_options=d.get("protocol_options"))))
        else:
            raise ValueError(f"{d['id']}: unsupported transport {t['type']}")
    return handles


async def main() -> None:
    await start(*(sys.argv[1:2]))
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
