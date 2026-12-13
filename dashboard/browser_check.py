"""Opt-in cross-browser regression checks against a private synthetic dashboard."""

import csv
import re
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


@contextmanager
def demo_server():
    # Reserve an ephemeral loopback port and pass the socket directly to the child.
    # Give it no live configuration, even if the caller has exported credentials.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        with subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--fd", str(sock.fileno()), "--log-level", "warning"],
            cwd=Path(__file__).parent, pass_fds=(sock.fileno(),), env={"DASHBOARD_DEMO": "1"},
        ) as server:
            try:
                yield f"http://127.0.0.1:{sock.getsockname()[1]}/"
            finally:
                server.terminate()


def check_layout(page, tab, content):
    expect(page.locator(f"#nav-{tab}")).to_have_attribute("aria-selected", "true")
    panel = page.locator(f"#tab-{tab}")
    expect(panel.locator(content).first).to_be_visible()
    expect(panel).not_to_have_attribute("aria-busy", "true")
    expect(page.locator("#load-state")).to_be_empty()
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if overflow > 0:
        raise AssertionError(f"{page.url} overflows by {overflow}px at {page.viewport_size}")


def sweep(page, url):
    page.goto(url)
    expect(page.locator("#demo-banner")).to_be_visible()
    page.locator("#auto").uncheck()
    check_layout(page, "health", ".incident-list time")
    expect(page.locator(".health-summary")).to_contain_text("9 / 9")
    expect(page.locator(".health-summary")).to_contain_text("1 failing · 2 warning")
    expect(page.locator(".incident-list")).to_contain_text("Langfuse metrics and traces")
    for tab, content in (("trends", ".chart svg"), ("flows", ".row-action"),
                         ("findings", ".row-action"), ("eval", ".matrix"), ("raw", ".row-action")):
        page.locator(f"#nav-{tab}").click()
        check_layout(page, tab, content)
        if tab == "eval":
            pending = page.locator("#tab-eval tr").filter(has_text="Pending review").first
            pending.locator(".row-action").press("Enter")
            expect(page.locator("#drawer-body")).to_contain_text("Pending review.")
            expect(page.locator("#drawer-body")).not_to_contain_text("Missed ")
            page.keyboard.press("Escape")
            expect(page.locator("#drawer")).to_be_hidden()
    for source in ("traces", "tables", "qdrant", "sql"):
        button = page.locator(f'[data-raw="{source}"]')
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        check_layout(page, "raw", "textarea" if source == "sql" else ".row-action")


@contextmanager
def delayed_response(page, path):
    # Hold a real demo response until the user has moved on. Observe cancellation
    # in the page because the engines report aborted network requests differently.
    page.evaluate("""path => {
        const original = window.fetch;
        window.fetch = async (input, options) => {
            if (!input.startsWith(path)) return original(input, options);
            window.fetch = original;
            const response = await original(input, options);
            await new Promise(resolve => {
                document.documentElement.dataset.held = path;
                window.releaseResponse = () => {
                    delete document.documentElement.dataset.held;
                    delete window.releaseResponse;
                    resolve();
                    return options.signal.aborted;
                };
            });
            return response;
        };
    }""", path)
    yield lambda: expect(page.locator("html")).to_have_attribute("data-held", path)
    if not page.evaluate("window.releaseResponse()"):
        raise AssertionError(f"Obsolete {path} request was not cancelled")


def check_trends(page, url):
    page.locator("#nav-health").click()
    page.locator("#nav-health").press("ArrowRight")
    expect(page.locator("#nav-trends")).to_be_focused()
    page.keyboard.press("Enter")
    panel = page.locator("#tab-trends")
    expect(panel.locator(".lede time")).to_have_count(2)
    expect(panel.locator(".lede")).to_contain_text("UTC")
    expect(panel.get_by_text("Highest model p95 by route", exact=True)).to_be_visible()
    hits = panel.locator('.chart .hit[tabindex="0"]')
    expect(hits).to_have_count(6)
    hits.first.focus()
    tip = page.locator("#tooltip .tt-title")
    before = tip.inner_text()
    page.keyboard.press("ArrowLeft")
    expect(tip).not_to_have_text(before)
    page.keyboard.press("Escape")
    expect(page.locator("#tooltip")).to_be_hidden()
    panel.get_by_role("button", name="Table for Spend by route").click()
    expect(panel.locator("tbody tr")).to_have_count(7)
    page.go_back()
    expect(page.locator("#tab-health")).to_be_visible()
    page.go_forward()
    for period, buckets in (("24h", 24), ("30d", 30), ("90d", 13), ("7d", 7)):
        page.locator(f'label[for="range-{period}"]').click()
        expect(panel.locator(".chart").first.locator(".hit")).to_have_count(buckets)

    with delayed_response(page, "/api/trends?range=30d") as wait_until_held:
        page.locator('label[for="range-30d"]').click()
        wait_until_held()
        page.locator('label[for="range-7d"]').click()
        check_layout(page, "trends", ".chart svg")
    expect(panel.locator(".chart").first.locator(".hit")).to_have_count(7)

    def unavailable(route):
        data = route.fetch().json()
        data["notes"] = ["Langfuse metrics unavailable"]
        route.fulfill(json=data)

    page.route(url + "api/trends?range=7d", unavailable, times=1)
    page.locator("#refresh").click()
    expect(panel.locator(".tiles")).to_contain_text("Usage data unavailable")
    values = panel.locator(".tile .value")
    expect(values.first).to_have_text("—")
    expect(values.nth(5)).to_have_text(re.compile(r"[\d,]+"))


def check_retry(page, url):
    # Drop the snapshots from the layout sweep before testing an initial load.
    page.reload()
    check_layout(page, "trends", ".chart svg")
    page.locator("#auto").uncheck()
    # An unreadable response exercises both retry paths without hiding console errors.
    page.route(url + "api/flows?range=7d", lambda route: route.fulfill(body="invalid"), times=1)
    page.locator("#nav-flows").click()
    alert = page.get_by_role("alert")
    retry = page.get_by_role("button", name="Retry")
    expect(alert).to_contain_text("Could not load this view")
    retry.click()
    check_layout(page, "flows", ".row-action")
    page.route(url + "api/flows?range=7d", lambda route: route.fulfill(body="invalid"), times=1)
    page.locator("#refresh").click()
    expect(alert).to_contain_text("Refresh failed")
    expect(page.locator("#tab-flows .row-action").first).to_be_visible()
    retry.click()
    check_layout(page, "flows", ".row-action")


def check_findings(page):
    page.locator("#nav-findings").click()
    panel = page.locator("#tab-findings")
    search = panel.get_by_role("searchbox")
    export = panel.get_by_role("button", name="Export CSV")
    count = panel.locator(".result-count")
    search.fill("no-such-verdict")
    expect(count).to_have_text("0 matching verdicts")
    expect(export).to_be_disabled()
    search.fill("GET")
    review = panel.locator('[data-filter="review"]')
    review.press("Enter")
    expect(count).to_have_text(re.compile(r"[\d,]+ matching verdicts"))
    expect(review).to_be_focused()
    total = int(count.inner_text().split()[0].replace(",", ""))
    rows = panel.locator(".row-action")
    expect(rows).to_have_count(50)
    panel.get_by_role("button", name="Next").click()
    expect(panel.locator(".pager")).to_contain_text("51–")
    with page.expect_download() as download:
        export.click()
    with download.value.path().open(encoding="utf-8", newline="") as file:
        records = list(csv.DictReader(file))
    if len(records) != total or len({row["id"] for row in records}) != total or any(
        row["label"] != "needs_review" or row["method"] != "GET" for row in records
    ):
        raise AssertionError("CSV does not match the filtered review queue")
    panel.get_by_role("button", name="Previous").click()
    expect(panel.locator(".pager")).to_contain_text("1–50")
    rows.first.press("Enter")
    expect(page.locator("#drawer-close")).to_be_focused()
    expect(page.locator("#drawer-body")).to_contain_text("Human review")
    page.keyboard.press("Escape")
    expect(rows.first).to_be_focused()
    with delayed_response(page, "/api/run/") as wait_until_held:
        rows.first.press("Enter")
        page.get_by_role("button", name="Open run").click()
        wait_until_held()
        page.keyboard.press("Escape")
        expect(rows.first).to_be_focused()
    expect(page.locator("#drawer")).to_be_hidden()
    rows.first.press("Enter")
    page.get_by_role("button", name="Open run").click()
    expect(page.locator("#drawer-body")).to_contain_text("Spend by step")
    title = page.locator("#drawer-title").inner_text()
    expect(page).to_have_url(re.compile(r"[?&]run="))
    page.reload()
    expect(page.locator("#drawer-title")).to_have_text(title)
    expect(page.locator("#drawer-body")).to_contain_text("Spend by step")
    page.keyboard.press("Escape")
    expect(page.locator("#drawer")).to_be_hidden()
    expect(page).not_to_have_url(re.compile(r"[?&]run="))


def check_touch(page):
    page.locator("#nav-findings").tap()
    panel = page.locator("#tab-findings")
    review = panel.locator('[data-filter="review"]')
    review.tap()
    expect(panel.get_by_role("heading", name="Review queue")).to_be_visible()
    rows = panel.locator(".row-action")
    expect(rows.first).to_have_accessible_name(re.compile(r"View verdict \S+ · \w+ /"))
    labels = rows.all_text_contents()
    if len(labels) != len(set(labels)):
        raise AssertionError("Verdict buttons must have distinct names")
    rows.first.tap()
    close = page.locator("#drawer-close")
    expect(close).to_have_accessible_name(re.compile("Close Verdict "))
    for target in (review, rows.first, close, panel.get_by_role("searchbox"), page.locator('label[for="range-7d"]')):
        box = target.bounding_box()
        if not box or round(min(box["width"], box["height"]), 2) < 44:
            raise AssertionError(f"Small touch target {target}: {box}")
    close.tap()
    expect(page.locator("#drawer")).to_be_hidden()
    check_layout(page, "findings", ".row-action")


def check_browser(engine, url):
    errors = []

    def restrict(route):
        request = route.request
        if request.method == "GET" and request.url.startswith(url):
            route.continue_()
        else:
            errors.append(f"Unexpected request: {request.method} {request.url}")
            route.abort()

    with engine.launch() as browser:
        print(engine.name, browser.version, flush=True)
        for width, theme in ((320, "light"), (390, "dark"), (1440, "light")):
            with browser.new_context(viewport={"width": width, "height": 900}, color_scheme=theme,
                                     has_touch=width < 760, locale="en-US", service_workers="block") as context:
                context.route("**/*", restrict)
                page = context.new_page()
                page.set_default_timeout(8000)
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                sweep(page, url)
                if width == 1440:
                    check_trends(page, url)
                    check_retry(page, url)
                    check_findings(page)
                else:
                    check_touch(page)
            if errors:
                raise AssertionError(errors)
            print(f"  {width}px {theme} passed", flush=True)


if __name__ == "__main__":
    with demo_server() as url, sync_playwright() as playwright:
        for engine in (playwright.chromium, playwright.firefox, playwright.webkit):
            check_browser(engine, url)
