from __future__ import annotations

import struct
from pathlib import Path

import pytest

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


def _make_cache(cache: Path, payload: bytes) -> Path:
    vk = cache / "vk"
    vk.mkdir(parents=True)
    (vk / "CHAIN").write_text("22b345f84eb58352", encoding="ascii")
    (vk / "aaaaaaaaaaaaaaaa.spv").write_bytes(payload)
    (vk / "aaaaaaaaaaaaaaaa.json").write_bytes(b"{}")
    return cache


def test_overlapping_writers_publish_complete_packs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _make_cache(tmp_path / "first", b"first shader")
    second = _make_cache(tmp_path / "second", b"second shader")
    out = tmp_path / "out" / "shaders.pack"
    first_input = first / "vk" / "aaaaaaaaaaaaaaaa.spv"
    read_bytes = Path.read_bytes

    def read(path: Path) -> bytes:
        if path == first_input:
            pack_cache(second, out)
            assert read_bytes(out).endswith(b"second shader{}")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    _, size = pack_cache(first, out)
    result = out.read_bytes()
    assert result.endswith(b"first shader{}")
    assert len(result) == size
    assert list(out.parent.iterdir()) == [out]


def test_failed_read_keeps_previous_pack_and_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = _make_cache(tmp_path / "cache", b"first shader")
    out = tmp_path / "out" / "shaders.pack"
    pack_cache(cache, out)
    previous = out.read_bytes()
    shader = cache / "vk" / "aaaaaaaaaaaaaaaa.spv"
    metadata = shader.with_suffix(".json")
    read_bytes = Path.read_bytes

    def read(path: Path) -> bytes:
        if path == shader:
            metadata.unlink()
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    with pytest.raises(FileNotFoundError):
        pack_cache(cache, out)
    assert out.read_bytes() == previous
    assert list(out.parent.iterdir()) == [out]
