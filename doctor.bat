@echo off
REM ===========================================================================
REM  FaceLogin -- doctor.bat
REM
REM  Double-click this file.
REM
REM  It creates the virtual environment if you do not have one, installs every
REM  dependency, checks Python, the .env file, the PostgreSQL connection, the
REM  database schema, the InsightFace model and the folder permissions, and
REM  then runs the whole test suite.
REM
REM  Everything it prints also lands in doctor-report.txt next to this file.
REM  If something is broken, send that one file -- it contains every command
REM  and every error message, and no passwords.
REM
REM  It does not modify your database contents and does not delete anything.
REM ===========================================================================
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0doctor.ps1"
