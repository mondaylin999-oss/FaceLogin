# Accessibility automation (task 134)

```text
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
npm ci --prefix tests/browser_tools --ignore-scripts --no-fund --no-audit
python -m pytest --browser-e2e tests/test_accessibility.py --tb=short -rP
```

Use Node.js 24/npm for the test-only engine. Axe-core 4.13.0 is pinned with npm
lockfile integrity; dependency scripts are disabled. Its JavaScript is not
vendored, served in production, or downloaded from a CDN during scans. Tests
inject it through a test-only same-origin browser resource, preserving CSP and
the application's security headers. Ordinary pytest skips these opt-in tests.

Four Chromium tests scan 28 rendered page/states across light and dark themes:
login, registration, face login, privacy, 404, face enrollment before/after camera
activation, dashboard, enrolled profile, populated login history, sessions, 403,
and the expanded face-deletion form. Authenticated setup uses the real UI and
disposable SQLite server from the [browser suite](browser-e2e-tests.md), with a
synthetic camera and detector. No real accounts or biometrics are used.

The enabled rule tags are WCAG 2.0 A/AA, 2.1 A/AA, 2.2 AA, and best practices.
All reported violations fail; no rule is disabled, no element is excluded, and
there is no allowlist or expected-failure baseline. Scans collect violations
through the group so a first finding does not hide remaining page findings.
Rule ID, impact, selector, failure explanation and help URL are reported.
Engine-version/applicable-rule assertions prevent an empty scan from passing.

`incomplete` results are printed as manual-review items, not counted as passes.
Use `-rP` to display them even for passing tests; the CI job includes that flag.
Automated checks do not establish WCAG conformance: keyboard operation, focus
order, screen readers, zoom/mobile layouts, video content, and other human-review
items still require manual testing. See the
[axe API and result documentation](https://www.deque.com/axe/core-documentation/api-documentation/).

## Findings fixed while enabling the gate

Inline text links now have underlines, semantic/brand colors have sufficient
light/dark contrast with matching button foregrounds, camera headings no longer
skip a level, and the overflowing enrolled-sample table is a named keyboard-
focusable region. These changes address findings from the actual scans, not
suppressed rules. Existing backend authentication/enrollment/liveness known
failures remain unrelated and unresolved.

The existing Chromium GitHub Actions job installs the locked engine and runs
both browser and accessibility tests. Local Windows results do not establish
that the remote Linux workflow has completed successfully.

Local verification: all four accessibility tests passed (28 page-state scans,
zero automated violations), alongside both existing browser tests. Axe still
requested human review of decorative/non-text contrast, camera-overlay contrast
against video, and camera caption applicability. These incomplete checks remain
visible and are not claimed as resolved or as evidence of WCAG conformance.
