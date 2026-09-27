/* ==========================================================================
   FaceLogin -- webcam access.

   One job: turn a <video> element into a source of JPEG frames, and make sure
   the camera light goes out the moment it is no longer needed.

   Notes
   -----
   * getUserMedia only works in a secure context: https://, or http://localhost
     / http://127.0.0.1 during development. Opening the app over http:// on a
     LAN address will fail, and the message below says so.
   * The on-screen preview is mirrored with CSS because that feels natural.
     The frame we send to the server is drawn from the raw video track, so the
     server always sees the true, un-mirrored image -- which is what the
     left/right liveness challenges depend on.
   ========================================================================== */
(function () {
    "use strict";

    function browserAdvice(agent) {
        if (/iPhone|iPad|iPod/i.test(agent)) {
            return "On iPhone or iPad, check this website's camera permission and your browser app's device permissions. Menu names vary by browser and OS version.";
        }
        if (/Edg\//.test(agent)) { return "In Edge, open Settings and search for site permissions, then review Camera for this site."; }
        if (/Firefox\//.test(agent)) { return "In Firefox, use the address-bar permissions panel or Settings > Privacy & Security > Permissions > Camera to review this site."; }
        if (/Chrome\//.test(agent)) { return "In Chrome, open Settings > Privacy and security > Site settings > Camera and review this site."; }
        if (/Safari\//.test(agent)) { return "In Safari on Mac, open Safari > Settings > Websites > Camera and review this site."; }
        return "Open your browser's site-permission settings and review Camera for this site. Check device privacy settings too.";
    }

    var messages = {
        off: "Camera is off. It is optional; use your password or a registered passkey instead.",
        requesting: "Waiting for camera permission. Choose Allow only if you want to use camera sign-in. If no prompt appears, check site permissions.",
        ready: "Camera preview is ready. You can stop it or leave this page at any time.",
        permission_denied: "Camera permission was blocked. Allow camera access for this site if you want to retry. Browser, device or organization policy may be responsible.",
        unavailable: "No usable camera was found. Connect or enable a camera, check its privacy shutter and device settings, then try again.",
        busy: "The camera could not be opened. It may be busy or blocked by device settings. Close other camera apps or video calls, check device privacy settings, then try again.",
        insecure: "The camera needs a secure connection. Open this site over HTTPS. For local development, use a browser-trusted localhost address. Do not bypass browser security warnings.",
        unsupported: "Camera access is unavailable in this browser or embedded page. Open the site directly in a supported browser, or use another sign-in method.",
        policy: "Browser or organization policy blocked camera access. Open the site directly, review device permissions, or ask your administrator if access is managed.",
        mode: "This camera does not support the requested video mode. Try a different camera or device, or use another sign-in method.",
        timeout: "The camera preview did not start in time. Close other camera apps and try again.",
        cancelled: "The camera request was stopped. Start again only when you are ready.",
        unknown: "The camera could not be started. Check device settings, then try again or use another sign-in method."
    };
    function errorCode(error) {
        if (error && Object.prototype.hasOwnProperty.call(messages, error.cameraCode)) { return error.cameraCode; }
        return ({NotAllowedError:"permission_denied", PermissionDeniedError:"permission_denied",
            NotFoundError:"unavailable", DevicesNotFoundError:"unavailable",
            NotReadableError:"busy", TrackStartError:"busy", SecurityError:"policy",
            OverconstrainedError:"mode", AbortError:"cancelled"})[error && error.name] || "unknown";
    }
    function cameraError(code) {
        var error = new Error(describeError({cameraCode:code}));
        error.cameraCode = code;
        return error;
    }

    /** Human wording for every getUserMedia failure the browser can raise. */
    function describeError(error) {
        return messages[errorCode(error)] + " " + browserAdvice(navigator.userAgent) +
            " You can use your password or a registered passkey; camera access is optional.";
    }

    /**
     * @param {HTMLVideoElement} video
     * @param {{width?: number, height?: number, facingMode?: string}} [options]
     */
    function CameraController(video, options) {
        this.video = video;
        this.options = options || {};
        this.stream = null;
        this.canvas = document.createElement("canvas");
        this._boundStop = this.stop.bind(this);
        this._generation = 0;
        this.state = "off";
        this.showState(!this.isSecureContext() ? "insecure" : !this.isSupported() ? "unsupported" : "off");
    }

    CameraController.prototype.showState = function (state) {
        this.state = state;
        var help = document.getElementById("camera-help");
        if (!help) { return; }
        help.setAttribute("data-camera-state", state);
        help.querySelector("[data-camera-message]").textContent = messages[state];
        help.querySelector("[data-camera-browser]").textContent = browserAdvice(navigator.userAgent);
    };

    CameraController.prototype.isSupported = function () {
        return !!(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function");
    };

    /** Trust the browser's secure-context decision, including ancestor policy. */
    CameraController.prototype.isSecureContext = function () {
        return window.isSecureContext === true;
    };

    /**
     * Ask for the camera and start the preview.
     * @returns {Promise<void>} rejects with an Error carrying a readable message.
     */
    CameraController.prototype.start = function () {
        var self = this;

        if (!this.isSecureContext()) {
            this.showState("insecure");
            return Promise.reject(cameraError("insecure"));
        }
        if (!this.isSupported()) {
            this.showState("unsupported");
            return Promise.reject(cameraError("unsupported"));
        }
        if (this.stream) { return Promise.resolve(); }
        var generation = ++this._generation;
        this.showState("requesting");
        window.addEventListener("pagehide", self._boundStop);
        window.addEventListener("beforeunload", self._boundStop);

        var constraints = {
            audio: false,
            video: {
                width:  { ideal: this.options.width  || 1280 },
                height: { ideal: this.options.height || 720 },
                facingMode: this.options.facingMode || "user"
            }
        };

        return Promise.resolve().then(function () { return navigator.mediaDevices.getUserMedia(constraints); })
            .then(function (stream) {
                if (generation !== self._generation) {
                    stream.getTracks().forEach(function (track) { track.stop(); });
                    throw cameraError("cancelled");
                }
                self.stream = stream;
                self.video.srcObject = stream;
                self.video.setAttribute("playsinline", "");
                self.video.muted = true;

                return self.video.play().catch(function () {
                    /* Autoplay can be refused until the user interacts; the
                       stream is still live, so this is not fatal. */
                });
            })
            .then(function () {
                return self._waitForFrame();
            })
            .then(function () {
                if (generation !== self._generation) { throw cameraError("cancelled"); }
                self.showState("ready");
            })
            .catch(function (error) {
                if (generation !== self._generation) { throw cameraError("cancelled"); }
                var code = errorCode(error);
                self.stop();
                self.showState(code);
                throw cameraError(code);
            });
    };

    /** Resolve once the video actually has pixels (metadata can lag). */
    CameraController.prototype._waitForFrame = function () {
        var video = this.video;
        if (video.readyState >= 2 && video.videoWidth > 0) { return Promise.resolve(); }
        return new Promise(function (resolve, reject) {
            var timer = window.setTimeout(function () {
                cleanup();
                reject(cameraError("timeout"));
            }, 10000);
            function cleanup() {
                window.clearTimeout(timer);
                video.removeEventListener("loadeddata", onReady);
            }
            function onReady() { cleanup(); resolve(); }
            video.addEventListener("loadeddata", onReady);
        });
    };

    CameraController.prototype.isRunning = function () {
        return !!this.stream;
    };

    /** Stop every track and clear the preview. Safe to call repeatedly. */
    CameraController.prototype.stop = function () {
        this._generation++;
        if (this.state === "ready" || this.state === "requesting") { this.showState("off"); }
        if (this.stream) {
            this.stream.getTracks().forEach(function (track) {
                try { track.stop(); } catch (e) { /* already stopped */ }
            });
            this.stream = null;
        }
        if (this.video) {
            try { this.video.pause(); } catch (e) { /* ignore */ }
            this.video.srcObject = null;
        }
        window.removeEventListener("pagehide", this._boundStop);
        window.removeEventListener("beforeunload", this._boundStop);
    };

    /**
     * Grab the current frame as a JPEG data URL.
     * @param {number} [quality] 0..1, default 0.9
     * @param {number} [maxWidth] downscale so the upload stays small
     * @returns {string|null}
     */
    CameraController.prototype.capture = function (quality, maxWidth) {
        if (!this.stream || !this.video.videoWidth) { return null; }

        var sourceW = this.video.videoWidth;
        var sourceH = this.video.videoHeight;
        var limit = maxWidth || 960;
        var scale = sourceW > limit ? limit / sourceW : 1;

        this.canvas.width = Math.round(sourceW * scale);
        this.canvas.height = Math.round(sourceH * scale);

        var context = this.canvas.getContext("2d");
        // No transform: the server must receive the true orientation.
        context.drawImage(this.video, 0, 0, this.canvas.width, this.canvas.height);
        return this.canvas.toDataURL("image/jpeg", quality || 0.9);
    };

    window.CameraController = CameraController;
    window.describeCameraError = describeError;
    window.cameraBrowserAdvice = browserAdvice;
}());
