## Why

yuanji-computer-use drives a real Windows desktop. The old top-left-corner abort was removed because a child session (`JEV_SESSION=1`) cannot read the cursor, but docs and config still describe it. Input can still land on a UAC prompt, the lock screen, or a higher-integrity window. A click can hit a window that covers the intended one. A full-screen grab of a covered Chromium window is the covering pixels, not the app. There is no way for the person at the keyboard to stop a live run except Ctrl-C in the terminal.

## What Changes

- Remove every leftover of the corner abort (`abort_corner_px` / `CLICKER_ABORT_CORNER_PX`, docs, tests, fakes). Document Esc as the stop.
- Before keyboard input, check the foreground process; before click/drag/scroll, check the window under the point. Refuse when the target integrity is higher than yuanji's, when the level cannot be read, or when the input desktop is not `Default`. Reuse MCP `forbidden` with `elevated_target:`, `target_unconfirmed:`, `secure_desktop:` prefixes. `run_goal` treats this like an approval denial. Cache once per call. The cursor read-back stays as a fallback.
- Before a click, refuse when another process's window covers the point (`missed`). Optional MCP `click(app=...)`. Element-from-point check starts log-only behind a setting.
- A ctypes-only listener process installs `WH_KEYBOARD_LL` while yuanji is armed, ignores yuanji's own injected keys via a per-process `dwExtraInfo` marker, and signals a named event that `check_abort` turns into `Abort('stopped by the user (Esc)')`. Fail open if the listener dies. Do not swallow Esc. In a child session the hook runs on the controller only.
- `CLICKER_CAPTURE=screen|auto|window` (default `screen`). `auto` crops when the window is front and clear, else PrintWindow, else a crop with `occluded_possible`. Composite onto a primary-screen canvas so coordinates stay unchanged. Optional `inspect_screen(app=..., window_only=...)`.

## Capabilities

### New Capabilities

- `windows-input-integrity`: refuse input to a higher-integrity process or an unreadable one, and when the input desktop is not Default.
- `windows-click-target`: window-level (always) and element-level (log-only by default) hit checks before a click.
- `windows-esc-stop`: Esc stop via a separate listener, own-input marker, owned-key release, child-session forwarding.
- `windows-window-capture`: per-window screenshot modes, occlusion flag, inspect_screen targeting an app without activating it.

### Modified Capabilities

- `mcp-server`: Esc replaces the corner abort; `forbidden` prefixes; optional `click(app)` and `inspect_screen(app, window_only)`; capture metadata on inspect and in `run.json`.

## Impact

- **代码**：`platforms/adapter.py` 与三个适配器；`config.Settings` 新变量；`helper` 门禁看点击处的应用；`tests/conftest.py` 拦截新的真机调用；打包入口增加 listener 子进程。
- **文档**：`docs/helper.md`、`docs/windows-session.md`、`docs/windows.md`、`README.md`、技能与接入提示词。
- **兼容**：默认截图仍是整屏；元素命中默认只记日志；listener 起不来时继续发输入并警告，不 fail-closed。
