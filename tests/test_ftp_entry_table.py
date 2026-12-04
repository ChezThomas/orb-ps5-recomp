# SPDX-License-Identifier: GPL-3.0-or-later
import struct
from pathlib import Path
from unittest.mock import Mock

import pytest

from builder import TITLE_ID
from builder.ftp_deploy import SUPPORTED_STORAGE_ROOTS, deploy_full_title
from scripts.gen_orbitals_code_ps5 import ENT_TABLE_MAGIC


@pytest.mark.parametrize("root", SUPPORTED_STORAGE_ROOTS)
def test_incremental_deploy_refreshes_executable_and_entry_table(tmp_path: Path, root: str) -> None:
    title = tmp_path / TITLE_ID
    for name in ("sce_module/libc.prx", "sce_sys/param.json"):
        path = title / name
        path.parent.mkdir(parents=True)
        path.touch()
    count = 8192
    table = struct.pack("<II", ENT_TABLE_MAGIC, count)
    table += struct.pack(f"<{count}I", *range(0, 4 * count, 4)) + bytes(count * 4)
    previous_table = table[:-4] + struct.pack("<I", 1)
    executable = b"B" * len(table)
    game = tmp_path / "game"
    (game / "romfs").mkdir(parents=True)
    (game / "ent_table.bin").write_bytes(table)
    (game / "romfs/ent_table.bin").write_bytes(table)
    (title / "eboot.bin").write_bytes(executable)

    data = f"{root}/orbitals-ps5/Orbitals_data"
    exe_path = f"{root}/homebrew/{TITLE_ID}/eboot.bin"
    table_path = f"{data}/ent_table.bin"
    asset_path = f"{data}/romfs/ent_table.bin"
    remote = {exe_path: b"A" * len(executable), table_path: previous_table, asset_path: table}
    ftp = Mock()
    ftp.size.side_effect = lambda name: len(remote[name]) if name in remote else None

    def store(command, source, blocksize):
        remote[command.removeprefix("STOR ")] = source.read()

    ftp.storbinary.side_effect = store
    result = deploy_full_title(
        "localhost", title_dir=title, game_dir=game, storage_root=root, ftp_factory=lambda: ftp
    )
    assert exe_path in result.uploaded and remote[exe_path] == executable
    assert table_path in result.uploaded and remote[table_path] == table
    assert asset_path in result.skipped
    assert result.uploaded[-1] == f"{root}/homebrew/{TITLE_ID}/sce_sys/param.json"
