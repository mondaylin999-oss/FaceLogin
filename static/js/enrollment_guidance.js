/* Local, advisory preview analysis. No uploads, storage, identity or gate changes. */
(function () {
    "use strict";
    function metrics(pixels, width, height) {
        var values = new Float32Array(width * height), sum = 0, edge = 0, count = 0;
        for (var i = 0; i < values.length; i++) {
            values[i] = pixels[i * 4] * 0.299 + pixels[i * 4 + 1] * 0.587 + pixels[i * 4 + 2] * 0.114;
            sum += values[i];
        }
        for (var y = 1; y < height - 1; y++) {
            for (var x = 1; x < width - 1; x++) {
                var p = y * width + x;
                edge += Math.abs(values[p] - values[p - 1]) + Math.abs(values[p] - values[p - width]);
                count += 2;
            }
        }
        return { light: sum / values.length, detail: count ? edge / count : 0, signature: values };
    }
    function difference(a, b) {
        if (!a || !b || a.length !== b.length) { return null; }
        var sum = 0;
        for (var i = 0; i < a.length; i++) { sum += Math.abs(a[i] - b[i]); }
        return sum / a.length;
    }
    function framing(faces, width, height, min, max) {
        if (![width, height, min, max].every(Number.isFinite) || width <= 0 || height <= 0 || min < 0 || max <= min) {
            throw new Error("Invalid local framing configuration");
        }
        if (faces.length !== 1) {
            return { distance: "Not measured — show one face only.", center: "Keep one face inside the oval guide." };
        }
        var b = faces[0].boundingBox;
        if (!b || ![b.x, b.y, b.width, b.height].every(Number.isFinite) || b.width <= 0 || b.height <= 0) {
            throw new Error("Invalid local bounds");
        }
        var ratio = Math.max(b.width, b.height) / Math.min(width, height);
        var centered = Math.abs((b.x + b.width / 2) / width - 0.5) <= 0.18 &&
                       Math.abs((b.y + b.height / 2) / height - 0.5) <= 0.18;
        return {
            distance: ratio < min ? "Move closer to the camera." : ratio > max ? "Move farther from the camera." : "Approximate distance looks suitable.",
            center: centered ? "Face appears near the center." : "Move your face toward the center of the oval."
        };
    }
    function Guidance(video, root) {
        this.video = video;
        this.root = root;
        this.canvas = document.createElement("canvas");
        this.faceCanvas = document.createElement("canvas");
        this.context = this.canvas.getContext("2d", { willReadFrequently: true });
        this.lastAccepted = null;
        this.latest = null;
        this.running = false;
        this.timer = null;
        this.generation = 0;
        this.detecting = false;
        this.detector = null;
        try {
            if (window.FaceDetector) { this.detector = new window.FaceDetector({ fastMode: true, maxDetectedFaces: 2 }); }
        } catch (_) { /* Explicit manual fallback below. */ }
    }
    Guidance.prototype.text = function (name, value) {
        var node = this.root.querySelector('[data-guidance="' + name + '"]');
        if (node && node.textContent !== value) { node.textContent = value; }
    };
    Guidance.prototype.manual = function () {
        this.text("distance", "Not measured locally — keep your whole face comfortably inside the oval.");
        this.text("center", "Not measured locally — align your face with the center of the oval.");
    };
    Guidance.prototype.tick = function () {
        var self = this;
        if (!this.running || document.hidden || !this.video.srcObject || this.video.readyState < 2 ||
                !this.video.videoWidth || !this.video.videoHeight) { return; }
        try {
            var scale = Math.min(160 / this.video.videoWidth, 120 / this.video.videoHeight);
            var width = Math.max(2, Math.round(this.video.videoWidth * scale));
            var height = Math.max(2, Math.round(this.video.videoHeight * scale));
            this.canvas.width = width;
            this.canvas.height = height;
            this.context.drawImage(this.video, 0, 0, width, height);
            // Central preview patch; never claim this is an identified face crop.
            var patchWidth = Math.floor(width / 2), patchHeight = Math.floor(height / 2);
            var measurement = metrics(this.context.getImageData(Math.floor(width / 4), Math.floor(height / 4),
                patchWidth, patchHeight).data, patchWidth, patchHeight);
            this.latest = measurement.signature;
            this.text("lighting", measurement.light < 55 ? "Preview looks dark — face a lamp or window." :
                measurement.light > 210 ? "Preview looks bright — reduce glare or backlighting." : "Preview brightness looks suitable.");
            this.text("sharpness", measurement.detail < 6 ? "Preview has little detail — hold still and check camera focus." : "Preview detail detected — hold still for capture.");
            var delta = difference(this.latest, this.lastAccepted);
            this.text("variety", delta === null ? "No comparison baseline yet — follow the next sample prompt." : delta < 5 ?
                "Preview is similar to the last sample — vary your angle or expression slightly." :
                "Preview changed — keep your face centered before capture. This does not confirm pose diversity.");
            if (!this.detector) { this.manual(); }
            if (this.detector && !this.detecting) {
                var generation = this.generation;
                this.faceCanvas.width = width;
                this.faceCanvas.height = height;
                this.faceCanvas.getContext("2d").drawImage(this.canvas, 0, 0);
                this.detecting = true;
                var timeout = window.setTimeout(function () {
                    if (self.running && generation === self.generation) { self.detector = null; self.manual(); }
                }, 2000);
                Promise.resolve(this.detector.detect(this.faceCanvas)).then(function (faces) {
                    if (!self.running || generation !== self.generation || !self.detector || document.hidden) { return; }
                    var advice = framing(faces, width, height,
                        Number(self.root.dataset.minRatio), Number(self.root.dataset.maxRatio));
                    self.text("distance", advice.distance);
                    self.text("center", advice.center);
                }).catch(function () {
                    if (generation === self.generation) { self.detector = null; self.manual(); }
                }).finally(function () { window.clearTimeout(timeout); self.detecting = false; });
            }
        } catch (_) {
            this.text("lighting", "Preview measurement unavailable — check lighting yourself.");
            this.text("sharpness", "Preview measurement unavailable — hold still and check focus.");
            this.latest = null;
            this.manual();
        }
    };
    Guidance.prototype.start = function () {
        this.stop();
        this.running = true;
        this.generation++;
        this.manual();
        this.tick();
        this.timer = window.setInterval(this.tick.bind(this), 700);
    };
    Guidance.prototype.accept = function (signature, captured) {
        this.lastAccepted = signature ? new Float32Array(signature) : null;
        var prompts = ["Look straight at the camera.", "Turn slightly to one side, keeping both eyes visible.",
            "Turn slightly to the other side, keeping both eyes visible.", "Try a small natural expression change."];
        this.text("next", prompts[captured % prompts.length]);
    };
    Guidance.prototype.stop = function () {
        this.running = false;
        this.generation++;
        if (this.timer) { window.clearInterval(this.timer); this.timer = null; }
        this.latest = null;
        this.lastAccepted = null;
        this.canvas.width = 0;
        this.canvas.height = 0;
        this.faceCanvas.width = 0;
        this.faceCanvas.height = 0;
        ["lighting", "sharpness", "distance", "center", "variety"].forEach(function (name) {
            this.text(name, "Preview checks paused. Start the camera to continue.");
        }, this);
    };
    window.EnrollmentGuidance = { Controller: Guidance, metrics: metrics, difference: difference, framing: framing };
}());
