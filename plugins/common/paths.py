# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Canonical path resolution and atomic text file persistence utilities for Caster plugins.
"""

import logging
import os
from pathlib import Path
import tempfile
from typing import Optional, Union

_logger = logging.getLogger("caster.plugins.common.paths")


def resolve_user_dir() -> Path:
    """
    Resolves the canonical Caster user directory across active Caster settings,
    CASTER_USER_DIR, Windows LOCALAPPDATA, and the POSIX ~/.caster fallback.
    """
    try:
        from castervoice.lib import settings

        if getattr(settings, "SETTINGS", None) and "paths" in settings.SETTINGS:
            user_dir = settings.SETTINGS["paths"].get("USER_DIR")
            if user_dir:
                return Path(user_dir).resolve()
    except Exception:
        pass

    env_dir = os.environ.get("CASTER_USER_DIR")
    if env_dir:
        return Path(env_dir).resolve()

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return (Path(local_app_data) / "caster").resolve()

    return (Path.home() / ".caster").resolve()


def resolve_plugins_dir(user_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolves the Caster user plugins directory."""
    base = Path(user_dir).resolve() if user_dir is not None else resolve_user_dir()
    return base / "caster_user_content" / "plugins"


def resolve_settings_path(
    file_path: Optional[Union[str, Path]] = None,
    user_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Resolves the authoritative path to Caster settings.toml across explicit overrides,
    active Caster runtime settings, and user directory fallbacks.
    """
    if file_path is not None:
        return Path(file_path).resolve()

    if user_dir is None:
        try:
            from castervoice.lib import settings

            fn = settings.get_filename()
            if fn:
                return Path(fn).resolve()
        except Exception:
            pass

    base = Path(user_dir).resolve() if user_dir is not None else resolve_user_dir()
    return base / "settings" / "settings.toml"


def resolve_rules_config_path(user_dir: Optional[Union[str, Path]] = None) -> Path:
    """
    Resolves the path to Caster rules.toml across active Caster runtime settings
    and user directory fallbacks.
    """
    if user_dir is None:
        try:
            from castervoice.lib import settings

            if getattr(settings, "SETTINGS", None) and "paths" in settings.SETTINGS:
                cfg_path = settings.SETTINGS["paths"].get("RULES_CONFIG_PATH")
                if cfg_path:
                    return Path(cfg_path).resolve()
        except Exception:
            pass

    base = Path(user_dir).resolve() if user_dir is not None else resolve_user_dir()
    return base / "settings" / "rules.toml"


def resolve_data_dir(user_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolves the Caster user data directory."""
    base = Path(user_dir).resolve() if user_dir is not None else resolve_user_dir()
    return base / "data"


def atomic_write_text(
    path: Union[str, Path],
    content: str,
    encoding: str = "utf-8",
    prefix: Optional[str] = None,
    suffix: str = ".tmp",
) -> Path:
    """
    Atomically writes text content to ``path`` using a temporary file in the target
    directory followed by ``flush()``, ``os.fsync()``, and ``os.replace()``.
    Removes any temporary file on failure.
    """
    target = Path(path).resolve()
    parent_dir = target.parent
    parent_dir.mkdir(parents=True, exist_ok=True)

    tmp_prefix = prefix if prefix is not None else f".{target.stem}_"
    temp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(parent_dir),
            delete=False,
            encoding=encoding,
            prefix=tmp_prefix,
            suffix=suffix,
        ) as temp_file:
            temp_path = temp_file.name
            temp_file.write(content)
            temp_file.flush()
            os.fsync(temp_file.fileno())

        os.replace(temp_path, str(target))
        temp_path = None
        return target
    except Exception:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise
