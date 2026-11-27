from __future__ import annotations

import struct
from pathlib import Path

from scripts.pack_nxs_cache import ENTRY_FMT, HEADER_FMT, MAGIC, pack_cache


def test_pack_nxs_cache_roundtrip(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    vk = cache / "vk"
    vk.mkdir(parents=True)
    chain = "22b345f84eb58352"
    (vk / "CHAIN").write_text(chain + "\n", encoding="utf-8")

    samples = {
        "bbbbbbbbbbbbbbbb": (b"\x03\x02\x23\x07" + b"\x00" * 20, b'{"chain": "22b345f84eb58352", "stage": "fs"}'),
        "aaaaaaaaaaaaaaaa": (b"\x03\x02\x23\x07" + b"\x11" * 16, b'{"chain": "22b345f84eb58352", "stage": "vs"}'),
    }
    for k, (spv, js) in samples.items():
        (vk / f"{k}.spv").write_bytes(spv)
        (vk / f"{k}.json").write_bytes(js)

    out = tmp_path / "orbitals_shaders.pack"
    count, total = pack_cache(cache, out)
    assert count == 2
    blob = out.read_bytes()
    assert len(blob) == total

    magic, cnt, _, ch, _ = struct.unpack_from(HEADER_FMT, blob, 0)
    assert magic == MAGIC
    assert cnt == 2
    assert ch == chain.encode("ascii")

    # Entries must be strictly sorted by key for binary search on PS5
    e0 = struct.unpack_from(ENTRY_FMT, blob, 64)
    e1 = struct.unpack_from(ENTRY_FMT, blob, 104)
    assert e0[0] == b"aaaaaaaaaaaaaaaa"
    assert e1[0] == b"bbbbbbbbbbbbbbbb"
    assert blob[e0[1] : e0[1] + e0[2]] == samples["aaaaaaaaaaaaaaaa"][0]
    assert blob[e0[3] : e0[3] + e0[4]] == samples["aaaaaaaaaaaaaaaa"][1]
    assert blob[e1[1] : e1[1] + e1[2]] == samples["bbbbbbbbbbbbbbbb"][0]
    assert blob[e1[3] : e1[3] + e1[4]] == samples["bbbbbbbbbbbbbbbb"][1]
