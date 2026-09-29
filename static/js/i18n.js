/* Translate browser-generated status text with the same checked-in catalog. */
(function () {
    "use strict";
    if (document.documentElement.lang !== "my") { return; }
    fetch("/static/i18n/my.json", { credentials: "same-origin" })
        .then(function (response) { return response.ok ? response.json() : {}; })
        .then(function (catalog) {
            function translate(value) {
                var key = value.replace(/\s+/g, " ").trim();
                var rendered = catalog[key];
                if (!rendered) {
                    var match = key.match(/^Time remaining: (\d+) seconds \(approximate\)\.$/);
                    if (match) { rendered = "ကျန်ချိန် — " + match[1] + " စက္ကန့် (ခန့်မှန်း)။"; }
                    match = key.match(/^(\d+) of (\d+) samples captured$/);
                    if (match) { rendered = "မျက်နှာနမူနာ " + match[1] + "/" + match[2] + " ခု ဖမ်းယူပြီး"; }
                    match = key.match(/^Step (\d+): (Completed|Current|Waiting|Stopped)$/);
                    if (match) {
                        rendered = "အဆင့် " + match[1] + " — " +
                            ({ Completed: "ပြီးဆုံး", Current: "လက်ရှိ", Waiting: "စောင့်ဆိုင်း", Stopped: "ရပ်ထား" })[match[2]];
                    }
                    match = key.match(/^(\d+) of (\d+) actions completed\. Current action (\d+): (.+)$/);
                    if (match) {
                        rendered = match[1] + "/" + match[2] + " လုပ်ဆောင်ချက် ပြီးဆုံးပါပြီ။ လက်ရှိ အဆင့် " +
                            match[3] + " — " + (catalog[match[4]] || match[4]);
                    }
                    match = key.match(/^Use at least (\d+) characters\.$/);
                    if (match) { rendered = "အနည်းဆုံး အက္ခရာ " + match[1] + " လုံး အသုံးပြုပါ။"; }
                    match = key.match(/^Use no more than (\d+) characters\.$/);
                    if (match) { rendered = "အများဆုံး အက္ခရာ " + match[1] + " လုံးသာ အသုံးပြုပါ။"; }
                }
                if (!rendered) { return value; }
                var leading = value.match(/^\s*/)[0];
                var trailing = value.match(/\s*$/)[0];
                return leading + rendered + trailing;
            }
            function update(node) {
                if (node.nodeType === Node.TEXT_NODE) {
                    if (node.parentElement && node.parentElement.closest('[translate="no"]')) { return; }
                    var value = node.nodeValue;
                    var translated = translate(value);
                    if (translated !== value) { node.nodeValue = translated; }
                    return;
                }
                if (node.nodeType !== Node.ELEMENT_NODE) { return; }
                if (node.closest('[translate="no"]')) { return; }
                if (node.matches("script, style, code")) { return; }
                ["aria-label", "title", "placeholder", "alt"].forEach(function (name) {
                    var value = node.getAttribute(name);
                    if (value) { node.setAttribute(name, translate(value)); }
                });
                Array.prototype.forEach.call(node.childNodes, update);
            }
            update(document.body);
            new MutationObserver(function (records) {
                records.forEach(function (record) {
                    if (record.type === "characterData") { update(record.target); }
                    else { Array.prototype.forEach.call(record.addedNodes, update); }
                });
            }).observe(document.body, { subtree: true, childList: true, characterData: true });
        });
}());
