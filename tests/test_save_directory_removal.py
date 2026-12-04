import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.build_orbitals_ps5 import DEFAULT_UPSTREAM, stage_runtime_sources


@pytest.fixture(scope="module")
def remove_directory(tmp_path_factory):
    cc = shutil.which("cc")
    if not cc or sys.platform == "win32":
        pytest.skip("requires a POSIX host C compiler")
    work = tmp_path_factory.mktemp("save-fs")
    staged = stage_runtime_sources(DEFAULT_UPSTREAM, work / "staged")
    runtime = DEFAULT_UPSTREAM / "runtime"
    plat = (staged / "plat.c").read_text()
    start = plat.index("int plat_mkdir(const char* p){ return mkdir")
    (work / "posix_dirs.inc").write_text(plat[start:plat.index("u64 plat_file_size(", start)])
    driver = work / "remove_dir.c"
    driver.write_text(r"""
#include <dirent.h>
#include <sys/stat.h>
#include "svc_fs.c"
#include "posix_dirs.inc"

static u8 memory[16];
u8 *g_mem = memory;
u64 g_title_id;
void logf_(int level, const char *fmt, ...) {}
int main(int argc, char **argv) {
    snprintf((char *)memory + 1, sizeof(memory) - 1, "%s", argv[2]);
    SvcObj *fs = hostfs_new("mount");
    IpcCtx ctx = {.cmd = atoi(argv[1]), .nx = 1, .x = {{.addr = 1, .size = sizeof(memory) - 1}}};
    int result = fs->dispatch(fs, &ctx);
    svcobj_unref(fs);
    printf("%d\n", result);
    return 0;
}
""")
    binary = work / "remove_dir"
    strip = "-Wl,-dead_strip" if sys.platform == "darwin" else "-Wl,--gc-sections"
    subprocess.run([cc, "-std=gnu11", "-O2", "-fshort-wchar", "-ffunction-sections",
                    "-fdata-sections", strip, "-I", staged, "-I", runtime, "-I",
                    Path(__file__).resolve().parents[1] / "ps5", driver, runtime / "ipc.c",
                    "-o", binary], check=True)
    return binary


@pytest.mark.parametrize(("command", "contents", "result"), [
    (3, "nonempty", 2 | (8 << 9)),
    (3, "empty", 0),
    (3, "missing", 2 | (1 << 9)),
    (3, "file", 2 | (1 << 9)),
    (4, "nonempty", 0),
    (13, "nonempty", 0),
])
def test_remove_save_directory(remove_directory, tmp_path, command, contents, result):
    mount = tmp_path / "mount"
    mount.mkdir()
    slot = mount / "slot"
    save = slot / "chapter" / "progress.bin"
    if contents == "nonempty":
        save.parent.mkdir(parents=True)
        save.write_bytes(b"checkpoint")
    elif contents == "empty":
        slot.mkdir()
    elif contents == "file":
        slot.write_bytes(b"checkpoint")
    reply = subprocess.check_output([remove_directory, str(command), "/slot"], cwd=tmp_path, text=True)
    if command == 3 and contents == "nonempty":
        assert save.read_bytes() == b"checkpoint"
    elif contents == "file":
        assert slot.read_bytes() == b"checkpoint"
    elif command == 13:
        assert list(slot.iterdir()) == []
    else:
        assert not slot.exists()
    assert int(reply) == result


def test_cannot_remove_empty_mount_root(remove_directory, tmp_path):
    reply = subprocess.check_output([remove_directory, "3", "/"], cwd=tmp_path, text=True)
    assert (tmp_path / "mount").is_dir()
    assert int(reply) == 2 | (6031 << 9)


@pytest.mark.parametrize("guest_path", ["", "///", "\\", "/\\/", "/./", "/././"])
def test_root_aliases_report_directory_not_deletable(remove_directory, tmp_path, guest_path):
    mount = tmp_path / "mount"
    mount.mkdir()
    checkpoint = mount / "checkpoint"
    checkpoint.write_bytes(b"saved")
    reply = subprocess.check_output([remove_directory, "3", guest_path], cwd=tmp_path, text=True)
    assert int(reply) == 2 | (6031 << 9)
    assert checkpoint.read_bytes() == b"saved"


def test_dot_prefixed_directory_is_not_the_root(remove_directory, tmp_path):
    slot = tmp_path / "mount" / ".slot"
    slot.mkdir(parents=True)
    checkpoint = slot / "checkpoint"
    checkpoint.write_bytes(b"saved")
    reply = subprocess.check_output([remove_directory, "3", "/.slot"], cwd=tmp_path, text=True)
    assert int(reply) == 2 | (8 << 9)
    assert checkpoint.read_bytes() == b"saved"


@pytest.mark.parametrize("matches", [0, 1, 2])
def test_stage_verifies_directory_handler(tmp_path, matches):
    upstream = tmp_path / "upstream"
    runtime = shutil.copytree(DEFAULT_UPSTREAM / "runtime", upstream / "runtime")
    service = runtime / "svc_fs.c"
    source = service.read_text()
    labels = "case 3: case 4: case 13: {"
    assert source.count(labels) == 1
    formatted = "case 3 :\n    case 4 :\n    case 13 : {"
    source = source.replace(labels, formatted if matches else "case 4: case 13: {")
    if matches == 2:
        source += "\nstatic int extra(int cmd){ switch(cmd){ " + formatted + " return 1; } } return 0; }\n"
    service.write_text(source)
    if matches == 1:
        staged = stage_runtime_sources(upstream, tmp_path / "staged")
        assert "if(rmdir(hp)==0) return 0;" in (staged / "svc_fs.c").read_text()
    else:
        with pytest.raises(ValueError, match=f"directory deletion handler in svc_fs.c, found {matches}"):
            stage_runtime_sources(upstream, tmp_path / "staged")
