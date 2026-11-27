#!/usr/bin/env python3
# ps5-switch-recomp-template — Bootstrap a new isolated Switch -> PS5 port repository.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Clone this universal template into a fresh port repo without touching prior ports."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
from pathlib import Path

TEMPLATE_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Initialize a new isolated Switch -> PS5 port repository.")
    ap.add_argument("--slug", required=True, help="Short lowercase project slug (e.g. smw, mk8, mp4)")
    ap.add_argument("--title", required=True, help="Human-readable game title (e.g. 'Game Title')")
    ap.add_argument("--title-id", required=True, help="Unique PS5 Title ID (e.g. PPSA99201)")
    ap.add_argument("--out", type=Path, required=True, help="Destination directory for the new port repo")
    ap.add_argument("--git-init", action="store_true", help="Initialize a fresh git repo in --out")
    args = ap.parse_args(argv)

    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.slug):
        raise SystemExit(f"Invalid --slug '{args.slug}': use lowercase letters, digits, '-' or '_'")
    if not re.fullmatch(r"PPSA\d{5}", args.title_id):
        raise SystemExit(f"Invalid --title-id '{args.title_id}': expected PPSA#####")

    dest = args.out.expanduser().resolve()
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"Destination directory already exists and is non-empty: {dest}")

    shutil.copytree(
        TEMPLATE_ROOT,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".pytest_cache", "build", "out"),
    )

    # Write a fresh bilingual PORT_BOOTSTRAP.md reminder inside the new repo
    bootstrap = dest / "PORT_BOOTSTRAP.md"
    bootstrap.write_text(
        f"# {args.title} — PS5 Port Bootstrap (`{args.title_id}`)\n\n"
        f"- **Slug:** `{args.slug}`\n"
        f"- **Title ID:** `{args.title_id}`\n"
        f"- **Remote Data Root:** `/data/{args.slug}-ps5/`\n"
        f"- **Remote Title Root:** `/data/homebrew/{args.title_id}/`\n"
        f"- **Playbook:** See [docs/GOLDEN_RULE.es.md](docs/GOLDEN_RULE.es.md) | [docs/GOLDEN_RULE.md](docs/GOLDEN_RULE.md)\n\n"
        "## First Steps\n"
        "1. Run `python3 scripts/preflight_audit.py <dump-folder-or-file>` to audit the target game.\n"
        "2. Rename `dkb_*` references in `ps5/`, `builder/`, `scripts/`, and `tests/test_naming_hygiene.py` to your new slug and Title ID.\n"
        "3. Symlink the PS5 SDK via `python3 scripts/setup_ps5_sdk.py --sdk-src <path-to-ps5-sdk>`.\n"
        "4. Follow Phases 0 → 5 in `docs/GOLDEN_RULE.md` using `scripts/ps5_test_harness.py` for autonomous console bring-up.\n",
        encoding="utf-8",
    )

    if args.git_init:
        subprocess.run(["git", "init", "-b", "main"], cwd=dest, check=True)
    print(f"[ok] Initialized new PS5 port template at {dest} (slug={args.slug}, title_id={args.title_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
