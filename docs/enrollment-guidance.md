# Enrollment capture guidance (task 143)

The face enrollment page now shows lighting, sharpness, distance, centering and
sample-variety hints. Continuous checks use a local canvas bounded to 160×120,
preserving camera aspect ratio, and its central half-size luminance patch every
700 ms while the preview is active and visible.
There are no new server endpoints, automatic frame uploads, dependencies, model
downloads, logs, browser storage or database changes. Capture remains the only
action that uploads an enrollment sample. Existing server quality, identity
consistency and minimum-sample checks are not weakened or bypassed.

## What each hint means

- Lighting: central-preview mean brightness, with dark/glare suggestions. This
  can reflect the background and is not calibrated face illumination.
- Sharpness: average neighboring luminance differences; low detail suggests
  checking focus/holding still. Texture can increase it. It is not the server's
  face-crop blur metric, a blur diagnosis, or a numerical quality score.
- Distance/centering: optional local `FaceDetector` bounding boxes, using the
  configured size-ratio bounds and a coarse central tolerance. Missing, failing
  or slow detection yields explicit manual oval guidance, not a measured pass.
  [The browser API is experimental and not universally available](https://developer.chrome.com/docs/capabilities/shape-detection).
  Users are not asked to enable experimental browser flags.
- Sample variety: approximate luminance difference from the preview associated
  with the last server-accepted sample, plus rotating straight-on/slight-turn/
  expression prompts. Background or lighting changes can change this value;
  it does not prove distinct face poses, biometric diversity or duplicate samples.
  Rejected samples do not advance the prompt or replace its comparison baseline.

No advice prevents capture or marks a sample accepted. Only the existing server
response advances enrollment. Sample signatures are small temporary luminance
arrays, not biometric embeddings, and are cleared on stop, service failure,
completion of the requested captures, tab hiding and page exit. Returning to a
visible preview starts without the old comparison baseline. No persistent sample
history is added. A pending capture request still follows the existing flow.

At most one native detector call is in flight. Detection falls back after two
seconds; stale results cannot update a stopped/hidden preview. Continuous analysis
does not run while hidden. Text provides the guidance without color-only cues;
the next-sample prompt is a polite live region, and continuous preview changes
do not move keyboard focus or announce every frame.

```text
python -m pytest --browser-e2e tests/test_browser_e2e.py tests/test_accessibility.py
```

Chromium tests cover deterministic synthetic pixel/framing metrics, optional
detector failure, no extra sample requests during live guidance, preserved
capture and enrollment, prompt advancement, and light/dark axe scans. Synthetic
camera/detector fixtures are not proof of native detection support, real-camera
quality, pose diversity or manual accessibility conformance. Advisory thresholds
require real-device testing before being treated as calibrated measurements.

The existing [release gate](release-gate.md) remains unchanged; this task does
not configure release evidence or verify a live deployment.
