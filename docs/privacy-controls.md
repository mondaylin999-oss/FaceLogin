# Privacy controls (task 146)

The public `/privacy` page describes data use. Signed-in users also see their
current face-storage consent record, active/staged sample counts and safe model metadata,
plus deployment-wide face-crop retention. Face measurements have no automatic
expiry; users can remove them from Profile, while backup retention is controlled
separately by the operator. These are visible policy settings, not per-user
retention switches. A positive crop retention setting only makes crops eligible
for purge; the operator must schedule and run `flask purge-face-images`. The app
does not verify that this is scheduled on a particular deployment.

New face enrollments require an unchecked, explicit consent checkbox. The API
accepts only JSON boolean `biometric_consent: true` at enrollment start, and
completion requires the same session's consent state. Cancellation clears that
state. Successful enrollment records a coarse `face_enrolled` event tagged
`explicit_consent_v1`. Older enrollment events are **not** treated as proof of
explicit consent. Deleting face data withdraws the active face profile; password
and registered-passkey access remain available. Existing face deletion still
requires password confirmation. There is no raw embedding, image or crop display.

`POST /privacy/export` requires a signed-in session, CSRF token and password
reconfirmation. It downloads a no-store JSON attachment containing account
details, active/staged face *metadata*, consent timestamp when recorded, configured
retention, passkey labels and owned login history. History includes recorded IP
and browser strings; users should store the downloaded file securely. The export
deliberately excludes password hashes, biometric vectors/crops, passkey public
keys and session secrets. It is a curated account-data export, not a complete
database backup. Neither the public privacy page nor the export accepts a user ID
parameter; every query is restricted to the authenticated account.

The consent record is an audit event rather than a new schema column. If that
audit write fails after enrollment commits, the privacy page reports no explicit
record instead of falsely claiming consent was recorded. It does not stop an
already committed enrollment. A stronger atomic consent ledger would require a
separate persistence change. Backup expiry and legal compliance cannot be
verified from this application alone.

The opt-in Chromium tests use a simulated camera; physical devices, real browser
permission dialogs and a live deployment remain unverified. The signed release
gate remains in force.
