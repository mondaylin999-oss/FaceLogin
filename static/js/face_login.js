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
    var instruction = document.getElementById("camera-instruction");
    var subtext     = document.getElementById("camera-subtext");
    var status      = document.getElementById("scan-status");
    var steps       = document.getElementById("steps");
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

    /* ---------------------------------------------------------------- */
    function setInstruction(text, hint) {
        instruction.hidden = false;
        instruction.firstChild.nodeValue = text;
        subtext.textContent = hint || "";
    }

    function renderSteps(state) {
        if (!state || !state.total) { steps.innerHTML = ""; return; }
        steps.innerHTML = "";
        for (var i = 0; i < state.total; i += 1) {
            var node = document.createElement("span");
            node.className = "step" + (i < state.step ? " done" : (i === state.step ? " active" : ""));
            node.textContent = "Step " + (i + 1) + (i < state.step ? " ✓" : "");
            steps.appendChild(node);
        }
    }

    function showOverlay(message) {
        overlayText.textContent = message;
        overlay.hidden = false;
        stage.setAttribute("data-state", "bad");
    }

    function stopScanning() {
        scanning = false;
        if (timer) { window.clearTimeout(timer); timer = null; }
        camera.stop();
        startBtn.hidden = false;
        stopBtn.hidden = true;
        instruction.hidden = true;
        stage.setAttribute("data-state", "");
        api.setBusy(startBtn, false);
    }

    function offerFallback(message, code) {
        stopScanning();
        api.setStatus(status, message, "err");
        document.getElementById("face-failure-title").textContent =
            code === "no_match" ? "Face not recognized." : "Face sign-in could not finish.";
        failBox.hidden = false;
        failBox.querySelector("a.btn-primary").focus();
    }

    /* ---- Start ------------------------------------------------------- */
    startBtn.addEventListener("click", function () {
        failBox.hidden = true;
        api.setBusy(startBtn, true, "Starting camera…");

        camera.start()
            .then(function () {
                return api.postJSON(challengeUrl, {});
            })
            .then(function (result) {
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
                startBtn.hidden = true;
                stopBtn.hidden = false;
                scanning = true;
                deadline = Date.now() + MAX_SCAN_MS;

                var state = result.data.state || {};
                renderSteps(state);
                setInstruction(state.instruction || "Look at the camera.", state.hint || "");
                api.setStatus(status, "Scanning…", "busy");
                scheduleFrame(300);
            })
            .catch(function (error) {
                api.setBusy(startBtn, false);
                showOverlay(error.message);
                offerFallback(error.message);
            });
    });

    stopBtn.addEventListener("click", function () {
        stopScanning();
        api.setStatus(status, "Camera stopped.", "");
    });

    /* ---- The frame loop ---------------------------------------------- */
    function scheduleFrame(delay) {
        if (!scanning) { return; }
        timer = window.setTimeout(sendFrame, delay === undefined ? FRAME_INTERVAL_MS : delay);
    }

    function sendFrame() {
        if (!scanning || inFlight) { return; }

        if (Date.now() > deadline) {
            offerFallback("Face sign-in timed out. Please try again, or use your password.");
            return;
        }

        var frame = camera.capture(0.9);
        if (!frame) { scheduleFrame(); return; }

        inFlight = true;
        api.postJSON(loginUrl, { image: frame }).then(function (result) {
            inFlight = false;
            if (!scanning) { return; }

            var data = result.data || {};

            /* Signed in. */
            if (result.ok && data.redirect) {
                scanning = false;
                camera.stop();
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
                    api.setStatus(status, "Good — next step.", "ok");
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

    window.addEventListener("pagehide", function () { camera.stop(); });

    api.setStatus(status, "Select “Start face scan” when you are ready.", "");
}());
