# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Fallback PluginBase interface for environments where Caster core plugin framework
is not yet installed in site-packages or upstream dependencies.
"""


class PluginBase(object):
    """
    Abstract base class establishing the lifecycle contract for Caster plugins.
    """

    name = "base_plugin"
    version = "0.1.0"
    description = "Base Caster Plugin"
    aliases = []

    def __init__(self):
        self._nexus = None
        self._config = {}
        self._is_running = False

    @property
    def is_running(self):
        return self._is_running

    def initialize(self, nexus, config):
        """
        Called during Caster startup prior to speech engine initialization.
        """
        self._nexus = nexus
        self._config = config or {}

    def start(self):
        """
        Called after engine configuration has completed.
        """
        self._is_running = True

    def stop(self):
        """
        Called during Caster shutdown or reload.
        """
        self._is_running = False

    def get_rules(self):
        """
        Returns a list of Dragonfly Rule classes or (RuleClass, RuleDetails) tuples.
        """
        return []


def unregister_printer_handler(handler) -> bool:
    """
    Safely unregisters a message handler from Caster's delegating printer pipeline.

    Prefers ``unregister_handler()`` when exposed by the host Caster runtime,
    falling back to direct ``_handlers`` removal on older builds.
    """
    if handler is None:
        return False

    try:
        from castervoice.lib import printer
    except ImportError:
        return False

    if not hasattr(printer, "get_delegating_handler"):
        return False

    try:
        dh = printer.get_delegating_handler()
    except Exception:
        return False

    if dh is None:
        return False

    if hasattr(dh, "unregister_handler"):
        try:
            dh.unregister_handler(handler)
            return True
        except Exception:
            return False

    handlers = getattr(dh, "_handlers", None)
    if handlers is not None:
        try:
            if handler in handlers:
                handlers.remove(handler)
                return True
        except Exception:
            return False

    return False
