/* Standards-based WebAuthn registration, sign-in and credential removal. */
(function () {
    "use strict";

    var api = window.FaceLogin;

    function fromBase64url(value) {
        var input = value.replace(/-/g, "+").replace(/_/g, "/");
        input += "=".repeat((4 - input.length % 4) % 4);
        var bytes = atob(input);
        var result = new Uint8Array(bytes.length);
        for (var i = 0; i < bytes.length; i += 1) { result[i] = bytes.charCodeAt(i); }
        return result.buffer;
    }

    function toBase64url(value) {
        if (value === null || value === undefined) { return null; }
        var bytes = new Uint8Array(value);
        var binary = "";
        for (var i = 0; i < bytes.byteLength; i += 1) { binary += String.fromCharCode(bytes[i]); }
        return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    }

    function creationOptions(options) {
        options.challenge = fromBase64url(options.challenge);
        options.user.id = fromBase64url(options.user.id);
        (options.excludeCredentials || []).forEach(function (item) {
            item.id = fromBase64url(item.id);
        });
        return options;
    }

    function requestOptions(options) {
        options.challenge = fromBase64url(options.challenge);
        (options.allowCredentials || []).forEach(function (item) {
            item.id = fromBase64url(item.id);
        });
        return options;
    }

    function serialize(credential) {
        var response = credential.response;
        var output = {
            id: credential.id,
            rawId: toBase64url(credential.rawId),
            type: credential.type,
            authenticatorAttachment: credential.authenticatorAttachment || null,
            clientExtensionResults: credential.getClientExtensionResults()
        };
        output.response = {
            clientDataJSON: toBase64url(response.clientDataJSON)
        };
        if (response.attestationObject) {
            output.response.attestationObject = toBase64url(response.attestationObject);
            output.response.transports = response.getTransports ? response.getTransports() : [];
        } else {
            output.response.authenticatorData = toBase64url(response.authenticatorData);
            output.response.signature = toBase64url(response.signature);
            output.response.userHandle = toBase64url(response.userHandle);
        }
        return output;
    }

    function browserMessage(error) {
        if (error && error.name === "NotAllowedError") {
            return "Passkey use was cancelled or timed out.";
        }
        if (error && error.name === "InvalidStateError") {
            return "This passkey is already registered on this device.";
        }
        return "Your browser could not use a passkey. Try another sign-in method.";
    }

    function supported() {
        return !!(window.PublicKeyCredential && navigator.credentials);
    }

    var loginButton = document.getElementById("btn-passkey-login");
    if (loginButton) {
        var loginStatus = document.getElementById("passkey-login-status");
        if (!supported()) {
            loginButton.disabled = true;
            api.setStatus(loginStatus, "Passkeys are not supported by this browser.", "err");
        } else {
            loginButton.addEventListener("click", function () {
                api.setBusy(loginButton, true, "Waiting for passkey…");
                api.setStatus(loginStatus, "Follow your device's passkey prompt.", "busy");
                api.postJSON(loginButton.dataset.optionsUrl, { next: loginButton.dataset.next || "" })
                    .then(function (start) {
                        if (!start.ok) { throw new Error(start.data.message); }
                        return navigator.credentials.get({ publicKey: requestOptions(start.data.options) });
                    })
                    .then(function (credential) {
                        return api.postJSON(loginButton.dataset.completeUrl, {
                            credential: serialize(credential)
                        });
                    })
                    .then(function (result) {
                        if (!result.ok) { throw new Error(result.data.message); }
                        api.setStatus(loginStatus, result.data.message, "ok");
                        window.location.assign(result.data.redirect || "/dashboard");
                    })
                    .catch(function (error) {
                        api.setBusy(loginButton, false);
                        api.setStatus(loginStatus, error.message || browserMessage(error), "err");
                    });
            });
        }
    }

    var registerButton = document.getElementById("btn-passkey-register");
    if (registerButton) {
        var registerStatus = document.getElementById("passkey-status");
        var nameInput = document.getElementById("passkey-name");
        if (!supported()) {
            registerButton.disabled = true;
            api.setStatus(registerStatus, "Passkeys are not supported by this browser.", "err");
        } else {
            registerButton.addEventListener("click", function () {
                api.setBusy(registerButton, true, "Creating passkey…");
                api.setStatus(registerStatus, "Follow your device's passkey prompt.", "busy");
                api.postJSON(registerButton.dataset.optionsUrl, {})
                    .then(function (start) {
                        if (!start.ok) { throw new Error(start.data.message); }
                        return navigator.credentials.create({ publicKey: creationOptions(start.data.options) });
                    })
                    .then(function (credential) {
                        return api.postJSON(registerButton.dataset.completeUrl, {
                            credential: serialize(credential),
                            name: nameInput ? nameInput.value : "Passkey"
                        });
                    })
                    .then(function (result) {
                        if (!result.ok) { throw new Error(result.data.message); }
                        api.setStatus(registerStatus, result.data.message, "ok");
                        window.setTimeout(function () { window.location.reload(); }, 700);
                    })
                    .catch(function (error) {
                        api.setBusy(registerButton, false);
                        api.setStatus(registerStatus, error.message || browserMessage(error), "err");
                    });
            });
        }

        Array.prototype.forEach.call(document.querySelectorAll("[data-passkey-open]"), function (button) {
            var row = document.getElementById(button.dataset.passkeyOpen);
            var form = row.querySelector("form");
            var passwordInput = form.querySelector('input[type="password"]');
            var submit = form.querySelector('button[type="submit"]');
            var cancel = form.querySelector("[data-passkey-cancel]");
            var localStatus = form.querySelector("[data-passkey-delete-status]");
            function close() {
                row.hidden = true;
                button.setAttribute("aria-expanded", "false");
                passwordInput.value = "";
                localStatus.textContent = "";
                localStatus.hidden = true;
                button.focus();
            }
            button.addEventListener("click", function () {
                row.hidden = false;
                button.setAttribute("aria-expanded", "true");
                passwordInput.focus();
            });
            cancel.addEventListener("click", close);
            form.addEventListener("keydown", function (event) {
                if (event.key === "Escape" && !cancel.disabled) {
                    event.preventDefault();
                    close();
                }
            });
            form.addEventListener("submit", function (event) {
                event.preventDefault();
                if (!passwordInput.value) {
                    localStatus.textContent = "Enter your current password to confirm.";
                    localStatus.hidden = false;
                    passwordInput.focus();
                    return;
                }
                var password = passwordInput.value;
                passwordInput.value = "";
                localStatus.hidden = true;
                api.setBusy(submit, true, "Deleting…");
                cancel.disabled = true;
                api.postJSON(form.dataset.passkeyDeleteUrl, { password: password }).then(function (result) {
                    if (!result.ok) {
                        api.setBusy(submit, false);
                        cancel.disabled = false;
                        localStatus.textContent = api.errorMessage(result);
                        localStatus.hidden = false;
                        passwordInput.focus();
                        return;
                    }
                    api.setStatus(registerStatus, result.data.message, "ok");
                    window.setTimeout(function () { window.location.reload(); }, 500);
                });
            });
        });
    }
}());
