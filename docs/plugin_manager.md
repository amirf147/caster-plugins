# Plugin Manager Guide

The `plugin_manager` plugin provides a headless registry engine, loopback IPC bridge, repository sync utility, and Qt interface for external Caster plugins. It handles filesystem discovery, platform and dependency validation, format-preserving TOML persistence in Caster `settings.toml`, declarative configuration schemas, and voice-driven subprocess orchestration.

---

## 1. System Architecture

The subsystem consists of three decoupled layers:

1. **Headless Core Engine (`core/`)**:
   - `models.py`: Immutable metadata and runtime record data structures (`PluginMetadata`, `PluginRecord`, `PluginHealthState`).
   - `options.py`: Declarative option schema definitions (`OptionDefinition`, `OptionType`) and type-coercing validation (`validate_and_coerce`).
   - `scanner.py` (`PluginScanner`): Traverses plugin directories, parses top-level `metadata.toml` keys and `[options.<key>]` tables, and falls back to `manifest.json` entries when metadata files are absent.
   - `validator.py` (`PluginValidator`): Evaluates operating system compatibility and verifies required Python packages via `importlib.metadata`.
   - `storage.py` (`SettingsTomlStore`, `CasterTomlStateAdapter`, `LocalJsonStateAdapter`): Provides thread-safe, format-preserving atomic persistence directly against Caster `settings.toml` via `tomlkit` (with an optional JSON adapter for isolated tests).
   - `config_store.py` (`CasterTomlConfigStore`, `PluginConfigStore`, `LocalJsonConfigStore`): Validates and persists per-plugin configuration overrides under `[plugins.<name>]` in `settings.toml` while preserving comments and formatting.
   - `manifest.py` (`ManifestResolver`): Loads local or remote `manifest.json` descriptors (defaulting to the `main` branch on GitHub) and compares installed plugin versions against manifest releases.
   - `sync.py` (`PluginSyncEngine`): Performs SHA-256 drift detection, file mirroring, stale file pruning, and orphaned plugin cleanup between a local `caster-plugins` checkout and the live Caster user plugins directory.
   - `ipc_server.py` (`PluginManagerIpcServer`): Loopback XML-RPC server (`127.0.0.1:8344`) hosted inside the Caster engine process to expose live `ping`, `get_running_plugins`, `load_plugin`, `unload_plugin`, `reload_plugin`, and `reload_all` endpoints.
   - `ipc_client.py` (`PluginManagerIpcClient`): Timeout-bounded XML-RPC client consumed by the GUI subprocess for live plugin reload and runtime status queries, degrading gracefully when Caster is offline.
   - `registry.py` (`PluginRegistry`): Main headless coordinator combining `PluginScanner`, `PluginValidator`, and unified `SettingsTomlStore` persistence.

2. **Qt Management Interface (`gui/`)**:
   - `window.py` (`PluginManagerWindow`): Top-level pop-up dialog with search filtering, status indicators, local sync controls, and tabbed inspection.
   - `theme.py`: Dark QSS stylesheet and color palette definitions.
   - `runner.py`: Standalone Qt entry point for launching the interface in an isolated subprocess.
   - `widgets/plugin_row.py` (`PluginRowWidget`): Card widget displaying plugin identity, health badges, and enable/disable toggles.
   - `widgets/detail_pane.py` (`DetailPane`): Inspector tab displaying metadata diagnostics, manifest version audit results, and dependency checks.
   - `widgets/settings_form.py` (`SettingsFormWidget`): Dynamic form builder mapping schema option types (`bool`, `int`, `float`, `string`, `choice`, `path`) to interactive Qt controls.

3. **Subprocess Dispatcher and Voice Integration**:
   - `plugin.py` (`PluginManagerPlugin`): Caster `PluginBase` integration hosting `PluginRegistry` and `PluginManagerIpcServer` and exposing companion voice rules via `get_rules()`.
   - `runner_bridge.py`: Non-blocking subprocess launcher with Win32 single-instance window focus handling.
   - `rules.py` (`PluginManagerRule`): Declarative Dragonfly companion voice grammar (`RuleDetails(name="plugin manager", watch_exclusion=True)`).

---

## 2. Voice Commands

`PluginManagerRule` defines three direct commands, and Caster's grammar activator exposes standard rule enable/disable controls for the `"plugin manager"` rule name:

| Voice Command | Action |
|---|---|
| `"plugin manager"` | Launches or focuses the Plugin Manager GUI window |
| `"plugin manager refresh"` | Triggers a live filesystem rescan across plugin directories |
| `"plugin manager close"` | Terminates or hides the active GUI process |
| `"enable plugin manager"` | Activates `PluginManagerRule` in Caster's grammar activator |
| `"disable plugin manager"` | Deactivates `PluginManagerRule` in Caster's grammar activator |

---

## 3. Standalone Execution

The interface can be launched directly from any PowerShell prompt without starting Caster:

```powershell
py -3.10 scripts/run_plugin_manager.py
```

Alternatively, launch the runner module directly:

```powershell
py -3.10 -m plugins.plugin_manager.gui.runner
```

---

## 4. Declarative Options Schema and Persistence

Plugins declare metadata using top-level keys in `metadata.toml` and define configurable parameters under `[options.<key>]` tables:

```toml
name = "example_plugin"
version = "1.0.0"
description = "Example plugin with schema options"
author = "Example Author"
dependencies = []
min_caster_version = "1.7.0"
platforms = ["windows", "linux", "darwin"]
entry_point = "plugin.py:ExamplePlugin"

[options.telemetry_enabled]
type = "bool"
default = true
description = "Enable real-time telemetry streaming"

[options.port]
type = "int"
default = 8424
min = 1024
max = 65535
description = "Network port for local IPC bridge"

[options.theme]
type = "choice"
default = "dark"
choices = ["dark", "light", "high_contrast"]
description = "Active UI theme"
```

Supported option types are `bool`, `int`, `float`, `string`, `choice`, and `path`. `SettingsFormWidget` generates matching Qt controls with validation and numeric bound enforcement, saving both activation state (`enabled`) and option overrides atomically under `[plugins.<name>]` in Caster's `settings.toml` (`%LOCALAPPDATA%\caster\settings.toml` on Windows or `~/.caster/settings.toml` on Linux/macOS):

```toml
[plugins.example_plugin]
enabled = true
telemetry_enabled = true
port = 8424
theme = "dark"
```
