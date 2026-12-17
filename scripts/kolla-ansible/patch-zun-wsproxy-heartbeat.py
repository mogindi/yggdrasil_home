#!/usr/bin/env python3
"""Enable periodic WebSocket pings in Zun's interactive console proxy."""

from pathlib import Path
import glob
import sys


CALL_SITE = "        RequestHandlerClass=websocketproxy.ZunProxyRequestHandler"
PATCHED_CALL_SITE = "        heartbeat=30,\n" + CALL_SITE


def candidate_paths() -> list[Path]:
    if len(sys.argv) > 1:
        return [Path(argument) for argument in sys.argv[1:]]
    return sorted({
        Path(path).resolve()
        for path in glob.glob(
            "/var/lib/kolla/venv/lib/python*/site-packages/"
            "zun/cmd/wsproxy.py"
        )
    })


def patch(path: Path) -> None:
    source = path.read_text()
    patched_count = source.count(PATCHED_CALL_SITE)
    call_site_count = source.count(CALL_SITE)
    if patched_count == 1 and call_site_count == 1:
        return
    if patched_count or call_site_count != 1:
        raise RuntimeError(
            f"expected exactly one unpatched Zun wsproxy constructor in {path}, "
            f"found {call_site_count} call site(s), {patched_count} patched"
        )
    path.write_text(source.replace(CALL_SITE, PATCHED_CALL_SITE))


def main() -> None:
    paths = candidate_paths()
    if len(paths) != 1:
        raise RuntimeError(
            f"expected one Zun wsproxy command module, found {len(paths)}: {paths}"
        )
    patch(paths[0])


if __name__ == "__main__":
    main()
