# Empty and error states (task 141)

Dashboard and profile explain that face enrollment is optional, and that password
or registered passkeys remain alternatives. Login history distinguishes no stored
records from a requested page beyond the available records. Empty history does
not imply a newly created account; retention or a missing audit write can also
leave no records. Each state offers an appropriate navigation action.

Camera permission denial explains browser settings and optional non-camera
methods. Face sign-in does not label camera, service or liveness failures as a
face identity mismatch. Only a `no_match` response gets the recognition-failure
heading; no enrollment or identity details are exposed to anonymous visitors.

Model/database errors show fixed recovery guidance instead of server diagnostic
text. Sign-in stops the frame loop and releases camera tracks. Enrollment stops
the camera on service failure, disables saving, and lets the user restart or
return to their profile. No automatic write retry is introduced. Saving errors
instruct users to check the resulting account state before submitting again;
they do not promise that nothing changed.

HTML database failures remain HTTP 503, not a misleading empty/success page. A
same-origin reload link is offered only for GET failures, never failed POSTs.
Existing API status/code contracts are preserved. Guidance is announced through
existing live status regions or the error page alert, with text rather than color
alone. Links and buttons remain keyboard accessible.

Verification:

```text
python -m pytest tests/test_empty_error_states.py
python -m pytest --browser-e2e tests/test_browser_e2e.py
python -m pytest --browser-e2e tests/test_accessibility.py
```

Browser cases use Chromium, a synthetic camera, injected permission denial and
controlled service-error responses; they check visible messages, camera release
and absence of repeated frame requests. The existing journeys and axe checks
remain included. This does not prove real camera permissions across all browsers,
native face-model operation, production database recovery or manual accessibility
conformance. Error-state design does not fix underlying infrastructure failures.

The task 140 [release gate](release-gate.md) still blocks provider builds until
signed release evidence is configured; this task does not bypass that safeguard.
