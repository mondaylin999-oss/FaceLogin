/* Staff-supervised student identity check. No biometric data stays in the page. */
(function () {
    "use strict";
    var root = document.getElementById("school-face-verify");
    if (!root) { return; }
    var api = window.FaceLogin;
    var camera = new window.CameraController(document.getElementById("school-camera"));
    var start = document.getElementById("school-scan-start");
    var stop = document.getElementById("school-scan-stop");
    var status = document.getElementById("school-scan-status");
    var overlay = document.getElementById("school-camera-overlay");
    var instruction = document.getElementById("school-instruction");
    var hint = document.getElementById("school-hint");
    var number = document.getElementById("school-student-number");
    var password = document.getElementById("school-staff-password");
    var identity = document.getElementById("school-identity-checked");
    var permission = document.getElementById("school-permission-recorded");
    var timer = null;
    var running = false;
    var busy = false;

    function end(message, kind) {
        running = false;
        if (timer) { window.clearTimeout(timer); timer = null; }
        camera.stop();
        start.hidden = false;
        stop.hidden = true;
        instruction.hidden = true;
        overlay.hidden = false;
        api.setBusy(start, false);
        if (message) { api.setStatus(status, message, kind || ""); }
    }

    function showStep(state) {
        instruction.hidden = false;
        instruction.firstChild.nodeValue = state.instruction || "Look at the camera.";
        hint.textContent = state.hint || "";
    }

    function nextFrame() {
        if (!running || busy) { return; }
        var frame = camera.capture(0.9);
        if (!frame) { timer = window.setTimeout(nextFrame, 800); return; }
        busy = true;
        api.postJSON(root.getAttribute("data-frame-url"), { image: frame }).then(function (result) {
            busy = false;
            if (!running) { return; }
            var data = result.data || {};
            if (result.ok && data.redirect) {
                end(data.message || "Student face verified.", "ok");
                window.location.href = data.redirect;
                return;
            }
            if (result.ok && data.state) {
                showStep(data.state);
                api.setStatus(status, data.message || "Follow the camera instruction.", "busy");
                timer = window.setTimeout(nextFrame, 800);
                return;
            }
            if (result.status === 400 && data.code && data.code !== "bad_response") {
                api.setStatus(status, data.message || "Adjust the camera and try again.", "err");
                timer = window.setTimeout(nextFrame, 1000);
                return;
            }
            end(api.errorMessage(result), "err");
        }).catch(function (error) { busy = false; end(error.message, "err"); });
    }

    start.addEventListener("click", function () {
        if (!number.value.trim()) { number.focus(); return; }
        if (!password.value) { password.focus(); return; }
        if (!identity.checked) { identity.focus(); return; }
        if (!permission.checked) { permission.focus(); return; }
        api.setBusy(start, true, "Starting…");
        camera.start().then(function () {
            var secret = password.value;
            password.value = "";
            return api.postJSON(root.getAttribute("data-challenge-url"), {
                student_number: number.value.trim(),
                staff_password: secret,
                identity_checked: identity.checked,
                permission_recorded: permission.checked
            });
        }).then(function (result) {
            if (!result.ok) { end(api.errorMessage(result), "err"); return; }
            running = true;
            start.hidden = true;
            stop.hidden = false;
            overlay.hidden = true;
            showStep(result.data.state || {});
            api.setStatus(status, "Follow the live camera prompts.", "busy");
            timer = window.setTimeout(nextFrame, 300);
        }).catch(function (error) { password.value = ""; end(error.message, "err"); });
    });
    stop.addEventListener("click", function () { end("Camera stopped."); });
    window.addEventListener("pagehide", function () { end(); });
}());
