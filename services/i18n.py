"""Small, explicit English/Myanmar UI catalog; never translate user data remotely."""

from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path

from flask import Blueprint, Response, current_app, redirect, request, session, url_for

bp = Blueprint("language", __name__)
UI_LANGUAGE_KEY = "ui_language"
_TEXT = re.compile(r">([^<>]+)<", re.DOTALL)
_ATTRIBUTE = re.compile(r'\b(aria-label|title|placeholder|alt)="([^"]*)"')
_SPACES = re.compile(r"\s+")
_TRANSLATABLE_KEYS = frozenset({"message", "title", "hint", "instruction", "detail"})
_VARIABLE_MESSAGES = (
    (re.compile(r"^(\d+) in the last 30 days$"), "ပြီးခဲ့သည့် ၃၀ ရက်အတွင်း {0} ကြိမ်"),
    (
        re.compile(r"^(\d+) password · (\d+) passkey$"),
        "စကားဝှက် {0} ကြိမ် · Passkey {1} ကြိမ်",
    ),
    (re.compile(r"^· (Face|Password|Passkey)( · Failed)?$"), "· {0}{1}"),
    (re.compile(r"^Welcome, (.+)$"), "ကြိုဆိုပါသည်၊ {0}"),
    (
        re.compile(r"^Delete passkey “(.+)”\? Confirm with your account password\.$"),
        "Passkey “{0}” ကို ဖျက်မလား။ အကောင့်စကားဝှက်ဖြင့် အတည်ပြုပါ။",
    ),
    (
        re.compile(
            r"^Step 2 of 2 — take (\d+) quick snapshots so we can recognise you\.$"
        ),
        "အဆင့် ၂/၂ — သင့်ကို မှတ်မိနိုင်ရန် ဓာတ်ပုံ {0} ပုံ ဖမ်းယူပါ။",
    ),
    (
        re.compile(
            r"^Your face is enrolled as (\d+) mathematical samples\. They are stored on the server only, are never shown on any page, and cannot be turned back into a photograph\.$"
        ),
        "သင့်မျက်နှာကို သင်္ချာနမူနာ {0} ခုဖြင့် မှတ်ပုံတင်ထားသည်။ ဆာဗာပေါ်တွင်သာ သိမ်းပြီး စာမျက်နှာတစ်ခုခုတွင် မပြသသလို ဓာတ်ပုံအဖြစ်လည်း ပြန်မပြောင်းနိုင်ပါ။",
    ),
    (re.compile(r"^Welcome back, (.+)\.$"), "ပြန်လည်ကြိုဆိုပါသည်၊ {0}။"),
    (
        re.compile(r"^Face captured successfully \((\d+) of (\d+)\)\.$"),
        "မျက်နှာနမူနာ ဖမ်းယူပြီး ({0}/{1})။",
    ),
    (
        re.compile(
            r"^Face captured successfully \((\d+) of (\d+)\)\. You can save now\.$"
        ),
        "မျက်နှာနမူနာ ဖမ်းယူပြီး ({0}/{1})။ ယခု သိမ်းနိုင်ပါသည်။",
    ),
    (
        re.compile(r"^Face registration complete\. (\d+) samples saved\.$"),
        "မျက်နှာမှတ်ပုံတင်မှု ပြီးဆုံးပါပြီ။ နမူနာ {0} ခု သိမ်းထားသည်။",
    ),
    (
        re.compile(r"^Signed out (\d+) other sessions?\.$"),
        "အခြားစက် {0} ခုမှ ထွက်ပြီးပါပြီ။",
    ),
    (
        re.compile(r"^Use at least (\d+) characters\.$"),
        "အနည်းဆုံး အက္ခရာ {0} လုံး အသုံးပြုပါ။",
    ),
    (
        re.compile(r"^Use no more than (\d+) characters\.$"),
        "အများဆုံး အက္ခရာ {0} လုံးသာ အသုံးပြုပါ။",
    ),
    (
        re.compile(r"^Username must be at least (\d+) characters\.$"),
        "အသုံးပြုသူအမည်သည် အနည်းဆုံး အက္ခရာ {0} လုံး ရှိရပါမည်။",
    ),
    (
        re.compile(r"^Username must be at most (\d+) characters\.$"),
        "အသုံးပြုသူအမည်သည် အများဆုံး အက္ခရာ {0} လုံးသာ ရှိနိုင်သည်။",
    ),
    (
        re.compile(r"^Password must be at least (\d+) characters long\.$"),
        "စကားဝှက်သည် အနည်းဆုံး အက္ခရာ {0} လုံး ရှိရပါမည်။",
    ),
    (
        re.compile(r"^Password must be at most (\d+) characters long\.$"),
        "စကားဝှက်သည် အများဆုံး အက္ခရာ {0} လုံးသာ ရှိနိုင်သည်။",
    ),
)


def locale() -> str:
    return "my" if session.get(UI_LANGUAGE_KEY) == "my" else "en"


def clear_session_preserving_language() -> None:
    """Clear authentication state while retaining only the validated UI preference."""
    myanmar = locale() == "my"
    session.clear()
    if myanmar:
        session[UI_LANGUAGE_KEY] = "my"


@lru_cache(maxsize=1)
def catalog() -> dict[str, str]:
    path = Path(__file__).resolve().parent.parent / "static" / "i18n" / "my.json"
    return json.loads(path.read_text(encoding="utf-8"))


def translate(value: str) -> str:
    if locale() != "my" or not value:
        return value
    key = _SPACES.sub(" ", html.unescape(value).strip())
    if key.endswith(" · FaceLogin"):
        translated_title = catalog().get(key[: -len(" · FaceLogin")])
        if translated_title:
            return translated_title + " · FaceLogin"
    fixed = catalog().get(key)
    if fixed is not None:
        return fixed
    for pattern, replacement in _VARIABLE_MESSAGES:
        match = pattern.fullmatch(key)
        if match:
            if replacement == "· {0}{1}":
                method, failed = match.groups()
                return (
                    "· "
                    + translate(method.lower())
                    + (" · မအောင်မြင်ပါ" if failed else "")
                )
            return replacement.format(*match.groups())
    return value


def _translate_markup(markup: str) -> str:
    def text_part(match: re.Match[str]) -> str:
        raw = match.group(1)
        opening = markup[markup.rfind("<", 0, match.start()) : match.start()]
        if re.search(r'\btranslate\s*=\s*["\']no["\']', opening):
            return match.group(0)
        translated = translate(raw)
        if translated == raw:
            return match.group(0)
        leading = raw[: len(raw) - len(raw.lstrip())]
        trailing = raw[len(raw.rstrip()) :]
        return ">" + leading + html.escape(translated) + trailing + "<"

    markup = _TEXT.sub(text_part, markup)

    def attribute_part(match: re.Match[str]) -> str:
        raw = match.group(2)
        translated = translate(raw)
        return match.group(1) + '="' + html.escape(translated, quote=True) + '"'

    return _ATTRIBUTE.sub(attribute_part, markup)


def _translate_json(value: object, key: str = "") -> object:
    if isinstance(value, dict):
        return {name: _translate_json(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [_translate_json(item, key) for item in value]
    if isinstance(value, str) and key in _TRANSLATABLE_KEYS:
        return translate(value)
    return value


@bp.post("/language")
def change_language():
    selected = request.form.get("language", "")
    if selected not in {"en", "my"}:
        return Response("Unsupported language", status=400)
    session[UI_LANGUAGE_KEY] = selected
    destination = request.form.get("next", "")
    if (
        not destination.startswith("/")
        or destination.startswith("//")
        or any(char in destination for char in "\\\r\n")
    ):
        destination = url_for("dashboard.index")
    return redirect(destination, code=303)


def register_i18n(app) -> None:
    app.register_blueprint(bp)

    @app.context_processor
    def language_globals():
        return {"ui_language": locale(), "translate": translate}

    @app.after_request
    def localize_response(response):
        if locale() != "my" or response.direct_passthrough:
            return response
        if response.mimetype == "text/html":
            response.set_data(_translate_markup(response.get_data(as_text=True)))
        elif response.mimetype == "application/json":
            data = response.get_json(silent=True)
            if data is not None:
                response.set_data(current_app.json.dumps(_translate_json(data)))
        return response
