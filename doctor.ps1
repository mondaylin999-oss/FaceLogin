# ===========================================================================
#  FaceLogin -- doctor.ps1
#
#  Called by doctor.bat. Sets the project up if needed, then checks every
#  moving part and writes the whole transcript to doctor-report.txt.
#
#  It never touches your database contents and never deletes anything.
# ===========================================================================

$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot

$Report = Join-Path $PSScriptRoot "doctor-report.txt"
if (Test-Path $Report) { Remove-Item $Report -Force }

$script:Failures = 0

function Log {
    param([string]$Text = "")
    Write-Host $Text
    Add-Content -Path $Report -Value $Text -Encoding UTF8
}

function Section {
    param([string]$Title)
    Log ""
    Log ("=" * 72)
    Log "  $Title"
    Log ("=" * 72)
}

function Run {
    param([string]$Title, [string]$Command)
    Log ""
    Log "--- $Title"
    Log "    > $Command"
    $output = cmd /c "$Command 2>&1"
    $code = $LASTEXITCODE
    foreach ($line in $output) { Log "    $line" }
    if ($code -ne 0) {
        Log "    [FAILED with exit code $code]"
        $script:Failures++
    } else {
        Log "    [OK]"
    }
    return $code
}

Section "FaceLogin doctor"
Log ("Started: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
Log ("Folder : " + $PSScriptRoot)
Log ("Windows: " + [System.Environment]::OSVersion.VersionString)

# ---------------------------------------------------------------------------
Section "1. Python"
$python = "python"
$version = cmd /c "python --version 2>&1"
Log "python --version -> $version"
if ($LASTEXITCODE -ne 0) {
    Log ""
    Log "Python was not found on your PATH."
    Log "Install Python 3.11 or 3.12 from https://www.python.org/downloads/"
    Log "and tick 'Add python.exe to PATH' during the install."
    $script:Failures++
    Log ""
    Log "Report written to $Report"
    exit 1
}

# ---------------------------------------------------------------------------
Section "2. Virtual environment"
$venvPython = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Log "No venv found -- creating one (this takes a few seconds)."
    Run "create venv" "python -m venv venv" | Out-Null
} else {
    Log "venv already exists."
}
if (Test-Path $venvPython) {
    $python = "`"$venvPython`""
    Log "Using $venvPython"
} else {
    Log "Could not create the virtual environment; falling back to the system Python."
}

# ---------------------------------------------------------------------------
Section "3. Core dependencies"
Log "These are all prebuilt wheels -- no compiler needed."
Run "upgrade pip" "$python -m pip install --upgrade pip --quiet" | Out-Null
$code = Run "install requirements.txt" "$python -m pip install -r requirements.txt --quiet"
if ($code -ne 0) {
    Log ""
    Log "The CORE install failed. The application cannot start without this."
    Log "If pip could not find a wheel at all, you are probably on Python 3.13 --"
    Log "install Python 3.11 or 3.12, delete the venv folder, and run this again."
}

# ---------------------------------------------------------------------------
Section "4. Face recognition dependencies (optional)"
Log "insightface has no Windows wheel on PyPI, so pip must compile it."
Log "If this step fails, the app STILL RUNS -- with password sign-in only."
Log ""
$faceCode = Run "install requirements-face.txt" "$python -m pip install -r requirements-face.txt"
if ($faceCode -ne 0) {
    $script:Failures--   # not a fatal failure: the app runs without it
    Log ""
    Log "  ----------------------------------------------------------------"
    Log "  FACE RECOGNITION IS NOT INSTALLED. The app will still start, and"
    Log "  password sign-in will work. Face sign-in will report that it is"
    Log "  unavailable."
    Log ""
    Log "  The usual cause is a missing C++ compiler. Three ways to fix it:"
    Log ""
    Log "   1. Install Microsoft C++ Build Tools (official, ~2-7 GB):"
    Log "        https://visualstudio.microsoft.com/visual-cpp-build-tools/"
    Log "      Tick 'Desktop development with C++', install, REBOOT, then:"
    Log "        venv\Scripts\activate"
    Log "        pip install -r requirements-face.txt"
    Log ""
    Log "   2. Use conda:  conda install -c conda-forge insightface"
    Log ""
    Log "   3. Use a community-built wheel matching your Python version."
    Log "      See README1.md, 'Installing the face stack on Windows'."
    Log "  ----------------------------------------------------------------"
}
Run "package versions" "$python -m pip list" | Out-Null

# ---------------------------------------------------------------------------
Section "5. Configuration"
if (Test-Path ".env") {
    Log ".env exists."
} else {
    Log ".env is MISSING. Creating one from .env.example..."
    Copy-Item ".env.example" ".env"
    Log "Created .env -- now open it and set DATABASE_URL and SECRET_KEY."
    $script:Failures++
}

# ---------------------------------------------------------------------------
Section "6. Environment self-check"
Run "verify/verify_setup.py" "$python verify\verify_setup.py" | Out-Null

# ---------------------------------------------------------------------------
Section "7. Automated tests"
Log "These use an in-memory database and a fake camera -- no PostgreSQL needed."
Run "pytest" "$python -m pytest -q" | Out-Null

# ---------------------------------------------------------------------------
Section "8. Application import"
Run "import the app" "$python -c `"from app import create_app; a=create_app(); print('routes:', len(list(a.url_map.iter_rules())))`"" | Out-Null

# ---------------------------------------------------------------------------
Section "Summary"
if ($script:Failures -eq 0) {
    Log "Everything passed."
    Log ""
    Log "Start the application with:"
    Log "    venv\Scripts\activate"
    Log "    python app.py"
    Log "Then open http://127.0.0.1:5000"
} else {
    Log "$($script:Failures) step(s) failed. The details are above."
    Log ""
    Log "Send doctor-report.txt to whoever is helping you -- it contains"
    Log "every command and every error, and no passwords."
}
Log ""
Log ("Finished: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
Log "Report written to $Report"

Write-Host ""
Write-Host "Press any key to close this window..."
$null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown")
exit $script:Failures
