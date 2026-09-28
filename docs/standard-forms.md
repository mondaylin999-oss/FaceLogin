# Standard forms (task 147)

Account creation, password sign-in/fallback, password change and privacy export
now share required-field labels, the same action-row layout and progressive
client-side validation. Face enrollment and face deletion use the same action
spacing; their existing camera/deletion flows remain separate. Reset/Cancel
clears editable fields without submitting. Registration's Cancel link returns to
sign-in. Sign-in itself does not need a Cancel action because it changes no data
until submitted.

`static/js/forms.js` checks native required/length constraints and matching
confirmation fields on submit, places a short message next to each invalid field,
sets `aria-invalid`/`aria-describedby`, and focuses the first invalid field.
Correcting a value removes the error while preserving its help-text reference.
Keyboard Enter submits through the same path. The script does not send values to
any new endpoint or store them. With JavaScript unavailable, existing server
validation and flashed messages still operate. Server checks remain authoritative
for reserved usernames, password policy, breached-password checks and identity.
For security, failed sign-in keeps its generic error rather than identifying
which credential was wrong.

Registration and password-change hints and `minlength` now match the server's
10-character minimum. Passwords are not copied into error messages. Required
indicators are visual, while the native `required` attribute provides the
programmatic requirement. Existing success notices (flashes/toasts) remain in
place; export starts a browser download. Enrollment storage copy now reflects
whether the installation stores audit crops.

Browser tests cover empty, short and mismatched values, focus/keyboard behavior,
error clearance and reset controls. Existing opt-in Chromium/axe tests exercise
the forms in both color schemes. These checks do not replace manual screen-reader
and real-device review.
