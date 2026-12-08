"""Allow `python3 -m quire_r1` invocation."""

import sys
from runtime.quire_r1_cli import main

if __name__ == "__main__":
    sys.exit(main())
