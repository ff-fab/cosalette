"""Path, version, and repo-root utility helpers for the package CLI."""

from __future__ import annotations

import contextlib
import os
import tempfile
from importlib.metadata import version
from pathlib import Path


def _get_package_assets_dir() -> Path:
    """Get the path to packaged guidance assets."""
    try:
        import cosalette

        package_path = Path(cosalette.__file__).parent
        return package_path / "assets" / "guidance"
    except ImportError, AttributeError:
        # Fallback if running in development
        return Path(__file__).parent.parent / "assets" / "guidance"


def _get_version() -> str:
    """Get the cosalette package version."""
    try:
        return version("cosalette")
    except Exception:
        return "unknown"


def _is_git_marker(marker: Path) -> bool:
    """Return True if *marker* is a ``.git`` entry that git itself would accept.

    A repository has a ``.git`` directory holding ``HEAD``; a linked worktree or
    submodule has a ``.git`` file whose first line is ``gitdir: <path>``.  A bare
    or empty ``.git`` directory (left behind by a tool or a test) is not a
    repository, so it must not capture the upward search.
    """
    if marker.is_dir():
        return (marker / "HEAD").is_file()
    if marker.is_file():
        try:
            with marker.open("rb") as handle:
                return handle.read(8) == b"gitdir: "
        except OSError:
            return False
    return False


def _find_repo_root() -> Path:
    """Walk up from cwd to find the repository root (a valid .git marker).

    Falls back to cwd if no .git directory or file is found.
    """
    current = Path.cwd().resolve()
    for parent in [current, *current.parents]:
        if _is_git_marker(parent / ".git"):
            return parent
    return Path.cwd()


def _find_instructions_dir() -> Path:
    """Return the canonical instructions directory relative to the repo root."""
    return _find_repo_root() / ".github" / "instructions"


def _get_canonical_relative_path(target: Path) -> str:
    """Get a robust relative path to the target from the repo root.

    Falls back to absolute path if relative calculation fails.
    """
    try:
        return str(target.resolve().relative_to(_find_repo_root().resolve()))
    except ValueError:
        return str(target.resolve())


def _is_canonical_default_target(target: Path) -> bool:
    """Check if the target is the canonical default instructions file.

    Returns True only for .github/instructions/cosalette.instructions.md
    """
    try:
        target_resolved = target.resolve()
        canonical_default = (
            _find_repo_root() / ".github" / "instructions" / "cosalette.instructions.md"
        ).resolve()
        return target_resolved == canonical_default
    except OSError:
        # If path resolution fails, be conservative and return False
        return False


def _atomic_write_text(file_path: Path, content: str) -> None:
    """Write *content* to *file_path* atomically via a sibling temp file.

    Uses ``os.replace()`` (POSIX ``rename(2)``) so the destination path is
    replaced rather than followed, guarding against a symlink race after the
    caller's ``is_symlink()`` check (CWE-59 hardening).
    """
    tmp_fd, tmp_path = tempfile.mkstemp(
        dir=file_path.parent, prefix=f".{file_path.name}.tmp"
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, file_path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise
