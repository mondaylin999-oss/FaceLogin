/* ==========================================================================
   FaceLogin -- shared frontend helpers.
   Loaded on every page. Exposes window.FaceLogin.
   No framework, no CDN: everything here is plain ES2018.
   ========================================================================== */
(function () {
    "use strict";

    /** The CSRF token Flask-WTF issued for this page. */
    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute("content") : "";
    }

    /**
     * POST JSON to one of the /api/ endpoints.
     *
     * Always resolves to { ok, status, data } -- a rejected promise only ever
     * means the network itself failed, so callers have one error path.
     */
    function postJSON(url, payload) {
        return fetch(url, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken(),
                "X-Requested-With": "XMLHttpRequest"
            },
            body: JSON.stringify(payload || {})
        }).then(function (response) {
            return response.json().catch(function () {
                return {
                    success: false,
                    message: "The server sent an unreadable response.",
                    code: "bad_response"
                };
            }).then(function (data) {
                return { ok: response.ok && data.success === true, status: response.status, data: data };
            });
        }).catch(function () {
            return {
                ok: false,
                status: 0,
                data: {
                    success: false,
                    message: "Could not reach the server. Check your connection and try again.",
                    code: "network_error"
                }
            };
        });
    }

    /** Fixed recovery advice for service errors; never show raw exception data. */
    function errorMessage(result) {
        var data = result.data || {};
        if (data.code === "engine_unavailable") {
            return "Face recognition is temporarily unavailable. Use your password or a registered passkey. " +
                   "If enrolling, return to your profile and try later.";
        }
        if (data.code === "database_unavailable") {
            return "Account data is temporarily unavailable. Wait a moment and try again. " +
                   "If you were saving a change, check your profile before submitting it again.";
        }
        if (result.status >= 500 || data.code === "bad_response") {
            return "The server could not complete this request. Try again later. " +
                   "If you were saving a change, check your profile before repeating it.";
        }
        return data.message || "This request could not finish. Please try again.";
    }

    /** A transient message in the bottom-right corner. Announced politely. */
    function toast(message, tone, timeoutMs) {
        var region = document.getElementById("toast-region");
        if (!region || !message) { return; }
        var node = document.createElement("div");
        node.className = "toast toast-" + (tone || "info");
        node.textContent = message;
        region.appendChild(node);
        window.setTimeout(function () {
            if (node.parentNode) { node.parentNode.removeChild(node); }
        }, timeoutMs || 5000);
    }

    /**
     * Update a .status-line element.
     * tone: "" | "ok" | "err" | "busy" (busy also shows a spinner)
     */
    function setStatus(element, message, tone) {
        if (!element) { return; }
        element.setAttribute("data-tone", tone || "");
        element.textContent = "";
        if (tone === "busy") {
            var spinner = document.createElement("span");
            spinner.className = "spinner";
            spinner.setAttribute("aria-hidden", "true");
            element.appendChild(spinner);
        }
        element.appendChild(document.createTextNode(message));
    }

    /** Enable/disable a button without losing its accessible name. */
    function setBusy(button, busy, busyLabel) {
        if (!button) { return; }
        if (busy) {
            if (!button.dataset.idleLabel) { button.dataset.idleLabel = button.textContent; }
            button.disabled = true;
            button.setAttribute("aria-busy", "true");
            button.textContent = busyLabel || button.dataset.idleLabel;
            var spinner = document.createElement("span");
            spinner.className = "spinner";
            spinner.setAttribute("aria-hidden", "true");
            button.prepend(spinner);
        } else {
            button.disabled = false;
            button.removeAttribute("aria-busy");
            if (button.dataset.idleLabel) { button.textContent = button.dataset.idleLabel; }
        }
    }

    /** Format an ISO timestamp using the visitor's own locale and timezone. */
    function formatLocal(isoString, format) {
        if (!isoString) { return "—"; }
        // Database timestamps are UTC even when SQLite returns a naive ISO value.
        var utcIso = /^\d{4}-\d{2}-\d{2}$/.test(isoString) ? isoString + "T00:00:00Z" :
            (/(?:Z|[+-]\d{2}:\d{2})$/i.test(isoString) ? isoString : isoString + "Z");
        var date = new Date(utcIso);
        if (isNaN(date.getTime())) { return isoString; }
        var method = format === "date" ? "toLocaleDateString" :
            (format === "time" ? "toLocaleTimeString" : "toLocaleString");
        if (document.documentElement.lang === "my") {
            return date[method]("my-MM-u-nu-mymr").replace(/[0-9]/g, function (digit) {
                return "၀၁၂၃၄၅၆၇၈၉"[Number(digit)];
            });
        }
        return date[method]();
    }

    /* Turn every <time data-iso="..."> into the reader's local time. The
       server stores and sends UTC; only the display is localised. */
    function localiseTimes(root) {
        var nodes = (root || document).querySelectorAll("time[data-iso]");
        Array.prototype.forEach.call(nodes, function (node) {
            var text = formatLocal(node.getAttribute("data-iso"), node.getAttribute("data-format"));
            if (text) { node.textContent = text; }
        });
    }

    document.addEventListener("DOMContentLoaded", function () {
        localiseTimes(document);

        /* Guard every destructive button behind a confirmation. */
        Array.prototype.forEach.call(
            document.querySelectorAll("[data-confirm]"),
            function (element) {
                element.addEventListener("click", function (event) {
                    if (!window.confirm(element.getAttribute("data-confirm"))) {
                        event.preventDefault();
                        event.stopPropagation();
                    }
                });
            }
        );
    });

    window.FaceLogin = {
        csrfToken: csrfToken,
        postJSON: postJSON,
        errorMessage: errorMessage,
        toast: toast,
        setStatus: setStatus,
        setBusy: setBusy,
        formatLocal: formatLocal,
        localiseTimes: localiseTimes
    };
}());
