# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from unittest.mock import Mock

import pytest

from builder import TITLE_ID
from builder.ftp_deploy import deploy_full_title


@pytest.mark.parametrize("storage_root", ["/data", "/mnt/ext1"])
def test_incremental_deploy_refreshes_same_size_title_artwork(tmp_path: Path, storage_root: str) -> None:
    title = tmp_path / TITLE_ID
    for name in ("eboot.bin", "sce_module/libc.prx", "sce_sys/param.json"):
        path = title / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    game = tmp_path / "game"
    (game / "romfs").mkdir(parents=True)
    old = b"A" * (65_536 + 148)
    new = b"B" * len(old)
    (game / "romfs/pic0.dds").write_bytes(old)
    game_art = f"{storage_root}/orbitals-ps5/Orbitals_data/romfs/pic0.dds"
    remote = {game_art: old}
    title_art = []
    for name in ("icon0.png", "pic0.dds", "pic1.dds"):
        (title / "sce_sys" / name).write_bytes(new)
        target = f"{storage_root}/homebrew/{TITLE_ID}/sce_sys/{name}"
        title_art.append(target)
        remote[target] = old

    ftp = Mock()
    ftp.size.side_effect = lambda name: len(remote[name]) if name in remote else None

    def store(command, source, blocksize):
        remote[command.removeprefix("STOR ")] = source.read()

    ftp.storbinary.side_effect = store
    result = deploy_full_title(
        "localhost", title_dir=title, game_dir=game, storage_root=storage_root, ftp_factory=lambda: ftp
    )
    for target in title_art:
        assert target in result.uploaded
        assert remote[target] == new
    assert game_art in result.skipped
