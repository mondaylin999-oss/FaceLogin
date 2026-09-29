/* ==========================================================================
   FaceLogin -- face enrolment screen.

   Flow:  start camera -> POST /api/face/register/start -> capture N samples
          (one POST /api/face/register each) -> POST /api/face/register/complete

   Every sample is validated server-side; this file only drives the camera and
   renders whatever verdict comes back.
   ========================================================================== */
(function () {
    "use strict";

    var root = document.getElementById("face-register");
    if (!root) { return; }

    var api = window.FaceLogin;
    var target = parseInt(root.getAttribute("data-target"), 10) || 5;
    var minimum = parseInt(root.getAttribute("data-min"), 10) || 3;

    var video       = document.getElementById("camera");
    var stage       = document.getElementById("camera-stage");
    var overlay     = document.getElementById("camera-overlay");
    var overlayText = document.getElementById("camera-overlay-text");
    var overlayTitle = document.getElementById("camera-overlay-title");
    var overlayLoading = document.getElementById("camera-loading");
    var status      = document.getElementById("capture-status");
    var dots        = document.getElementById("sample-dots");
    var bar         = document.getElementById("progress-fill");
    var progress    = bar.parentNode;

    var startBtn    = document.getElementById("btn-start");
    var captureBtn  = document.getElementById("btn-capture");
    var finishBtn   = document.getElementById("btn-finish");
    var cancelBtn   = document.getElementById("btn-cancel");
    var consent     = document.getElementById("biometric-consent");

    var camera = new window.CameraController(video);
    var guidance = new window.EnrollmentGuidance.Controller(video, document.getElementById("enrollment-guidance"));
    var captured = 0;
    var busy = false;

    /* ---------------------------------------------------------------- */
    function renderDots() {
        dots.innerHTML = "";
        for (var i = 0; i < target; i += 1) {
            var dot = document.createElement("span");
            dot.className = "sample-dot" +
                (i < captured ? " filled" : (i === captured ? " active" : ""));
            dot.textContent = i < captured ? "✓" : String(i + 1);
            dot.setAttribute("aria-hidden", "true");
            dots.appendChild(dot);
        }
        dots.setAttribute("aria-label", captured + " of " + target + " samples captured");
        bar.style.width = Math.round((captured / target) * 100) + "%";
        progress.setAttribute("aria-valuenow", String(captured));
        finishBtn.disabled = captured < minimum;
        captureBtn.disabled = captured >= target;
        if (captured >= target) {
            api.setStatus(status, "All samples captured. Select “Save my face profile”.", "ok");
        }
    }

    function showOverlay(message) {
        overlayLoading.hidden = true;
        overlayTitle.textContent = "Camera is off";
        overlayText.textContent = message;
        overlay.hidden = false;
        stage.setAttribute("data-state", "bad");
    }

    function hideOverlay() {
        overlay.hidden = true;
        overlayLoading.hidden = true;
        stage.setAttribute("data-state", "");
    }

    function showPreparation(title, message) {
        overlayLoading.hidden = false;
        overlayTitle.textContent = title;
        overlayText.textContent = message;
        overlay.hidden = false;
        stage.setAttribute("data-state", "busy");
        api.setStatus(status, message, "busy");
    }

    function showFailure(result) {
        var message = api.errorMessage(result);
        api.setStatus(status, message, "err");
        if (result.status >= 500 || result.data.code === "engine_unavailable" ||
                result.data.code === "database_unavailable" || result.data.code === "bad_response") {
            camera.stop();
            guidance.stop();
            showOverlay(message);
            startBtn.hidden = false;
            captureBtn.hidden = true;
            finishBtn.disabled = true;
        }
    }

    /* ---- Start ------------------------------------------------------- */
    startBtn.addEventListener("click", function () {
        if (!consent.checked) {
            consent.focus();
            api.setStatus(status, "Confirm biometric storage before starting the camera.", "err");
            return;
        }
        api.setBusy(startBtn, true, "Starting camera…");
        showPreparation("Starting camera", "Allow camera access when asked.");
        camera.start()
            .then(function () {
                showPreparation("Preparing enrollment", "Setting up your enrollment session. This may take a moment.");
                return api.postJSON(root.getAttribute("data-start-url"), { biometric_consent: true });
            })
            .then(function (result) {
                api.setBusy(startBtn, false);
                if (!result.ok) {
                    camera.stop();
                    showOverlay(api.errorMessage(result));
                    showFailure(result);
                    return;
                }
                captured = 0;
                guidance.start();
                guidance.accept(null, 0);
                hideOverlay();
                startBtn.hidden = true;
                captureBtn.hidden = false;
                cancelBtn.hidden = false;
                renderDots();
                api.setStatus(status, "Look straight at the camera, then select “Capture”.", "");
                captureBtn.focus();
            })
            .catch(function (error) {
                api.setBusy(startBtn, false);
                showOverlay(error.message);
                api.setStatus(status, error.message, "err");
            });
    });

    /* ---- Capture one sample ------------------------------------------ */
    captureBtn.addEventListener("click", function () {
        if (busy || captured >= target) { return; }
        guidance.tick();
        var frame = camera.capture(0.92);
        if (!frame) {
            api.setStatus(status, "The camera is not ready yet. Wait a moment and try again.", "err");
            return;
        }

        busy = true;
        var capturedSignature = guidance.latest ? new Float32Array(guidance.latest) : null;
        stage.setAttribute("data-state", "busy");
        api.setBusy(captureBtn, true, "Checking…");
        api.setStatus(status, captured === 0 ?
            "Checking the image… The face model may take a moment to initialize." :
            "Checking the image…", "busy");

        api.postJSON(root.getAttribute("data-sample-url"), { image: frame })
            .then(function (result) {
                busy = false;
                api.setBusy(captureBtn, false);

                if (!result.ok) {
                    stage.setAttribute("data-state", "bad");
                    showFailure(result);
                    return;
                }

                captured = result.data.progress.captured;
                guidance.accept(capturedSignature, captured);
                if (captured >= target) {
                    guidance.stop();
                    guidance.text("next", "All samples captured — save when ready.");
                }
                stage.setAttribute("data-state", "good");
                renderDots();
                if (captured < target) {
                    api.setStatus(
                        status,
                        result.data.message + " Change your expression or angle slightly, then capture again.",
                        "ok"
                    );
                }
            });
    });

    /* ---- Finish ------------------------------------------------------ */
    finishBtn.addEventListener("click", function () {
        if (busy) { return; }
        busy = true;
        api.setBusy(finishBtn, true, "Saving…");
        api.setStatus(status, "Saving your face profile…", "busy");

        api.postJSON(root.getAttribute("data-complete-url"), {})
            .then(function (result) {
                busy = false;
                api.setBusy(finishBtn, false);
                if (!result.ok) {
                    showFailure(result);
                    return;
                }
                camera.stop();
                guidance.stop();
                api.setStatus(status, result.data.message, "ok");
                api.toast(result.data.message, "success");
                window.setTimeout(function () {
                    window.location.href = result.data.redirect || "/dashboard";
                }, 700);
            });
    });

    /* ---- Cancel ------------------------------------------------------ */
    cancelBtn.addEventListener("click", function () {
        api.postJSON(root.getAttribute("data-cancel-url"), {}).then(function () {
            camera.stop();
            guidance.stop();
            window.location.href = root.getAttribute("data-exit-url");
        });
    });

    /* The camera must never keep running after the page is gone. */
    window.addEventListener("pagehide", function () { guidance.stop(); camera.stop(); });
    document.addEventListener("visibilitychange", function () {
        if (document.hidden) { guidance.stop(); }
        else if (camera.isRunning() && captured < target) { guidance.start(); guidance.accept(null, captured); }
    });

    renderDots();
    api.setStatus(status, "Select “Start camera” when you are ready.", "");
}());
