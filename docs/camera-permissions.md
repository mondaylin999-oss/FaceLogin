# Camera permission recovery (task 145)

Face sign-in and enrollment share a camera-help panel. Camera access remains
optional and is requested only by the existing Start action. Password and
registered-passkey alternatives remain available; enrollment guidance does not
change server authentication or biometric validation.

The controller reports off, requesting and ready states, and distinguishes
permission blocked, no camera, camera-open failure, insecure context, unsupported
API, policy restriction, unsupported video mode and preview timeout. A camera-open
failure is not proof that another app is using the device. Permission denial may
come from browser, OS or organization policy. Fixed recovery messages never echo
native exception details or device identifiers.

Secure-context checks use the browser's decision, not a hostname workaround.
Insecure or unsupported contexts do not call getUserMedia. Instructions never ask
users to bypass security warnings or disable browser protections.

Browser-family hints are selected locally from the existing user-agent string;
this adds no telemetry or permission-setting changes. Mobile Apple devices get
general site/app permission advice because menus vary. Unknown browsers get a
generic fallback. Official instructions are available as ordinary help links:

- [Chrome](https://support.google.com/chrome/answer/2693767)
- [Edge/Windows](https://support.microsoft.com/en-us/windows/privacy/windows-camera-microphone-and-privacy)
- [Firefox](https://support.mozilla.org/en-US/kb/how-manage-your-camera-and-microphone-permissions)
- [Safari on Mac](https://support.apple.com/guide/safari/ibrwe2159f50/mac)

Stopping or leaving the page invalidates the current camera attempt. If a pending
permission request subsequently returns a stream, its tracks are stopped without
attaching it to the preview. A stale rejection cannot stop a newer stream. This
does not cancel the browser's native permission prompt or an in-flight server
request. The existing preview wait remains bounded to ten seconds. Instruction
text has an opaque dark background so changing camera pixels cannot reduce its
contrast.

Eight new opt-in Chromium cases exercise four reported error states, two
preflight failures, browser-family hints and late-grant cleanup. These use
simulated camera behavior, not physical hardware or actual OS permission dialogs.
Real-device checks across browsers and managed devices remain necessary.
Existing server liveness concurrency findings and the signed deployment release
gate are unchanged; this task does not verify a production deployment.

Local verification: 27 Chromium/accessibility tests passed, and the default
suite passed 667 tests with 56 skips and four existing strict known failures.
Service coverage was 99.92%. Formatting, lint, the 11-module type boundary and
deployment manifest checks passed. An unrelated log-redaction assertion was made
deterministic: numeric user IDs are checked in identity fields, not searched as
substrings of timestamps; password/token/exception leakage checks remain intact.
