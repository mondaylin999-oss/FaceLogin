/* Shared progressive validation for ordinary account forms. Server checks remain authoritative. */
(function () {
    "use strict";

    function fieldError(input, message) {
        var field = input.closest(".field");
        if (!field) { return; }
        var id = input.id + "-error";
        var error = document.getElementById(id);
        if (!error) {
            error = document.createElement("p");
            error.id = id;
            error.className = "field-error";
            field.appendChild(error);
        }
        error.textContent = message || "";
        error.hidden = !message;
        if (message) {
            input.setAttribute("aria-invalid", "true");
            var described = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
            if (described.indexOf(id) === -1) { described.push(id); }
            input.setAttribute("aria-describedby", described.join(" "));
        } else {
            input.removeAttribute("aria-invalid");
            var remaining = (input.getAttribute("aria-describedby") || "").split(/\s+/)
                .filter(function (item) { return item && item !== id; });
            if (remaining.length) { input.setAttribute("aria-describedby", remaining.join(" ")); }
            else { input.removeAttribute("aria-describedby"); }
        }
    }

    function errorMessage(input) {
        if (input.validity.valueMissing) { return "This field is required."; }
        if (input.validity.tooShort) { return "Use at least " + input.minLength + " characters."; }
        if (input.validity.tooLong) { return "Use no more than " + input.maxLength + " characters."; }
        if (input.validity.typeMismatch) { return "Enter a valid value."; }
        return "Check this value and try again.";
    }

    document.querySelectorAll("form[data-standard-form]").forEach(function (form) {
        var inputs = Array.prototype.slice.call(form.querySelectorAll(".field input:not([type=hidden])"));
        // Download forms do not navigate, so opt in only submit buttons that do.
        var submit = form.querySelector('button[type="submit"][data-busy-label]');
        var status = null;
        if (submit) {
            status = document.createElement("p");
            status.className = "loading-status";
            status.setAttribute("role", "status");
            status.setAttribute("aria-live", "polite");
            status.hidden = true;
            form.insertAdjacentElement("afterend", status);
        }
        function clearLoading() {
            if (!submit) { return; }
            window.FaceLogin.setBusy(submit, false);
            form.removeAttribute("aria-busy");
            status.textContent = "";
            status.hidden = true;
        }
        window.addEventListener("pageshow", clearLoading);
        inputs.forEach(function (input) {
            input.addEventListener("input", function () { fieldError(input, ""); });
            input.addEventListener("change", function () { fieldError(input, ""); });
        });
        form.addEventListener("reset", function () {
            window.setTimeout(function () {
                inputs.forEach(function (input) { fieldError(input, ""); });
            }, 0);
        });
        form.addEventListener("submit", function (event) {
            var first = null;
            inputs.forEach(function (input) {
                var message = input.checkValidity() ? "" : errorMessage(input);
                if (!message && input.name === "confirm_password") {
                    var password = form.querySelector('input[name="new_password"]') ||
                        form.querySelector('input[name="password"]');
                    if (password && input.value !== password.value) {
                        message = "Passwords do not match.";
                    }
                }
                fieldError(input, message);
                if (message && !first) { first = input; }
            });
            if (first) {
                event.preventDefault();
                first.focus();
                return;
            }
            if (submit) {
                var message = submit.dataset.busyLabel;
                window.FaceLogin.setBusy(submit, true, message);
                form.setAttribute("aria-busy", "true");
                status.hidden = false;
                status.textContent = message;
            }
        });
    });
}());
