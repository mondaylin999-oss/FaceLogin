#!/usr/bin/env bash
# ===========================================================================
#  FaceLogin -- doctor.sh  (macOS / Linux equivalent of doctor.bat)
#
#      bash doctor.sh
#
#  Sets the project up if needed, checks every moving part, runs the tests,
#  and writes the transcript to doctor-report.txt.
#  It never modifies your database contents and never deletes anything.
# ===========================================================================
set -uo pipefail
cd "$(dirname "$0")"

REPORT="doctor-report.txt"
: > "$REPORT"
FAILURES=0

log()     { echo "$*" | tee -a "$REPORT"; }
section() { log ""; log "========================================================================"; log "  $*"; log "========================================================================"; }

run() {
    local title="$1"; shift
    log ""
    log "--- $title"
    log "    > $*"
    if "$@" >>"$REPORT" 2>&1; then
        log "    [OK]"
    else
        log "    [FAILED]"
        FAILURES=$((FAILURES + 1))
    fi
}

section "FaceLogin doctor"
log "Started: $(date '+%Y-%m-%d %H:%M:%S')"
log "Folder : $(pwd)"
log "System : $(uname -a)"

section "1. Python"
if ! command -v python3 >/dev/null 2>&1; then
    log "python3 was not found. Install Python 3.11 or 3.12 and try again."
    exit 1
fi
log "python3 --version -> $(python3 --version 2>&1)"

section "2. Virtual environment"
if [ ! -x "venv/bin/python" ]; then
    log "No venv found -- creating one."
    python3 -m venv venv >>"$REPORT" 2>&1 || FAILURES=$((FAILURES + 1))
else
    log "venv already exists."
fi
PY="venv/bin/python"
[ -x "$PY" ] || PY="python3"
log "Using $PY"

section "3. Core dependencies"
run "upgrade pip"          "$PY" -m pip install --upgrade pip --quiet
run "install requirements.txt" "$PY" -m pip install -r requirements.txt --quiet

section "4. Face recognition dependencies (optional)"
log "If this fails, the app still runs -- with password sign-in only."
if "$PY" -m pip install -r requirements-face.txt >>"$REPORT" 2>&1; then
    log "    [OK] face stack installed"
else
    log "    [SKIPPED] insightface could not be built."
    log "    The app will start; face sign-in will report it is unavailable."
    log "    Linux/macOS usually just need build tools:  build-essential / xcode-select --install"
    log "    Or use conda:  conda install -c conda-forge insightface"
fi

section "5. Configuration"
if [ -f .env ]; then
    log ".env exists."
else
    log ".env is MISSING -- creating it from .env.example."
    cp .env.example .env
    log "Now edit .env and set DATABASE_URL and SECRET_KEY."
    FAILURES=$((FAILURES + 1))
fi

section "6. Environment self-check"
run "verify/verify_setup.py" "$PY" verify/verify_setup.py

section "7. Automated tests"
log "These use an in-memory database and a fake camera -- no PostgreSQL needed."
run "pytest" "$PY" -m pytest -q

section "8. Application import"
run "import the app" "$PY" -c "from app import create_app; a = create_app(); print('routes:', len(list(a.url_map.iter_rules())))"

section "Summary"
if [ "$FAILURES" -eq 0 ]; then
    log "Everything passed."
    log ""
    log "Start the application with:"
    log "    source venv/bin/activate"
    log "    python app.py"
    log "Then open http://127.0.0.1:5000"
else
    log "$FAILURES step(s) failed. The details are above and in $REPORT."
fi
log ""
log "Finished: $(date '+%Y-%m-%d %H:%M:%S')"
exit "$FAILURES"
