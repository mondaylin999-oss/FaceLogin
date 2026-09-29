"""Real Chromium/UI/network/database with synthetic camera and detector only."""

import json
import threading
from types import SimpleNamespace

import pytest
from werkzeug.serving import make_server

from app import create_app
from extensions import db
from models.face_data import FaceData
from models.login_log import LoginLog
from models.passkey_credential import PasskeyCredential
from models.session_record import SessionRecord
from models.user import User
from services import face_index, face_service
from services.liveness import challenge_store
from tests.conftest import FakeFace, make_embedding

pytestmark = pytest.mark.browser_e2e
PASSWORD = "Str0ngPass!1"


@pytest.fixture
def browser_app(tmp_path, monkeypatch):
    database = tmp_path / "browser-e2e.sqlite"
    application = create_app(
        "testing",
        overrides={
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + database.as_posix(),
            "SQLALCHEMY_ENGINE_OPTIONS": {},
            "WTF_CSRF_ENABLED": True,
            "SESSION_COOKIE_SECURE": False,
            "RATELIMIT_ENABLED": False,
            "STORE_FACE_IMAGES": False,
            "MAX_FACE_SAMPLES": 3,
            "MIN_FACE_SAMPLES": 2,
            "LIVENESS_ENABLED": True,
            "LIVENESS_CHALLENGE_COUNT": 1,
            "FACE_BLUR_MIN_VARIANCE": 0,
            "FACE_DISTANCE_THRESHOLD": 0.5,
            "FACE_MATCH_MARGIN": 0.05,
        },
    )
    face_index.reset_index()
    face_service.reset_face_service()
    challenge_store.clear()
    detector = SimpleNamespace(calls=0)

    def detect(image):
        detector.calls += 1
        height, width = image.shape[:2]
        return [
            FakeFace(
                make_embedding(133),
                [width * 0.3, height * 0.2, width * 0.7, height * 0.8],
                pose_yaw=0.0,
            )
        ]

    monkeypatch.setattr(
        face_service.get_face_service(application.config), "detect", detect
    )
    with application.app_context():
        db.create_all()
    server = make_server("127.0.0.1", 0, application)
    thread = threading.Thread(
        target=server.serve_forever, name="browser-test-server", daemon=True
    )
    thread.start()
    try:
        yield SimpleNamespace(
            app=application,
            url=f"http://127.0.0.1:{server.server_port}",
            detector=detector,
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive(), "Local test server failed to stop"
        with application.app_context():
            db.session.remove()
            db.engine.dispose()
        face_index.reset_index()
        face_service.reset_face_service()
        challenge_store.clear()


@pytest.fixture
def browser_page(browser_app):
    # Missing tooling/browser is an error when explicitly opted in, not a skip.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=[
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
            ],
        )
        context = browser.new_context(base_url=browser_app.url, permissions=["camera"])
        context.set_default_timeout(15000)
        # Tests must not depend on CDNs or communicate with external services.
        context.route(
            "**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith(browser_app.url + "/")
                else route.abort()
            ),
        )
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on(
            "response",
            lambda response: (
                errors.append(f"HTTP {response.status}: {response.url}")
                if response.status >= 500
                else None
            ),
        )
        try:
            yield page
            assert errors == [], "Unexpected browser/server errors: " + repr(errors)
        finally:
            context.close()
            browser.close()


def register(page):
    page.goto("/register")
    page.locator("#username").fill("browser-user")
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm_password").fill(PASSWORD)
    page.get_by_role("button", name="Create account and continue").click()
    page.wait_for_url("**/face/register")


def test_standard_form_validation_focus_and_reset(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/register")
    page.get_by_role("button", name="Create account and continue").click()
    expect(page.locator("#username")).to_be_focused()
    expect(page.locator("#username-error")).to_have_text("This field is required.")
    expect(page.locator("#username")).to_have_attribute("aria-invalid", "true")
    page.locator("#username").fill("form-user")
    expect(page.locator("#username")).not_to_have_attribute("aria-invalid", "true")
    expect(page.locator("#username")).to_have_attribute(
        "aria-describedby", "username-hint"
    )
    page.locator("#password").fill("short123")
    page.get_by_role("button", name="Create account and continue").click()
    expect(page.locator("#password-error")).to_have_text("Use at least 10 characters.")
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm_password").fill("differentpass")
    page.get_by_role("button", name="Create account and continue").click()
    expect(page.locator("#confirm_password-error")).to_have_text(
        "Passwords do not match."
    )
    expect(page.locator("#confirm_password")).to_be_focused()
    page.locator("#confirm_password").fill(PASSWORD)
    page.locator("#confirm_password").press("Enter")
    page.wait_for_url("**/face/register")

    page.goto("/privacy")
    page.locator("#export-password").fill(PASSWORD)
    page.get_by_role("button", name="Cancel").click()
    expect(page.locator("#export-password")).to_be_empty()
    page.goto("/profile")
    page.locator("#current_password").fill(PASSWORD)
    page.locator('form[action="/profile/password"] button[type="reset"]').click()
    expect(page.locator("#current_password")).to_be_empty()


def test_standard_auth_form_has_recoverable_loading_state(browser_app, browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/register")
    form = page.locator("form[data-standard-form]")
    submit = form.locator('button[type="submit"]')
    page.locator("#username").fill("loading-user")
    page.locator("#password").fill(PASSWORD)
    page.locator("#confirm_password").fill(PASSWORD)
    # Exercise the submit handler without navigating, so its pending state is observable.
    page.evaluate("""() => {
        const form = document.querySelector('form[data-standard-form]');
        form.dispatchEvent(new Event('submit', {bubbles:true, cancelable:true}));
    }""")
    expect(form).to_have_attribute("aria-busy", "true")
    expect(submit).to_be_disabled()
    expect(submit).to_contain_text("Creating account…")
    expect(submit.locator(".spinner")).to_have_count(1)
    expect(page.locator(".loading-status")).to_have_text("Creating account…")
    from tests.test_accessibility import scan

    failures = []
    scan(page, browser_app, failures)
    assert failures == [], failures
    page.evaluate("window.dispatchEvent(new Event('pageshow'))")
    expect(submit).to_be_enabled()
    expect(submit).to_have_text("Create account and continue")
    expect(page.locator(".loading-status")).to_be_hidden()

    register(page)
    page.goto("/privacy")
    page.locator("#export-password").fill(PASSWORD)
    with page.expect_download():
        page.get_by_role("button", name="Download my data (JSON)").click()
    expect(page.get_by_role("button", name="Download my data (JSON)")).to_be_enabled()
    expect(page.locator(".loading-status")).to_have_count(0)


def test_myanmar_language_switch_translates_auth_and_accessibility_labels(
    browser_app, browser_page
):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/login")
    page.locator("#ui-language").select_option("my")
    page.locator(".language-form button").click()
    expect(page.locator("html")).to_have_attribute("lang", "my")
    expect(page.get_by_role("heading", name="ပြန်လည်ကြိုဆိုပါသည်")).to_be_visible()
    expect(page.get_by_role("combobox", name="ဘာသာစကား")).to_have_value("my")
    page.get_by_role("button", name="စကားဝှက်ဖြင့် ဝင်မည်").click()
    expect(page.locator("#username-error")).to_have_text(
        "ဤအချက်ကို ဖြည့်ရန် လိုအပ်သည်။"
    )
    from tests.test_accessibility import scan

    failures = []
    scan(page, browser_app, failures)
    assert failures == [], failures
    page.goto("/privacy")
    expect(
        page.get_by_role("heading", name="ကိုယ်ရေးလုံခြုံမှုနှင့် မျက်နှာဒေတာ")
    ).to_be_visible()
    date = page.evaluate("FaceLogin.formatLocal('2026-09-29T10:00:00Z')")
    assert any(char in date for char in "၀၁၂၃၄၅၆၇၈၉"), date
    page.set_viewport_size({"width": 375, "height": 760})
    page.goto("/login")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_myanmar_history_uses_local_dates_and_translated_table(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    page.locator("#ui-language").select_option("my")
    page.locator(".language-form button").click()
    page.goto("/login-history")
    expect(page.get_by_role("heading", name="ဝင်ရောက်မှုမှတ်တမ်း")).to_be_visible()
    date = (
        page.locator("#history-content tbody tr").first.locator("td").first.inner_text()
    )
    assert any(char in date for char in "၀၁၂၃၄၅၆၇၈၉"), date
    assert "UTC" not in date


def test_myanmar_face_progress_translates_server_and_browser_text(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.locator("#ui-language").select_option("my")
    page.locator(".language-form button").click()
    page.locator("#btn-scan").click()
    expect(page.locator("#camera-instruction")).to_contain_text("ခေါင်း")
    expect(page.locator("#liveness-summary")).to_contain_text("လုပ်ဆောင်ချက်")
    expect(page.locator("#steps li").first).to_contain_text("အဆင့်")
    page.locator("#btn-stop").click()


def test_history_pagination_shows_skeleton_and_restores_on_back(
    browser_app, browser_page
):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    with browser_app.app.app_context():
        user = User.query.one()
        db.session.add_all(
            LoginLog(user_id=user.id, login_method="password", success=True)
            for _ in range(21)
        )
        db.session.commit()
    page.goto("/login-history")
    expect(page.locator("#history-content tbody tr")).to_have_count(20)
    expect(page.locator("#history-loading")).to_be_hidden()
    page.evaluate("""() => {
        const next = document.querySelector('[data-history-pagination] a:last-child');
        next.href = '#next-page-preview';
        next.click();
    }""")
    expect(page.locator("#history-content")).to_be_hidden()
    expect(page.locator("#history-loading")).to_be_visible()
    expect(page.locator("#history-loading").get_by_role("status")).to_have_text(
        "Loading sign-in history…"
    )
    expect(page.locator(".history-skeleton .skeleton-line")).to_have_count(5)
    from tests.test_accessibility import scan

    failures = []
    scan(page, browser_app, failures)
    assert failures == [], failures
    page.evaluate("window.dispatchEvent(new Event('pageshow'))")
    expect(page.locator("#history-content")).to_be_visible()
    expect(page.locator("#history-loading")).to_be_hidden()
    page.goto("/login-history")
    page.get_by_role("link", name="Next").click()
    page.wait_for_url("**/login-history?page=2")
    expect(page.locator("#history-content tbody tr")).to_have_count(2)


def test_passkey_delete_confirmation_is_inline_and_restores_focus(
    browser_app, browser_page
):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    with browser_app.app.app_context():
        user = User.query.one()
        db.session.add(
            PasskeyCredential(
                user_id=user.id,
                credential_id=b"accessibility-fixture",
                public_key=b"synthetic-public-key",
                rp_id="127.0.0.1",
                name="Test phone",
            )
        )
        db.session.commit()
    dialogs = []
    page.on("dialog", lambda dialog: dialogs.append(dialog.type))
    page.goto("/profile")
    button = page.get_by_role("button", name="Delete passkey Test phone")
    button.click()
    expect(button).to_have_attribute("aria-expanded", "true")
    password = page.locator('[id^="passkey-password-"]')
    expect(password).to_be_focused()
    from tests.test_accessibility import scan

    failures = []
    scan(page, browser_app, failures)
    assert failures == [], failures
    password.press("Escape")
    expect(button).to_be_focused()
    expect(button).to_have_attribute("aria-expanded", "false")
    button.click()
    password.fill("wrong-password")
    with page.expect_response("**/api/passkey/*/delete") as rejected:
        page.get_by_role("button", name="Delete this passkey").click()
    assert rejected.value.status == 401
    expect(page.locator("[data-passkey-delete-status]")).to_contain_text("incorrect")
    expect(password).to_be_focused()
    page.locator("[data-passkey-cancel]").click()
    expect(button).to_be_focused()
    assert dialogs == []
    button.click()
    password.fill(PASSWORD)
    with page.expect_response("**/api/passkey/*/delete") as deleted:
        page.get_by_role("button", name="Delete this passkey").click()
    assert deleted.value.status == 200
    expect(button).to_have_count(0)


def test_enrollment_consent_precedes_camera_permission(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    page.evaluate("""() => {
        window.cameraRequests = 0;
        navigator.mediaDevices.getUserMedia = () => {
            window.cameraRequests++;
            return Promise.reject(new DOMException('blocked', 'NotAllowedError'));
        };
    }""")
    page.locator("#btn-start").click()
    expect(page.locator("#capture-status")).to_contain_text("Confirm biometric storage")
    assert page.evaluate("window.cameraRequests") == 0
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator("#capture-status")).to_contain_text(
        "Camera permission was blocked"
    )
    assert page.evaluate("window.cameraRequests") == 1


@pytest.mark.parametrize("enrollment", [False, True])
def test_camera_preparation_has_visible_progress_and_clears_on_failure(
    browser_app, browser_page, enrollment
):
    from playwright.sync_api import expect

    page = browser_page
    if enrollment:
        register(page)
        page.locator("#biometric-consent").check()
    else:
        page.goto("/face/login")
    page.evaluate("""() => {
        FaceLogin.postJSON = () => new Promise(resolve => { window.finishPreparation = resolve; });
    }""")
    page.locator("#btn-start" if enrollment else "#btn-scan").click()
    expect(page.locator("#camera-overlay-title")).to_contain_text("Preparing")
    expect(page.locator("#camera-loading")).to_be_visible()
    status = page.locator("#capture-status" if enrollment else "#scan-status")
    expect(status).to_contain_text("Setting up your")
    expect(status.locator(".spinner")).to_have_count(1)
    from tests.test_accessibility import scan

    failures = []
    scan(page, browser_app, failures)
    assert failures == [], failures
    page.evaluate("""() => window.finishPreparation({ok:false,status:503,
        data:{code:'engine_unavailable',message:'private-server-detail'}})""")
    expect(page.locator("#camera-loading")).to_be_hidden()
    expect(status).to_contain_text("temporarily unavailable")
    expect(status).not_to_contain_text("private-server-detail")


def test_local_enrollment_guidance_is_advisory_and_does_not_upload(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    samples = []
    page.on(
        "request",
        lambda request: (
            samples.append(request.url)
            if request.url.endswith("/api/face/register")
            else None
        ),
    )
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator('[data-guidance="lighting"]')).not_to_contain_text(
        "Start the camera"
    )
    page.wait_for_timeout(1600)
    assert samples == []
    expect(page.locator("#btn-capture")).to_be_enabled()
    page.locator("#btn-capture").click()
    expect(page.locator("#sample-dots .filled")).to_have_count(1)
    expect(page.locator('[data-guidance="next"]')).to_contain_text(
        "Turn slightly to one side"
    )
    assert len(samples) == 1
    page.goto("/profile")


def test_local_metrics_and_framing_are_deterministic(browser_page):
    page = browser_page
    register(page)
    values = page.evaluate("""() => {
        const api = EnrollmentGuidance;
        const solid = value => new Uint8ClampedArray(Array.from({length:16}, () => [value,value,value,255]).flat());
        const dark = api.metrics(solid(10), 4, 4);
        const light = api.metrics(solid(240), 4, 4);
        const centered = api.framing([{boundingBox:{x:60,y:30,width:40,height:60}}],160,120,.18,.9);
        const far = api.framing([{boundingBox:{x:0,y:0,width:10,height:10}}],160,120,.18,.9);
        const close = api.framing([{boundingBox:{x:0,y:0,width:150,height:120}}],160,120,.18,.9);
        return {dark:dark.light, light:light.light, detail:dark.detail,
            same:api.difference(dark.signature,dark.signature), changed:api.difference(dark.signature,light.signature),
            centered,far,close,multiple:api.framing([],160,120,.18,.9)};
    }""")
    assert abs(values["dark"] - 10) < 0.01
    assert abs(values["light"] - 240) < 0.01
    assert values["detail"] == values["same"] == 0
    assert values["changed"] > 200
    assert "near the center" in values["centered"]["center"]
    assert "closer" in values["far"]["distance"]
    assert "toward the center" in values["far"]["center"]
    assert "farther" in values["close"]["distance"]
    assert "Not measured" in values["multiple"]["distance"]
    lifecycle = page.evaluate("""async () => {
        window.FaceDetector = class { detect() { return Promise.resolve([
            {boundingBox:{x:60,y:15,width:40,height:60}}
        ]); } };
        const root = document.querySelector('#enrollment-guidance');
        const preview = {srcObject:{},readyState:2,videoWidth:1280,videoHeight:720};
        const controller = new EnrollmentGuidance.Controller(preview,root);
        controller.context = {drawImage(){}, getImageData(x,y,w,h){
            return {data:new Uint8ClampedArray(w*h*4).fill(100)};
        }};
        controller.running = true;
        controller.tick();
        await new Promise(resolve => setTimeout(resolve,20));
        const shape = [controller.canvas.width,controller.canvas.height];
        const center = root.querySelector('[data-guidance="center"]').textContent;
        controller.accept(controller.latest,1);
        controller.stop();
        return {shape,center,cleared:controller.latest===null && controller.lastAccepted===null &&
            controller.canvas.width===0 && controller.faceCanvas.width===0 && !controller.running};
    }""")
    assert lifecycle["shape"] == [160, 90]
    assert "near the center" in lifecycle["center"]
    assert lifecycle["cleared"]


def test_guidance_failure_never_blocks_capture(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.add_init_script(
        "window.FaceDetector = class { detect() { return Promise.reject(new Error('private-detector-detail')); } }"
    )
    register(page)
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator('[data-guidance="distance"]')).to_contain_text(
        "Not measured locally"
    )
    expect(page.locator("#btn-capture")).to_be_enabled()
    page.locator("#btn-capture").click()
    expect(page.locator("#sample-dots .filled")).to_have_count(1)
    expect(page.locator("#enrollment-guidance")).not_to_contain_text(
        "private-detector-detail"
    )


def logout(page):
    page.get_by_role("navigation", name="Main").get_by_role(
        "button", name="Sign out", exact=True
    ).click()
    page.wait_for_url("**/login")


@pytest.mark.parametrize(
    "name,state,text",
    [
        ("NotAllowedError", "permission_denied", "permission was blocked"),
        ("NotFoundError", "unavailable", "No usable camera"),
        ("NotReadableError", "busy", "may be busy"),
        ("SecurityError", "policy", "organization policy"),
    ],
)
def test_camera_recovery_states_are_safe_and_retryable(browser_page, name, state, text):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate(
        """name => { navigator.mediaDevices.getUserMedia = () =>
        Promise.reject(new DOMException('private-device-detail', name)); }""",
        name,
    )
    page.locator("#btn-scan").click()
    expect(page.locator("#camera-help")).to_have_attribute("data-camera-state", state)
    expect(page.locator("[data-camera-message]")).to_contain_text(text)
    expect(page.locator("#scan-status")).not_to_contain_text("private-device-detail")
    expect(page.locator("#btn-scan")).to_be_enabled()
    assert page.locator("#camera").evaluate("video => video.srcObject === null")


@pytest.mark.parametrize(
    "capability,state",
    [("isSecureContext", "insecure"), ("isSupported", "unsupported")],
)
def test_camera_preflight_does_not_request_permission(browser_page, capability, state):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate(
        """capability => {
        window.mediaRequests=0;
        navigator.mediaDevices.getUserMedia=()=>{window.mediaRequests++;throw new Error('unexpected request');};
        CameraController.prototype[capability]=()=>false;
    }""",
        capability,
    )
    page.locator("#btn-scan").click()
    expect(page.locator("#camera-help")).to_have_attribute("data-camera-state", state)
    assert page.evaluate("window.mediaRequests") == 0
    expect(page.locator("#scan-status")).to_contain_text("camera access is optional")


def test_camera_browser_recovery_instructions(browser_page):
    page = browser_page
    page.goto("/face/login")
    result = page.evaluate(
        """() => ['Edg/100','Firefox/100','Chrome/100','Version/16 Safari/100','iPhone CriOS/100','Other']
        .map(agent=>cameraBrowserAdvice(agent))"""
    )
    for advice, expected in zip(
        result,
        ["Edge", "Firefox", "Chrome", "Safari on Mac", "iPhone", "site-permission"],
    ):
        assert expected in advice


def test_pending_camera_grant_is_discarded_after_stop(browser_page):
    page = browser_page
    page.goto("/face/login")
    result = page.evaluate("""async () => {
        let resolve,stops=0;
        navigator.mediaDevices.getUserMedia=()=>new Promise(done=>{resolve=done;});
        const camera=new CameraController(document.querySelector('#camera'));
        const pending=camera.start().catch(error=>error.cameraCode);
        await Promise.resolve();
        camera.stop();
        resolve({getTracks:()=>[{stop(){stops++;}}]});
        const code=await pending;
        return {code,stops,running:camera.isRunning(),video:camera.video.srcObject};
    }""")
    assert result == {"code": "cancelled", "stops": 1, "running": False, "video": None}


def test_liveness_progress_current_completed_and_waiting(browser_app, browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate("""() => {
        let calls=0;
        FaceLogin.postJSON = url => Promise.resolve({ok:true,status:200,data:{liveness:true,
            passed:url !== '/api/face/login/challenge',state:{total:3,
                step:url === '/api/face/login/challenge' ? 0 : 1,complete:false,
                seconds_left:30, instruction:url === '/api/face/login/challenge' ?
                    'Turn LEFT.' : 'Turn RIGHT.',hint:'Keep both eyes visible.'}}});
    }""")
    page.locator("#btn-scan").click()
    expect(page.locator("#steps li")).to_have_count(3)
    expect(page.locator("#steps li").nth(0)).to_have_text("Step 1: Completed")
    expect(page.locator("#steps li").nth(1)).to_have_attribute("aria-current", "step")
    expect(page.locator("#steps li").nth(2)).to_have_text("Step 3: Waiting")
    expect(page.locator("#liveness-summary")).to_contain_text(
        "1 of 3 actions completed. Current action 2: Turn RIGHT."
    )
    expect(page.locator("#scan-countdown")).to_contain_text("Time remaining:")
    from tests.test_accessibility import scan

    failures = []
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
        # Let Chromium commit the media change before axe reads computed colors.
        page.wait_for_timeout(300)
        scan(page, browser_app, failures)
    if failures:
        pytest.fail(json.dumps(failures, indent=2), pytrace=False)
    page.locator("#btn-stop").click()
    expect(page.locator("#scan-countdown")).to_be_hidden()
    expect(page.locator("#liveness-summary")).to_contain_text("Camera stopped")
    expect(page.locator("#steps [aria-current]")).to_have_count(0)
    expect(page.locator("#steps li").nth(1)).to_have_text("Step 2: Stopped")


def test_liveness_timeout_stops_hung_frame_and_ignores_late_response(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate("""() => {
        FaceLogin.postJSON = url => url === '/api/face/login/challenge' ?
            Promise.resolve({ok:true,status:200,data:{liveness:true,
                state:{total:1,step:0,complete:false,seconds_left:1,instruction:'Look straight.'}}}) :
            new Promise(resolve => { window.finishOldFrame = resolve; });
    }""")
    page.locator("#btn-scan").click()
    expect(page.locator("#fail-box")).to_be_visible()
    expect(page.locator("#scan-status")).to_contain_text("timed out")
    expect(page.get_by_role("link", name="Try face recognition again")).to_be_visible()
    assert page.locator("#camera").evaluate("video => video.srcObject === null")
    page.evaluate(
        "window.finishOldFrame({ok:true,status:200,data:{state:{total:1,step:1,complete:true}}})"
    )
    expect(page.locator("#liveness-summary")).to_contain_text("Scan stopped")
    expect(page.locator("#scan-countdown")).to_be_hidden()


def test_disabled_liveness_is_not_claimed_as_a_pass(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate(
        """() => { FaceLogin.postJSON = () => Promise.resolve({ok:true,status:200,
        data:{liveness:false,state:{total:1,step:0,complete:false,instruction:'Look straight.'}}}); }"""
    )
    page.locator("#btn-scan").click()
    expect(page.locator("#liveness-summary")).to_contain_text("disabled on this site")
    expect(page.locator("#steps li")).to_have_count(0)
    page.locator("#btn-stop").click()


def test_security_overview_navigation_and_current_session(browser_page):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    page.get_by_role("navigation", name="Main").get_by_role(
        "link", name="Security", exact=True
    ).click()
    expect(
        page.get_by_role("heading", name="Account security", exact=True)
    ).to_be_visible()
    expect(page.get_by_text("Current session", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="Security", exact=True)).to_have_attribute(
        "aria-current", "page"
    )
    page.get_by_role("link", name="Manage all sessions").click()
    page.wait_for_url("**/sessions")
    page.goto("/security")
    page.get_by_role("link", name="Add a passkey", exact=True).click()
    page.wait_for_url("**/profile#passkey-profile")
    expect(page.locator("#btn-passkey-register")).to_be_visible()


@pytest.mark.parametrize("enrollment", [False, True])
def test_camera_denial_has_recovery_not_identity_failure(browser_page, enrollment):
    from playwright.sync_api import expect

    page = browser_page
    if enrollment:
        register(page)
    else:
        page.goto("/face/login")
    page.evaluate(
        """() => { navigator.mediaDevices.getUserMedia = () =>
            Promise.reject(new DOMException('private-camera-detail', 'NotAllowedError')); }"""
    )
    if enrollment:
        page.locator("#biometric-consent").check()
    page.locator("#btn-start" if enrollment else "#btn-scan").click()
    status = page.locator("#capture-status" if enrollment else "#scan-status")
    expect(status).to_contain_text("Allow camera access for this site")
    expect(status).to_contain_text("registered passkey")
    expect(status).not_to_contain_text("private-camera-detail")
    assert page.locator("#camera").evaluate("video => video.srcObject === null")
    if not enrollment:
        expect(page.locator("#face-failure-title")).to_have_text(
            "Face sign-in could not finish."
        )
        expect(
            page.get_by_role("link", name="Other sign-in options, including passkeys")
        ).to_be_visible()


@pytest.mark.parametrize("code", ["engine_unavailable", "database_unavailable"])
def test_face_service_error_stops_frame_loop(browser_page, code):
    from playwright.sync_api import expect

    page = browser_page
    page.goto("/face/login")
    page.evaluate(
        """code => {
            const original = FaceLogin.postJSON;
            window.failureCalls = 0;
            FaceLogin.postJSON = (url, body) => {
                if (url === '/api/face/login') {
                    window.failureCalls++;
                    return Promise.resolve({ok:false, status:503,
                        data:{code:code, message:'private-server-detail'}});
                }
                return original(url, body);
            };
        }""",
        code,
    )
    page.locator("#btn-scan").click()
    expect(page.locator("#fail-box")).to_be_visible()
    expect(page.locator("#scan-status")).to_contain_text("temporarily unavailable")
    expect(page.locator("#scan-status")).not_to_contain_text("private-server-detail")
    expect(page.locator("#face-failure-title")).to_have_text(
        "Face sign-in could not finish."
    )
    assert page.locator("#camera").evaluate("video => video.srcObject === null")
    page.wait_for_timeout(1000)
    assert page.evaluate("window.failureCalls") == 1


@pytest.mark.parametrize("code", ["engine_unavailable", "database_unavailable"])
def test_enrollment_service_failure_releases_camera(browser_page, code):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator("#btn-capture")).to_be_visible()
    page.evaluate(
        """code => { FaceLogin.postJSON = () => Promise.resolve({ok:false,
            status:503, data:{code:code, message:'private-server-detail'}}); }""",
        code,
    )
    page.locator("#btn-capture").click()
    expect(page.locator("#capture-status")).to_contain_text("temporarily unavailable")
    expect(page.locator("#capture-status")).not_to_contain_text("private-server-detail")
    expect(page.locator("#btn-start")).to_be_visible()
    expect(page.locator("#btn-finish")).to_be_disabled()
    assert page.locator("#camera").evaluate("video => video.srcObject === null")


def test_registration_password_camera_face_login_deletion_and_logout(
    browser_app, browser_page
):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    with browser_app.app.app_context():
        user = User.query.one()
        assert user.check_password(PASSWORD)
        assert SessionRecord.query.filter_by(is_revoked=False).count() == 1
    logout(page)
    page.locator("#username").fill("browser-user")
    page.locator("#password").fill(PASSWORD)
    page.locator('form[action="/login"] button[type="submit"]').click()
    page.wait_for_url("**/dashboard")
    page.goto("/face/register")
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator("#btn-capture")).to_be_visible()
    assert page.locator("#camera").evaluate("video => video.videoWidth > 0")
    for captured in range(1, 4):
        with page.expect_response(
            lambda response: response.url.endswith("/api/face/register")
            and response.request.method == "POST"
        ) as response:
            page.locator("#btn-capture").click()
        assert response.value.status == 200
        assert response.value.json()["progress"]["captured"] == captured
        expect(page.locator("#sample-dots .filled")).to_have_count(captured)
    page.locator("#btn-finish").click()
    page.wait_for_url("**/dashboard")
    with browser_app.app.app_context():
        assert FaceData.query.filter_by(is_active=True).count() == 3
        assert FaceData.query.filter_by(is_active=False).count() == 0
    logout(page)
    page.goto("/face/login")
    page.locator("#btn-scan").click()
    page.wait_for_url("**/dashboard")
    with browser_app.app.app_context():
        assert LoginLog.query.filter_by(login_method="face", success=True).count() == 1
        assert SessionRecord.query.filter_by(is_revoked=False).count() == 1
    page.goto("/profile")
    page.locator("#btn-delete-face").click()
    page.locator("#delete-password").fill("WrongPass!1")
    with page.expect_response("**/api/face/delete") as rejected:
        page.locator('#delete-face-form button[type="submit"]').click()
    assert rejected.value.status == 403
    with browser_app.app.app_context():
        assert FaceData.query.count() == 3
    page.locator("#delete-password").fill(PASSWORD)
    with page.expect_response("**/api/face/delete") as deleted:
        page.locator('#delete-face-form button[type="submit"]').click()
    assert deleted.value.status == 200
    expect(page.locator("#face-status")).to_contain_text("permanently deleted")
    with browser_app.app.app_context():
        assert FaceData.query.count() == 0
    # Wait for the UI's scheduled reload before interacting with the next form.
    expect(page.locator("#btn-delete-face")).to_have_count(0)
    logout(page)
    page.goto("/dashboard")
    page.wait_for_url("**/login?**")
    with browser_app.app.app_context():
        assert SessionRecord.query.filter_by(is_revoked=False).count() == 0
    assert browser_app.detector.calls >= 4


def test_browser_enforces_csrf_and_rejects_wrong_password(browser_app, browser_page):
    from playwright.sync_api import expect

    page = browser_page
    register(page)
    logout(page)
    page.locator("#username").fill("browser-user")
    page.locator("#password").fill("WrongPass!1")
    with page.expect_response(
        lambda response: response.url.endswith("/login")
        and response.request.method == "POST"
    ) as denied:
        page.locator('form[action="/login"] button[type="submit"]').click()
    assert denied.value.status == 401
    expect(page.locator("#password")).to_have_value("")
    # A real same-origin fetch without the CSRF header must be denied.
    result = page.evaluate("""async () => {
        const response = await fetch('/api/face/login/challenge', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'
        });
        return {status: response.status, body: await response.json()};
    }""")
    assert result["status"] == 400 and result["body"]["code"] == "csrf_error"
    with browser_app.app.app_context():
        assert User.query.count() == 1 and FaceData.query.count() == 0
        assert SessionRecord.query.filter_by(is_revoked=False).count() == 0
