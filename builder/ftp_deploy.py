# orbitals-ps5-recomp — Full, save-safe, incremental PS5 FTP deployer for PPSA99201.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Safe incremental FTP deployer for the full Orbitals PS5-Port bundle."""

from __future__ import annotations

import ftplib
import posixpath
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from builder import PROJECT_ROOT, REMOTE_DATA_ROOT, REMOTE_TITLE_ROOT, TITLE_ID

DEFAULT_TITLE_DIR = PROJECT_ROOT / "out" / TITLE_ID
DEFAULT_SHADER_CACHE_DIR = PROJECT_ROOT / "build" / "shader_cache"

ALWAYS_UPLOAD_NAMES: frozenset[str] = frozenset(
    {
        "Orbitals.ini",
        "param.json",
        "manifest.tsv",
    }
)
SIZE_SKIP_MIN_BYTES = 65536  # 64 KiB

ALLOWED_REMOTE_PREFIXES: tuple[str, ...] = (
    REMOTE_TITLE_ROOT,
    REMOTE_DATA_ROOT,
)

PROTECTED_SAVE_PREFIX = f"{REMOTE_DATA_ROOT}/saves"

PLANNED_REMOTE_DIRS: tuple[str, ...] = (
    REMOTE_DATA_ROOT,
    f"{REMOTE_DATA_ROOT}/logs",
    f"{REMOTE_DATA_ROOT}/Orbitals_data",
    f"{REMOTE_DATA_ROOT}/Orbitals_nvn",
    f"{REMOTE_DATA_ROOT}/Orbitals_nvn/cache",
    f"{REMOTE_DATA_ROOT}/Orbitals_nvn/vk",
    PROTECTED_SAVE_PREFIX,
    REMOTE_TITLE_ROOT,
    f"{REMOTE_TITLE_ROOT}/sce_module",
    f"{REMOTE_TITLE_ROOT}/sce_sys",
)


def should_skip_by_size(
    remote_path: str,
    local_size: int,
    remote_size: int | None,
    *,
    force: bool = False,
) -> bool:
    """Return True if *remote_path* may be skipped by matching FTP SIZE.

    Small files (<= 64 KiB) and mutable control/config/manifest files
    (``Orbitals.ini``, ``param.json``, ``manifest.tsv``) are
    always uploaded so same-size updates are never skipped.
    """
    if force or remote_size is None:
        return False
    if local_size <= SIZE_SKIP_MIN_BYTES:
        return False
    if posixpath.basename(remote_path) in ALWAYS_UPLOAD_NAMES:
        return False
    return remote_size == local_size


class ProtectedSavePathError(PermissionError, ValueError):
    """Raised when an operation attempts to write or delete inside /data/orbitals-ps5/saves/."""


@dataclass
class DeployResult:
    """Summary returned by :func:`deploy_full_title`."""

    uploaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)
    dry_run: bool = False


def assert_safe_remote(remote_path: str) -> str:
    """Validate and normalize *remote_path*, restricting it to Orbitals PS5 prefixes."""
    if not isinstance(remote_path, str) or not remote_path:
        raise ValueError(f"Unsafe empty remote path: {remote_path!r}")
    if "\\" in remote_path:
        raise ValueError(f"Backslashes are not allowed in remote path: {remote_path!r}")
    if "\x00" in remote_path or any(ord(ch) < 32 or ord(ch) == 127 for ch in remote_path):
        raise ValueError(f"Control characters are not allowed in remote path: {remote_path!r}")
    if not remote_path.startswith("/"):
        raise ValueError(f"Remote path must be absolute: {remote_path!r}")

    segments = remote_path.split("/")
    if any(seg in (".", "..") for seg in segments):
        raise ValueError(f"Dot traversal segments are not allowed in remote path: {remote_path!r}")

    norm = posixpath.normpath(remote_path)
    if not any(norm == prefix or norm.startswith(prefix + "/") for prefix in ALLOWED_REMOTE_PREFIXES):
        raise ValueError(
            f"Remote path {norm!r} is outside allowed prefixes {ALLOWED_REMOTE_PREFIXES}"
        )
    return norm


def is_protected_save_path(remote_path: str) -> bool:
    """Return True if *remote_path* targets ``/data/orbitals-ps5/saves`` or anything inside it."""
    norm = assert_safe_remote(remote_path)
    return norm == PROTECTED_SAVE_PREFIX or norm.startswith(PROTECTED_SAVE_PREFIX + "/")


def _assert_writable_remote(remote_path: str) -> str:
    norm = assert_safe_remote(remote_path)
    if is_protected_save_path(norm):
        raise ProtectedSavePathError(
            f"Refusing to write or delete under protected save directory: {norm!r}"
        )
    return norm


def _matching_prefix(norm_path: str) -> str:
    for prefix in ALLOWED_REMOTE_PREFIXES:
        if norm_path == prefix or norm_path.startswith(prefix + "/"):
            return prefix
    raise ValueError(f"Remote path {norm_path!r} does not match allowed prefixes")


class DkbFullFtpDeployer:
    """Passive, save-safe, incremental FTP client confined to Orbitals PS5 paths."""

    def __init__(
        self,
        host: str,
        port: int = 2121,
        timeout: float = 60.0,
        ftp_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._ftp_factory: Callable[[], Any] = ftp_factory or ftplib.FTP
        self._ftp: Any | None = None

    def connect(self) -> None:
        if self._ftp is not None:
            return
        ftp = self._ftp_factory()
        ftp.connect(self.host, self.port, timeout=self.timeout)
        try:
            ftp.login()
            ftp.set_pasv(True)
        except Exception:
            try:
                ftp.close()
            except Exception:
                pass
            raise
        self._ftp = ftp

    def __enter__(self) -> DkbFullFtpDeployer:
        self.connect()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _require_ftp(self) -> Any:
        if self._ftp is None:
            raise RuntimeError("FTP connection is not open")
        return self._ftp

    def mkdir_p(self, remote_dir: str) -> None:
        """Create *remote_dir* starting from its allowed prefix without touching parent dirs."""
        norm = assert_safe_remote(remote_dir)
        if norm.startswith(PROTECTED_SAVE_PREFIX + "/"):
            raise ProtectedSavePathError(
                f"Refusing to create subdirectories inside protected save path: {norm!r}"
            )
        prefix = _matching_prefix(norm)
        ftp = self._require_ftp()

        targets = [prefix]
        rel = norm[len(prefix) :].strip("/")
        if rel:
            cur = prefix
            for part in rel.split("/"):
                cur = f"{cur}/{part}"
                targets.append(cur)

        for target in targets:
            safe_target = assert_safe_remote(target)
            try:
                ftp.mkd(safe_target)
            except ftplib.error_perm as mkd_exc:
                try:
                    ftp.cwd(safe_target)
                except ftplib.error_perm:
                    raise mkd_exc

    def chmod_777(self, remote_path: str) -> None:
        safe = assert_safe_remote(remote_path)
        if safe.startswith(PROTECTED_SAVE_PREFIX + "/"):
            raise ProtectedSavePathError(
                f"Refusing to chmod inside protected save directory: {safe!r}"
            )
        ftp = self._require_ftp()
        try:
            ftp.sendcmd(f"SITE CHMOD 777 {safe}")
        except ftplib.error_perm:
            pass

    def size_if_exists(self, remote_path: str) -> int | None:
        """Query remote file size via FTP ``SIZE``; return ``None`` if absent or unsupported."""
        safe = assert_safe_remote(remote_path)
        ftp = self._require_ftp()
        try:
            if hasattr(ftp, "size"):
                res = ftp.size(safe)
                return int(res) if res is not None else None
            resp = ftp.sendcmd(f"SIZE {safe}")
            parts = str(resp).split()
            if parts and parts[0] == "213" and len(parts) >= 2:
                return int(parts[1])
        except (ftplib.error_perm, ftplib.error_reply, ValueError, OSError):
            return None
        return None

    def delete_quiet(self, remote_path: str) -> None:
        safe = _assert_writable_remote(remote_path)
        ftp = self._require_ftp()
        try:
            ftp.delete(safe)
        except ftplib.error_perm:
            pass
        except ftplib.error_reply as exc:
            if not str(exc).startswith("226"):
                raise

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        blocksize: int = 512 * 1024,
    ) -> str:
        safe = _assert_writable_remote(remote_path)
        if not local_path.is_file():
            raise FileNotFoundError(f"Missing local artifact: {local_path}")
        ftp = self._require_ftp()

        self.delete_quiet(safe)
        with local_path.open("rb") as fp:
            ftp.storbinary(f"STOR {safe}", fp, blocksize=blocksize)
        self.chmod_777(safe)
        return safe

    def close(self) -> None:
        if self._ftp is None:
            return
        ftp = self._ftp
        self._ftp = None
        try:
            ftp.quit()
        except Exception:
            try:
                ftp.close()
            except Exception:
                pass


def _collect_tree_uploads(
    local_root: Path,
    remote_root: str,
) -> tuple[list[str], list[tuple[Path, str]]]:
    """Collect subdirectories and file upload pairs under *local_root*."""
    if not local_root.is_dir():
        return [], []
    extra_dirs: list[str] = []
    uploads: list[tuple[Path, str]] = []
    seen_dirs: set[str] = set()
    for path in sorted(local_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(local_root).as_posix()
        remote_file = _assert_writable_remote(f"{remote_root}/{rel}")
        remote_parent = posixpath.dirname(remote_file)
        if remote_parent not in seen_dirs:
            seen_dirs.add(remote_parent)
            extra_dirs.append(remote_parent)
        uploads.append((path, remote_file))
    return extra_dirs, uploads


def _build_full_upload_plan(
    title_dir: Path,
    *,
    orbitals_ini: Path | None = None,
    shader_cache_dir: Path | None = None,
    game_dir: Path | None = None,
    include_shaders: bool = False,
) -> tuple[list[str], list[tuple[Path, str]]]:
    """Build directory creation list and ordered upload plan with ``param.json`` strictly LAST."""
    eboot = title_dir / "eboot.bin"
    libc_prx = title_dir / "sce_module" / "libc.prx"
    param_json = title_dir / "sce_sys" / "param.json"

    for required in (eboot, libc_prx, param_json):
        if not required.is_file():
            raise FileNotFoundError(f"Missing required deployment artifact: {required}")

    dirs: list[str] = [assert_safe_remote(d) for d in PLANNED_REMOTE_DIRS]
    plan: list[tuple[Path, str]] = [
        (eboot, _assert_writable_remote(f"{REMOTE_TITLE_ROOT}/eboot.bin")),
        (libc_prx, _assert_writable_remote(f"{REMOTE_TITLE_ROOT}/sce_module/libc.prx")),
    ]

    for art_name in ("icon0.png", "pic0.dds", "pic1.dds"):
        art_path = title_dir / "sce_sys" / art_name
        if art_path.is_file():
            plan.append((art_path, _assert_writable_remote(f"{REMOTE_TITLE_ROOT}/sce_sys/{art_name}")))

    ini_path = Path(orbitals_ini) if orbitals_ini is not None else (title_dir / "Orbitals.ini")
    if ini_path.is_file():
        plan.append((ini_path, _assert_writable_remote(f"{REMOTE_DATA_ROOT}/Orbitals.ini")))

    if include_shaders and shader_cache_dir is not None:
        sc = Path(shader_cache_dir)
        pack = sc if sc.is_file() else (sc / "orbitals_shaders.pack")
        if pack.is_file():
            plan.append((pack, _assert_writable_remote(f"{REMOTE_DATA_ROOT}/Orbitals_nvn/cache/orbitals_shaders.pack")))
        elif sc.is_dir():
            extra_dirs, shader_uploads = _collect_tree_uploads(sc, f"{REMOTE_DATA_ROOT}/Orbitals_nvn/cache")
            dirs.extend(extra_dirs)
            plan.extend(shader_uploads)

    if game_dir is not None and Path(game_dir).is_dir():
        for sub in ("exefs", "romfs"):
            sub_dir = Path(game_dir) / sub
            if sub_dir.is_dir():
                extra_dirs, sub_uploads = _collect_tree_uploads(
                    sub_dir,
                    f"{REMOTE_DATA_ROOT}/Orbitals_data/{sub}",
                )
                dirs.extend(extra_dirs)
                plan.extend(sub_uploads)
        ent_tbl = Path(game_dir) / "ent_table.bin"
        if ent_tbl.is_file():
            plan.append((ent_tbl, _assert_writable_remote(f"{REMOTE_DATA_ROOT}/Orbitals_data/ent_table.bin")))

    # param.json MUST be uploaded strictly LAST so shadowmount only registers a complete bundle.
    plan.append((param_json, _assert_writable_remote(f"{REMOTE_TITLE_ROOT}/sce_sys/param.json")))

    dedup_dirs = list(dict.fromkeys(dirs))
    return dedup_dirs, plan


def deploy_full_title(
    host: str,
    port: int = 2121,
    title_dir: Path = DEFAULT_TITLE_DIR,
    *,
    orbitals_ini: Path | None = None,
    shader_cache_dir: Path | None = DEFAULT_SHADER_CACHE_DIR,
    game_dir: Path | None = None,
    include_shaders: bool = False,
    force: bool = False,
    dry_run: bool = False,
    ftp_factory: Callable[[], Any] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> DeployResult:
    """Deploy the complete PPSA99201 bundle and PS5 data layout over passive FTP."""
    resolved_title = Path(title_dir)
    dirs, plan = _build_full_upload_plan(
        resolved_title,
        orbitals_ini=orbitals_ini,
        shader_cache_dir=shader_cache_dir,
        game_dir=game_dir,
        include_shaders=include_shaders,
    )

    if dry_run:
        return DeployResult(
            uploaded=[remote for _, remote in plan],
            skipped=[],
            dirs=dirs,
            dry_run=True,
        )

    if not host or not host.strip():
        raise ValueError("PS5 host is required when dry_run is False")

    def _log(msg: str) -> None:
        if progress_cb is not None:
            progress_cb(msg)

    uploaded: list[str] = []
    skipped: list[str] = []

    with DkbFullFtpDeployer(host=host.strip(), port=port, ftp_factory=ftp_factory) as deployer:
        for remote_dir in dirs:
            deployer.mkdir_p(remote_dir)
            deployer.chmod_777(remote_dir)
            _log(f"mkdir {remote_dir}")

        for local_path, remote_path in plan:
            local_size = local_path.stat().st_size
            basename = posixpath.basename(remote_path)
            if not force and local_size > SIZE_SKIP_MIN_BYTES and basename not in ALWAYS_UPLOAD_NAMES:
                remote_size = deployer.size_if_exists(remote_path)
                if should_skip_by_size(remote_path, local_size, remote_size, force=force):
                    skipped.append(remote_path)
                    _log(f"skip (SIZE={local_size}): {remote_path}")
                    continue
            _log(f"upload ({local_size:,} B): {remote_path}")
            uploaded.append(deployer.upload_file(local_path, remote_path))

    return DeployResult(
        uploaded=uploaded,
        skipped=skipped,
        dirs=dirs,
        dry_run=False,
    )
