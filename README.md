# Caster Plugins Repository

Dedicated distribution repository for optional Caster plugins, visual overlays, and external bridges.

![Taskbar HUD & ADCE Live Telemetry](docs/media/taskbar_hud_adce_demo.gif)

> **Live Telemetry and Context**: Combining [**`taskbar_hud`**](plugins/taskbar_hud) with the **`adce`** (Active Desktop Context Engine) plugin projects real-time speech hypotheses, executed commands, microphone states, and sub-window semantic focus zones directly into the Windows 11 Taskbar system tray.

---

## Overview

This repository hosts external plugins for the [Caster](https://github.com/dictation-toolbox/Caster) voice programming framework. Keeping visual overlays, IPC bridges, and management interfaces outside Caster Core isolates optional runtime dependencies from core grammar execution.

---

## Prerequisites and Caster Core Dependency

Live plugin execution requires the [`amirf147/Caster`](https://github.com/amirf147/Caster) fork on the experimental `feat/core-plugin-architecture` branch rather than stock upstream `dictation-toolbox/Caster` `master`.

Specifically, `feat/core-plugin-architecture` supplies the core runtime APIs that plugins load against:
- **Core Plugin Runtime**: `castervoice.lib.plugin` (`PluginBase`), `castervoice.lib.ctrl.mgr.plugin_manager`, and the `castervoice.bin.plugin_cli` installation tool.
- **Engine Microphone Mode Listener (`feat/engine-mic-listener`)**: Already merged into `feat/core-plugin-architecture`, providing `EngineModesManager.add_mic_listener` and `remove_mic_listener` for `taskbar_hud` and `dynamic_cursor`.
- **Printer Handler Unregistration**: `printer.py` handler unregistration support used by `taskbar_hud` and `dynamic_cursor` during clean plugin teardown.

### CI and Isolated Testing

The test dependency file [`requirements-dev.txt`](requirements-dev.txt) installs upstream `dictation-toolbox/Caster` `master` so CI can validate plugins without depending on the experimental fork branch. When running tests or standalone tools against upstream Caster, plugins fall back automatically to [`plugins/common/plugin_base.py`](plugins/common/plugin_base.py) for `PluginBase` compatibility and skip integration suites that explicitly require experimental core hooks.

---

## Available Plugins

| Plugin | Version | Description | Target Environment |
|---|---|---|---|
| [**`taskbar_hud`**](plugins/taskbar_hud) | `1.1.0` | Named Pipe bridge projecting real-time speech telemetry directly into the Windows 11 Taskbar via [Caster Taskbar HUD](https://github.com/amirf147/caster-taskbar-hud) with event-driven Win32 hooks and two-phase context resolution. | Windows 11 Taskbar |
| **`adce`** | `1.0.0` | Active Desktop Context Engine SSE client providing sub-millisecond focus predicates for integrated terminals and editors. | Local HTTP/SSE Port 8424 |
| [**`plugin_manager`**](plugins/plugin_manager) | `1.0.0` | Extensible plugin manager GUI and headless registry engine with TOML persistence, schema-driven configuration, loopback XML-RPC control, and companion voice rules. | Desktop Pop-up Dialog |
| [**`dynamic_cursor`**](plugins/dynamic_cursor) | `1.0.0` | Event-driven bridge projecting Caster mic states and ADCE semantic focus badges onto the Windows hardware cursor via [dynamic-cursor](https://github.com/amirf147/dynamic-cursor). | Windows Hardware Cursor |

---

## Shared Architecture (`plugins/common`)

Plugins share core infrastructure in `plugins/common`:
- **Unified Desktop Context Provider ([`desktop_context.py`](plugins/common/desktop_context.py))**: Combines Win32 `EVENT_SYSTEM_FOREGROUND` hooks with ADCE SSE telemetry into a single canonical `ContextSnapshot` stream with staleness fallback and hook recovery.
- **Unified Context Resolver ([`context_resolver.py`](plugins/common/context_resolver.py))**: Prioritizes active in-memory Caster runtime data (`nexus._grammar_manager._managed_rules`) with AST fallbacks for offline testing, implementing executable/title filtering and safe `FuncContext` evaluation.
- **Named Pipe Transport ([`named_pipe.py`](plugins/common/named_pipe.py))**: Shared bounded, asynchronous Windows Named Pipe client supporting length-prefixed and NDJSON framing, exponential backoff, idle health probing, and cached state replay on reconnect.
- **Shell Overlay Exclusions**: Suppresses Windows Shell infrastructure windows (Alt+Tab overlays, taskbars, desktop backdrops) to prevent false-positive rule matches.
- **Plugin Lifecycle Fallbacks ([`plugin_base.py`](plugins/common/plugin_base.py))**: Provides a fallback `PluginBase` implementation for isolated execution and CI testing against upstream Caster.

---

## Installation Workflow

With `amirf147/Caster` checked out on `feat/core-plugin-architecture`, install plugins into your Caster user directory using the plugin CLI:

```powershell
py -3.10 -m castervoice.bin.plugin_cli list
py -3.10 -m castervoice.bin.plugin_cli install taskbar_hud
```

Plugins install into `%LOCALAPPDATA%\caster\caster_user_content\plugins\<name>\` and persist activation state and options under `[plugins.<name>]` in `%LOCALAPPDATA%\caster\settings.toml`.

## Contributing a Plugin

Each plugin directory must contain:
1. `metadata.toml`: Declarative manifest using top-level keys (`name`, `version`, `description`, `author`, `dependencies`, `min_caster_version`, `platforms`, `entry_point`) and optional `[options.<key>]` tables.
2. `plugin.py`: A subclass of `PluginBase` implementing `initialize()`, `start()`, and `stop()`.
3. `__init__.py`: Package export file.
