"""`python -m otonom_depo.simulation` giriş noktası."""

import sys

from otonom_depo.simulation.runner import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
