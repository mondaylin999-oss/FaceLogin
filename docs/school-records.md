# School records foundation

The school tables are intentionally separate from FaceLogin authentication.
`students` and `teachers` carry school identifiers and may optionally link to
existing `users` accounts. They contain no photos, embeddings, or passwords.
Deleting a linked login account sets the school record's `user_id` to null;
whether to retain or remove school history remains a school policy decision.

`school_classes` identifies a class by `(code, term)` and assigns one teacher.
`class_enrollments` records one membership per student and class; disabling a
membership does not delete historical attendance. `scheduled_lessons` belong to
one class, have ordered start/end times, and may be scheduled, completed, or
cancelled. Store schedule times as UTC; convert to the school's timezone in a
future teacher-facing workflow.

`attendance_records` has one row per `(lesson_id, student_id)` and a status of
needs review, present, late, absent, or excused. Composite foreign keys ensure the lesson and
student's enrollment belong to the same class. The database rejects duplicate
rows, invalid statuses, impossible lesson times, and cross-class attendance.
These are record-integrity rules, **not proof that a student was physically
present**. The in-class check-in workflow additionally verifies active
enrollment, an open lesson window, a staff-verified face profile, and live
1:1 face matching. There is no attendance-from-login or open attendance CRUD
endpoint.

For a fresh standalone PostgreSQL database use `database/schema.sql`; for an
existing standalone database use the repeatable `database/migrate_existing.sql`.
For Supabase apply `20261003120000_add_school_attendance_records.sql` through
the normal migration workflow before using school records. The new Supabase
tables have RLS enabled and no anon/authenticated access; an optional
`facelogin_app` backend role receives a backend-only policy. Vercel and Render
must use the migrated PostgreSQL database; a GitHub push alone does not apply
the migration to a live Supabase project.

## Staff-verified face profiles

School face verification is an optional, staff-supervised workflow. After
applying `20261003183000_add_school_face_verifications.sql` to Supabase, set
`SCHOOL_ENROLLMENT_ENABLED=true` on the backend and restart it. Keep this flag
off until the migration is complete. An active teacher account linked through
`teachers.user_id` sees only students on its active class rosters. A student's
account must already be linked through `students.user_id` and have an enrolled
face profile. There is no student-controlled endpoint for marking that profile
school-verified.

Before using biometrics, also apply
`20261004160000_add_student_biometric_safeguards.sql` and set
`SCHOOL_SAFEGUARDS_ENABLED=true`. This extra flag prevents any school-facing
query from using the new student preference columns before the migration.
Staff face verification and biometric check-in fail closed until the school
operator explicitly sets `SCHOOL_BIOMETRIC_APPROVED=true`, a nonempty internal
approval reference, privacy-assessment reference, jurisdiction, a 1–3650 day
biometric retention limit, and `SCHOOL_MANUAL_ATTENDANCE_ENABLED=true`. These
gates also require a separately approved, documented school pilot via
`SCHOOL_PILOT_APPROVED=true`, `SCHOOL_PILOT_REPORT_REFERENCE`, and an ISO
`SCHOOL_PILOT_REVIEW_BY` date that has not passed. An expired pilot sign-off
stops school face verification/check-in without stopping supervised manual
attendance. The report reference is an operator attestation, not a machine
assessment of the report or evidence of a safe error rate. The gates also
require the attendance-window and review features to be enabled so
the manual route is available before school face enrollment begins. These
settings record operator attestations, **not proof of legal compliance**. The
school must obtain location-specific advice and retain the actual approval,
assessment, permission records, privacy notice, and alternative-process policy
outside this app. A teacher's checkbox alone does not establish valid consent.
Before setting the operator flags, the school should record at least:

- responsible decision-maker, approval date/reference, applicable jurisdiction,
  and a review/expiry date;
- purpose, necessity/proportionality analysis, applicable lawful basis and
  child/parent permissions reviewed for that location;
- data flow, suppliers, access roles, breach response, accuracy and bias testing;
- a child-friendly notice, accessible manual check-in procedure, and evidence
  that choosing it causes no attendance penalty;
- retention periods for face samples **and** school records, deletion owner,
  opt-out handling, and a schedule for the dry-run cleanup command.

These are prompts for an actual school-approved assessment, not an assessment
performed by this codebase.

The teacher must check the student against the school's identity record in
person, confirm that permission for biometric use has been recorded, enter the
student number and their own password, and observe a live face scan. The scan
must pass the liveness challenge and match the student's existing profile.
The confirmation fields are staff attestations, not automatic proof of legal
consent or identity. Keep the underlying permission record in the school's
approved system; this table does not store consent documents or face images.

Each successful check appends a `school_face_verifications` row with the teacher,
student, linked account, timestamp, and a digest of active face *row IDs* (not
embeddings). A replacement/deletion of the face profile or a different linked
account makes the earlier approval invalid. Staff must verify the new profile
again. Student self-registration can still support personal FaceLogin, but it
does not count as school verification. Because the current head-turn challenge
is basic, the teacher's in-person observation is essential and higher-assurance
anti-spoofing may be needed for school policy.

## In-class check-in

Apply `20261003200000_add_attendance_windows.sql` and then
`20261004120000_add_attendance_review.sql` after the earlier school migrations.
Set `SCHOOL_ATTENDANCE_ENABLED=true` and
`SCHOOL_ATTENDANCE_REVIEW_ENABLED=true` on the backend only after both are
applied. School attendance requires `SCHOOL_SAFEGUARDS_ENABLED=true` after its
migration. Biometric check-in additionally requires
`SCHOOL_ENROLLMENT_ENABLED=true` and the operator safeguards above. These flags
stay off by default so an automatic deployment never queries an unmigrated
database or labels a scan as final presence. Set
`SCHOOL_CHECKIN_WINDOW_MINUTES` to 1–15 (default 10); the backend clamps values
outside that range. A teacher linked to the class may open its scheduled lesson
once, only between its start and end times. The window closes automatically
after that short period or at lesson end, whichever comes first; the teacher
can close it early. A window cannot be reopened for the same lesson.

A signed-in student linked to an active school record sees only open windows
for their active class enrollments. They claim their school ID number and pass
a fresh head-turn challenge. The final frame is compared **only** against that
student's currently staff-verified face profile (1:1); the code does not search
all student faces. Before writing attendance, the server rechecks the window,
enrollment, linked account, and verified profile version. The unique
`(lesson_id, student_id)` constraint rejects simultaneous duplicate attempts.
This records a provisional `needs_review` with the student's account as
recorder. It does not automatically infer absence or guarantee physical
presence against sophisticated presentation attacks; school policy and
teacher supervision remain necessary.

### Non-biometric attendance and withdrawal

With `SCHOOL_MANUAL_ATTENDANCE_ENABLED=true`, the assigned teacher can verify
the student's identity in person and record a manual check-in in the **same
attendance window**. This needs no face profile, biometric approval, or camera.
The teacher enters the student's school ID, attests to the in-person check,
and gives a brief observation. It creates the same `needs_review` status as a
face scan, with a reason in the attendance audit trail. The school must make
this route operationally available without a penalty or delay; code cannot
guarantee staffing or an equal real-world queue.

A linked student can use **School privacy** to opt out with password
confirmation. This deletes every face sample on that account, invalidates
school verification, and also removes optional FaceLogin face sign-in.
Password/passkey sign-in and manual attendance remain available. Re-registering
a general FaceLogin profile does not undo school opt-out. School staff cannot
override a student's opt-out through the verification screen.
Only the assigned active teacher can open a window, make manual check-ins,
verify school faces, or review/correct that class's attendance. Students can
see only their own check-in and biometric-choice screens. The new preference
columns inherit the school tables' backend-only Supabase RLS; anon and
authenticated Data API roles remain denied. The cleanup command is for a
trusted server operator, not a web endpoint.

`SCHOOL_BIOMETRIC_RETENTION_DAYS` also makes school face approvals expire at
the configured age. Run `flask purge-school-face-data` for a read-only count,
then schedule `flask purge-school-face-data --apply` after validating the dry
run. It deletes old school-linked face samples only when the latest school
verification and all stored samples are older than the limit; it does not
delete a newer personal profile. Opt-out attempts immediate deletion; if
storage fails, school biometric use still stops and the cleanup command can
retry pre-opt-out samples without deleting a newer personal profile. The command is
**not scheduled automatically** by a GitHub push. Attendance, correction, and
verification metadata are separate school records and require a school-approved
records-retention/deletion schedule; this command does not erase those records.
Because FaceLogin and school attendance share a face profile, retention or
opt-out will also disable that account's optional face sign-in. Schools should
review whether this coupling is acceptable before enabling biometrics.

For UK context, the [ICO's school facial-recognition case study](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/cctv-and-video-surveillance/guidance-on-video-surveillance-including-cctv/case-study/)
discusses an assessment, necessity/proportionality, children's consent and a
genuine alternative. The ICO notes that this guidance is under review, and
rules differ by jurisdiction. This document is an implementation runbook, not
legal advice or a completed privacy assessment.

## Pilot before school biometric use

The checked-in synthetic recognition and liveness tests do **not** measure
performance on children, school cameras, or presentation attacks. Before
enabling school biometrics, obtain the school's local approval and permissions
for a supervised pilot, then use the actual devices, heights, lighting,
classroom positions, age ranges, glasses/headwear, and network conditions.
Begin with authorized adult/synthetic trials; involve children only after the
school has approved the specific pilot and its privacy/retention process.
Keep manual attendance available throughout. Never use a pilot scan to mark
real attendance or disadvantage a child who declines a scan.

For each *end-to-end 1:1 attempt*, record the claimed identity, true outcome,
conditions, and reason for a rejection in the school's restricted pilot record.
Test genuine students, consented different-person attempts, printed/photos-on-
screen attacks, and video replay. Also test refusals, duplicate check-ins,
camera failures, and teacher-supervised manual check-in. Use more than one
session/day so enrollment and check-in are not captured under identical light.
Do not stage attacks against a real attendance deployment. The school must
retain raw evidence only for its approved period and restrict access; do not
commit images, embeddings, student IDs, or case notes to GitHub.

Export **only** five non-identifying columns to a local CSV:

```text
lighting,camera,age_group,attempt_type,accepted
classroom,webcam_a,under_12,genuine,1
dim,webcam_b,teen,impostor,0
classroom,webcam_a,under_12,photo,0
classroom,webcam_a,under_12,video,0
```

Use `python verify/school_pilot.py path/to/local-pilot.csv`. `accepted=1`
means the full school biometric flow accepted the attempt, not just that a
face-distance comparison succeeded. The reporter shows genuine false rejects,
impostor false matches, and photo/video spoof accepts overall and by lighting,
camera, and broad age group. Cells with fewer than ten attempts are suppressed
in breakdowns. It rejects extra columns to reduce accidental export of IDs;
**the operator must still ensure labels do not identify a person**. Keep the
CSV outside the repository and delete it under the school's pilot retention
policy. A missing attempt category gives an incomplete-pilot exit status.

The school must set written acceptance limits *before* testing, review every
false match and accepted spoof, compare false-reject rates across relevant
groups and conditions, confirm that the manual route is equally practical,
and document any remediation/retest and decision. A zero-error small sample
does not establish safety. The current head-turn check is **not dedicated
presentation-attack detection** and may fail against prepared video, masks,
or deepfakes; an accepted spoof is a no-go, not a result to average away.
Known in-process challenge replay concurrency risk is documented in
[liveness tests](liveness-deterministic-tests.md) and should be resolved before
real biometric use. Only after addressing these risks and independently
reviewing the pilot should an operator set the pilot sign-off flags. Renew the
pilot after material camera, model, threshold, challenge, or population
changes, and before its review-by date. The app does not itself conduct or
validate a real school pilot.

NIST's [face-recognition demographic evaluation](https://pages.nist.gov/frvt/html/frvt_demographics.html)
notes image-quality and demographic effects. Its current
[authentication guidance](https://pages.nist.gov/800-63-4/sp800-63b.html)
calls for facial presentation-attack detection and a non-biometric option in
its covered authentication context. Those publications inform this protocol;
they do not certify this particular app or set a school-specific legal standard.

## Teacher review and corrections

The assigned teacher can review each lesson's roster, including students whose
enrollments or class were later deactivated. The page shows explicit counts for
present, late, absent, needs review, excused, and unmarked. A student without a
check-in is *unmarked*, not automatically absent. After the lesson ends, the
teacher may finalize or correct each status, including creating an absent row
for an unmarked student. A reason of 10–500 characters is required. Every
change inserts an `attendance_corrections` row in the same transaction as the
attendance update, recording the previous and new status, teacher, time, and
reason. There is no edit/delete endpoint for that history. Reasons should
describe classroom observations without unnecessary sensitive information.

The review migration reclassifies identifiable earlier student-origin face
check-ins from `present` to `needs_review`, with a system audit entry. It does
not change teacher-entered `present` rows or rows whose origin cannot be
identified from the old schema. Review those older ambiguous records manually.

Tests use disposable databases and never insert real student information:
`python -m pytest tests/test_school_records.py tests/test_school_face_verification.py tests/test_school_attendance.py tests/test_school_attendance_review.py tests/test_school_safeguards.py tests/test_school_pilot.py`.
PostgreSQL migration tests are
opt-in with an isolated test database; see [PostgreSQL tests](postgres-tests.md).
