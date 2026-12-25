# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Thread-safe, atomic persistence store for plugin configuration parameters.
"""

import json
import logging
from pathlib import Path
import threading
from typing import Any, Dict, Optional, Union

try:
    from plugins.common.paths import atomic_write_text, resolve_user_dir
except ImportError:
    try:
        from ...common.paths import atomic_write_text, resolve_user_dir
    except ImportError:
        try:
            from caster_user_content.plugins.common.paths import (
                atomic_write_text,
                resolve_user_dir,
            )
        except ImportError:
            from common.paths import atomic_write_text, resolve_user_dir

from .options import OptionDefinition, validate_and_coerce
from .storage import SettingsTomlStore

_logger = logging.getLogger("caster.plugins.plugin_manager.config_store")

CasterTomlConfigStore = SettingsTomlStore


class LocalJsonConfigStore:
    """
    Thread-safe JSON file configuration adapter with atomic write-and-replace semantics.
    """

    def __init__(self, file_path: Optional[Union[str, Path]] = None):
        if file_path is None:
            self._path = resolve_user_dir() / "plugin_configs.json"
        else:
            self._path = Path(file_path).resolve()

        self._lock = threading.RLock()
        self._cached_configs: Dict[str, Dict[str, Any]] = {}
        self._is_loaded = False

    @property
    def path(self) -> Path:
        return self._path

    def _ensure_loaded(self):
        if self._is_loaded:
            return

        if not self._path.exists():
            self._cached_configs = {}
            self._is_loaded = True
            return

        try:
            content = self._path.read_text(encoding="utf-8").strip()
            if not content:
                self._cached_configs = {}
            else:
                data = json.loads(content)
                if isinstance(data, dict):
                    self._cached_configs = {
                        str(k): dict(v) for k, v in data.items() if isinstance(v, dict)
                    }
                else:
                    self._cached_configs = {}
        except Exception as ex:
            _logger.warning("Failed to parse plugin config store from %s: %s", self._path, ex)
            self._cached_configs = {}

        self._is_loaded = True

    def get_plugin_config(
        self, plugin_name: str, definitions: Dict[str, OptionDefinition]
    ) -> Dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            overrides = self._cached_configs.get(plugin_name, {})
            effective: Dict[str, Any] = {}

            for opt_name, defn in definitions.items():
                if opt_name in overrides:
                    raw_val = overrides[opt_name]
                    is_valid, coerced_val, _ = validate_and_coerce(defn, raw_val)
                    if is_valid:
                        effective[opt_name] = coerced_val
                    else:
                        effective[opt_name] = defn.default
                else:
                    effective[opt_name] = defn.default

            return effective

    def set_plugin_config(
        self,
        plugin_name: str,
        config: Dict[str, Any],
        definitions: Dict[str, OptionDefinition],
    ) -> Dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            valid_overrides: Dict[str, Any] = {}
            for key, val in config.items():
                if key in definitions:
                    defn = definitions[key]
                    is_valid, coerced_val, err_msg = validate_and_coerce(defn, val)
                    if not is_valid:
                        raise ValueError(f"Invalid value for option '{key}': {err_msg}")
                    valid_overrides[key] = coerced_val

            self._cached_configs[plugin_name] = valid_overrides
            self._flush_to_disk()
            return self.get_plugin_config(plugin_name, definitions)

    def reset_plugin_config(
        self, plugin_name: str, definitions: Dict[str, OptionDefinition]
    ) -> Dict[str, Any]:
        with self._lock:
            self._ensure_loaded()
            if plugin_name in self._cached_configs:
                del self._cached_configs[plugin_name]
                self._flush_to_disk()
            return self.get_plugin_config(plugin_name, definitions)

    def _flush_to_disk(self):
        payload = json.dumps(self._cached_configs, indent=2, sort_keys=True)
        try:
            atomic_write_text(self._path, payload, prefix="plugin_configs_")
        except Exception as ex:
            _logger.error("Failed to atomically save plugin configs to %s: %s", self._path, ex)
            raise


def PluginConfigStore(file_path: Optional[Union[str, Path]] = None):  # noqa: N802
    """
    Factory creating a configuration store. Selects LocalJsonConfigStore if a .json path
    is provided; otherwise returns SettingsTomlStore targeting settings.toml.
    """
    if file_path is not None and str(file_path).endswith(".json"):
        return LocalJsonConfigStore(file_path=file_path)
    return SettingsTomlStore(file_path=file_path)
