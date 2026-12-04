"""Entry point inside the portable Windows GUI launcher."""

import ctypes
import os
import traceback
from pathlib import Path


def main() -> int:
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    folder = local / "PS5 Orbitals Builder"
    try:
        os.environ.setdefault("ORBITALS_DESKTOP_OUTPUT", str(folder))
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PS5Orbitals.Builder.Desktop")
        from builder.gui import main as launch

        return launch()
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, ModuleNotFoundError):
            message += "\n\nExtract the entire ZIP into one folder and open the Builder there."
        try:
            folder.mkdir(parents=True, exist_ok=True)
            report = folder / "startup-error.log"
            report.write_text(traceback.format_exc(), encoding="utf-8")
            message += f"\n\nDiagnostic details are in {report}"
        except OSError:
            pass
        ctypes.windll.user32.MessageBoxW(
            None,
            message,
            "PS5 Orbitals Builder could not start",
            0x10,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
