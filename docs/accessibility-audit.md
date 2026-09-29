# Accessibility audit (task 148)

The app retains one main landmark, a named navigation landmark and a keyboard
skip link. New browser assertions check those landmarks, the visible keyboard
focus ring and the reduced-motion stylesheet. Existing local axe-core 4.13 scans
cover public/authenticated pages in light and dark themes, including active
camera flows; this audit adds password fallback and an expanded passkey-delete
confirmation. The passkey table is a named keyboard-scrollable region.

Passkey deletion no longer opens a browser password prompt. An inline,
password-confirmed panel has a labeled input, an alert for errors, a Cancel
button and Escape handling. Opening it focuses the password field; Cancel/Escape
returns focus to its Delete button. A request in progress disables Cancel until
the server responds, so the UI cannot imply an in-flight deletion was cancelled.
The face-data confirmation likewise exposes expanded state and restores focus
after Cancel; wrong-password errors refocus its input. Neither panel is modal,
so neither traps focus or claims `role=dialog`.

The camera preview is silent and purely visual, so it is hidden from assistive
technology; enrollment guidance, camera status, liveness steps and countdown
remain text. Decorative brand glyphs are CSS shapes instead of text characters,
which avoids ambiguous contrast analysis for non-text glyphs. Theme changes no
longer animate button background colors independently of foreground colors,
avoiding a temporary low-contrast state. The existing reduced-motion rule still
shortens transitions and animations for users who request it.

Automated scans and simulated-camera browser tests cannot prove full WCAG
conformance. Manual screen-reader testing (especially live announcements),
keyboard testing on physical devices, real camera prompts and the deployed site
remain necessary. This task does not verify live deployment or change the signed
release gate.
