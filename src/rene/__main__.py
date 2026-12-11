"""Entry point for `python -m rene`."""

import sys

from rene.cli import main

sys.exit(main(sys.argv[1:]))
