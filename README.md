# FaceLogin — account sign-in and optional school attendance

FaceLogin lets you sign in with a password, a registered passkey, or—when the
site operator enables it—your face. A school can also use a separate,
teacher-supervised attendance workflow. **School facial recognition is off by
default and is not ready for real students merely because the website runs.**

This guide is for people using the website. Developers and school operators
should use the [developer guide](README1.md) and
[school rollout guide](docs/school-records.md).

## Your account

Select **Create account** and choose a username and a password of at least 12
characters. You can later add a passkey under **Profile → Passkeys**. Passkeys
use your device or passkey provider; the site stores a public credential, not
the private key. A passkey is a way to sign in **without** using this site's
face-recognition system.

Face registration is optional. If enabled, choose **Skip for now** to continue
without it. To register, allow camera access, keep one well-lit face in the
frame, capture several slightly different views, accept the face-data notice,
and save the profile. If a scan fails, use your password or an existing passkey.
Password sign-in remains subject to normal account and lockout controls.

Face sign-in asks you to turn your head and look forward. This is a **basic
challenge, not proof against prepared video, masks, deepfakes, or camera-feed
injection**. Do not treat a successful scan as proof that nobody else could
use the account. If you did not recognize an activity entry, change your
password and contact the site operator.

## If your school uses attendance

You see school pages only if your school has linked your account to its records
and enabled the relevant features. Registering a face for personal sign-in does
**not** make it a school-approved face profile. A teacher must check your
identity in person before school face verification is recorded.

- When a teacher opens a short lesson check-in window, you can claim your own
  school ID and follow the live camera prompts. The system compares your face
  only with your verified school record, not with every student's face.
- You can choose **non-biometric check-in** instead. During the same window,
  ask your teacher to verify you in person and enter a manual check-in. You do
  not need a camera or face profile for this option.
- Either check-in initially means **Needs review**. A teacher later records
  present, late, absent, excused, or needs review, with a reason and history.
  A scan records an attempt to check in; it does **not** prove you remained in
  class for the lesson.

If **School privacy** appears in the navigation, you can opt out of school
facial recognition with password confirmation. This stops school face use and
deletes this account's stored face samples. Because the same profile also
supports optional FaceLogin face sign-in, that method stops working too;
password and registered-passkey sign-in remain available. Your school
attendance records are governed by a separate records policy. Ask your school
how to correct a mistake or use the manual route without delay or penalty.

## Your data and controls

The site stores a one-way password hash, registered passkey public credentials,
login and session records, and—only if you enroll a face—biometric measurements
called embeddings. It can store face-image crops if the operator explicitly
enables that setting; the **Privacy** page shows the installation's setting.
School records, when used, are separate from login records.

Under **Profile**, you can re-register or delete your face profile, change
your password, and manage passkeys. **Sessions** lets you see and revoke other
signed-in sessions. **Login history** shows recorded attempts on your account.
The **Privacy** page explains retention settings and offers a password-confirmed
account-data export; the export excludes passwords, face measurements, images,
and passkey secrets. Keep an exported file private because it includes account
and login-history details.

Deleting face data removes it from the active profile, not necessarily from
existing backups until their retention period ends. If a deletion reports an
error, contact the site operator. For school use, opt-out blocks further school
face checks even if storage cleanup needs operator attention.

## Camera and sign-in help

- The camera needs HTTPS, except on `localhost` during development. Allow the
  browser's camera permission for this site.
- Face a light source, remove anything covering your face, and keep others out
  of the frame. Poor lighting can cause genuine users to be rejected.
- If the camera is unavailable, in use, or permission is denied, use your
  password or a registered passkey. For attendance, ask for the supervised
  manual check-in during the open lesson window.
- If you lose access to all sign-in methods, contact the site operator. There
  is no self-service email password reset in this project.

Face matching and head-turn prompts are convenience features, not a guarantee
of identity or physical attendance. For school use, human review, a workable
non-biometric option, and the school's own approval and privacy process remain
essential.
