/* Show a non-interactive placeholder while a history page is navigating. */
(function () {
    "use strict";

    var pagination = document.querySelector("[data-history-pagination]");
    var content = document.getElementById("history-content");
    var loading = document.getElementById("history-loading");
    if (!pagination || !content || !loading) { return; }

    function restore() {
        content.hidden = false;
        loading.hidden = true;
    }
    window.addEventListener("pageshow", restore);
    pagination.addEventListener("click", function (event) {
        var link = event.target.closest("a[href]");
        if (!link || link.getAttribute("aria-disabled") === "true" ||
                event.defaultPrevented || event.button !== 0 || event.metaKey ||
                event.ctrlKey || event.shiftKey || event.altKey ||
                link.getAttribute("aria-current") === "page") { return; }
        content.hidden = true;
        loading.hidden = false;
    });
}());
