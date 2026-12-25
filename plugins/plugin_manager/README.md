# Caster Plugin Manager

Headless registry engine, loopback IPC control bridge, sync utility, and Qt management interface for external Caster plugins.

---

## Key Features

- **Filesystem Discovery**: Scans plugin directories, parses top-level `metadata.toml` keys and `[options.<key>]` schemas, and resolves fallback entries from `manifest.json`.
- **Platform and Dependency Validation**: Evaluates operating system compatibility and verifies required Python packages via `importlib.metadata`.
- **Format-Preserving TOML Persistence**: Stores plugin activation states and configuration overrides atomically under `[plugins.<name>]` in Caster `settings.toml` using `tomlkit`, preserving existing comments and formatting (with optional JSON adapters available for isolated unit tests).
- **Dynamic Configuration Forms**: Auto-generates type-safe settings forms (`bool`, `int`, `float`, `string`, `choice`, `path`) directly from schema definitions.
- **Live Runtime IPC**: Exposes a loopback XML-RPC bridge (`127.0.0.1:8344`) allowing the GUI subprocess to query running plugins and invoke live load, unload, and reload operations inside Caster.
- **Manifest Auditing and Local Sync**: Compares installed plugin versions against `manifest.json` (`main` branch) and mirrors local repository source trees into Caster user space using SHA-256 drift checks.
- **Qt Management Dialog**: Search-filtered plugin list, health status badges, tabbed detail and settings panes, and dark styling.
- **Voice Companion Rules**: Declarative Dragonfly voice grammar (`"plugin manager"`, `"plugin manager refresh"`, `"plugin manager close"`).
- **Isolated Child Process**: Runs the GUI in a separate subprocess to keep Caster's voice recognition threads responsive.

---

## Directory Layout

```text
plugins/plugin_manager/
├── __init__.py               # Package exports
├── metadata.toml             # Top-level plugin manifest
├── plugin.py                 # Caster PluginBase lifecycle hook and IPC server host
├── rules.py                  # Declarative Dragonfly voice companion rules
├── runner_bridge.py          # Subprocess launcher and Win32 focus manager
├── core/
│   ├── __init__.py           # Core package exports
│   ├── config_store.py       # Per-plugin settings persistence under [plugins.<name>]
│   ├── ipc_client.py         # Timeout-bounded loopback XML-RPC client
│   ├── ipc_server.py         # Loopback XML-RPC server bridging live Caster PluginManager
│   ├── manifest.py           # Local and remote manifest.json version auditor
│   ├── models.py             # Data records (PluginRecord, PluginMetadata, PluginHealthState)
│   ├── options.py            # Declarative OptionDefinition and OptionType validation
│   ├── registry.py           # Headless coordinator API
│   ├── scanner.py            # Filesystem scanner and top-level TOML metadata parser
│   ├── storage.py            # Unified atomic SettingsTomlStore and storage adapters
│   ├── sync.py               # SHA-256 drift detection and repository-to-user-space sync engine
│   └── validator.py          # Platform and dependency requirement checker
└── gui/
    ├── __init__.py           # GUI package exports
    ├── window.py             # Top-level Qt dialog (QDialog)
    ├── theme.py              # Dark QSS stylesheet and color palette
    ├── runner.py             # Standalone Qt application entry point
    └── widgets/
        ├── __init__.py       # Widget exports
        ├── plugin_row.py     # Individual plugin list card widget
        ├── detail_pane.py    # Overview and diagnostics inspection tab
        └── settings_form.py  # Schema-driven dynamic configuration form
```

---

## Configuration and Metadata Format

Plugin manifests use top-level keys in `metadata.toml` rather than a `[plugin]` table, with optional `[options.<key>]` sections for user-configurable parameters. Runtime enabled flags and option overrides persist under `[plugins.<name>]` in `%LOCALAPPDATA%\caster\settings.toml` (or `~/.caster/settings.toml` on Linux/macOS):

```toml
[plugins.dynamic_cursor]
enabled = true
pipe_name = "dynamic_cursor"
```

---

## Programmatic API Usage

```python
from plugins.plugin_manager import PluginRegistry

registry = PluginRegistry()
records = registry.scan()

for record in records.values():
    print(f"Plugin: {record.metadata.name} [{record.health.value}]")
    print(f"  Enabled: {record.enabled}")

# Toggle plugin enabled state atomically in settings.toml
registry.set_enabled("taskbar_hud", True)

# Read and update validated plugin options under [plugins.dynamic_cursor]
cfg = registry.get_plugin_config("dynamic_cursor")
registry.set_plugin_config("dynamic_cursor", {"enable_mic_tint": True})
```

---

## Running Standalone

Launch the interface directly from the repository root:

```powershell
py -3.10 scripts/run_plugin_manager.py
```

---

## Running Tests

Execute the Plugin Manager test suite:

```powershell
py -3.10 -m pytest tests/test_plugin_manager_core.py tests/test_plugin_manager_gui.py tests/test_plugin_manager_ipc.py tests/test_plugin_manager_manifest.py tests/test_plugin_manager_options.py tests/test_plugin_manager_runtime.py tests/test_plugin_manager_sync.py tests/test_plugin_manager_toml_storage.py
```
