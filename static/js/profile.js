/* ==========================================================================
   FaceLogin -- profile page: face-data deletion.

   Deletion is irreversible, so it takes two deliberate steps and the account
   password. The password is sent once, over the same session, and is never
   stored anywhere in this file.
   ========================================================================== */
(function () {
    "use strict";

    var root = document.getElementById("face-profile");
    if (!root) { return; }

    var api = window.FaceLogin;
    var deleteBtn = document.getElementById("btn-delete-face");
    var form      = document.getElementById("delete-face-form");
    var cancelBtn = document.getElementById("btn-delete-cancel");
    var status    = document.getElementById("face-status");
    var password  = document.getElementById("delete-password");

    if (!deleteBtn || !form) { return; }

    deleteBtn.addEventListener("click", function () {
        form.hidden = false;
        deleteBtn.hidden = true;
        deleteBtn.setAttribute("aria-expanded", "true");
        password.focus();
    });

    cancelBtn.addEventListener("click", function () {
        form.hidden = true;
        deleteBtn.hidden = false;
        deleteBtn.setAttribute("aria-expanded", "false");
        password.value = "";
        api.setStatus(status, "Your face data is stored securely and can be deleted at any time.", "");
        deleteBtn.focus();
    });

    form.addEventListener("submit", function (event) {
        event.preventDefault();
        var value = password.value;
        if (!value) {
            api.setStatus(status, "Please enter your password to confirm.", "err");
            password.focus();
            return;
        }

        var submit = form.querySelector('button[type="submit"]');
        api.setBusy(submit, true, "Deleting…");
        api.setStatus(status, "Deleting your face data…", "busy");

        api.postJSON(root.getAttribute("data-delete-url"), { password: value })
            .then(function (result) {
                password.value = "";
                api.setBusy(submit, false);

                if (!result.ok) {
                    api.setStatus(status, api.errorMessage(result), "err");
                    password.focus();
                    return;
                }
                api.setStatus(status, result.data.message, "ok");
                api.toast(result.data.message, "success");
                window.setTimeout(function () { window.location.reload(); }, 1200);
            });
    });
}());
