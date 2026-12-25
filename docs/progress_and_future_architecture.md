# Progress Tracking & Future Architecture

## Current Progress & Delivered Enhancements

### 1. Plugin Manager: Local Repository Synchronization & Dev Links
- **GUI Integration:** Added the `Update from Local` action button to the Plugin Manager header toolbar in `plugins/plugin_manager/gui/window.py`.
- **Target & Source Resolution:** Integrated `PluginSyncEngine` with deterministic fallback paths (`CASTER_PLUGINS_REPO` environment variable, `local_registry_path` from `settings.toml`, and local repository workspace checkouts).
- **Safe Sync & Pruning:** Synchronizes live plugins into Caster user space (`caster_user_content/plugins/`) using SHA-256 content verification, prunes stale source files and orphaned `.pyc`/`.pyo` bytecode artifacts in `__pycache__`, removes orphaned plugin directories while preserving user configurations, and triggers live Caster `reload_all()` over loopback XML-RPC when connected.
- **Opt-In Dev Junction / Symlink Mode:** Added `link_plugin_dev()`, `link_all_dev()`, `unlink_plugin_dev()`, and `is_dev_link()` helpers to `PluginSyncEngine` (creating unprivileged NTFS directory junctions on Windows or symlinks on POSIX). All link removal paths unlink the reparse point or symlink directly without traversing into source repository directories, and `PluginScanner` safely skips broken or circular links.

### 2. Declarative Plugin Option Schemas
- **Complete Schema Coverage:** Declared `[options.*]` configuration schemas in `metadata.toml` across all four plugins (`adce`, `taskbar_hud`, `plugin_manager`, and `dynamic_cursor`) aligned with runtime `config` keys.
- **GUI Settings Round-Trip:** Verified that `SettingsFormWidget` renders typed controls (`bool`, `int` with port range bounds, `string`, `path`) for every plugin and persists edits atomically through `SettingsTomlStore`.

### 3. ADCE: Decoupled Daemon Lifecycle
- **Path Resolution:** Added default repository fallback to `active-desktop-context-engine/src/ADCE.Daemon` when environment variables are absent.
- **Socket Liveness Verification:** Validates port `8424` before spawning. Connects immediately if already running without launching duplicate processes.
- **Decoupled Process Persistence:** Removed process-killing hooks (`taskkill`) from `AdcePlugin.stop()`. Disabling or reloading the plugin in Caster disconnects the bridge client while leaving the daemon running for external tools and future reconnects.

---

## Future Architecture & Backlog

### Item 1: Remote Update Pipeline
* **Concept:** Implement an automated in-app update mechanism driven by remote manifest releases on GitHub.
* **Pipeline Requirements:**
  * **Manifest Versioning:** Enforce synchronized version bumping across `metadata.toml` and root `manifest.json`.
  * **Download & Extraction:** Implement non-destructive ZIP extraction from GitHub releases into user space, with atomic temporary staging and SHA-256 integrity verification.
  * **Rollback Protection:** Automatically revert to previous plugin versions if a newly extracted plugin fails validation during Caster startup.
