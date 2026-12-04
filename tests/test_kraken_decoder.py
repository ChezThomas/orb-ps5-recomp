from pathlib import Path

import pytest


NXSHADER = Path(__file__).resolve().parents[1] / "third_party/upstream/tools/nxshader"


def test_bundled_decoder_reads_huffman_block(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(NXSHADER))
    import nxs_kraken
    from nxs_ue_nv2 import oodle_decoder

    if not nxs_kraken.compiler():
        pytest.skip("Building the bundled decoder requires a C++ compiler")
    library = nxs_kraken.build(tmp_path, NXSHADER / "kraken/kraken.cpp")
    decode = oodle_decoder(library)
    # Two one-bit symbols, A and B. The three interleaved streams exercise
    # the Huffman table permutation and read in forward and reverse order.
    block = bytes.fromhex(
        "8c06 000022 2002fc001e 00820a10 0800"
        "0000000000000000 aaaaaaaaaaaaaaaa ffffffffffffffff"
    )
    assert decode(block, 192) == b"ABAABB" * 32
