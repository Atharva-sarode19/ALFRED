"""
Computer interaction and automation (Phase 7).

ALFRED observes and operates a supported computer interface -- a controlled browser (Playwright) or the
desktop (PyAutoGUI) -- through one tool, `computer`, that runs inside the existing agent loop, tool
registry, permission/confirmation system and workflow engine. Nothing here is a separate agent.

* `provider.py`      -- the replaceable `ComputerProvider` abstraction (the only seam to a control backend).
* `browser.py`       -- `PlaywrightBrowserProvider`: an isolated browser, structured DOM element data.
* `desktop.py`       -- `DesktopProvider`: screenshots + mouse/keyboard; elements come from vision.
* `vision.py`        -- screenshot understanding through the Phase 6 multimodal path (`LLMProvider`).
* `policy.py`        -- permitted sites, permitted keys, and the LOW / MEDIUM / HIGH risk of an action.
* `verification.py`  -- did the action take effect? (verified, probably, unverified, failed, ambiguous)
* `controller.py`    -- the action lifecycle: observe, resolve, check, act, re-observe, verify, report;
                        plus limits, retries, the repeat guard and cancellation.
"""
