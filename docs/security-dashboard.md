# Authentication security dashboard (task 142)

The authenticated `/security` page combines existing account/session controls
into a read-only overview. Reach it through the Security navigation link or the
dashboard's Review account security button.

- Active, non-revoked, non-expired sessions: total count and up to five entries,
  current browser first, then latest activity. Only coarse device labels and
  approximate networks are displayed; no tokens, token hashes, exact IPs or raw
  user agents. Existing session management handles actual revocation.
- Five latest recorded successful sign-ins, newest first.
- Recorded failures attributed to this account in the last seven days: count
  and up to five latest entries, newest first. Anonymous/unattributed failures
  and other accounts' events are excluded. Failure detail strings are not shown.
- Password, registered passkey count/server support, and face enrollment versus
  server incident policy. Registration does not prove browser support, correct
  origin configuration, native model availability or biometric recognition.
- Contextual links to add/review passkeys, inspect/revoke sessions and change
  passwords. No risk score or assurance of account safety is presented.

Every query is account-scoped. URL parameters cannot select another user. The
response is no-store and noindex. No new state-changing endpoint, camera access,
authentication probe or external service call is introduced. Normal middleware
may still touch session activity or upgrade a legacy session as on other signed-in
pages; viewing the summary itself does not revoke sessions or change credentials.

Counts describe recorded data, not all real-world events: retention, unavailable
audit writes and unattributed attempts can leave gaps. Recorded failures alone
are not proof of compromise. Public-key material, biometric samples and raw
authentication diagnostics are not included in the rendered page.

```text
python -m pytest tests/test_security_dashboard.py
python -m pytest --browser-e2e tests/test_browser_e2e.py tests/test_accessibility.py
```

Tests verify account isolation, bounded history/session display, expired/revoked
session exclusion, private-data omission, method/incident states, no misleading
empty-data assurance, navigation and the current-session label. The new page is
included in light/dark axe scans. Automated accessibility scans are not complete
manual conformance checks. Tests use synthetic data, not production accounts.

Task 140's [release gate](release-gate.md) remains in place; pushing this feature
does not provision signed release evidence or prove a live deployment.
