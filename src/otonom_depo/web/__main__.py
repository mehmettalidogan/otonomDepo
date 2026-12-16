"""`python -m otonom_depo.web` giriş noktası."""

import argparse
from collections.abc import Sequence
import sys

from otonom_depo.web.server import serve


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m otonom_depo.web",
        description="otonomDepo tarayıcı arayüzü",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Dinlenecek adres (varsayılan 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Dinlenecek port (varsayılan 8765)")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.port < 0 or args.port > 65535:
        print("port 0 ile 65535 arasında olmalı", file=sys.stderr)
        return 2

    server = serve(host=args.host, port=args.port)
    bound_host, bound_port = server.server_address[:2]
    print(f"otonomDepo arayüzü hazır: http://{bound_host}:{bound_port}", flush=True)
    print("Durdurmak için Ctrl+C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nArayüz kapatıldı.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
