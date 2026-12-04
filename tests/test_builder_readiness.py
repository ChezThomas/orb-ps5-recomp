# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from builder import TITLE_ID, cli


@pytest.mark.parametrize("appimage", [False, True])
def test_cli_checks_selected_build_outputs(tmp_path, monkeypatch, capsys, appimage):
    checkout = tmp_path / "source"
    monkeypatch.setattr(cli, "PROJECT_ROOT", checkout)
    if appimage:
        monkeypatch.setenv("ORBITALS_APPIMAGE_ROOT", str(checkout))
    else:
        monkeypatch.delenv("ORBITALS_APPIMAGE_ROOT", raising=False)
    title = tmp_path / "output" / TITLE_ID
    shaders = tmp_path / "separate shader cache"
    build = title.parent / "_work" if appimage else checkout / "build"
    paths = {
        "runtime": build / "runtime_ps5/liborbitals_rt_ps5.a",
        "nvn": build / "nvn_ps5/libnvn_ps5.a",
        "code": build / "game_obj_ps5/liborbitals_code_ps5.a",
        "shaders": shaders / "orbitals_shaders.pack",
        "eboot": title / "eboot.bin",
    }
    args = ["--check", "--json", "--title-dir", str(title), "--shader-cache-dir", str(shaders)]
    for exists in (False, True):
        if exists:
            for path in paths.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        assert cli.main(args) == 0
        report = json.loads(capsys.readouterr().out)
        for key, path in paths.items():
            assert report[key] == {"ok": exists, "path": str(path)}


def test_cli_checks_shader_pack_supplied_as_a_file(tmp_path, capsys):
    pack = tmp_path / "custom.pack"
    pack.touch()
    assert cli.main(["--check", "--json", "--shader-cache-dir", str(pack)]) == 0
    assert json.loads(capsys.readouterr().out)["shaders"] == {"ok": True, "path": str(pack)}


def test_verify_kit_follows_gui_output_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    qt = pytest.importorskip("PyQt6.QtWidgets")
    from builder.gui import PS5OrbitalsBuilderWindow

    app = qt.QApplication.instance() or qt.QApplication([])
    window = PS5OrbitalsBuilderWindow(lang="en", auto_connect_modal=False)
    built = tmp_path / "completed output"
    for path in (built / TITLE_ID / "eboot.bin", built / "shader_cache/orbitals_shaders.pack"):
        path.parent.mkdir(parents=True)
        path.touch()
    try:
        for directory, status in ((built, "[BUILT"), (tmp_path / "empty output", "[NOT BUILT")):
            window.out_edit.setText(str(directory))
            window.log_box.clear()
            window.btn_verify.click()
            lines = window.log_box.toPlainText().splitlines()
            for filename in ("eboot.bin", "orbitals_shaders.pack"):
                assert any(line.strip().startswith(status) and filename in line for line in lines)
    finally:
        window.close()
        app.processEvents()
