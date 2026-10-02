# FaceLogin — sign in with your face


FaceLogin is a website built around signing in with your face. Your password
always works when the camera does not. You can optionally add a WebAuthn
passkey, which works with Windows Hello, Touch ID, Face ID, Android device
unlock, password-manager passkeys, and FIDO2 security keys.

```
                  ┌──────────────────────┐
                  │   Sign in page       │
                  └──────────┬───────────┘
                             │
              ┌──────────────┴──────────────┐
              │                             │
       Sign in with face          Passkey or password
              │                             │
     look at the camera              username + password
              │                             │
      recognised?                       correct?
        │        │                        │      │
      yes        no                     yes      no
        │        │                        │      │
        │        └──► use your password ──┤      └──► try again
        │                                 │
        └────────────► Dashboard ◄────────┘
```

---

## Contents

1. [Creating your account](#1-creating-your-account)
2. [Registering your face](#2-registering-your-face)
3. [Signing in with your face](#3-signing-in-with-your-face)
4. [When face sign-in does not work](#4-when-face-sign-in-does-not-work)
5. [Your dashboard](#5-your-dashboard)
6. [Your login history](#6-your-login-history)
7. [Your profile](#7-your-profile)
8. [What we store about you](#8-what-we-store-about-you)
9. [Deleting your face data](#9-deleting-your-face-data)
10. [Camera problems](#10-camera-problems)
11. [Common questions](#11-common-questions)
12. [Getting help](#12-getting-help)

---

## 1. Creating your account

Open the site and select **Create account**.

You need two things:

- **A username.** 3 to 32 characters. Letters, numbers, dots, dashes and
  underscores. It does not have to be your real name.
- **A password.** At least 12 characters, with no leading or trailing spaces.
  We prefer long, unique passwords over short arbitrary complexity rules.

> **Your password is not optional, even if you plan to use your face.**
> It is what gets you in when the camera cannot. Choose something you will
> remember, or write it down somewhere safe.

Once the account exists you are taken straight to face registration.

After signing in, open **Profile → Passkeys** to add one or more passkeys.
Passkey registration and login require HTTPS in production; `localhost` is
also accepted by browsers for development. The server stores only the public
credential and replay counter. The private key never leaves your device.

---

## 2. Registering your face

This takes about a minute. You will take five snapshots.

**Before you start:**

- Sit facing a window or a lamp. Light on your face, not behind you.
- Take off sunglasses and anything covering your face. Ordinary glasses are
  fine — but if you sometimes wear glasses and sometimes don't, take some
  snapshots each way.
- Make sure nobody else is in the picture.

**The steps:**

1. Select **Start camera**. Your browser asks for permission — choose *Allow*.
2. Position yourself so your face fills the dashed oval.
3. Select **Capture**. You will see *"Face captured successfully (1 of 5)."*
4. Move your head slightly — a small turn, a different expression — and
   capture again. Five slightly different snapshots recognise you far better
   than five identical ones.
5. After at least three snapshots, **Save my face profile** becomes available.
   Select it.

That's it. The camera turns off and you land on your dashboard.

**Messages you might see, and what to do:**

| Message | What to do |
|---|---|
| *No face detected. Please look at the camera.* | Turn a light on, or face the camera more directly. |
| *Please move closer to the camera.* | Your face is too small in the frame. Lean in. |
| *Please move farther away from the camera.* | You are too close — your face is being cut off. |
| *Multiple faces detected. Only one person should be visible.* | Ask the other person to step out of shot. |
| *The image is blurry. Hold still and try again.* | Stop moving for a moment, then capture. |
| *This capture does not look like the earlier ones.* | Somebody else stepped in front of the camera, or the light changed a lot. Start over with **Cancel**. |
| *This face is already registered to another account.* | Somebody has already registered this face. One face, one account. |

---

## 3. Signing in with your face

1. On the sign-in page, select **Sign in with face**.
2. Select **Start face scan** and allow the camera.
3. Follow the prompts on the video. You will be asked to do two things, for
   example *"Slowly turn your head to your LEFT"* and then *"Look straight at
   the camera."*
4. When you have done both, you are signed in.

**Why the head turns?** A photograph of you cannot turn its head. The prompts
are how the system checks that a real person is sitting there, rather than
someone holding up a picture. They change every time, so a recording of a
previous sign-in does not help either.

If a prompt does not seem to register, turn a little further and hold the
position for a second. The check reads a fresh frame roughly once a second.

---

## 4. When face sign-in does not work

You will see:

> **Face not recognized.** No account was created and nothing was changed.

with two buttons:

- **Try face recognition again** — worth one more go if the light was bad or
  you were half out of frame.
- **Sign in with password** — type your username and password. This always
  works.

Nothing bad has happened. A failed face sign-in never creates an account,
never changes your account, and never signs you in as somebody else. It is
recorded in your login history so you can see it later.

Common reasons the camera does not recognise you:

- The room is much darker (or much brighter) than when you registered.
- You are wearing a hat, a mask, or sunglasses.
- Something about your face has genuinely changed — a beard, a very different
  hairstyle. Sign in with your password, then re-register your face from your
  profile. It takes a minute and fixes it permanently.

---

## 5. Your dashboard

The first page after you sign in. It shows:

- **Welcome, [your username]** and how you just signed in — by face or by
  password — with the time.
- **Successful sign-ins** — how many, and how many in the last 30 days.
- **By face** — how many of those used your face rather than your password.
- **Face profile** — *Active* with the number of snapshots enrolled, or
  *Not set up*.
- **Account** — your username, when the account was created, and your previous
  sign-in.
- **Failed attempts** — only appears if something failed in the last 7 days.
  If you did not cause them, change your password.
- **Recent activity** — your last five sign-ins.

From here you can reach your profile, your full history, face re-registration
and sign-out.

---

## 6. Your login history

Select **Login history** in the top bar. Every sign-in attempt on your account:

| Date | Time | Method | Result | IP address |
|---|---|---|---|---|
| 2026-09-06 | 14:30:20 | Face | Success | 192.168.1.14 |
| 2026-09-05 | 09:12:03 | Password | Success | 192.168.1.14 |
| 2026-09-05 | 09:11:41 | Password | Failed | 203.0.113.9 |

Times are shown in your own timezone.

**This page is yours alone.** No other user of the site can see it, and there
is no page anywhere in FaceLogin that shows one person another person's
history.

Long histories are split across pages; use the numbers at the bottom.

---

## 7. Your profile

Select **Profile** in the top bar.

**Account** — your username, when you joined, whether the account is active,
your total sign-ins, and whether face sign-in is set up.

**Face profile** — how many snapshots are enrolled, when each was taken, and
how good the camera thought each one was. You will not see the snapshots
themselves, because they are not kept (see the next section). From here you can:

- **Re-register my face** — take a fresh set. Do this if recognition has got
  unreliable, or if you have changed how you look. Your current face profile
  keeps working right up until you save the new one, so you cannot lock
  yourself out halfway through.
- **Delete my face data** — see [section 9](#9-deleting-your-face-data).

**Change password** — enter your current password, then the new one twice.

---

## 8. What we store about you

| What | Stored? | Details |
|---|---|---|
| Your username | Yes | Exactly what you typed. |
| Your password | **No** | Only a scrambled, one-way version. It cannot be turned back into your password — not by anyone, including whoever runs the site. |
| Photos of your face | **No** | The snapshots are processed and thrown away.\* |
| A measurement of your face | Yes | A 512-number biometric embedding. It is not a photograph, but it is sensitive data and must be protected. |
| Your sign-ins | Yes | Time, method, success or failure, IP address, and which browser you used. |

\* Unless whoever runs this particular installation has deliberately turned on
audit images. The **Privacy page** on the deployed site tells you
which setting is in force where you are.

**What never leaves the server:** your face measurement, anybody else's face
measurement, and your scrambled password. When you sign in with your face, the
only thing your browser is told is *recognised* (and where to go next) or
*not recognised*. Nothing more.

---

## 9. Deleting your face data

You can remove your face from the system whenever you like.

1. Sign in.
2. Go to **Profile**.
3. Select **Delete my face data**.
4. Enter your password to confirm.

Every face measurement on your account is deleted from the active database.
Existing database backups may retain a copy until their retention period ends;
ask the site operator about its backup policy.

**Your account survives.** You sign in with your password from then on, your
login history is untouched, and you can register a new face any time.

If you delete your whole account, the face data goes with it automatically.

---

## 10. Camera problems

**"Camera permission was blocked."**
You (or the browser) said no. Select the padlock or camera icon in the address
bar, allow the camera for this site, and reload the page.

**"The camera needs a secure connection."**
The site must be on `https://`, or on `http://localhost` if you are running it
on your own machine. A plain `http://` address on a network will show the page
but never open the camera. Tell whoever runs the site.

**"The camera is already in use by another application."**
A video call, a camera app, or another browser tab has it. Close them and try
again.

**"No camera was found on this device."**
There is no webcam, or it is disabled in your system settings. Use your
password.

**The camera works but nothing is ever recognised.**
Sign in with your password, then re-register your face in the same room and
lighting you actually sign in from.

**Nothing happens when you allow the camera.**
Reload the page. If it still does nothing, try a different browser — recent
Chrome, Edge, Firefox and Safari all work.

---

## 11. Common questions

**Can somebody unlock my account with a photograph of me?**
Not with a printed photo or a still image on a phone: those cannot turn their
head when the prompt asks them to. But this is a basic check, not a
professional anti-spoofing system — a prepared video or a good mask could
defeat it. That is why FaceLogin is a convenience layer on top of your
password, and not a replacement for it.

**Can two people share one face profile?**
No. Each face belongs to one account. If you try to register a face that is
already enrolled somewhere else, you are told so and the registration is
refused.

**What about my twin / my sibling?**
When two enrolled faces are too close to tell apart, FaceLogin refuses to
guess and asks for a password. It would rather inconvenience you than sign you
in as your brother.

**Do I have to use my face at all?**
No. Select **Skip for now** during setup, or never register a face. Password
sign-in works perfectly well on its own.

**Does it work on my phone?**
Yes. The pages are built for small screens, and the front camera is used by
default. The site must be on `https://`.

**Does it work in the dark?**
Poorly. Face recognition needs light on your face. In a dark room, use your
password.

**Is my face sent to Google / Amazon / anyone else?**
No. All the processing happens on the server running FaceLogin. Nothing is
sent to an outside service, and nothing is used to train anything.

**Someone else's failed attempts are in my history. What do I do?**
Change your password (Profile → Change password). If failed attempts keep
appearing, tell whoever runs the site — the IP address in your history is
useful to them.

---

## 12. Getting help

- The **Privacy page** on the deployed site answers the data questions in
  full, including which settings this particular installation uses.
- If you are locked out completely — you have forgotten your password and the
  camera will not recognise you — whoever runs the site can reset your
  password. There is no self-service password reset by design: an email-based
  reset would be a second way into every account.
- If you run this site yourself, see the [deployment guide](deploy/README.md),
  [architecture overview](docs/architecture.md), and [verification guide](verify/README.md).

---

*FaceLogin uses face recognition as a convenience. Your password is the thing
that actually guarantees you can always get in. Keep it safe.*
