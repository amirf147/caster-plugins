# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Active Desktop Context Engine (ADCE) Plugin

Integrates out-of-process semantic focus context stream into Caster.
"""

import os
import logging
import socket
import subprocess
import sys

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
from .client import AdceBridgeClient

_DEFAULT_ADCE_REPO = os.path.normpath(os.path.expanduser(r"~\Documents\repos\active-desktop-context-engine"))

try:
    from caster_user_content.environment_variables import ADCE_DIRECTORY, ADCE_PROJECT
except ImportError:
    try:
        from environment_variables import ADCE_DIRECTORY, ADCE_PROJECT
    except ImportError:
        ADCE_DIRECTORY = None
        ADCE_PROJECT = "src/ADCE.Daemon"

if not ADCE_DIRECTORY and os.path.isdir(_DEFAULT_ADCE_REPO):
    ADCE_DIRECTORY = _DEFAULT_ADCE_REPO

_logger = logging.getLogger("caster.plugins.adce")


def _is_daemon_alive(host="127.0.0.1", port=8424, timeout=0.5):
    """Checks whether the ADCE daemon is actively listening on host:port."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, socket.error):
        return False


def _spawn_daemon(host="127.0.0.1", port=8424, command=None, cwd=None):
    """Spawns the ADCE daemon process detached in the background."""
    if not cwd:
        if ADCE_DIRECTORY and os.path.isdir(ADCE_DIRECTORY):
            cwd = ADCE_DIRECTORY
        elif os.path.isdir(_DEFAULT_ADCE_REPO):
            cwd = _DEFAULT_ADCE_REPO

    if not command:
        if ADCE_PROJECT:
            command = ["dotnet", "run", "--project", ADCE_PROJECT]
        else:
            command = ["dotnet", "run"]
    elif isinstance(command, str):
        command = [command]

    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )

    _logger.info("ADCE daemon not detected on %s:%d. Spawning: %s (cwd=%s)", host, port, command, cwd)
    try:
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            shell=False,
        )
        _logger.info("ADCE daemon spawned with PID %s", proc.pid)
        return proc
    except Exception as ex:
        _logger.warning("Failed to auto-spawn ADCE daemon: %s", ex)
        return None


class AdcePlugin(PluginBase):
    name = "adce"
    version = "1.0.0"
    description = "Active Desktop Context Engine (ADCE) SSE Bridge"

    def __init__(self):
        super(AdcePlugin, self).__init__()
        self._client = None
        self._host = "127.0.0.1"
        self._port = 8424
        self._autostart = True
        self._startup_command = None
        self._startup_cwd = None
        self._spawned_proc = None

    def initialize(self, nexus, config):
        super(AdcePlugin, self).initialize(nexus, config)
        if sys.platform != "win32":
            _logger.warning("adce plugin is only supported on Windows (win32). Skipping initialization.")
            return

        self._host = config.get("host") or "127.0.0.1"
        self._port = int(config.get("port", 8424))
        self._autostart = bool(config.get("autostart", True))
        raw_cmd = config.get("startup_command", None)
        self._startup_command = raw_cmd.strip() or None if isinstance(raw_cmd, str) else raw_cmd
        raw_cwd = config.get("startup_cwd", None)
        self._startup_cwd = raw_cwd.strip() or None if isinstance(raw_cwd, str) else raw_cwd
        self._client = AdceBridgeClient.get_instance(host=self._host, port=self._port)
        if hasattr(self._client, "configure"):
            self._client.configure(host=self._host, port=self._port)

    def start(self):
        super(AdcePlugin, self).start()
        if sys.platform != "win32":
            return

        # 1. Probe daemon status at most once and auto-spawn if missing and enabled
        if self._autostart:
            if _is_daemon_alive(self._host, self._port):
                _logger.info("ADCE daemon already running on %s:%d. Reusing instance.", self._host, self._port)
            else:
                self._spawned_proc = _spawn_daemon(
                    host=self._host,
                    port=self._port,
                    command=self._startup_command,
                    cwd=self._startup_cwd,
                )

        # 2. Start bridge client connection; its SSE reconnect loop handles initial readiness
        if self._client:
            self._client.start()

    def stop(self):
        super(AdcePlugin, self).stop()
        if self._client:
            self._client.stop()
        # Decoupled daemon lifecycle: disabling the plugin disconnects the bridge client
        # while leaving the background ADCE daemon process intact for other consumers.
        self._spawned_proc = None


def get_plugin():
    return AdcePlugin()
