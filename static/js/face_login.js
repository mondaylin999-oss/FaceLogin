/* ==========================================================================
   FaceLogin -- face sign-in screen.

   Flow:  start camera
          -> POST /api/face/login/challenge      (server picks the actions)
          -> POST /api/face/login  (one frame at a time, ~700 ms apart)
             ... the server answers with the next instruction, or the verdict
          -> redirect on success, or offer the password fallback on failure.

   The browser never learns anything about who is enrolled: it only ever sees
   "keep going", "recognised, here is where to go next", or "not recognised".
   ========================================================================== */
(function () {
    "use strict";

    var root = document.getElementById("face-login");
    if (!root) { return; }

    var api = window.FaceLogin;
    var challengeUrl = root.getAttribute("data-challenge-url");
    var loginUrl     = root.getAttribute("data-login-url");
    var fallbackUrl  = root.getAttribute("data-fallback-url");

    var video       = document.getElementById("camera");
    var stage       = document.getElementById("camera-stage");
    var overlay     = document.getElementById("camera-overlay");
    var overlayText = document.getElementById("camera-overlay-text");
    var overlayTitle = document.getElementById("camera-overlay-title");
    var overlayLoading = document.getElementById("camera-loading");
    var instruction = document.getElementById("camera-instruction");
    var subtext     = document.getElementById("camera-subtext");
    var status      = document.getElementById("scan-status");
    var steps       = document.getElementById("steps");
    var summary     = document.getElementById("liveness-summary");
    var countdown   = document.getElementById("scan-countdown");
    var startBtn    = document.getElementById("btn-scan");
    var stopBtn     = document.getElementById("btn-stop");
    var failBox     = document.getElementById("fail-box");

    var camera = new window.CameraController(video);

    /** How long to wait between frames. Fast enough to feel live, slow
        enough that a CPU-only InsightFace pass keeps up. */
    var FRAME_INTERVAL_MS = 750;
    /** Give up after this long so the camera never runs forever. */
    var MAX_SCAN_MS = 60000;

    var scanning = false;
    var inFlight = false;
    var timer = null;
    var deadline = 0;
    var watchdog = null;
    var attemptId = 0;
    var livenessActive = true;
    var lastState = null;
    var renderedStepKey = null;

    /* ---------------------------------------------------------------- */
    function setInstruction(text, hint) {
        instruction.hidden = false;
        instruction.firstChild.nodeValue = text;
        subtext.textContent = hint || "";
    }

    function renderSteps(state) {
        if (!livenessActive) {
            steps.innerHTML = "";
            summary.textContent = "Liveness challenges are disabled on this site. Face verification is still required.";
            return;
        }
        if (!state || !Number.isInteger(state.total) || state.total < 1 || state.total > 20 ||
                !Number.isInteger(state.step) || state.step < 0 || state.step > state.total) {
            steps.innerHTML = "";
            summary.textContent = "Progress information is unavailable. Follow the camera instruction or start a fresh scan.";
            return;
        }
        lastState = state;
        if (Number.isFinite(state.seconds_left)) {
            deadline = Math.min(deadline, performance.now() + Math.max(0, state.seconds_left) * 1000);
        }
        var message = state.complete ? "Liveness actions completed. Verifying your face…" :
            state.step + " of " + state.total + " actions completed. Current action " +
            (state.step + 1) + ": " + (state.instruction || "Follow the on-screen instruction.");
        if (summary.textContent !== message) { summary.textContent = message; }
        var key = state.step + ":" + state.total + ":" + Boolean(state.complete);
        if (key === renderedStepKey) { return; }
        renderedStepKey = key;
        steps.innerHTML = "";
        for (var i = 0; i < state.total; i += 1) {
            var node = document.createElement("li");
            node.className = "step" + (i < state.step ? " done" : (i === state.step ? " active" : ""));
            node.textContent = "Step " + (i + 1) + ": " + (i < state.step ? "Completed" : i === state.step ? "Current" : "Waiting");
            if (i === state.step && !state.complete) { node.setAttribute("aria-current", "step"); }
            steps.appendChild(node);
        }
    }

    function showOverlay(message) {
        overlayLoading.hidden = true;
        overlayTitle.textContent = "Camera is off";
        overlayText.textContent = message;
        overlay.hidden = false;
        stage.setAttribute("data-state", "bad");
    }

    function showPreparation(title, message) {
        overlayLoading.hidden = false;
        overlayTitle.textContent = title;
        overlayText.textContent = message;
        overlay.hidden = false;
        stage.setAttribute("data-state", "busy");
        api.setStatus(status, message, "busy");
    }

    function stopScanning() {
        attemptId++;
        scanning = false;
        inFlight = false;
        if (timer) { window.clearTimeout(timer); timer = null; }
        if (watchdog) { window.clearInterval(watchdog); watchdog = null; }
        countdown.hidden = true;
        renderedStepKey = null;
        steps.querySelectorAll('[aria-current="step"]').forEach(function (node) {
            node.removeAttribute("aria-current");
            node.classList.remove("active");
            node.textContent = node.textContent.replace(": Current", ": Stopped");
        });
        camera.stop();
        startBtn.hidden = false;
        stopBtn.hidden = true;
        instruction.hidden = true;
        stage.setAttribute("data-state", "");
        api.setBusy(startBtn, false);
    }

    function offerFallback(message, code) {
        stopScanning();
        showOverlay(message);
        summary.textContent = "Scan stopped. Start a fresh attempt or use another sign-in method.";
        api.setStatus(status, message, "err");
        document.getElementById("face-failure-title").textContent =
            code === "no_match" ? "Face not recognized." : "Face sign-in could not finish.";
        failBox.hidden = false;
        failBox.querySelector("a.btn-primary").focus();
    }

    /* ---- Start ------------------------------------------------------- */
    startBtn.addEventListener("click", function () {
        var run = ++attemptId;
        steps.innerHTML = "";
        renderedStepKey = null;
        summary.textContent = "Preparing a new scan. Allow camera access when asked.";
        failBox.hidden = true;
        api.setBusy(startBtn, true, "Starting camera…");
        showPreparation("Starting camera", "Allow camera access when asked.");

        camera.start()
            .then(function () {
                if (run !== attemptId) { return null; }
                showPreparation("Preparing face scan", "Setting up your sign-in attempt. This may take a moment.");
                return api.postJSON(challengeUrl, {});
            })
            .then(function (result) {
                if (!result || run !== attemptId) { return; }
                api.setBusy(startBtn, false);

                if (result.data && result.data.redirect) {
                    window.location.href = result.data.redirect;
                    return;
                }
                if (!result.ok) {
                    offerFallback(api.errorMessage(result), result.data.code);
                    return;
                }

                overlay.hidden = true;
                overlayLoading.hidden = true;
                startBtn.hidden = true;
                stopBtn.hidden = false;
                scanning = true;
                deadline = performance.now() + MAX_SCAN_MS;

                var state = result.data.state || {};
                livenessActive = result.data.liveness !== false;
                lastState = null;
                renderSteps(state);
                countdown.hidden = false;
                function updateCountdown() {
                    if (!scanning || run !== attemptId) { return; }
                    var remaining = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
                    countdown.textContent = "Time remaining: " + remaining + " seconds (approximate).";
                    if (!remaining) {
                        offerFallback("This scan timed out. Start a fresh attempt and follow each action, or use your password or a registered passkey.");
                    }
                }
                updateCountdown();
                if (!scanning) { return; }
                watchdog = window.setInterval(updateCountdown, 250);
                setInstruction(state.instruction || "Look at the camera.", state.hint || "");
                api.setStatus(status, "Scanning… The face model may take a moment to initialize on the first check.", "busy");
                scheduleFrame(300);
            })
            .catch(function (error) {
                if (run !== attemptId) { return; }
                api.setBusy(startBtn, false);
                showOverlay(error.message);
                offerFallback(error.message);
            });
    });

    stopBtn.addEventListener("click", function () {
        stopScanning();
        summary.textContent = "Camera stopped. Start a fresh scan when you are ready.";
        api.setStatus(status, "Camera stopped.", "");
    });

    /* ---- The frame loop ---------------------------------------------- */
    function scheduleFrame(delay) {
        if (!scanning) { return; }
        timer = window.setTimeout(sendFrame, delay === undefined ? FRAME_INTERVAL_MS : delay);
    }

    function sendFrame() {
        if (!scanning || inFlight) { return; }

        if (performance.now() >= deadline) {
            offerFallback("Face sign-in timed out. Please try again, or use your password.");
            return;
        }

        var frame = camera.capture(0.9);
        if (!frame) { scheduleFrame(); return; }

        inFlight = true;
        var run = attemptId;
        api.postJSON(loginUrl, { image: frame }).then(function (result) {
            if (run !== attemptId) { return; }
            inFlight = false;
            if (!scanning) { return; }

            var data = result.data || {};

            /* Signed in. */
            if (result.ok && data.redirect) {
                if (lastState && livenessActive) {
                    renderSteps(Object.assign({}, lastState, { step: lastState.total, complete: true }));
                }
                stopScanning();
                summary.textContent = "Face verified. Signing you in…";
                stage.setAttribute("data-state", "good");
                api.setStatus(status, data.message || "Recognised.", "ok");
                instruction.hidden = true;
                window.setTimeout(function () { window.location.href = data.redirect; }, 500);
                return;
            }

            /* Still working through the challenges. */
            if (result.ok && data.state) {
                renderSteps(data.state);
                if (data.passed) {
                    stage.setAttribute("data-state", "good");
                    api.setStatus(status, data.state.complete ? "Actions complete — verifying your face." : "Action completed — follow the next instruction.", "ok");
                } else {
                    stage.setAttribute("data-state", "busy");
                    api.setStatus(status, data.message || "Keep going…", "busy");
                }
                if (!data.state.complete) {
                    setInstruction(data.state.instruction || "", data.state.hint || "");
                }
                scheduleFrame();
                return;
            }

            /* Definitive refusal: stop and offer the password. */
            if (data.code === "no_match" || data.code === "liveness_failed") {
                offerFallback(data.message || "Face not recognized.", data.code);
                return;
            }
            if (data.code === "challenge_expired") {
                offerFallback("That attempt timed out. Select “Try face recognition again”.");
                return;
            }
            if (data.code === "rate_limited") {
                offerFallback("Too many attempts. Please wait a minute, or use your password.");
                return;
            }
            if (data.code === "engine_unavailable" || data.code === "database_unavailable" ||
                    result.status >= 500 || data.code === "bad_response") {
                offerFallback(api.errorMessage(result), data.code);
                return;
            }
            if (data.code === "network_error") {
                api.setStatus(status, data.message, "err");
                scheduleFrame(2000);
                return;
            }

            /* Recoverable frame problems: no face, too far, blurry... */
            stage.setAttribute("data-state", "bad");
            api.setStatus(status, data.message || "Adjust your position and hold still.", "err");
            scheduleFrame();
        });
    }

    window.addEventListener("pagehide", stopScanning);

    api.setStatus(status, "Select “Start face scan” when you are ready.", "");
}());
