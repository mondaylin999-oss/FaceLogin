# Liveness progress (task 144)

Face sign-in now has a semantic ordered step list with Completed, Current and
Waiting text, `aria-current="step"`, and a polite summary announcing the current
action and completed count. Future challenge actions are not exposed. The
existing camera instructions remain visible while scanning; progress updates do
not move keyboard focus. The summary changes only when the action/count changes.

A visible, non-live countdown shows approximate remaining seconds. It uses a
monotonic browser clock and the smaller of the 60-second client scan budget and
the server's reported remaining time. Later responses cannot extend that budget.
An independent timer checks expiry every 250 ms after challenge acknowledgment,
even when a frame request is stalled. Expiry stops scanning, clears timers,
releases the camera, and presents fresh-attempt/password/passkey recovery paths.
The countdown is not announced every second; timeout uses the existing status
region. Initial camera-permission/challenge setup is not covered by this timer.

Stopped, timed-out or superseded attempts cannot apply late response updates to
the current UI. This does not cancel work already received by the server, undo
an authentication response, fix server-side races, or replace server expiry and
identity checks. The existing final-frame concurrency known failure remains.
Users should use the fresh-attempt link after timeout rather than assume an old
server request was cancelled. No new endpoint, biometric payload, challenge
ordering or threshold is introduced.

When liveness is disabled, the page explicitly says so rather than suggesting
actions passed. Completing actions is distinguished from successful face
verification/sign-in. Only a successful authentication response shows the final
verified message and marks the action list complete. Manual Stop and page exit
also clear the progress timer and camera.

```text
python -m pytest --browser-e2e tests/test_browser_e2e.py tests/test_accessibility.py
```

Browser tests exercise current/completed/waiting states, a stalled frame request,
timeout recovery, ignored late responses, disabled liveness, and existing real
local journeys with synthetic detector/camera fixtures. Light/dark axe checks
remain included; these are not a manual screen-reader or real-camera validation.
Server anti-spoofing strength and the existing server concurrency defect are not
changed by visual progress improvements. Production release evidence setup is
still required by the [release gate](release-gate.md).
