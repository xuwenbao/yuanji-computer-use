## Context

Corner abort was deleted from `check_abort` (child sessions get access denied on `GetCursorPos`) but `CLICKER_ABORT_CORNER_PX` and the docs remained. dsh-computer-use-win (commit `4b0cff25`) has a working Esc hook, integrity checks, click-point asserts, and PrintWindow capture; this change follows those ideas inside jev's adapter/protocol/settings rules.

## Goals / Non-Goals

**Goals:** four safety features plus the corner cleanup, unit-tested off Windows, one PR onto `dev`.

**Non-Goals:** changing the default capture mode to `auto` (needs WAA validation later); swallowing Esc; fail-closed when the listener dies; a new MCP error kind; reading the mouse to detect the secure desktop.

## Decisions

- New adapter calls go on `Desktop` and every adapter (macos/WAA no-op or default). New settings are `CLICKER_*` fields on `config.Settings`.
- Integrity and secure-desktop refusals raise `Forbidden(Abort)` so `run_goal` stops like `Denied`, and primitives map to MCP `forbidden` with the reason prefix.
- Window hit-check uses `WindowFromPoint` → root owner. Same-process windows (menus, dialogs) are allowed. A point outside the target rect (taskbar, desktop) skips the window check and still goes through integrity.
- Element hit-check walks UIA parents (~60) and also allows a hit that is an ancestor of the target. `CLICKER_ELEMENT_HIT=log|on|off`, default `log`.
- The Esc listener is a separate ctypes-only process with its own message loop. Own input is marked in `dwExtraInfo` with a per-process random value; `LLKHF_INJECTED` is not enough (RDP keys are injected too). Esc is not swallowed. On stop, only keys/buttons yuanji pressed and has not released are lifted.
- Child session: hook on the controller (console session); child installs none; stop uses `SessionChannel.cancel`.
- `CLICKER_CAPTURE` default stays `screen`. Window images are pasted onto a primary-monitor canvas at screen position so `to_points` / OCR / AX mapping do not change.
- Fail open: listener missing or dead → keep sending, warn in the run log, `run.json`, and `clicker status`.

## Risks / Trade-offs

- PrintWindow with `PW_RENDERFULLCONTENT` still half-paints some Chromium/CEF windows and goes black on DirectComposition; black-frame rejection plus `occluded_possible` is the mitigation, not a guarantee.
- A low-level hook that is too slow is silently removed by Windows; reinstall on arm.
- Integrity `OpenProcessToken` on some system processes is denied → `target_unconfirmed` (refuse), which may block clicks on the desktop/taskbar if those PIDs are unreadable. Taskbar clicks are still allowed at the window layer; if explorer's token is readable at Medium they go through.
