"""Local axe scans in real Chromium; no rule exclusions or remote page scans."""

from pathlib import Path

import pytest

# Import pytest fixtures explicitly; no production-only test routes are added.
from tests.test_browser_e2e import (
    browser_app as browser_app,
    browser_page as browser_page,
    register,
)

pytestmark = pytest.mark.browser_e2e
AXE = (
    Path(__file__).parent / "browser_tools" / "node_modules" / "axe-core" / "axe.min.js"
)


def scan(page, app, failures):
    assert AXE.is_file(), "Install axe with npm ci --prefix tests/browser_tools"
    source = app.url + "/__test__/axe.min.js"
    page.context.route(
        source,
        lambda route: route.fulfill(
            path=str(AXE), content_type="application/javascript"
        ),
    )
    # A same-origin test resource respects the app's CSP; no bypass_csp flag.
    page.add_script_tag(url=source)
    result = page.evaluate("""async () => {
        await document.fonts.ready;
        const result = await axe.run(document, {
            runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a',
                'wcag21aa', 'wcag22aa', 'best-practice']}
        });
        const summarize = items => items.map(item => ({id: item.id,
            impact: item.impact, help: item.help, helpUrl: item.helpUrl,
            nodes: item.nodes.map(node => ({target: node.target,
                failureSummary: node.failureSummary}))}));
        return {version: result.testEngine.version, passes: result.passes.length,
            violations: summarize(result.violations), incomplete: summarize(result.incomplete)};
    }""")
    assert result["version"] == "4.13.0"
    assert result["passes"] > 0, "axe did not execute applicable checks"
    # Incomplete results are visible, not silently counted as passes.
    if result["incomplete"]:
        print("Manual accessibility review:", page.url, result["incomplete"])
    if result["violations"]:
        failures.append({"page": page.url, "violations": result["violations"]})


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_public_authentication_privacy_and_error_pages(
    browser_app, browser_page, scheme
):
    failures = []
    page = browser_page
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    for path, status in [
        ("/login", 200),
        ("/register", 200),
        ("/face/login", 200),
        ("/privacy", 200),
        ("/missing-accessibility-page", 404),
    ]:
        response = page.goto(path)
        assert response.status == status
        scan(page, browser_app, failures)
    assert failures == [], f"Accessibility violations: {failures}"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_authenticated_dashboard_profile_history_and_error_pages(
    browser_app, browser_page, scheme
):
    from playwright.sync_api import expect

    page = browser_page
    failures = []
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    register(page)
    scan(
        page, browser_app, failures
    )  # Initial face enrollment, before camera activation.
    page.locator("#biometric-consent").check()
    page.locator("#btn-start").click()
    expect(page.locator("#btn-capture")).to_be_visible()
    scan(page, browser_app, failures)  # Active camera controls/status.
    for captured in range(1, 4):
        page.locator("#btn-capture").click()
        expect(page.locator("#sample-dots .filled")).to_have_count(captured)
    page.locator("#btn-finish").click()
    page.wait_for_url("**/dashboard")
    for path, status in [
        ("/dashboard", 200),
        ("/security", 200),
        ("/profile", 200),
        ("/login-history", 200),
        ("/sessions", 200),
        ("/privacy", 200),
        ("/diagnostics", 403),
    ]:
        response = page.goto(path)
        assert response.status == status
        scan(page, browser_app, failures)
    page.goto("/profile")
    page.locator("#btn-delete-face").click()
    expect(page.locator("#delete-face-form")).to_be_visible()
    scan(page, browser_app, failures)
    assert failures == [], f"Accessibility violations: {failures}"
