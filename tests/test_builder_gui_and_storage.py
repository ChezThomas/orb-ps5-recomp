# orbitals-ps5-recomp — Tests for PS5 storage auto-detection and Retro-Anime Builder GUI.
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from pathlib import Path

import pytest

from builder.ftp_deploy import (
    ProtectedSavePathError,
    _assert_writable_remote,
    deploy_full_title,
    detect_ps5_storage,
)
from builder.gui import UI_STRINGS, format_ps5_structure_tree


class _FakeFtp:
    def __init__(self, existing_dirs: set[str]) -> None:
        self.existing = existing_dirs
        self.connected = False

    def connect(self, host: str, port: int, timeout: float = 8.0) -> None:
        self.connected = True

    def login(self) -> None:
        pass

    def set_pasv(self, on: bool) -> None:
        pass

    def cwd(self, path: str) -> None:
        if path not in self.existing:
            raise OSError(f"550 {path} not found")

    def quit(self) -> None:
        pass


def test_detect_ps5_storage_finds_internal_m2_and_usb() -> None:
    targets = detect_ps5_storage(
        "10.0.0.195",
        2121,
        ftp_factory=lambda: _FakeFtp({"/data", "/mnt/ext1", "/mnt/usb0"}),
    )
    roots = [t.root for t in targets]
    assert roots == ["/data", "/mnt/ext1", "/mnt/usb0"]
    assert targets[1].title_root == "/mnt/ext1/homebrew/PPSA99201"
    assert targets[1].data_root == "/mnt/ext1/orbitals-ps5"


def test_storage_root_m2_deploy_and_save_protection(tmp_path: Path) -> None:
    title = tmp_path / "PPSA99201"
    (title / "sce_module").mkdir(parents=True)
    (title / "sce_sys").mkdir(parents=True)
    (title / "eboot.bin").write_bytes(b"eboot")
    (title / "sce_module" / "libc.prx").write_bytes(b"libc")
    (title / "sce_sys" / "param.json").write_text("{}", encoding="utf-8")

    res = deploy_full_title(
        "10.0.0.195",
        2121,
        title,
        storage_root="/mnt/ext1",
        dry_run=True,
    )
    assert res.uploaded[0] == "/mnt/ext1/homebrew/PPSA99201/eboot.bin"
    assert res.uploaded[-1] == "/mnt/ext1/homebrew/PPSA99201/sce_sys/param.json"

    with pytest.raises(ProtectedSavePathError):
        _assert_writable_remote("/mnt/ext1/orbitals-ps5/saves/slot0.sav")


def test_gui_strings_bilingual_and_no_xci_keys_or_mods() -> None:
    assert set(UI_STRINGS["en"].keys()) == set(UI_STRINGS["es"].keys())
    for lang in ("en", "es"):
        joined = "\n".join(UI_STRINGS[lang].values()).lower()
        assert "prod.keys" not in joined
        assert "gamebanana" not in joined
    tree = format_ps5_structure_tree("/mnt/ext1", "es")
    assert "/mnt/ext1/homebrew/PPSA99201/" in tree
    assert "/mnt/ext1/orbitals-ps5/" in tree
    assert "saves/" in tree


def test_gui_verify_kit_and_connected_reconnect_labels() -> None:
    import os

    pyqt6 = pytest.importorskip("PyQt6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from builder.gui import PS5OrbitalsBuilderWindow

    app = pyqt6.QApplication.instance() or pyqt6.QApplication([])
    win = PS5OrbitalsBuilderWindow(lang="en", auto_connect_modal=False)
    win._on_verify()
    assert "SDK" in win.log_box.toPlainText() or "kit" in win.log_box.toPlainText().lower()

    win._connected = True
    win._refresh_status_card()
    assert "Connected" in win.btn_connect_sb.text()
    assert "Reconnect" in win.btn_connect_page.text()

    win.set_language("es")
    assert "Conectado" in win.btn_connect_sb.text()
    assert "Reconectar" in win.btn_connect_page.text()
    win.close()
    app.processEvents()
