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

    /** Human wording for every getUserMedia failure the browser can raise. */
    function describeError(error) {
        var name = error && error.name ? error.name : "";
        switch (name) {
            case "NotAllowedError":
            case "PermissionDeniedError":
                return "Camera permission was blocked. Allow camera access for this site " +
                       "in your browser settings, then try again. If camera access is not available, " +
                       "use your password or a registered passkey; camera access is optional.";
            case "NotFoundError":
            case "DevicesNotFoundError":
                return "No camera was found on this device. You can sign in with your password instead.";
            case "NotReadableError":
            case "TrackStartError":
                return "The camera is already in use by another application. " +
                       "Close it (video call, camera app) and try again.";
            case "OverconstrainedError":
                return "This camera does not support the requested video mode.";
            case "SecurityError":
                return "The browser blocked camera access. The page must be served over HTTPS.";
            case "AbortError":
                return "The camera stopped unexpectedly. Please try again.";
            default:
                return "The camera could not be started. You can sign in with your password instead.";
        }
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
    }

    CameraController.prototype.isSupported = function () {
        return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
    };

    /** True on https://, http://localhost and http://127.0.0.1. */
    CameraController.prototype.isSecureContext = function () {
        if (window.isSecureContext) { return true; }
        var host = window.location.hostname;
        return host === "localhost" || host === "127.0.0.1" || host === "::1";
    };

    /**
     * Ask for the camera and start the preview.
     * @returns {Promise<void>} rejects with an Error carrying a readable message.
     */
    CameraController.prototype.start = function () {
        var self = this;

        if (!this.isSecureContext()) {
            return Promise.reject(new Error(
                "The camera needs a secure connection. Use http://localhost:5000 during " +
                "development, or serve the site over HTTPS."
            ));
        }
        if (!this.isSupported()) {
            return Promise.reject(new Error(
                "This browser does not support camera access. Try a recent Chrome, Edge, " +
                "Firefox or Safari, or sign in with your password."
            ));
        }
        if (this.stream) { return Promise.resolve(); }

        var constraints = {
            audio: false,
            video: {
                width:  { ideal: this.options.width  || 1280 },
                height: { ideal: this.options.height || 720 },
                facingMode: this.options.facingMode || "user"
            }
        };

        return navigator.mediaDevices.getUserMedia(constraints)
            .then(function (stream) {
                self.stream = stream;
                self.video.srcObject = stream;
                self.video.setAttribute("playsinline", "");
                self.video.muted = true;

                // Release the camera if the user navigates away or hides the tab.
                window.addEventListener("pagehide", self._boundStop);
                window.addEventListener("beforeunload", self._boundStop);

                return self.video.play().catch(function () {
                    /* Autoplay can be refused until the user interacts; the
                       stream is still live, so this is not fatal. */
                });
            })
            .then(function () {
                return self._waitForFrame();
            })
            .catch(function (error) {
                self.stop();
                throw new Error(error && error.message && error.name === undefined
                    ? error.message
                    : describeError(error));
            });
    };

    /** Resolve once the video actually has pixels (metadata can lag). */
    CameraController.prototype._waitForFrame = function () {
        var video = this.video;
        if (video.readyState >= 2 && video.videoWidth > 0) { return Promise.resolve(); }
        return new Promise(function (resolve, reject) {
            var timer = window.setTimeout(function () {
                cleanup();
                reject(new Error("The camera did not start in time. Please try again."));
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
}());
