# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from unittest.mock import Mock

import pytest

from builder import PROJECT_ROOT, TITLE_ID
from builder.ftp_deploy import deploy_full_title


@pytest.mark.parametrize("storage_root", ["/data", "/mnt/ext1"])
def test_folder_deploy_refreshes_bundled_pipeline_seed(tmp_path: Path, storage_root: str) -> None:
    title = tmp_path / TITLE_ID
    for name in ("eboot.bin", "sce_module/libc.prx", "sce_sys/param.json"):
        path = title / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    seed = (PROJECT_ROOT / "ps5" / "pipeline_seed.tsv").read_bytes()
    remote_title = f"{storage_root}/homebrew/{TITLE_ID}"
    remote_seed = f"{remote_title}/Orbitals_nvn/pipeline_seed.tsv"
    files = {remote_seed: b"x" * len(seed)}
    ftp = Mock()
    ftp.size.side_effect = lambda name: len(files[name]) if name in files else None

    def store(command, source, blocksize):
        files[command.removeprefix("STOR ")] = source.read()

    ftp.storbinary.side_effect = store
    result = deploy_full_title("localhost", title_dir=title, storage_root=storage_root, ftp_factory=lambda: ftp)
    assert files[remote_seed] == seed
    assert remote_seed in result.uploaded
    assert f"{remote_title}/Orbitals_nvn" in result.dirs
    assert result.uploaded[-1] == f"{remote_title}/sce_sys/param.json"


def test_seed_lookup_prefers_project_seed_and_allows_missing_seed(tmp_path: Path, monkeypatch) -> None:
    import builder

    monkeypatch.setattr(builder, "PROJECT_ROOT", tmp_path)
    assert builder.bundled_pipeline_seed() is None
    fallback = tmp_path / "third_party/upstream/tools/nxshader/pipeline_seeds/0f8ef52cf4eee37628f366a539d5d6ad.tsv"
    fallback.parent.mkdir(parents=True)
    fallback.touch()
    assert builder.bundled_pipeline_seed() == fallback
    preferred = tmp_path / "ps5/pipeline_seed.tsv"
    preferred.parent.mkdir()
    preferred.touch()
    assert builder.bundled_pipeline_seed() == preferred
