# SPDX-License-Identifier: GPL-3.0-or-later
import io
import struct
from pathlib import Path

import pytest

from romfs_fixture import make_image

from builder import cli
from builder.romfs_image import RomfsFile, iter_romfs_files
from builder.romfs_shaders import image_extractions


TOOLS = Path(__file__).resolve().parents[1] / 'third_party/upstream/tools/nxshader'


def iostore_pair():
    # Two uncompressed chunks in nonadjacent blocks. The middle block has no shaders.
    head = bytearray(144)
    head[:16] = b'-==--==--==--==-'
    head[16] = 8
    struct.pack_into('<9I', head, 20, 144, 2, 3, 12, 0, 0, 16, 0, 1)
    ids = bytes(11) + b'\x08' + bytes(11) + b'\x09'
    offsets = b''.join(n.to_bytes(5, 'big') for n in (1, 4, 35, 3))
    blocks = b''.join(n.to_bytes(5, 'little') + b'\x10\0\0\x10\0\0\0' for n in (0, 16, 32))
    return head + ids + offsets + blocks, b'_LIBR' + bytes(30) + b'GPU' + bytes(10)


@pytest.mark.parametrize('data_first', [False, True])
def test_image_feeds_only_shader_blocks_to_iostore(tmp_path, monkeypatch, data_first):
    monkeypatch.syspath_prepend(str(TOOLS))
    import nxs_iostore

    image = tmp_path / 'romfs.bin'
    toc, data = iostore_pair()
    entries = {'partial.utoc': b'ignore', 'Game/Paks/level.utoc': toc, 'Game/Paks/level.ucas': data, 'ambient': bytes(7000)}
    image.write_bytes(make_image(entries, data_first))
    with image.open('rb') as stream:
        extents = list(iter_romfs_files(stream))
        assert {k: RomfsFile(stream, off, n).read() for k, off, n in extents} == entries
    job, = image_extractions(image, nxs_iostore.write_chunks, nxs_iostore.MAX_TOTAL)
    out = tmp_path / 'chunks'
    report = job[2](out)
    assert (out / 'library/000001.bin').read_bytes() == b'LIBR'
    assert (out / 'code/000001.bin').read_bytes() == b'GPU'
    assert report['ucas_bytes_read'] == 32
    assert report['blocks_read'] == 2


def test_overlapping_views_have_separate_cursors():
    stream = io.BytesIO(b'0123456789')
    a, b = RomfsFile(stream, 1, 4), RomfsFile(stream, 3, 5)
    assert a.read(2) == b'12'
    assert b.read(3) == b'345'
    assert a.read(99) == b'34'
    b.seek(-1, 2)
    assert b.read() == b'7' and a.tell() == 4
    b.seek(55)
    assert b.read(2) == b''
    with pytest.raises(ValueError):
        b.seek(-1)


@pytest.mark.parametrize('damage', ['truncated header', 'overlap', 'directory cycle', 'file cycle', 'extent', 'name'])
def test_invalid_metadata_is_rejected(damage):
    blob = make_image({'abc': b'data'}, False)
    _, _, _, dirs, _, _, _, files, _, _ = struct.unpack_from('<10Q', blob)
    if damage == 'truncated header':
        del blob[50:]
    elif damage == 'overlap':
        struct.pack_into('<Q', blob, 56, dirs)
    elif damage == 'directory cycle':
        struct.pack_into('<I', blob, dirs + 8, 0)
    elif damage == 'file cycle':
        struct.pack_into('<I', blob, files + 4, 0)
    elif damage == 'extent':
        struct.pack_into('<Q', blob, files + 16, len(blob))
    else:
        blob[files + 32:files + 35] = b'../'
    with pytest.raises(ValueError):
        list(iter_romfs_files(io.BytesIO(blob)))


def test_failed_chunk_extraction_can_be_retried(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    import nxs_iostore

    path, out = tmp_path / 'romfs.bin', tmp_path / 'chunks'
    toc, data = iostore_pair()
    broken = make_image({'a.utoc': toc, 'a.ucas': data[:10]}, True)
    path.write_bytes(broken)
    first, = image_extractions(path, nxs_iostore.write_chunks, nxs_iostore.MAX_TOTAL)
    with pytest.raises(ValueError):
        first[2](out)
    assert sorted(tmp_path.iterdir()) == [path]
    path.write_bytes(make_image({'a.utoc': toc, 'a.ucas': data}, True))
    with pytest.raises(ValueError, match='changed'):
        first[2](out)
    fixed, = image_extractions(path, nxs_iostore.write_chunks, nxs_iostore.MAX_TOTAL)
    assert fixed[1] != first[1]
    assert fixed[2](out)['shader_code'] == 1


@pytest.mark.parametrize('layout', ['folder', 'image', 'both'])
def test_full_build_selects_shader_source(tmp_path, monkeypatch, layout):
    game = tmp_path / 'game'
    exefs = game / 'exefs'; exefs.mkdir(parents=True)
    for name in ('main', 'main.npdm', 'rtld', 'sdk'):
        (exefs / name).write_bytes(b'exec')
    if layout != 'folder':
        (game / 'romfs.bin').write_bytes(make_image({}, True))
    if layout != 'image':
        (game / 'romfs').mkdir()
    upstream = tmp_path / 'custom-source'
    monkeypatch.setattr(cli, 'resolve_upstream_root', lambda: upstream)
    monkeypatch.setattr(cli, '_is_valid_upstream', lambda p: True)
    monkeypatch.setattr(cli, '_is_valid_sdk', lambda p: True)
    monkeypatch.setenv('ORBITALS_APPIMAGE_ROOT', str(tmp_path))
    calls = []

    def run(cmd, **kwargs):
        if Path(cmd[1]).name == 'nxs_prepare.py':
            args = dict(zip(cmd[2::2], cmd[3::2]))
            expected = game / ('romfs' if layout == 'folder' else 'romfs.bin')
            assert Path(args['--romfs']) == expected
            if layout == 'folder':
                assert Path(cmd[1]) == upstream / 'tools/nxshader/nxs_prepare.py'
            else:
                assert Path(cmd[1]) == TOOLS / 'nxs_prepare.py'
                assert Path(kwargs['env']['ORBITALS_SHADER_TOOL_DIR']) == upstream / 'tools/nxshader'
                cache_root = Path(args['--cache']).parent
                assert cache_root.parent == tmp_path / '_work/nxs_images'
                assert Path(args['--work']).parent == cache_root
            cache = Path(args['--cache']) / 'vk'
            cache.mkdir(parents=True)
            (cache / 'fixture.spv').touch()
            calls.append(args)
        return type('Result', (), {'returncode': 0})()

    monkeypatch.setattr(cli.subprocess, 'run', run)
    cli.run_full_build(game_dir=game, title_dir=tmp_path / 'title', build_shaders=True,
                       shader_cache_dir=tmp_path / 'pack')
    assert len(calls) == 1


def one_compute_shader():
    # One Ampere EXIT instruction and a generated NVN2 compute control block.
    ctl = bytearray(224)
    struct.pack_into('<II', ctl, 0, 0x98761234, 0xc9)
    struct.pack_into('<I', ctl, 0x30, len(ctl))
    struct.pack_into('<I4xII', ctl, 0x38, 16, 256, 256)
    ctl[0x56] = 5
    struct.pack_into('<3I', ctl, 0x58, 1, 1, 1)
    code = struct.pack('<2Q', 0x794d, 0x000fea0003800000) + bytes(240)
    record = code + bytes(4) + ctl
    cid = bytes(11) + b'\x09'

    def array(count, contents=b''):
        return struct.pack('<I', count) + contents

    library = (struct.pack('<I', 1) + array(0) + array(1, bytes(20)) + array(1, cid) + array(0)
               + array(1, bytes(8)) + array(1, struct.pack('<4I', 0, 1, len(record), len(record)))
               + array(1, bytes(4)))
    head = bytearray(144)
    head[:16] = b'-==--==--==--==-'
    head[16] = 8
    struct.pack_into('<9I', head, 20, 144, 2, 2, 12, 0, 0, 1024, 0, 1)
    blocks = b''.join(i.to_bytes(5, 'little') + (1024).to_bytes(3, 'little')*2 + b'\0' for i in [0, 1024])
    offsets = b''.join(n.to_bytes(5, 'big') for n in (0, len(library), 1024, len(record)))
    toc = head + bytes(11) + b'\x08' + cid + offsets + blocks
    return toc, library.ljust(1024, b'\0') + record.ljust(1024, b'\0'), bytes(ctl), code


def test_image_and_loose_iostore_decode_the_same_capture(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    import nxs_prepare
    import nxs_ue_nv2

    toc, ucas, ctl, code = one_compute_shader()
    root = tmp_path / 'romfs'
    root.mkdir()
    (root / 'level.utoc').write_bytes(toc)
    (root / 'level.ucas').write_bytes(ucas)
    image = tmp_path / 'romfs.bin'
    image.write_bytes(make_image({'Game/level.utoc': toc, 'Game/level.ucas': ucas}, True))
    for tag, source in [('loose', root), ('image', image)]:
        _, _, extract = next(nxs_prepare.extraction_jobs(str(source)))
        chunks, decoded = tmp_path / (tag+'-chunks'), tmp_path / (tag+'-decoded')
        assert extract(str(chunks))['shader_code'] == 1
        # This fixture contains an uncompressed UE group, so no codec is invoked.
        assert nxs_ue_nv2.run(str(chunks), str(decoded), '', decoder=lambda _: None) == 0
        key = nxs_ue_nv2.runtime_key(ctl, code)
        assert (decoded / (key+'.ctl')).read_bytes() == ctl
        assert (decoded / (key+'.code')).read_bytes() == code


def test_same_basename_in_separate_directories_has_distinct_jobs(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    import nxs_iostore

    path = tmp_path / 'romfs.bin'
    toc, data = iostore_pair()
    entries = {n+'/level'+ext: blob for n in ('Game', 'Update') for ext, blob in (('.utoc', toc), ('.ucas', data))}
    path.write_bytes(make_image(entries, False))
    jobs = list(image_extractions(path, nxs_iostore.write_chunks, nxs_iostore.MAX_TOTAL))
    assert len({key for key, _, _ in jobs}) == 2
    for key, _, extract in jobs:
        assert extract(tmp_path / key)['shader_code'] == 1
