"""The desktop sidecar's entry point: PyInstaller freezes this with the banyan package (docs/13 §4.1).

The shell runs ``banyan-sidecar serve --host 127.0.0.1 --port P --data-dir D`` in desktop mode; any
other ``banyan`` command works too (``banyan-sidecar db check --data-dir D``).
"""

import sys

from banyan.cli import main

if __name__ == "__main__":
    sys.exit(main())
