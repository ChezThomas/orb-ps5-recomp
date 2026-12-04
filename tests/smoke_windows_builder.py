"""Run with the extracted Windows bundle's runtime/python.exe to smoke-test the release."""

import os
import runpy
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path


def main() -> None:
    root = Path(sys.executable).resolve().parents[1]
    launcher = root / "PS5 Orbitals Builder.exe"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    with tempfile.TemporaryDirectory() as work:
        for args, code in [(["--help"], 0), (["--invalid-option"], 2)]:
            process = subprocess.run([launcher, *args], cwd=work, timeout=30)
            assert process.returncode == code, (args, process.returncode)

    from PIL import Image
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QPlainTextEdit, QTextEdit

    assert Image.new("RGB", (1, 1), "#112233").getpixel((0, 0)) == (17, 34, 51)
    app = QApplication(["smoke", "-platform", "offscreen"])
    assert app.platformName() == "offscreen"
    result = []

    def verify():
        try:
            from builder.cli import default_title_dir

            window = next(w for w in app.topLevelWidgets() if hasattr(w, "btn_verify"))
            assert window.isVisible()
            window.btn_verify.click()
            logs = window.findChildren(QPlainTextEdit) + window.findChildren(QTextEdit)
            assert any("SDK" in log.toPlainText() and "[err]" not in log.toPlainText() for log in logs)
            assert Path(os.environ["ORBITALS_DESKTOP_OUTPUT"]) in default_title_dir().parents
            result.append(window.windowTitle())
        except Exception:
            traceback.print_exc()
        finally:
            app.quit()

    # Reuse the executable's actual zipapp entry so the event loop can be closed automatically.
    QTimer.singleShot(100, verify)
    sys.argv[:] = [str(launcher)]
    try:
        runpy.run_path(str(launcher), run_name="__main__")
    except SystemExit as exc:
        assert exc.code in (0, None)
    assert result, "The packaged GUI did not pass Verify Kit smoke testing."
    print("Windows Builder smoke test passed")


if __name__ == "__main__":
    main()
