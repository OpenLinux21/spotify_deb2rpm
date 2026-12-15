"""Run from a source checkout, without installing a Python package."""

import sys

from spotify_deb2rpm.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
