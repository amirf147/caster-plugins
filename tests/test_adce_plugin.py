# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Unit tests for AdcePlugin startup, single-probe daemon auto-spawn, and teardown.
"""

import unittest
from unittest.mock import MagicMock, patch

from plugins.adce import plugin as adce_plugin_mod
from plugins.adce.plugin import AdcePlugin


class TestAdcePluginLifecycle(unittest.TestCase):
    """Verifies AdcePlugin startup efficiency and removal of dead helper code."""

    def test_dead_helpers_removed(self):
        self.assertFalse(hasattr(adce_plugin_mod, "_terminate_process_tree"))
        plugin = AdcePlugin()
        self.assertFalse(hasattr(plugin, "_atexit_registered"))

    def test_start_probes_daemon_once_when_alive_and_does_not_sleep(self):
        plugin = AdcePlugin()
        mock_client = MagicMock()

        with patch.object(adce_plugin_mod.sys, "platform", "win32"), patch.object(
            adce_plugin_mod.AdceBridgeClient, "get_instance", return_value=mock_client
        ), patch.object(adce_plugin_mod, "_is_daemon_alive", return_value=True) as mock_alive, patch.object(
            adce_plugin_mod, "_spawn_daemon"
        ) as mock_spawn, patch("time.sleep") as mock_sleep:
            plugin.initialize(MagicMock(), {"host": "127.0.0.1", "port": 8424, "autostart": True})
            plugin.start()

        mock_alive.assert_called_once_with("127.0.0.1", 8424)
        mock_spawn.assert_not_called()
        mock_sleep.assert_not_called()
        mock_client.start.assert_called_once()

    def test_start_probes_daemon_once_spawns_without_sleep_and_starts_client(self):
        plugin = AdcePlugin()
        mock_client = MagicMock()
        fake_proc = MagicMock()

        with patch.object(adce_plugin_mod.sys, "platform", "win32"), patch.object(
            adce_plugin_mod.AdceBridgeClient, "get_instance", return_value=mock_client
        ), patch.object(adce_plugin_mod, "_is_daemon_alive", return_value=False) as mock_alive, patch.object(
            adce_plugin_mod, "_spawn_daemon", return_value=fake_proc
        ) as mock_spawn, patch("time.sleep") as mock_sleep:
            plugin.initialize(
                MagicMock(),
                {
                    "host": "127.0.0.1",
                    "port": 8424,
                    "autostart": True,
                    "startup_command": ["adce"],
                    "startup_cwd": ".",
                },
            )
            plugin.start()

        mock_alive.assert_called_once_with("127.0.0.1", 8424)
        mock_spawn.assert_called_once_with(
            host="127.0.0.1",
            port=8424,
            command=["adce"],
            cwd=".",
        )
        self.assertIs(plugin._spawned_proc, fake_proc)
        mock_sleep.assert_not_called()
        mock_client.start.assert_called_once()

        plugin.stop()
        mock_client.stop.assert_called_once()
        self.assertIsNone(plugin._spawned_proc)

    def test_start_with_autostart_disabled_does_not_probe_spawn_or_sleep(self):
        plugin = AdcePlugin()
        mock_client = MagicMock()

        with patch.object(adce_plugin_mod.sys, "platform", "win32"), patch.object(
            adce_plugin_mod.AdceBridgeClient, "get_instance", return_value=mock_client
        ), patch.object(adce_plugin_mod, "_is_daemon_alive", return_value=False) as mock_alive, patch.object(
            adce_plugin_mod, "_spawn_daemon"
        ) as mock_spawn, patch("time.sleep") as mock_sleep:
            plugin.initialize(MagicMock(), {"host": "127.0.0.1", "port": 8424, "autostart": False})
            plugin.start()

        self.assertLessEqual(mock_alive.call_count, 1)
        mock_alive.assert_not_called()
        mock_spawn.assert_not_called()
        mock_sleep.assert_not_called()
        mock_client.start.assert_called_once()

    def test_empty_string_startup_options_normalize_to_none(self):
        plugin = AdcePlugin()
        mock_client = MagicMock()

        with patch.object(adce_plugin_mod.sys, "platform", "win32"), patch.object(
            adce_plugin_mod.AdceBridgeClient, "get_instance", return_value=mock_client
        ), patch.object(adce_plugin_mod, "_is_daemon_alive", return_value=False), patch.object(
            adce_plugin_mod, "_spawn_daemon", return_value=None
        ) as mock_spawn:
            plugin.initialize(
                MagicMock(),
                {
                    "host": "",
                    "port": 8424,
                    "autostart": True,
                    "startup_command": "   ",
                    "startup_cwd": "",
                },
            )
            plugin.start()

        mock_spawn.assert_called_once_with(
            host="127.0.0.1",
            port=8424,
            command=None,
            cwd=None,
        )


if __name__ == "__main__":
    unittest.main()
