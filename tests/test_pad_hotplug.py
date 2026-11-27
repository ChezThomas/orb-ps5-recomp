from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_C = PROJECT_ROOT / "ps5" / "orbitals_backend_ps5.c"


def test_backend_rescans_login_users_for_2p_hotplug() -> None:
    """video_poll must periodically rescan sceUserServiceGetLoginUserIdList so a second
    DualSense controller signed in after boot (e.g. Guest / player(1)) is bound to slot 1."""
    src = BACKEND_C.read_text(encoding="utf-8")
    assert "scePadClose(" in src
    assert "pad_rescan(" in src
    # Must not reject valid negative-signed PS5 user IDs via `list.user_id[i] > 0`
    assert "list.user_id[i] > 0" not in src
    assert "__atomic_store_n(conns[s], connected, __ATOMIC_RELEASE)" in src
