# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Taskbar HUD Plugin

Integrates Caster voice recognition and mic telemetry with the Windows 11
Taskbar HUD Windhawk mod via Named Pipe with unified desktop context.
"""

import logging
import sys

from castervoice.lib import printer
try:
    from castervoice.lib.plugin import PluginBase
except ImportError:
    try:
        from plugins.common.plugin_base import PluginBase
    except ImportError:
        try:
            from ..common.plugin_base import PluginBase
        except ImportError:
            try:
                from caster_user_content.plugins.common.plugin_base import PluginBase
            except ImportError:
                from common.plugin_base import PluginBase

try:
    from plugins.common.plugin_base import unregister_printer_handler
except ImportError:
    try:
        from ..common.plugin_base import unregister_printer_handler
    except ImportError:
        try:
            from caster_user_content.plugins.common.plugin_base import unregister_printer_handler
        except ImportError:
            from common.plugin_base import unregister_printer_handler

try:
    from plugins.common.desktop_context import DesktopContextProvider
except ImportError:
    try:
        from ..common.desktop_context import DesktopContextProvider
    except ImportError:
        try:
            from caster_user_content.plugins.common.desktop_context import DesktopContextProvider
        except ImportError:
            from common.desktop_context import DesktopContextProvider

from .bridge import TaskbarHudBridgeClient
from .printer_handler import TaskbarHudPrintHandler
try:
    from plugins.common.context_resolver import resolve_active_rules
except ImportError:
    try:
        from ..common.context_resolver import resolve_active_rules
    except ImportError:
        try:
            from caster_user_content.plugins.common.context_resolver import resolve_active_rules
        except ImportError:
            from common.context_resolver import resolve_active_rules

_logger = logging.getLogger("caster.plugins.taskbar_hud")


class TaskbarHudPlugin(PluginBase):
    name = "taskbar_hud"
    version = "1.1.0"
    description = "Windows 11 Taskbar HUD Windhawk Mod Bridge with Decoupled Context Engine"

    def __init__(self):
        super(TaskbarHudPlugin, self).__init__()
        self._bridge = None
        self._print_handler = None
        self._running = False

    def initialize(self, nexus, config):
        super(TaskbarHudPlugin, self).initialize(nexus, config)
        if sys.platform != "win32":
            _logger.warning("taskbar_hud plugin is only supported on Windows (win32). Skipping initialization.")
            return

        pipe_name = config.get("pipe_name") or "CasterTaskbarHud"
        self._bridge = TaskbarHudBridgeClient.get_instance(pipe_name=pipe_name)

        # 1. Register delegating printer message handler
        self._print_handler = TaskbarHudPrintHandler(bridge=self._bridge)
        printer.get_delegating_handler().register_handler(self._print_handler)

        # 2. Register mic state observer on EngineModesManager
        if nexus and hasattr(nexus, "engine_modes_manager") and nexus.engine_modes_manager:
            nexus.engine_modes_manager.add_mic_listener(self._on_mic_mode_changed)

    def _on_mic_mode_changed(self, mode):
        """Dispatches mic state transitions to Taskbar HUD."""
        if not self._bridge:
            return
        status = "sleeping" if mode in ("sleeping", "off") else "idle"
        command = "Sleeping" if mode in ("sleeping", "off") else "Ready"
        self._bridge.send_update(
            mic_state=mode,
            status=status,
            command=command,
        )

    def _on_desktop_context_changed(self, snapshot):
        """Forwards desktop context snapshots and active rules to Taskbar HUD."""
        if not self._bridge or not self._running:
            return

        zone = "--"
        raw_zone = ""
        if snapshot.is_adce_connected:
            raw_zone = (getattr(snapshot, "raw_semantic_zone", "") or "").strip()
            if raw_zone and raw_zone.lower() not in ("unknown", "--"):
                zone = raw_zone

        rules_str = "Global"

        if snapshot.process_name or snapshot.window_title:
            try:
                active = resolve_active_rules(
                    process_name=snapshot.process_name,
                    window_title=snapshot.window_title,
                    semantic_zone=(
                        (raw_zone or snapshot.semantic_zone)
                        if snapshot.is_adce_connected
                        else ""
                    ),
                    hwnd=snapshot.hwnd,
                )
                rules_str = ", ".join(active) if active else "Global"
            except Exception as ex:
                _logger.debug("Context resolution error: %s", ex)

        if self._bridge._cached_rules != rules_str or self._bridge._cached_zone != zone:
            _logger.debug(
                "[Taskbar HUD] Focus: '%s' -> Rules: '%s' | Zone: '%s'",
                snapshot.process_name,
                rules_str,
                zone,
            )

        self._bridge.send_update(adce_zone=zone, rules=rules_str)

    def start(self):
        super(TaskbarHudPlugin, self).start()
        if sys.platform != "win32":
            return
        self._running = True

        if self._bridge:
            # Seed initial baseline state before starting transport so first connect replays real mic state
            current_mic = "on"
            if self._nexus and hasattr(self._nexus, "engine_modes_manager") and self._nexus.engine_modes_manager:
                current_mic = self._nexus.engine_modes_manager.get_mic_mode() or "on"

            status = "sleeping" if current_mic in ("sleeping", "off") else "idle"
            command = "Sleeping" if current_mic in ("sleeping", "off") else "Ready"

            self._bridge.send_update(
                mic_state=current_mic,
                status=status,
                command=command,
                rules="Global",
                adce_zone="--",
            )
            self._bridge.start()

        if DesktopContextProvider:
            DesktopContextProvider.get_instance().add_listener(self._on_desktop_context_changed)

    def stop(self):
        super(TaskbarHudPlugin, self).stop()
        self._running = False

        if DesktopContextProvider:
            DesktopContextProvider.get_instance().remove_listener(self._on_desktop_context_changed)

        if self._bridge:
            self._bridge.stop()
        if self._print_handler:
            unregister_printer_handler(self._print_handler)
            self._print_handler = None
        if self._nexus and hasattr(self._nexus, "engine_modes_manager") and self._nexus.engine_modes_manager:
            try:
                self._nexus.engine_modes_manager.remove_mic_listener(self._on_mic_mode_changed)
            except Exception:
                pass


def get_plugin():
    return TaskbarHudPlugin()
