# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Amir Farhadi

"""
Automated unit and integration tests for Unified Desktop Context Provider.

Verifies canonical semantic zone mapping, snapshot immutability, immediate listener
replay on subscription, disconnect fallback behavior preserving foreground window
details, and seamless integration with Dynamic Cursor and Taskbar HUD plugins.
"""

from dataclasses import FrozenInstanceError
import sys
import unittest
from unittest.mock import MagicMock, patch

from plugins.common.desktop_context import (
    DesktopContextProvider,
    ContextSnapshot,
    SemanticZone,
    canonicalize_zone,
    classify_process_zone,
)
from plugins.dynamic_cursor.plugin import DynamicCursorPlugin
from plugins.taskbar_hud.plugin import TaskbarHudPlugin


class TestCanonicalSemanticZoneMapping(unittest.TestCase):
    """Verifies deterministic mapping from raw ADCE strings and integer IDs to canonical zones."""

    def test_editor_zone_mappings(self):
        for raw in ("1", "editor", "editorbuffer", "editorcodebuffer", "codeeditor", "Editor_Buffer", "EDITORCODEBUFFER"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.EDITOR,
                f"Failed canonicalizing editor zone variant: {raw}",
            )

    def test_terminal_zone_mappings(self):
        for raw in ("2", "terminal", "integratedterminal", "integrated_terminal", "console", "shell", "TERMINAL"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.TERMINAL,
                f"Failed canonicalizing terminal zone variant: {raw}",
            )

    def test_document_and_writing_zone_mappings(self):
        for raw in ("3", "document", "doc", "writing", "gitcommitbox", "git_commit_box", "notes"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.DOCUMENT,
                f"Failed canonicalizing document zone variant: {raw}",
            )

    def test_web_zone_mappings(self):
        for raw in ("5", "6", "web", "webdocument", "documentcontent", "addressbar", "browser", "Web_Document"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.WEB,
                f"Failed canonicalizing web zone variant: {raw}",
            )

    def test_chat_zone_mappings(self):
        for raw in ("11", "18", "chat", "chatprompt", "chatconversation", "chatassistant", "assistant", "Chat_Prompt"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.CHAT,
                f"Failed canonicalizing chat zone variant: {raw}",
            )

    def test_unknown_and_invalid_zone_mappings(self):
        for raw in ("", None, "unknown", "--", "sidebar", "random_unmapped_zone"):
            self.assertEqual(
                canonicalize_zone(raw),
                SemanticZone.UNKNOWN,
                f"Failed mapping unknown zone: {raw}",
            )

    def test_classify_process_zone(self):
        self.assertEqual(classify_process_zone("code.exe"), SemanticZone.EDITOR)
        self.assertEqual(classify_process_zone("pwsh"), SemanticZone.TERMINAL)
        self.assertEqual(classify_process_zone("waterfox.exe"), SemanticZone.WEB)
        self.assertEqual(classify_process_zone("notepad"), SemanticZone.DOCUMENT)
        self.assertEqual(classify_process_zone("calc.exe"), SemanticZone.UNKNOWN)


class TestContextSnapshotImmutability(unittest.TestCase):
    """Verifies that ContextSnapshot instances are strictly immutable frozen dataclasses."""

    def test_snapshot_default_values(self):
        snap = ContextSnapshot()
        self.assertEqual(snap.hwnd, 0)
        self.assertEqual(snap.process_name, "")
        self.assertEqual(snap.window_title, "")
        self.assertEqual(snap.semantic_zone, SemanticZone.UNKNOWN)
        self.assertEqual(snap.raw_semantic_zone, "")
        self.assertEqual(snap.active_file, "")
        self.assertEqual(snap.terminal_shell, "")
        self.assertFalse(snap.is_adce_connected)

    def test_snapshot_reassignment_raises_frozen_error(self):
        snap = ContextSnapshot(
            hwnd=1001,
            process_name="code",
            window_title="main.py - VSCode",
            semantic_zone=SemanticZone.EDITOR,
            active_file="main.py",
            terminal_shell="",
            is_adce_connected=True,
        )
        with self.assertRaises(FrozenInstanceError):
            snap.process_name = "notepad"
        with self.assertRaises(FrozenInstanceError):
            snap.hwnd = 2002
        with self.assertRaises(FrozenInstanceError):
            snap.is_adce_connected = False


class TestDesktopContextProviderLifecycle(unittest.TestCase):
    """Verifies singleton provider subscriptions, replay caching, and disconnect behavior."""

    def setUp(self):
        DesktopContextProvider._reset_for_testing(enable_hooks=False)
        self.provider = DesktopContextProvider.get_instance()

    def tearDown(self):
        DesktopContextProvider._reset_for_testing()

    def test_listener_immediate_replay_on_subscription(self):
        # Update baseline state in provider
        self.provider.update_adce_context(
            semantic_zone="terminal",
            active_file="",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="Terminal - Code",
        )

        received_snapshots = []

        def listener(snapshot: ContextSnapshot):
            received_snapshots.append(snapshot)

        # Immediate replay must invoke listener synchronously upon subscription
        self.provider.add_listener(listener)
        self.assertEqual(len(received_snapshots), 1)
        snap = received_snapshots[0]
        self.assertEqual(snap.process_name, "code")
        self.assertEqual(snap.semantic_zone, SemanticZone.TERMINAL)
        self.assertEqual(snap.terminal_shell, "pwsh.exe")
        self.assertTrue(snap.is_adce_connected)

        # Subsequent context updates must propagate to registered listener
        self.provider.update_adce_context(
            semantic_zone="editorcodebuffer",
            active_file="app.py",
            terminal_shell="",
            is_connected=True,
            process_name="code",
            window_title="app.py - Code",
        )
        self.assertEqual(len(received_snapshots), 2)
        self.assertEqual(received_snapshots[1].semantic_zone, SemanticZone.EDITOR)
        self.assertEqual(received_snapshots[1].active_file, "app.py")

        # Unregister listener
        self.provider.remove_listener(listener)
        self.provider.update_adce_context(
            semantic_zone="web",
            active_file="",
            terminal_shell="",
            is_connected=True,
            process_name="code",
            window_title="Docs - Code",
        )
        self.assertEqual(len(received_snapshots), 2)

    def test_disconnect_fallback_preserves_foreground_window(self):
        # Establish connected context
        self.provider.update_adce_context(
            semantic_zone="2",
            active_file="script.py",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="script.py - VSCode",
        )

        received = []
        self.provider.add_listener(lambda s: received.append(s))
        self.assertEqual(received[-1].is_adce_connected, True)

        # Trigger disconnect update
        self.provider.update_adce_context(is_connected=False)
        last_snap = received[-1]

        # Window identity preserved
        self.assertEqual(last_snap.process_name, "code")
        self.assertEqual(last_snap.window_title, "script.py - VSCode")
        self.assertFalse(last_snap.is_adce_connected)
        self.assertEqual(last_snap.active_file, "")
        self.assertEqual(last_snap.terminal_shell, "")

        # Fallback zone classified to editor for code rather than cleared to blank
        self.assertEqual(last_snap.semantic_zone, SemanticZone.EDITOR)

    def test_enable_hooks_false_skips_win32_hooks_and_foreground_queries(self):
        with patch("plugins.common.desktop_context._get_foreground_window_info") as mock_fg:
            mock_fg.return_value = ("Antigravity", "Workspace", 999)
            self.provider.start()
            received = []
            self.provider.add_listener(received.append)

            self.assertFalse(self.provider._running)
            self.assertIsNone(self.provider._hook_thread)
            self.assertIsNone(self.provider._debouncer_thread)
            mock_fg.assert_not_called()
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0], ContextSnapshot())

    def test_start_preserves_already_populated_snapshot(self):
        provider = DesktopContextProvider(enable_hooks=True)
        provider.update_adce_context(
            semantic_zone="terminal",
            active_file="main.py",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="main.py - VSCode",
        )

        with patch("plugins.common.desktop_context._get_foreground_window_info") as mock_fg, \
                patch("plugins.common.desktop_context.threading.Thread") as mock_thread:
            mock_fg.return_value = ("Antigravity", "Live OS Window", 12345)
            mock_thread.return_value = MagicMock()

            received = []
            provider.add_listener(received.append)
            try:
                mock_fg.assert_not_called()
                snap = provider.get_current_snapshot()
                self.assertEqual(snap.process_name, "code")
                self.assertEqual(snap.window_title, "main.py - VSCode")
                self.assertEqual(snap.semantic_zone, SemanticZone.TERMINAL)
                self.assertTrue(snap.is_adce_connected)
                self.assertEqual(received[-1], snap)
            finally:
                provider.stop()

    def test_add_listener_seeds_empty_snapshot_before_initial_callback(self):
        provider = DesktopContextProvider(enable_hooks=True)
        with patch("plugins.common.desktop_context.sys.platform", "win32"), \
                patch("plugins.common.desktop_context._get_foreground_window_info") as mock_fg, \
                patch("plugins.common.desktop_context.threading.Thread") as mock_thread:
            mock_fg.return_value = ("waterfox", "Docs - Waterfox", 4242)
            mock_thread.return_value = MagicMock()

            received = []
            provider.add_listener(received.append)
            try:
                mock_fg.assert_called_once()
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0].process_name, "waterfox")
                self.assertEqual(received[0].window_title, "Docs - Waterfox")
                self.assertEqual(received[0].hwnd, 4242)
                self.assertEqual(received[0].semantic_zone, SemanticZone.WEB)
            finally:
                provider.stop()


class TestPluginUnifiedContextIntegration(unittest.TestCase):
    """Verifies that Dynamic Cursor and Taskbar HUD plugins consume DesktopContextProvider."""

    def setUp(self):
        DesktopContextProvider._reset_for_testing(enable_hooks=False)
        self.provider = DesktopContextProvider.get_instance()

    def tearDown(self):
        DesktopContextProvider._reset_for_testing()

    def test_dynamic_cursor_integration(self):
        plugin = DynamicCursorPlugin()
        mock_bridge = MagicMock()
        plugin._bridge = mock_bridge
        plugin._running = True

        # Simulate provider context transitions
        self.provider.update_adce_context(
            semantic_zone="terminal",
            active_file="",
            terminal_shell="cmd.exe",
            is_connected=True,
            process_name="code",
            window_title="cmd",
        )

        # Dynamic Cursor subscribes to DesktopContextProvider
        self.provider.add_listener(plugin._on_desktop_context_changed)

        # Immediate replay triggers update_context_layer
        mock_bridge.update_context_layer.assert_called_with("terminal_prompt")

        # Update to web zone in browser
        self.provider.update_adce_context(
            semantic_zone="webdocument",
            active_file="",
            terminal_shell="",
            is_connected=True,
            process_name="waterfox",
            window_title="Mozilla",
        )
        mock_bridge.update_context_layer.assert_called_with("web_globe")

        # Unregister on stop
        plugin.stop()
        self.assertNotIn(plugin._on_desktop_context_changed, self.provider._listeners)

    def test_taskbar_hud_integration(self):
        plugin = TaskbarHudPlugin()
        mock_bridge = MagicMock()
        mock_bridge._cached_rules = ""
        mock_bridge._cached_zone = ""
        plugin._bridge = mock_bridge
        plugin._running = True

        # Seed provider with active context
        self.provider.update_adce_context(
            semantic_zone="editorcodebuffer",
            active_file="main.py",
            terminal_shell="",
            is_connected=True,
            process_name="code",
            window_title="main.py - VSCode",
        )

        with patch("plugins.taskbar_hud.plugin.resolve_active_rules") as mock_resolve:
            mock_resolve.return_value = ["PythonRule", "VSCodeRule"]

            # Taskbar HUD subscribes to DesktopContextProvider
            self.provider.add_listener(plugin._on_desktop_context_changed)

            # Assert resolve_active_rules received hwnd and fine-grained ADCE zone
            mock_resolve.assert_called_with(
                process_name="code",
                window_title="main.py - VSCode",
                semantic_zone="editorcodebuffer",
                hwnd=0,
            )

            # Verify bridge was notified with active rules and fine-grained ADCE zone
            mock_bridge.send_update.assert_called_with(
                adce_zone="editorcodebuffer",
                rules="PythonRule, VSCodeRule",
            )

        # Unregister on stop
        plugin.stop()
        self.assertNotIn(plugin._on_desktop_context_changed, self.provider._listeners)

    def test_taskbar_hud_preserves_fine_grained_adce_zones_within_same_coarse_bucket(self):
        hud_plugin = TaskbarHudPlugin()
        hud_bridge = MagicMock()
        hud_bridge._cached_rules = ""
        hud_bridge._cached_zone = ""
        hud_plugin._bridge = hud_bridge
        hud_plugin._running = True

        cursor_plugin = DynamicCursorPlugin()
        cursor_bridge = MagicMock()
        cursor_plugin._bridge = cursor_bridge
        cursor_plugin._running = True

        with patch("plugins.taskbar_hud.plugin.resolve_active_rules", return_value=["Firefox"]):
            self.provider.add_listener(hud_plugin._on_desktop_context_changed)
            self.provider.add_listener(cursor_plugin._on_desktop_context_changed)
            try:
                hud_bridge.send_update.reset_mock()
                cursor_bridge.update_context_layer.reset_mock()

                # Transitions inside the same coarse bucket ("web") must still dispatch fine-grained zones
                for raw_zone in ("web_document", "address_bar", "tab_bar"):
                    self.provider.update_adce_context(
                        semantic_zone=raw_zone,
                        is_connected=True,
                        process_name="waterfox",
                        window_title="Docs - Waterfox",
                    )
                    self.assertEqual(self.provider.get_current_snapshot().raw_semantic_zone, raw_zone)
                    self.assertEqual(self.provider.get_current_snapshot().semantic_zone, SemanticZone.WEB)
                    hud_bridge.send_update.assert_called_with(
                        adce_zone=raw_zone,
                        rules="Firefox",
                    )
                    cursor_bridge.update_context_layer.assert_called_with("web_globe")

                # Unmapped IDE zones and chat sub-zones remain fine-grained in HUD
                for raw_zone in ("chat_prompt", "chat_conversation", "command_palette", "sidebar_explorer", "git_commit_box"):
                    self.provider.update_adce_context(
                        semantic_zone=raw_zone,
                        is_connected=True,
                        process_name="antigravity",
                        window_title="workspace - Antigravity",
                    )
                    hud_bridge.send_update.assert_called_with(
                        adce_zone=raw_zone,
                        rules="Firefox",
                    )

                # Explicit unknown/empty ADCE zones render as "--" rather than leaking process fallback
                for unknown_zone in ("unknown", "Unknown", "--", ""):
                    self.provider.update_adce_context(
                        semantic_zone=unknown_zone,
                        is_connected=True,
                        process_name="waterfox",
                        window_title="Docs - Waterfox",
                    )
                    hud_bridge.send_update.assert_called_with(
                        adce_zone="--",
                        rules="Firefox",
                    )
            finally:
                hud_plugin.stop()
                cursor_plugin.stop()

    def test_adce_client_disconnect_preserves_window_details(self):
        from plugins.adce.client import AdceBridgeClient

        client = AdceBridgeClient.get_instance()
        client._current_process = "code"
        client._current_title = "test.py - Code"
        client._current_zone = "editor"
        client._is_connected = True

        notifications = []

        def listener(process_name, window_title, semantic_zone, active_file, is_connected, **kwargs):
            notifications.append({
                "proc": process_name,
                "title": window_title,
                "zone": semantic_zone,
                "connected": is_connected,
            })

        client.add_context_listener(listener)
        try:
            client._handle_disconnect()
            self.assertGreaterEqual(len(notifications), 1)
            last = notifications[-1]
            self.assertEqual(last["proc"], "code")
            self.assertEqual(last["title"], "test.py - Code")
            self.assertFalse(last["connected"])
        finally:
            client.remove_context_listener(listener)

    def test_adce_ingest_dispatches_once_per_plugin_via_desktop_context_only(self):
        from plugins.adce.client import AdceBridgeClient

        client = AdceBridgeClient.get_instance()
        initial_adce_listeners = list(client._context_listeners)

        hud_plugin = TaskbarHudPlugin()
        cursor_plugin = DynamicCursorPlugin()

        self.assertFalse(hasattr(hud_plugin, "_on_adce_context_changed"))
        self.assertFalse(hasattr(cursor_plugin, "_on_adce_context_changed"))

        mock_nexus = MagicMock()
        mock_nexus.engine_modes_manager.get_mic_mode.return_value = "on"

        hud_bridge = MagicMock()
        hud_bridge._cached_rules = ""
        hud_bridge._cached_zone = ""
        cursor_bridge = MagicMock()

        with patch("plugins.taskbar_hud.plugin.TaskbarHudBridgeClient.get_instance", return_value=hud_bridge), \
                patch("plugins.dynamic_cursor.plugin.DynamicCursorBridgeClient.get_instance", return_value=cursor_bridge), \
                patch("plugins.taskbar_hud.plugin.resolve_active_rules", return_value=["VSCodeRule"]):
            hud_plugin.initialize(mock_nexus, {"pipe_name": "test_hud_once"})
            cursor_plugin.initialize(mock_nexus, {"pipe_name": "test_cursor_once", "autostart_daemon": False})

            # Neither plugin may attach directly to AdceBridgeClient listeners
            self.assertEqual(list(client._context_listeners), initial_adce_listeners)

            hud_plugin.start()
            cursor_plugin.start()
            try:
                hud_bridge.send_update.reset_mock()
                cursor_bridge.update_context_layer.reset_mock()

                client._ingest_snapshot(
                    {
                        "window": {"process_name": "code", "title": "app.py - VSCode"},
                        "focus": {"semantic_zone": "IntegratedTerminal"},
                        "ide_context": {"active_tab": {"title": "app.py"}},
                    }
                )

                # Exactly one dispatch per plugin: fine-grained zone to HUD, coarse badge to cursor
                hud_bridge.send_update.assert_called_once_with(
                    adce_zone="IntegratedTerminal",
                    rules="VSCodeRule",
                )
                cursor_bridge.update_context_layer.assert_called_once_with("terminal_prompt")
            finally:
                hud_plugin.stop()
                cursor_plugin.stop()


class TestAdceGitCommitPredicate(unittest.TestCase):
    """Verifies is_ide_git_commit() matches only git commit box zones, not all document zones."""

    def setUp(self):
        from plugins.adce.client import AdceBridgeClient

        self.client = AdceBridgeClient()

    def test_document_zones_in_ide_do_not_match_git_commit(self):
        self.client._current_process = "code"
        for zone in (SemanticZone.DOCUMENT, "document", "Document", "18", "doc", "writing", "notes", "editor", "terminal"):
            self.client._current_zone = zone
            self.assertFalse(
                self.client.is_ide_git_commit(),
                f"is_ide_git_commit() must be False for non-git-commit zone: {zone!r}",
            )

    def test_git_commit_zones_in_ide_match(self):
        for proc in ("code", "antigravity", "cursor", "code.exe"):
            self.client._current_process = proc
            for zone in ("GitCommitBox", "gitcommitbox", "git_commit_box", "git-commit-box", "git_commit", "3"):
                self.client._current_zone = zone
                self.assertTrue(
                    self.client.is_ide_git_commit(),
                    f"is_ide_git_commit() must be True for proc={proc!r}, zone={zone!r}",
                )

    def test_non_ide_or_empty_process_never_matches(self):
        for proc in ("", "notepad", "waterfox", "explorer"):
            self.client._current_process = proc
            self.client._current_zone = "GitCommitBox"
            self.assertFalse(self.client.is_ide_git_commit())
            self.client._current_zone = "terminal"
            self.assertFalse(self.client.is_ide_terminal())
            self.client._current_zone = "editor"
            self.assertFalse(self.client.is_ide_editor())


class TestAdceStallFallbackAndHookRecovery(unittest.TestCase):
    """Verifies ADCE silent stall fallback, heartbeat refresh, and WinEventHook recovery."""

    def test_adce_stall_fallback_on_foreground_window_change(self):
        fake_now = [100.0]
        provider = DesktopContextProvider(
            enable_hooks=False,
            adce_stale_timeout=5.0,
            clock=lambda: fake_now[0],
        )
        received = []
        provider.add_listener(received.append)

        # ADCE connects and reports integrated terminal in VSCode
        provider.update_adce_context(
            semantic_zone="terminal",
            active_file="app.py",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="app.py - VSCode",
        )
        self.assertTrue(received[-1].is_adce_connected)
        self.assertEqual(received[-1].semantic_zone, SemanticZone.TERMINAL)

        # While ADCE is fresh, case-insensitive same-process Win32 update preserves ADCE zone
        fake_now[0] = 102.0
        provider._handle_foreground_window_changed(555, "Code", "app.py - VSCode")
        self.assertEqual(received[-1].hwnd, 555)
        self.assertEqual(received[-1].semantic_zone, SemanticZone.TERMINAL)
        self.assertEqual(received[-1].raw_semantic_zone, "terminal")
        self.assertEqual(received[-1].terminal_shell, "pwsh.exe")
        self.assertTrue(received[-1].is_adce_connected)

        # While ADCE is fresh, switching to another app immediately reflects Win32 fallback (no lockout)
        fake_now[0] = 102.5
        provider._handle_foreground_window_changed(777, "waterfox", "Docs - Waterfox")
        self.assertEqual(received[-1].process_name, "waterfox")
        self.assertEqual(received[-1].semantic_zone, SemanticZone.WEB)
        self.assertEqual(received[-1].raw_semantic_zone, "")
        self.assertEqual(received[-1].terminal_shell, "")
        self.assertTrue(received[-1].is_adce_connected)

        # Advance past adce_stale_timeout (5.0s since last ADCE update at t=100.0)
        fake_now[0] = 106.0
        provider._handle_foreground_window_changed(888, "notepad", "notes.txt - Notepad")
        self.assertEqual(received[-1].process_name, "notepad")
        self.assertEqual(received[-1].semantic_zone, SemanticZone.DOCUMENT)
        self.assertEqual(received[-1].raw_semantic_zone, "")
        self.assertFalse(received[-1].is_adce_connected)

        # ADCE recovery restores connected state
        fake_now[0] = 107.0
        provider.update_adce_context(
            semantic_zone="document",
            active_file="notes.txt",
            terminal_shell="",
            is_connected=True,
            process_name="notepad",
            window_title="notes.txt - Notepad",
        )
        self.assertTrue(received[-1].is_adce_connected)
        self.assertEqual(received[-1].hwnd, 888)

    def test_adce_stall_fallback_when_idle_and_identical_heartbeat_refresh(self):
        fake_now = [10.0]
        provider = DesktopContextProvider(
            enable_hooks=False,
            adce_stale_timeout=5.0,
            clock=lambda: fake_now[0],
        )
        received = []
        provider.add_listener(received.append)

        provider.update_adce_context(
            semantic_zone="terminal",
            active_file="script.py",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="script.py - VSCode",
        )
        count_after_connect = len(received)

        # Identical ADCE poll refreshes heartbeat timestamp without redundant listener dispatch
        fake_now[0] = 14.0
        provider.update_adce_context(
            semantic_zone="terminal",
            active_file="script.py",
            terminal_shell="pwsh.exe",
            is_connected=True,
            process_name="code",
            window_title="script.py - VSCode",
        )
        self.assertEqual(len(received), count_after_connect)

        # At t=18.0 (4.0s since refreshed heartbeat), ADCE is still healthy
        fake_now[0] = 18.0
        self.assertFalse(provider._check_adce_staleness())
        self.assertTrue(provider.get_current_snapshot().is_adce_connected)

        # At t=20.0 (6.0s since last heartbeat), ADCE stalls and falls back cleanly while idle
        fake_now[0] = 20.0
        self.assertTrue(provider._check_adce_staleness())
        snap = provider.get_current_snapshot()
        self.assertFalse(snap.is_adce_connected)
        self.assertEqual(snap.process_name, "code")
        self.assertEqual(snap.window_title, "script.py - VSCode")
        self.assertEqual(snap.semantic_zone, SemanticZone.EDITOR)
        self.assertEqual(snap.raw_semantic_zone, "")
        self.assertEqual(snap.active_file, "")
        self.assertEqual(snap.terminal_shell, "")
        self.assertEqual(received[-1], snap)

    @unittest.skipUnless(sys.platform == "win32", "Windows WinEventHook test")
    def test_win_event_hook_loop_recovers_from_null_hook_and_unexpected_wm_quit(self):
        provider = DesktopContextProvider(enable_hooks=True, hook_retry_delay=0.0)
        provider._running = True

        mock_user32 = MagicMock()
        mock_kernel32 = MagicMock()
        mock_kernel32.GetCurrentThreadId.return_value = 999

        # First SetWinEventHook fails (NULL), second succeeds (1001), third succeeds (1002)
        mock_user32.SetWinEventHook.side_effect = [0, 1001, 1002]

        get_msg_calls = [0]

        def fake_get_message(*args):
            get_msg_calls[0] += 1
            if get_msg_calls[0] == 1:
                # Unexpected WM_QUIT while provider._running is still True
                return 0
            # Second loop terminates cleanly on stop
            provider._running = False
            return 0

        mock_user32.GetMessageW.side_effect = fake_get_message

        with patch("plugins.common.desktop_context._user32", mock_user32), \
                patch("plugins.common.desktop_context._kernel32", mock_kernel32), \
                patch("plugins.common.desktop_context.WINEVENTPROC", side_effect=lambda fn: fn):
            provider._win_event_hook_loop()

        self.assertEqual(mock_user32.SetWinEventHook.call_count, 3)
        unhook_handles = [call.args[0] for call in mock_user32.UnhookWinEvent.call_args_list]
        self.assertEqual(unhook_handles, [1001, 1002])


if __name__ == "__main__":
    unittest.main()
