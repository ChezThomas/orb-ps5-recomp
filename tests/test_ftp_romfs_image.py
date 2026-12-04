# SPDX-License-Identifier: GPL-3.0-or-later
import ftplib
import posixpath
from unittest.mock import Mock

import pytest

from builder import TITLE_ID
from builder.ftp_deploy import SUPPORTED_STORAGE_ROOTS, deploy_full_title


@pytest.fixture
def layout(tmp_path):
    title = tmp_path / TITLE_ID
    for name in ("eboot.bin", "sce_module/libc.prx", "sce_sys/param.json"):
        path = title / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"title")
    game = tmp_path / "game"
    (game / "exefs").mkdir(parents=True)
    (game / "exefs/main").write_bytes(b"program")
    (game / "ent_table.bin").write_bytes(b"table")
    return title, game


class Server:
    def __init__(self):
        self.files = {}
        self.cwd = "/"
        self.ftp = Mock(spec=ftplib.FTP)
        self.ftp.cwd.side_effect = lambda path: setattr(self, "cwd", path)
        self.ftp.size.side_effect = lambda path: len(self.files[path]) if path in self.files else None
        self.ftp.delete.side_effect = lambda path: self.files.pop(path, None)
        self.ftp.rename.side_effect = lambda src, dst: self.files.__setitem__(dst, self.files.pop(src))
        self.ftp.storbinary.side_effect = self.store
        self.ftp.retrlines.side_effect = self.list_files

    def list_files(self, command, callback):
        assert command in ("MLSD", "NLST")
        for path in self.files:
            if posixpath.dirname(path) == self.cwd:
                callback(("type=file; " if command == "MLSD" else "") + posixpath.basename(path))
        return "226 Transfer complete"

    def store(self, command, source, blocksize):
        assert command.startswith("STOR ")
        self.files[command[5:]] = source.read()
        return "226 Transfer complete"

    def deploy(self, layout, **kwargs):
        title, game = layout
        return deploy_full_title("localhost", title_dir=title, game_dir=game, ftp_factory=lambda: self.ftp, **kwargs)


@pytest.mark.parametrize("mount", SUPPORTED_STORAGE_ROOTS)
@pytest.mark.parametrize("mixed", [False, True])
def test_ftp_publishes_image_even_if_the_previous_size_matches(layout, mount, mixed):
    _, game = layout
    if mixed:
        (game / "romfs").mkdir()
        (game / "romfs/loose").write_bytes(b"unused")
    payload = b"A" * 70000
    (game / "romfs.bin").write_bytes(payload)
    remote = f"{mount}/orbitals-ps5/Orbitals_data/romfs.bin"
    server = Server()
    server.files[remote] = b"B" * len(payload)
    result = server.deploy(layout, storage_root=mount)
    assert remote in result.uploaded and server.files[remote] == payload
    assert not any("/romfs/" in p for p in result.uploaded)
    assert any(p.endswith("/exefs/main") for p in result.uploaded)
    assert result.uploaded[-1].endswith("/sce_sys/param.json")
    assert set(server.files) == set(result.uploaded)


@pytest.mark.parametrize("failure", ["transfer", "rename", "truncated"])
def test_ftp_keeps_previous_image_after_failed_publish_and_allows_retry(layout, failure):
    _, game = layout
    (game / "romfs.bin").write_bytes(b"fresh image")
    remote = "/data/orbitals-ps5/Orbitals_data/romfs.bin"
    server = Server()
    server.files[remote] = b"previous image"
    if failure == "rename":
        server.ftp.rename.side_effect = ftplib.error_perm("550 Rename denied")
    else:
        def store(command, source, blocksize):
            server.files[command[5:]] = source.read(3)
            if failure == "transfer":
                raise ftplib.error_temp("426 Transfer aborted")
            return "226 Transfer complete"
        server.ftp.storbinary.side_effect = store
    with pytest.raises((OSError, ftplib.Error)):
        server.deploy(layout)
    assert server.files == {remote: b"previous image"}
    server.ftp.rename.side_effect = lambda src, dst: server.files.__setitem__(dst, server.files.pop(src))
    server.ftp.storbinary.side_effect = server.store
    assert remote in server.deploy(layout).uploaded
    assert server.files[remote] == b"fresh image"


@pytest.mark.parametrize("fallback", [False, True])
def test_old_remote_image_cannot_shadow_loose_upload(layout, fallback):
    _, game = layout
    (game / "romfs").mkdir()
    (game / "romfs/chapter").write_bytes(b"chapter")
    server = Server()
    remote = "/data/orbitals-ps5/Orbitals_data/romfs.bin"
    server.files[remote] = b"old"
    def listing(command, callback):
        if command == "MLSD" and fallback:
            raise ftplib.error_perm("502 Unknown command")
        return server.list_files(command, callback)
    server.ftp.retrlines.side_effect = listing
    server.ftp.size.side_effect = ftplib.error_perm("550 SIZE unavailable")
    with pytest.raises(ValueError, match="romfs.bin"):
        server.deploy(layout, force=True)
    assert server.files == {remote: b"old"}
    server.ftp.storbinary.assert_not_called()
    server.ftp.rename.assert_not_called()
    del server.files[remote]
    assert any(p.endswith("/romfs/chapter") for p in server.deploy(layout).uploaded)


def test_ambiguous_directory_listing_error_propagates_before_upload(layout):
    _, game = layout
    (game / "romfs").mkdir()
    (game / "romfs/chapter").write_bytes(b"chapter")
    server = Server()
    server.ftp.retrlines.side_effect = ftplib.error_perm("550 Listing denied")
    with pytest.raises(ftplib.error_perm, match="Listing denied"):
        server.deploy(layout)
    server.ftp.storbinary.assert_not_called()


def test_partial_upload_does_not_inspect_or_replace_installed_image(layout):
    _, game = layout
    remote = "/data/orbitals-ps5/Orbitals_data/romfs.bin"
    server = Server()
    server.files[remote] = b"installed"
    for options in ({}, {"include_romfs": False}):
        if options:
            (game / "romfs.bin").write_bytes(b"not selected")
        result = server.deploy(layout, **options)
        assert remote not in result.uploaded and server.files[remote] == b"installed"
        assert any(p.endswith("/ent_table.bin") for p in result.uploaded)
    server.ftp.retrlines.assert_not_called()
    server.ftp.rename.assert_not_called()


def test_empty_image_rejected_before_connection(layout):
    _, game = layout
    (game / "romfs.bin").touch()
    server = Server()
    with pytest.raises(ValueError, match="romfs.bin"):
        server.deploy(layout)
    server.ftp.connect.assert_not_called()
