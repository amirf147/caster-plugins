# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Filesystem scanner and metadata parser for Caster plugins.
Supports isolated TOML parsing and manifest reconciliation with per-directory fault containment.
"""

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import tomlkit

try:
    from plugins.common.paths import resolve_plugins_dir
except ImportError:
    try:
        from ...common.paths import resolve_plugins_dir
    except ImportError:
        try:
            from caster_user_content.plugins.common.paths import resolve_plugins_dir
        except ImportError:
            from common.paths import resolve_plugins_dir

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]

from .manifest import ManifestResolver
from .models import PluginHealthState, PluginMetadata, PluginRecord
from .options import OptionDefinition

_logger = logging.getLogger("caster.plugins.plugin_manager.scanner")


def parse_toml_bytes(data: bytes) -> Dict[str, Any]:
    """Parses TOML bytes using tomlkit, tomllib, or tomli."""
    try:
        doc = tomlkit.parse(data.decode("utf-8"))
        return doc.unwrap() if hasattr(doc, "unwrap") else dict(doc)
    except Exception as ex_tomlkit:
        if tomllib is not None:
            try:
                return tomllib.loads(data.decode("utf-8"))
            except Exception:
                pass
        raise ex_tomlkit


def resolve_default_search_dirs() -> List[Path]:
    """
    Resolves standard plugin search directories across Caster user space and local source.
    """
    dirs: List[Path] = []

    # 1. Caster user content plugins directory
    user_plugins = resolve_plugins_dir()
    if user_plugins.exists() and user_plugins.is_dir():
        dirs.append(user_plugins)

    # 2. Local development repository plugins directory
    repo_plugins = Path(__file__).resolve().parents[2]
    if repo_plugins.exists() and repo_plugins.is_dir() and repo_plugins.name == "plugins" and repo_plugins not in dirs:
        dirs.append(repo_plugins)

    return dirs


class PluginScanner:
    """
    Discovers installed Caster plugins across specified search directories.
    """

    def __init__(self, search_dirs: Optional[List[Union[str, Path]]] = None, manifest_path: Optional[Union[str, Path]] = None):
        if search_dirs is None:
            resolved_defaults = resolve_default_search_dirs()
            if resolved_defaults:
                self._search_dirs = resolved_defaults
            else:
                current_file = Path(__file__).resolve()
                self._search_dirs = [current_file.parents[2]]
        else:
            self._search_dirs = [Path(p).resolve() for p in search_dirs]

        self._manifest_resolver = ManifestResolver(manifest_path=manifest_path)
        self._manifest_path = self._manifest_resolver.manifest_path

    @property
    def manifest_path(self) -> Optional[Path]:
        return self._manifest_resolver.manifest_path

    @property
    def manifest_resolver(self) -> ManifestResolver:
        return self._manifest_resolver

    @property
    def search_dirs(self) -> List[Path]:
        return list(self._search_dirs)

    def scan_directory(self, base_dir: Path) -> Dict[str, PluginRecord]:
        """
        Scans a single directory for subfolders containing plugin metadata.
        Faults in individual plugins, broken links, and circular junctions are
        contained and do not interrupt the scan.
        """
        records: Dict[str, PluginRecord] = {}
        try:
            if not base_dir.exists() or not base_dir.is_dir():
                _logger.debug("Plugin search directory does not exist: %s", base_dir)
                return records
            resolved_base = os.path.normcase(os.path.realpath(str(base_dir)))
            children = sorted(base_dir.iterdir())
        except OSError as ex:
            _logger.warning("Failed to inspect plugin directory %s: %s", base_dir, ex)
            return records

        seen_real_children: Set[str] = set()
        for child in children:
            if child.name.startswith(".") or child.name.startswith("__"):
                continue

            try:
                if not child.is_dir():
                    continue
                resolved_child = os.path.normcase(os.path.realpath(str(child)))
                if resolved_child == resolved_base or resolved_base.startswith(
                    resolved_child + os.sep
                ):
                    _logger.warning(
                        "Skipping circular plugin directory link: %s -> %s",
                        child,
                        resolved_child,
                    )
                    continue
                if resolved_child in seen_real_children:
                    continue
                seen_real_children.add(resolved_child)

                metadata_file = child / "metadata.toml"
                has_metadata = metadata_file.exists()
            except OSError as ex:
                _logger.warning("Skipping unreadable or broken plugin entry %s: %s", child, ex)
                continue

            if has_metadata:
                name, record = self._parse_metadata_file(child, metadata_file)
                records[name] = record
            else:
                # Check if this directory is recognized by manifest.json
                manifest_record = self._match_manifest_entry(child)
                if manifest_record is not None:
                    records[manifest_record.metadata.name] = manifest_record

        return records

    def scan_all(self) -> Dict[str, PluginRecord]:
        """
        Scans all configured search directories and returns aggregated records.
        Earlier search directories take precedence over later directories.
        Deduplicates search directories that resolve to the same real filesystem path.
        """
        all_records: Dict[str, PluginRecord] = {}
        seen_real_dirs: Set[str] = set()
        for search_dir in self._search_dirs:
            try:
                real_dir = os.path.normcase(os.path.realpath(str(search_dir)))
            except OSError:
                real_dir = os.path.normcase(str(search_dir))
            if real_dir in seen_real_dirs:
                continue
            seen_real_dirs.add(real_dir)

            dir_records = self.scan_directory(search_dir)
            for name, record in dir_records.items():
                if name not in all_records:
                    all_records[name] = record
        return all_records

    def _parse_metadata_file(self, plugin_dir: Path, metadata_file: Path) -> Tuple[str, PluginRecord]:
        """
        Parses a single metadata.toml file safely.
        """
        try:
            raw_bytes = metadata_file.read_bytes()
            data = parse_toml_bytes(raw_bytes)

            name = data.get("name", plugin_dir.name)
            version = data.get("version", "0.0.0")
            description = data.get("description", "")
            author = data.get("author", "")
            dependencies = data.get("dependencies", [])
            min_caster_version = data.get("min_caster_version")
            platforms = data.get("platforms", ["windows", "linux", "darwin"])
            entry_point = data.get("entry_point")

            # Parse [options] table
            raw_options = data.get("options", {})
            parsed_options: Dict[str, OptionDefinition] = {}
            if isinstance(raw_options, dict):
                for opt_name, opt_spec in raw_options.items():
                    if isinstance(opt_spec, dict):
                        parsed_options[opt_name] = OptionDefinition.from_dict(opt_name, opt_spec)

            metadata = PluginMetadata(
                name=name,
                version=version,
                description=description,
                author=author,
                dependencies=list(dependencies),
                min_caster_version=min_caster_version,
                platforms=list(platforms),
                entry_point=entry_point,
                plugin_dir=plugin_dir,
                options=parsed_options,
            )
            return name, PluginRecord(metadata=metadata, health=PluginHealthState.READY)

        except Exception as ex:
            _logger.warning("Failed to parse plugin metadata in %s: %s", plugin_dir, ex)
            fallback_metadata = PluginMetadata(
                name=plugin_dir.name,
                version="0.0.0",
                description="Malformed metadata descriptor",
                plugin_dir=plugin_dir,
            )
            return plugin_dir.name, PluginRecord(
                metadata=fallback_metadata,
                health=PluginHealthState.MALFORMED_METADATA,
                diagnostic_message="Metadata parse failure: {}".format(ex),
            )

    def _match_manifest_entry(self, plugin_dir: Path) -> Optional[PluginRecord]:
        """
        Attempts to construct a PluginRecord using ManifestResolver if present.
        """
        entry = self._manifest_resolver.get_plugin_manifest_entry(plugin_dir.name)
        if not entry:
            return None

        try:
            raw_options = entry.get("options", {})
            parsed_options: Dict[str, OptionDefinition] = {}
            if isinstance(raw_options, dict):
                for opt_name, opt_spec in raw_options.items():
                    if isinstance(opt_spec, dict):
                        parsed_options[opt_name] = OptionDefinition.from_dict(opt_name, opt_spec)

            metadata = PluginMetadata(
                name=plugin_dir.name,
                version=entry.get("version", "0.0.0"),
                description=entry.get("description", ""),
                author=entry.get("author", ""),
                dependencies=list(entry.get("dependencies", [])),
                min_caster_version=entry.get("min_caster_version"),
                platforms=list(entry.get("platforms", ["windows", "linux", "darwin"])),
                entry_point=entry.get("entry_point"),
                plugin_dir=plugin_dir,
                options=parsed_options,
            )
            return PluginRecord(metadata=metadata, health=PluginHealthState.READY)
        except Exception as ex:
            _logger.debug("Failed to extract manifest record for %s: %s", plugin_dir, ex)
            return None
