# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Cross-platform file synchronization engine for Caster plugins.
Safely mirrors plugin source packages from repository checkouts into Caster's live user directory.
"""

import hashlib
import logging
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Union

try:
    from plugins.common.paths import resolve_plugins_dir, resolve_settings_path
except ImportError:
    try:
        from ...common.paths import resolve_plugins_dir, resolve_settings_path
    except ImportError:
        try:
            from caster_user_content.plugins.common.paths import (
                resolve_plugins_dir,
                resolve_settings_path,
            )
        except ImportError:
            from common.paths import resolve_plugins_dir, resolve_settings_path

_logger = logging.getLogger("caster.plugins.plugin_manager.sync")

# File patterns to exclude from synchronization
EXCLUDED_PATTERNS: Set[str] = {
    "__pycache__",
    ".pytest_cache",
    ".git",
    ".gitignore",
    ".DS_Store",
    "config.toml",  # Preserve local user config overrides in destination
}

EXCLUDED_EXTENSIONS: Set[str] = {
    ".pyc",
    ".pyo",
    ".tmp",
    ".bak",
}


def is_dev_link(path: Union[str, Path]) -> bool:
    """
    Returns True if path is a filesystem symlink or a Windows NTFS directory junction.
    Safely handles broken links and Python <3.12 where os.path.islink() returns False for junctions.
    """
    p = Path(path)
    if os.path.islink(p):
        return True
    if sys.platform == "win32":
        try:
            st = os.lstat(p)
        except OSError:
            return False
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs & reparse_attr:
            reparse_tag = getattr(st, "st_reparse_tag", 0)
            mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
            symlink_tag = getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C)
            if reparse_tag in (mount_tag, symlink_tag):
                return True
    return False


def resolve_link_target(path: Union[str, Path]) -> Optional[Path]:
    """Returns normalized target path for a symlink or NTFS junction, or None if not a link."""
    if not is_dev_link(path):
        return None
    try:
        raw = os.readlink(path)
        if sys.platform == "win32" and raw.startswith("\\\\?\\"):
            raw = raw[4:]
        target = Path(raw)
        if not target.is_absolute():
            target = Path(path).parent / target
        return Path(os.path.normpath(os.path.abspath(str(target))))
    except OSError:
        try:
            return Path(os.path.realpath(str(path)))
        except OSError:
            return None


def _paths_point_to_same_dir(link_path: Path, source_path: Path) -> bool:
    """Returns True if link_path is a dev link resolving to the exact same directory as source_path."""
    if not is_dev_link(link_path):
        return False
    if os.path.exists(link_path) and os.path.exists(source_path):
        try:
            return os.path.samefile(link_path, source_path)
        except OSError:
            pass
    target = resolve_link_target(link_path)
    if target is None:
        return False
    return os.path.normcase(os.path.realpath(str(target))) == os.path.normcase(
        os.path.realpath(str(source_path))
    )


def safe_remove_link_or_dir(path: Union[str, Path]) -> None:
    """
    Safely removes a directory or dev link (NTFS junction / symlink).
    Never traverses into or deletes contents of a junction or symlink target.
    """
    p = Path(path)
    if not os.path.lexists(p):
        return

    if is_dev_link(p):
        if sys.platform == "win32":
            try:
                os.rmdir(p)
            except OSError:
                os.unlink(p)
        else:
            os.unlink(p)
        return

    if p.is_dir():
        # Unlink any nested dev links before rmtree so Python <3.12 never traverses junctions
        for root, dirs, _files in os.walk(p, topdown=True, followlinks=False):
            root_path = Path(root)
            keep_dirs: List[str] = []
            for d in dirs:
                child = root_path / d
                if is_dev_link(child):
                    safe_remove_link_or_dir(child)
                else:
                    keep_dirs.append(d)
            dirs[:] = keep_dirs
        shutil.rmtree(p, ignore_errors=False)
    else:
        os.unlink(p)


def _create_dev_link(link_path: Path, target_path: Path) -> None:
    """
    Creates an NTFS directory junction on Windows (no elevation required) or a
    directory symlink on POSIX pointing link_path to target_path.
    """
    link_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_target = target_path.resolve()
    if sys.platform == "win32":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(resolved_target)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            err_detail = (res.stderr or res.stdout or "").strip()
            raise OSError(
                f"Failed to create NTFS junction {link_path} -> {resolved_target}: {err_detail}"
            )
    else:
        os.symlink(str(resolved_target), str(link_path), target_is_directory=True)


def compute_file_sha256(file_path: Path) -> str:
    """Calculates SHA-256 hash of a file for deterministic content equality."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def should_ignore(path: Path) -> bool:
    """Returns True if the path or any of its components match exclusion rules."""
    for part in path.parts:
        if part in EXCLUDED_PATTERNS or part.startswith(".bak_"):
            return True
    if path.suffix.lower() in EXCLUDED_EXTENSIONS:
        return True
    return False


def resolve_default_target_dir() -> Path:
    """Resolves the standard destination directory in Caster user space."""
    return resolve_plugins_dir()


class PluginSyncEngine:
    """
    Synchronizes plugin directory trees between source repository and live user space.
    Operates identically across Windows, Linux, and macOS.
    """

    def __init__(
        self,
        source_dir: Optional[Union[str, Path]] = None,
        target_dir: Optional[Union[str, Path]] = None,
    ):
        if target_dir is None:
            self._target_dir = resolve_default_target_dir()
        else:
            self._target_dir = Path(target_dir).resolve()

        if source_dir is None:
            resolved = self.resolve_local_source_dir(target_dir=self._target_dir)
            if resolved is not None:
                self._source_dir = resolved
            else:
                current_file = Path(__file__).resolve()
                self._source_dir = current_file.parents[2]
        else:
            self._source_dir = Path(source_dir).resolve()

    @classmethod
    def resolve_local_source_dir(cls, target_dir: Optional[Union[str, Path]] = None) -> Optional[Path]:
        """
        Resolves local source plugins repository directory across environment variables,
        settings.toml configuration, manifest location, and workspace paths.
        Avoids returning the target user directory itself.
        """
        target = Path(target_dir).resolve() if target_dir is not None else resolve_default_target_dir()

        # 1. Environment variable override
        repo_env = os.environ.get("CASTER_PLUGINS_REPO")
        if repo_env:
            p = Path(repo_env).resolve()
            cand = p if p.name == "plugins" else (p / "plugins")
            if cand.is_dir() and cand.resolve() != target:
                return cand.resolve()

        # 2. Local registry path in settings.toml
        try:
            settings_path = resolve_settings_path()
            if settings_path.exists():
                import tomlkit
                with open(settings_path, "r", encoding="utf-8") as f:
                    doc = tomlkit.parse(f.read())
                reg_path = doc.get("plugins_config", {}).get("local_registry_path")
                if reg_path:
                    cand = Path(reg_path).resolve().parent / "plugins"
                    if cand.is_dir() and cand.resolve() != target:
                        return cand.resolve()
        except Exception:
            pass

        # 3. Repository root relative to this file
        current_file = Path(__file__).resolve()
        possible_manifest = current_file.parents[3] / "manifest.json"
        if possible_manifest.exists():
            cand = possible_manifest.parent / "plugins"
            if cand.is_dir() and cand.resolve() != target:
                return cand.resolve()

        # 4. Standard developer workspace paths
        for dev_cand in [
            Path.home() / "Documents" / "repos" / "caster-plugins" / "plugins",
            current_file.parents[2],
        ]:
            if dev_cand.is_dir() and dev_cand.resolve() != target:
                return dev_cand.resolve()

        return None

    @property
    def source_dir(self) -> Path:
        return self._source_dir

    @property
    def target_dir(self) -> Path:
        return self._target_dir

    @staticmethod
    def is_dev_link(path: Union[str, Path]) -> bool:
        """Returns True if path is a filesystem symlink or a Windows NTFS directory junction."""
        return is_dev_link(path)

    def discover_source_plugins(self) -> List[str]:
        """Returns list of plugin package directory names available in source repository."""
        if not self._source_dir.exists() or not self._source_dir.is_dir():
            return []

        plugins = []
        for child in sorted(self._source_dir.iterdir()):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            if (child / "metadata.toml").exists() or (child / "plugin.py").exists() or (child / "__init__.py").exists():
                plugins.append(child.name)
        return plugins

    def get_plugin_drift(self, plugin_name: str) -> Dict[str, Any]:
        """
        Audits file drift between source and target directories for a single plugin.
        """
        src_plugin = self._source_dir / plugin_name
        dst_plugin = self._target_dir / plugin_name

        if not src_plugin.exists() or not src_plugin.is_dir():
            return {
                "plugin_name": plugin_name,
                "status": "missing_in_source",
                "linked": False,
                "added_files": [],
                "modified_files": [],
                "stale_files": [],
                "unchanged_files": [],
            }

        all_src_files = sorted(
            str(p.relative_to(src_plugin)).replace("\\", "/")
            for p in src_plugin.rglob("*")
            if p.is_file() and not should_ignore(p.relative_to(src_plugin))
        )

        # Detect live dev junction/symlink already pointing to the exact same source directory
        if _paths_point_to_same_dir(dst_plugin, src_plugin):
            return {
                "plugin_name": plugin_name,
                "status": "linked",
                "linked": True,
                "added_files": [],
                "modified_files": [],
                "stale_files": [],
                "unchanged_files": all_src_files,
            }

        # Missing target, broken dev link, or dev link pointing to a different directory
        if (
            not dst_plugin.exists()
            or not dst_plugin.is_dir()
            or is_dev_link(dst_plugin)
        ):
            return {
                "plugin_name": plugin_name,
                "status": "missing_in_target",
                "linked": False,
                "added_files": all_src_files,
                "modified_files": [],
                "stale_files": [],
                "unchanged_files": [],
            }

        added: List[str] = []
        modified: List[str] = []
        stale: List[str] = []
        unchanged: List[str] = []

        src_files: Dict[str, Path] = {}
        for p in src_plugin.rglob("*"):
            if p.is_file():
                rel_path = p.relative_to(src_plugin)
                if not should_ignore(rel_path):
                    src_files[str(rel_path).replace("\\", "/")] = p

        dst_files: Dict[str, Path] = {}
        for p in dst_plugin.rglob("*"):
            if p.is_file():
                rel_path = p.relative_to(dst_plugin)
                if not should_ignore(rel_path):
                    dst_files[str(rel_path).replace("\\", "/")] = p

        for rel, src_path in src_files.items():
            if rel not in dst_files:
                added.append(rel)
            else:
                dst_path = dst_files[rel]
                if compute_file_sha256(src_path) == compute_file_sha256(dst_path):
                    unchanged.append(rel)
                else:
                    modified.append(rel)

        for rel in dst_files:
            if rel not in src_files:
                stale.append(rel)

        status = "synced" if (not added and not modified and not stale) else "drifted"

        return {
            "plugin_name": plugin_name,
            "status": status,
            "linked": False,
            "added_files": sorted(added),
            "modified_files": sorted(modified),
            "stale_files": sorted(stale),
            "unchanged_files": sorted(unchanged),
        }

    def get_all_drift(self) -> Dict[str, Dict[str, Any]]:
        """Audits drift across all available source plugins."""
        plugins = self.discover_source_plugins()
        return {p: self.get_plugin_drift(p) for p in plugins}

    def cleanup_stale_bytecode(
        self,
        plugin_dir: Path,
        dry_run: bool = False,
        pending_deleted_files: Optional[Set[str]] = None,
    ) -> List[str]:
        """
        Walks __pycache__ directories under plugin_dir and removes .pyc/.pyo files whose
        corresponding .py source file no longer exists in the parent directory.
        Removes empty __pycache__ directories left behind.
        """
        if not plugin_dir.exists() or not plugin_dir.is_dir() or is_dev_link(plugin_dir):
            return []

        removed: List[str] = []
        pending = pending_deleted_files or set()

        for root, _dirs, files in os.walk(plugin_dir, topdown=False, followlinks=False):
            root_path = Path(root)
            if root_path.name != "__pycache__":
                continue

            parent_dir = root_path.parent
            for fname in sorted(files):
                if not fname.lower().endswith((".pyc", ".pyo")):
                    continue
                module_stem = fname.split(".", 1)[0]
                expected_src = parent_dir / f"{module_stem}.py"
                try:
                    expected_rel = str(expected_src.relative_to(plugin_dir)).replace("\\", "/")
                except ValueError:
                    expected_rel = ""

                if not expected_src.exists() or expected_rel in pending:
                    pyc_path = root_path / fname
                    rel_pyc = str(pyc_path.relative_to(plugin_dir)).replace("\\", "/")
                    if not dry_run:
                        try:
                            pyc_path.unlink()
                            removed.append(rel_pyc)
                        except OSError as ex:
                            _logger.warning("Failed to remove stale bytecode %s: %s", pyc_path, ex)
                    else:
                        removed.append(rel_pyc)

            if not dry_run:
                try:
                    if root_path.exists() and not any(root_path.iterdir()):
                        os.rmdir(root_path)
                except OSError:
                    pass

        return sorted(removed)

    def sync_plugin(
        self,
        plugin_name: str,
        dry_run: bool = False,
        prune_stale: bool = True,
    ) -> Dict[str, Any]:
        """
        Synchronizes a single plugin package from source to target.
        Detects active dev links pointing to the same source directory and skips
        destructive overwrite. Cleans stale .pyc/.pyo files and empty __pycache__ dirs.
        """
        drift = self.get_plugin_drift(plugin_name)
        if drift["status"] == "missing_in_source":
            raise FileNotFoundError(f"Plugin '{plugin_name}' not found in source directory {self._source_dir}")

        src_plugin = self._source_dir / plugin_name
        dst_plugin = self._target_dir / plugin_name

        if drift.get("linked"):
            return {
                "plugin_name": plugin_name,
                "dry_run": dry_run,
                "linked": True,
                "copied": [],
                "deleted": [],
                "pruned_bytecode": [],
                "unchanged_count": len(drift["unchanged_files"]),
            }

        copied: List[str] = []
        deleted: List[str] = []
        pruned_bytecode: List[str] = []

        if not dry_run:
            # Replace broken or mismatched dev links safely without touching their targets
            if is_dev_link(dst_plugin):
                safe_remove_link_or_dir(dst_plugin)

            dst_plugin.mkdir(parents=True, exist_ok=True)

            # Copy added and modified files
            for rel in drift["added_files"] + drift["modified_files"]:
                src_file = src_plugin / Path(rel)
                dst_file = dst_plugin / Path(rel)
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                copied.append(rel)

            # Prune stale files and stale bytecode if requested
            if prune_stale:
                for rel in drift["stale_files"]:
                    dst_file = dst_plugin / Path(rel)
                    if dst_file.exists():
                        try:
                            dst_file.unlink()
                            deleted.append(rel)
                        except OSError as ex:
                            _logger.warning("Failed to remove stale file %s: %s", dst_file, ex)

                pruned_bytecode = self.cleanup_stale_bytecode(dst_plugin, dry_run=False)

                # Clean up empty parent directories after source and bytecode pruning
                for root, dirs, files in os.walk(dst_plugin, topdown=False, followlinks=False):
                    root_path = Path(root)
                    if root_path != dst_plugin:
                        try:
                            if not any(root_path.iterdir()):
                                os.rmdir(root_path)
                        except OSError:
                            pass
        else:
            if prune_stale and dst_plugin.exists() and dst_plugin.is_dir() and not is_dev_link(dst_plugin):
                pruned_bytecode = self.cleanup_stale_bytecode(
                    dst_plugin,
                    dry_run=True,
                    pending_deleted_files=set(drift["stale_files"]),
                )

        return {
            "plugin_name": plugin_name,
            "dry_run": dry_run,
            "linked": False,
            "copied": sorted(copied if not dry_run else (drift["added_files"] + drift["modified_files"])),
            "deleted": sorted(deleted if not dry_run else drift["stale_files"]),
            "pruned_bytecode": sorted(pruned_bytecode),
            "unchanged_count": len(drift["unchanged_files"]),
        }

    def sync_all(
        self,
        dry_run: bool = False,
        prune_stale: bool = True,
        prune_orphans: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        """Synchronizes all source plugins into target user directory."""
        if prune_orphans:
            self.prune_orphaned_plugins(dry_run=dry_run)
        plugins = self.discover_source_plugins()
        results = {}
        for name in plugins:
            results[name] = self.sync_plugin(name, dry_run=dry_run, prune_stale=prune_stale)
        return results

    def link_plugin_dev(
        self,
        plugin_name: str,
        source_dir: Optional[Union[str, Path]] = None,
        target_dir: Optional[Union[str, Path]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Opt-in developer mode: creates an NTFS directory junction (Windows) or symlink (POSIX)
        in target_dir pointing directly to the source plugin directory.
        Safely unlinks an existing dev link before replacing without touching source files.
        """
        src_base = Path(source_dir).resolve() if source_dir is not None else self._source_dir
        dst_base = Path(target_dir).resolve() if target_dir is not None else self._target_dir

        src_plugin = src_base / plugin_name
        dst_plugin = dst_base / plugin_name

        if not src_plugin.exists() or not src_plugin.is_dir():
            raise FileNotFoundError(f"Plugin '{plugin_name}' not found in source directory {src_base}")

        if _paths_point_to_same_dir(dst_plugin, src_plugin):
            return {
                "plugin_name": plugin_name,
                "status": "already_linked",
                "source": str(src_plugin),
                "target": str(dst_plugin),
                "dry_run": dry_run,
            }

        if not dry_run:
            if os.path.lexists(dst_plugin):
                safe_remove_link_or_dir(dst_plugin)
            _create_dev_link(dst_plugin, src_plugin)

        return {
            "plugin_name": plugin_name,
            "status": "linked",
            "source": str(src_plugin),
            "target": str(dst_plugin),
            "dry_run": dry_run,
        }

    def unlink_plugin_dev(
        self,
        plugin_name: str,
        target_dir: Optional[Union[str, Path]] = None,
        dry_run: bool = False,
    ) -> bool:
        """
        Safely removes an NTFS junction or symlink for plugin_name without deleting source files.
        Returns True if a dev link existed and was unlinked (or would be in dry_run).
        """
        dst_base = Path(target_dir).resolve() if target_dir is not None else self._target_dir
        dst_plugin = dst_base / plugin_name
        if not is_dev_link(dst_plugin):
            return False
        if not dry_run:
            safe_remove_link_or_dir(dst_plugin)
        return True

    def link_all_dev(
        self,
        source_dir: Optional[Union[str, Path]] = None,
        target_dir: Optional[Union[str, Path]] = None,
        dry_run: bool = False,
        prune_orphans: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        """Links all discoverable source plugins into target_dir using dev junctions or symlinks."""
        engine = (
            self
            if (source_dir is None and target_dir is None)
            else PluginSyncEngine(
                source_dir=source_dir if source_dir is not None else self._source_dir,
                target_dir=target_dir if target_dir is not None else self._target_dir,
            )
        )
        if prune_orphans:
            engine.prune_orphaned_plugins(dry_run=dry_run)
        results: Dict[str, Dict[str, Any]] = {}
        for name in engine.discover_source_plugins():
            results[name] = engine.link_plugin_dev(name, dry_run=dry_run)
        return results

    def discover_target_plugins(self) -> List[str]:
        """
        Returns list of installed plugin directory names (including dev links) in target directory.
        Never includes hidden entries, dunder entries (__pycache__, __init__.py), or non-directory files.
        """
        if not self._target_dir.exists() or not self._target_dir.is_dir():
            return []

        plugins: List[str] = []
        for child in sorted(self._target_dir.iterdir()):
            if child.name.startswith((".", "_")):
                continue
            if is_dev_link(child):
                plugins.append(child.name)
                continue
            if not child.is_dir():
                continue
            plugins.append(child.name)
        return plugins

    def get_orphaned_plugins(self) -> List[str]:
        """Returns list of plugin names present in target directory but absent from source repository."""
        if not self._source_dir.exists() or not self._source_dir.is_dir():
            return []
        source_plugins = set(self.discover_source_plugins())
        return [p for p in self.discover_target_plugins() if p not in source_plugins]

    def prune_orphaned_plugins(
        self,
        dry_run: bool = False,
        source_dir: Optional[Union[str, Path]] = None,
        target_dir: Optional[Union[str, Path]] = None,
    ) -> List[str]:
        """
        Removes plugin directories (or dev links) in target directory that no longer exist
        in source repository. Safely unlinks junctions/symlinks without deleting target contents.
        """
        engine = (
            self
            if (source_dir is None and target_dir is None)
            else PluginSyncEngine(
                source_dir=source_dir if source_dir is not None else self._source_dir,
                target_dir=target_dir if target_dir is not None else self._target_dir,
            )
        )
        orphaned = engine.get_orphaned_plugins()
        pruned: List[str] = []
        for name in orphaned:
            target_plugin = engine.target_dir / name
            if not dry_run and os.path.lexists(target_plugin):
                try:
                    safe_remove_link_or_dir(target_plugin)
                    pruned.append(name)
                except OSError as ex:
                    _logger.warning("Failed to remove orphaned plugin directory %s: %s", target_plugin, ex)
            else:
                pruned.append(name)
        return pruned
