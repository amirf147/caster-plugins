# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Shared common utilities, plugin base classes, and context resolvers for Caster plugins.
"""

from .plugin_base import PluginBase, unregister_printer_handler
from .paths import (
    atomic_write_text,
    resolve_data_dir,
    resolve_plugins_dir,
    resolve_rules_config_path,
    resolve_settings_path,
    resolve_user_dir,
)
from .named_pipe import (
    NamedPipeTransport,
    LengthPrefixedFraming,
    NdjsonFraming,
)
from .desktop_context import (
    DesktopContextProvider,
    ContextSnapshot,
    SemanticZone,
    canonicalize_zone,
    classify_process_zone,
    SHELL_EXCLUDED_CLASSES,
    IDE_PROCESS_NAMES,
    BROWSER_PROCESS_NAMES,
    TERMINAL_PROCESS_NAMES,
    WRITING_PROCESS_NAMES,
)

__all__ = [
    "PluginBase",
    "unregister_printer_handler",
    "atomic_write_text",
    "resolve_data_dir",
    "resolve_plugins_dir",
    "resolve_rules_config_path",
    "resolve_settings_path",
    "resolve_user_dir",
    "NamedPipeTransport",
    "LengthPrefixedFraming",
    "NdjsonFraming",
    "DesktopContextProvider",
    "ContextSnapshot",
    "SemanticZone",
    "canonicalize_zone",
    "classify_process_zone",
    "SHELL_EXCLUDED_CLASSES",
    "IDE_PROCESS_NAMES",
    "BROWSER_PROCESS_NAMES",
    "TERMINAL_PROCESS_NAMES",
    "WRITING_PROCESS_NAMES",
]
