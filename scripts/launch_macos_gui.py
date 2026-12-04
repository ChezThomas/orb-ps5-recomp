# SPDX-License-Identifier: GPL-3.0-or-later
"""Start the checkout's GUI and surface import failures when launched from Finder."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def launch(argv: list[str]) -> int:
    try:
        from builder.gui import main

        return main(argv)
    except ImportError as error:
        message = f"Check the macOS setup instructions in README.md.\n\n{error}"
        print(message, file=sys.stderr)
        streams = (sys.stdin, sys.stdout, sys.stderr)
        if not any(stream.isatty() for stream in streams if stream is not None):
            subprocess.run(
                [
                    "/usr/bin/osascript", "-e",
                    'on run argv\n'
                    'display alert "Could not start PS5 Orbitals Builder" message (item 1 of argv)\n'
                    'end run',
                    message,
                ],
                check=False,
            )
        return 1


if __name__ == "__main__":
    # Select this checkout explicitly, even when Python safe-path mode is enabled.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(launch(sys.argv[1:]))
