## 1. Corner abort leftovers

- [x] 1.1 Remove `abort_corner_px` / `CLICKER_ABORT_CORNER_PX` from settings, tests, README, docs, skills, helper comments, fakes
- [x] 1.2 Point abort docs at Esc instead of the top-left corner

## 2. Integrity and secure desktop

- [x] 2.1 Pure compare + desktop-name rules; Windows adapter checks before keyboard / click / drag / scroll
- [x] 2.2 Gate uses the app at the click point; `Forbidden` → MCP `forbidden`; `run_goal` aborts
- [x] 2.3 Intercept new machine calls in `tests/conftest.py`

## 3. Click-point verification

- [ ] 3.1 Window-level always-on check; MCP `click(app=...)`; outside-rect points skip it
- [ ] 3.2 Element-level log-only behind `CLICKER_ELEMENT_HIT`

## 4. Esc stop

- [ ] 4.1 ctypes listener process, named event, own-input marker, fail-open, do not swallow Esc
- [ ] 4.2 Child session: hook on controller, cancel channel; release only owned keys
- [ ] 4.3 Packaged entry point; `CLICKER_STOP_KEY`; status warning

## 5. Per-window screenshot

- [ ] 5.1 `CLICKER_CAPTURE`; PrintWindow path; composite onto screen canvas; `occluded_possible`
- [ ] 5.2 `inspect_screen(app, window_only)`; capture info in inspect output and `run.json`
