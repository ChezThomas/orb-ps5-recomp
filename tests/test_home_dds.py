# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest

from builder import bc7_dds
from builder.artwork import ArtworkOptions


@pytest.mark.parametrize("from_pngs", [False, True], ids=["custom-cover", "existing-pngs"])
def test_pic0_keeps_the_logo_and_pic1_the_clean_backdrop(tmp_path: Path, monkeypatch, from_pngs: bool) -> None:
    image = pytest.importorskip("PIL.Image")
    monkeypatch.setattr(bc7_dds, "_ensure_native_encoder", lambda: None)
    size = (64, 48)
    background = image.new("RGB", size, "blue")
    logo = image.new("RGBA", (16, 16), "red")
    if from_pngs:
        background.save(tmp_path / "pic1.png")
        background.paste(logo, (8, 24))
        background.save(tmp_path / "pic0.png")
        options = None
    else:
        cover_path = tmp_path / "cover.png"
        logo_path = tmp_path / "logo.png"
        background.save(cover_path)
        logo.save(logo_path)
        options = ArtworkOptions(cover_image=cover_path, logo_image=logo_path)

    bc7_dds.generate_ps5_home_dds(tmp_path, options=options, size=size)

    with image.open(tmp_path / "pic0.dds") as hero:
        assert hero.getchannel("R").getextrema()[1] > 240
    with image.open(tmp_path / "pic1.dds") as backdrop:
        assert backdrop.getchannel("R").getextrema()[1] < 8
        assert backdrop.getchannel("B").getextrema()[0] > 240
