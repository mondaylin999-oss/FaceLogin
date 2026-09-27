# Deploying FaceLogin

`python app.py` runs Flask's development server. It is not built to face the
internet. This folder is about what to do instead.

For production incidents and approved recovery procedures, use the
[operational runbook](RUNBOOK.md).

Before anything else, understand the one constraint that shapes every choice
below:

> **The camera only works over HTTPS.**
> `navigator.mediaDevices.getUserMedia()` is refused in an insecure context.
> The only exception browsers make is `http://localhost` and `http://127.0.0.1`
> on the same machine. Serving FaceLogin over plain `http://192.168.1.20:5000`
> to a phone on the same Wi-Fi will show the page and then fail to open the
> camera, with a message that is easy to mistake for a permission problem.

---

## 1. The smallest real deployment: Windows + waitress

Waitress is a production WSGI server that runs natively on Windows.

```bat
venv\Scripts\activate
pip install waitress

set FLASK_ENV=production
set HOST=127.0.0.1
set PORT=8000
python serve.py
```

Then put a TLS terminator in front of it — IIS with URL Rewrite, nginx for
Windows, or Caddy (which gets a certificate on its own). Bind waitress to
`127.0.0.1` so nothing reaches it except through the proxy.

In `.env`:

```
FLASK_ENV=production
FLASK_DEBUG=0
SESSION_COOKIE_SECURE=true
TRUSTED_PROXY_COUNT=1
SECRET_KEY=<a fresh 64-character hex string, not the one from development>
```

`TRUSTED_PROXY_COUNT=1` tells the app that exactly one proxy sits in front of
it, so `X-Forwarded-For` can be trusted for the IP address in the login log.
Leave it at `0` if nothing is in front, otherwise anyone can forge their IP.

## 2. Linux: gunicorn + nginx

```bash
pip install gunicorn
FLASK_ENV=production gunicorn --bind 127.0.0.1:8000 --workers 2 --timeout 60 wsgi:app
```

`--timeout 60` matters: a CPU-only InsightFace pass on a slow machine can take
a second or two, and the default 30-second timeout is fine but the default
`--workers` count is not — see the warning below.

A minimal nginx site:

```nginx
server {
    listen 443 ssl http2;
    server_name facelogin.example.com;

    ssl_certificate     /etc/letsencrypt/live/facelogin.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/facelogin.example.com/privkey.pem;

    # A base64 camera frame is roughly 4/3 the size of the JPEG.
    client_max_body_size 8m;

    location / {
        proxy_pass         http://127.0.0.1:8000;
        proxy_set_header   Host              $host;
        proxy_set_header   X-Real-IP         $remote_addr;
        proxy_set_header   X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}

server {
    listen 80;
    server_name facelogin.example.com;
    return 301 https://$host$request_uri;
}
```

## 3. ⚠ Deploying with more than one worker

Two pieces of state live in process memory:

| State | Where | What breaks with several workers |
|---|---|---|
| Liveness challenge sessions | `services/liveness.ChallengeStore` | Frame 2 of a challenge lands on a different worker, which has never heard of that `challenge_id`, and the user sees "that attempt timed out" |
| Rate-limit counters | Flask-Limiter, `memory://` | Each worker counts separately, so N workers means N times the allowed attempts |

Three ways to deal with it, cheapest first:

1. **One worker.** With `--threads 4` a single gunicorn worker handles a
   classroom or a small office comfortably. This is the right answer for a
   portfolio project or an internal tool.
2. **Sticky sessions.** `ip_hash;` in an nginx upstream block pins each client
   to one worker. Fixes liveness; does not fix rate limiting.
3. **Shared backends.** Set `RATELIMIT_STORAGE_URI=redis://localhost:6379` for
   the limiter, and move `ChallengeStore` onto Redis too (it is about forty
   lines: the class already has a single, small interface —
   `create` / `get` / `discard`).

Also set `FACE_EAGER_LOAD=true` so each worker loads InsightFace at start-up
rather than on the first unlucky user's request. Each worker holds its own copy
of the model — roughly 300–400 MB of RAM — so size the machine accordingly.

## 4. Database

PostgreSQL should not be on the public internet. Keep it on `localhost` or on a
private network, and give the application its own role rather than `postgres`:

```sql
CREATE ROLE facelogin LOGIN PASSWORD 'a long random password';
GRANT CONNECT ON DATABASE face_login TO facelogin;
GRANT USAGE ON SCHEMA public TO facelogin;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO facelogin;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO facelogin;
```

Then `DATABASE_URL=postgresql://facelogin:...@localhost:5432/face_login`.
Note the role has no `DROP` and no `CREATE TABLE`: schema changes are done
deliberately, by you, using the versioned SQL in `supabase/migrations/` or
`database/schema.sql` for a new standalone installation.

Back up on a schedule. The face embeddings are not recoverable — if you lose
them every user has to re-enrol.

```bat
pg_dump -U postgres -Fc face_login > face_login_2026-09-06.dump
```

## 5. Running as a service

**Windows** — use [NSSM](https://nssm.cc/) to wrap waitress:

```bat
nssm install FaceLogin "C:\path\to\FaceLogin\venv\Scripts\waitress-serve.exe" ^
    --listen=127.0.0.1:8000 wsgi:app
nssm set FaceLogin AppDirectory C:\path\to\FaceLogin
nssm set FaceLogin AppEnvironmentExtra FLASK_ENV=production
nssm start FaceLogin
```

**Linux** — `/etc/systemd/system/facelogin.service`:

```ini
[Unit]
Description=FaceLogin
After=network.target postgresql.service

[Service]
User=facelogin
WorkingDirectory=/opt/facelogin
Environment=FLASK_ENV=production
ExecStart=/opt/facelogin/venv/bin/gunicorn --bind 127.0.0.1:8000 --workers 1 --threads 4 --timeout 60 wsgi:app
Restart=always

[Install]
WantedBy=multi-user.target
```

## 6. Before you call it live

- [ ] Logs are collected from stdout as one JSON object per line. Correlate
      requests using `X-Request-ID` and the `request_id` log field; `route` is
      a route template, not a URL with query parameters. `user_identifier` is
      a keyed pseudonym, not a username or database ID.
- [ ] `SECRET_KEY` is a fresh random value, different from development.
- [ ] `.env` is not in the repository (`git log --all -- .env` returns nothing).
- [ ] `FLASK_ENV=production` and `FLASK_DEBUG=0`.
- [ ] `SESSION_COOKIE_SECURE=true`, and the site really is on HTTPS.
- [ ] `TRUSTED_PROXY_COUNT` matches your actual number of proxies.
- [ ] `RATELIMIT_ENABLED=true`, with Redis if you run more than one worker.
- [ ] `FACE_DISTANCE_THRESHOLD` was measured with `verify/tune_threshold.py`,
      not guessed.
- [ ] `python verify/verify_setup.py` passes against the production database.
- [ ] `python verify/verify_api.py https://your-host` passes.
- [ ] Database backups run on a schedule and you have restored one at least once.
- [ ] `logs/` is on a disk with room, and rotation is on (it is, by default:
      five files of 2 MB).
- [ ] Users have been told, in writing, what biometric data is stored and how
      to delete it. `/privacy` says it; make sure someone actually reads it.

## 7. What this deployment is still not

FaceLogin implements a basic head-turn liveness check. That is enough to stop a
printed photograph or a still image on a phone. It is **not** presentation-attack
detection: a prepared video, a silicone mask or a deepfake will get through.

Do not use it as the only factor for anything that matters — money, medical
records, physical access. It is a convenience layer on top of a password, and
the password is always there.
