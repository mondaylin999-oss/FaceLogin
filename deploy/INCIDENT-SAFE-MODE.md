# Incident-safe mode (task 121)

Set `INCIDENT_SAFE_MODE=true` in the hosting environment and restart/redeploy all
instances to disable face login during an incident. This is an operator-owned
server configuration switch: accounts, request/query parameters, cookies and
browser settings cannot enable or disable it. No process-local admin toggle is
provided because it would diverge across workers/hosts. The Diagnostics allowlist
does not itself grant deployment configuration access.

While enabled:

- `/face/login` shows a no-camera fallback page with HTTP 503.
- Challenge and frame-login APIs return HTTP 503 with `face_login_disabled`,
  a fixed fallback message and `/login` URL; they do not analyze images or create
  new challenges. These responses prohibit caching.
- Challenge state for a requesting browser is discarded. Final identity/session
  completion also checks the policy; restarting clears in-memory challenges.
- Login/fallback pages hide face-login links and keep password/passkey controls.
- Password and WebAuthn flows, sessions and account data remain unchanged.
- Eager face-model loading is skipped. Readiness no longer requires the face
  model, even if READINESS_REQUIRE_FACE_MODEL is true. Database, limiter and
  image-storage requirements are still checked. Missing configured model-root
  directories no longer abort configuration validation in this mode.
- Startup emits `security.incident_safe_mode`, and effective feature metadata
  reports face_login=false. The required-model alert collector must use the
  effective policy: model_required=0 during incident-safe mode.

Face enrollment/deletion and existing face data are not disabled or deleted by
this login-only policy; enrollment may lazily load a model. This is not a full
biometric-processing shutdown. CSRF, rate limits, account lockouts, session
validation and passkey verification are not bypassed. Database/core dependency
outages can still prevent all authentication. Existing signed-in sessions are
not automatically revoked by this switch.

After remediation, set the flag to false and redeploy all instances. Verify
model readiness and the protected face metrics before restoring normal routing.
Do not claim a mode transition is complete while old instances still serve the
previous configuration. Existing FEATURE_FACE_LOGIN_ENABLED=false is also
enforced by face-login routes, but incident-safe mode is the switch that changes
readiness/model-startup policy. It does not override disabled password/passkey
configuration or create passkeys for accounts that do not have them.
