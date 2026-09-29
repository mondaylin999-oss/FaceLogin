# Responsive loading states (task 149)

Navigating account forms show a visible busy label and spinner only after client-side
validation succeeds. The submit button is disabled while the browser navigates,
and a separate polite status announces progress. The `pageshow` handler restores
the button and status when a browser returns to a cached page. Server validation
remains authoritative; a failed submission renders a new page with its existing
error message. The privacy-data download form stays interactive because it does
not navigate away from the page.

Login-history pagination replaces the old table with a short visual skeleton
and a text status while the next server-rendered page loads. The skeleton is
hidden from assistive technology. The old content returns if the browser
restores the page from its back/forward cache. Modified clicks and the current
or disabled page do not trigger the placeholder. With JavaScript disabled,
pagination remains an ordinary link.

Face sign-in and enrollment show camera and setup progress on the camera stage.
The first actual image check explains that loading the face model may take a
moment; the earlier setup request does not claim the model is initialized.
Enrollment exposes the number of accepted samples as a progressbar. Busy
spinners are decorative; live text carries the meaning. Motion stops under the
system reduced-motion setting.

Opt-in Chromium tests cover form and history states, camera preparation and
failure cleanup, browser-cache restoration, and axe scans while loading. They
use a simulated camera and synthetic data, not a real device or production
model. Server-rendered first-page waits still depend on browser navigation
feedback; these placeholders do not promise a completion time.
