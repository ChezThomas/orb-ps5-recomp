import os
import struct

import pytest

from scripts.gen_orbitals_code_ps5 import ENT_TABLE_MAGIC, stage_ps5_module_c


TABLE = struct.pack("<6I", ENT_TABLE_MAGIC, 2, 4, 12, 1, 0)


@pytest.fixture
def staged(tmp_path):
    (tmp_path / "module.c").write_text(
        "static const u32 ENT_OFF[2]={4,12};\n"
        "static const u32 ENT_FN[2]={1,0};\n"
    )
    module, table = stage_ps5_module_c(tmp_path, tmp_path / "data")
    assert table.read_bytes() == TABLE
    return module, table


@pytest.mark.parametrize("damaged", [
    pytest.param(b"", id="empty"),
    pytest.param(TABLE[:7], id="short-header"),
    pytest.param(TABLE[:8], id="header-only"),
    pytest.param(TABLE[:-4], id="missing-word"),
    pytest.param(TABLE[:-1], id="missing-byte"),
    pytest.param(b"BAD!" + TABLE[4:], id="bad-magic"),
    pytest.param(struct.pack("<II", ENT_TABLE_MAGIC, 0), id="zero-count"),
    pytest.param(TABLE + b"\0", id="extra-byte"),
])
def test_rebuilds_invalid_cached_table(staged, tmp_path, damaged):
    module, table = staged
    table.write_bytes(damaged)
    assert stage_ps5_module_c(tmp_path, table.parent) == (module, table)
    assert table.read_bytes() == TABLE


def test_reuses_complete_cached_table(staged, tmp_path):
    module, table = staged
    stamp = max(module.stat().st_mtime_ns, table.stat().st_mtime_ns) + 10_000_000_000
    for path in staged:
        os.utime(path, ns=(stamp, stamp))
    before = [path.stat().st_mtime_ns for path in staged]
    assert stage_ps5_module_c(tmp_path, table.parent) == (module, table)
    assert [path.stat().st_mtime_ns for path in staged] == before
