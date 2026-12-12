"""
K² FRS — Playwright End-to-End Suite for Next.js Admin Console.
Executes browser automation against the standalone/production Next.js build.
Validates DOM structure, navigation, accessibility, responsive viewports,
and the non-negotiable domain invariant displays (denominator N/A, biometric redaction).
"""

from base64 import b32decode
import os
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
import pytest
from cryptography.fernet import Fernet
from playwright.sync_api import sync_playwright, Page, Browser
from app.services.mfa_service import totp_at_step

ADMIN_CONSOLE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "apps", "admin_console"))
TEST_PORT = 3099
BASE_URL = f"http://localhost:{TEST_PORT}"

pytestmark = pytest.mark.playwright


@pytest.fixture(scope="session")
def admin_server(live_backend_port):
    """Starts the Next.js production server on TEST_PORT for the duration of the test session."""
    node_bin = "node"
    next_cli = os.path.join("node_modules", "next", "dist", "bin", "next")

    with tempfile.TemporaryFile(mode="w+b") as server_log:
        proc = subprocess.Popen(
            [node_bin, next_cli, "start", "--hostname", "127.0.0.1", "-p", str(TEST_PORT)],
            cwd=ADMIN_CONSOLE_DIR,
            env={**os.environ, "BACKEND_INTERNAL_URL": f"http://127.0.0.1:{live_backend_port}"},
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 20
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(f"{BASE_URL}/", timeout=2) as resp:
                        if resp.status == 200:
                            break
                except OSError:
                    time.sleep(0.5)
            else:
                server_log.seek(0)
                pytest.fail(f"Next.js server startup failed: {server_log.read().decode(errors='replace')}")

            yield BASE_URL
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@pytest.fixture(scope="session")
def playwright_instance():
    """Initializes Playwright instance."""
    p = sync_playwright().start()
    yield p
    p.stop()


@pytest.fixture(scope="session")
def browser(playwright_instance) -> Browser:
    """Launches headless Chromium browser."""
    b = playwright_instance.chromium.launch(headless=True)
    yield b
    b.close()


@pytest.fixture
def page(browser: Browser) -> Page:
    """Provides an authenticated admin browser tab/page for administrative console tests."""
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.add_init_script("""
        window.localStorage.setItem('kucet_frs_auth_user', JSON.stringify({
            user_id: 'USR-PRINCIPAL-FIXTURE',
            email: 'principal@example.test',
            role: 'SUPER_ADMIN'
        }));
    """)
    p = context.new_page()
    yield p
    context.close()


def test_e2e_dashboard_layout_and_navigation(admin_server, page: Page):
    """Dashboard loads with branding, navigation sidebar, and system readiness indicator."""
    page.goto(f"{admin_server}/")
    assert "FRS" in page.title() or "KUCET" in page.content()

    # Verify header branding
    header = page.locator("header")
    assert header.is_visible()
    assert "Kakatiya University" in page.content()

    # Verify accessibility skip-to-content anchor
    skip_link = page.locator('a[href="#main-content"]')
    assert skip_link.count() >= 1

    # Verify main navigation links exist in the sidebar
    assert page.locator('a[href="/students"]').count() >= 1
    assert page.locator('a[href="/reports/attendance"]').count() >= 1
    assert page.locator('a[href="/audit/logs"]').count() >= 1
    assert page.locator('a[href="/governance"]').count() >= 1
    assert page.locator('a[href="/system/readiness"]').count() >= 1


def test_e2e_student_directory_page(admin_server, page: Page):
    """Student directory displays tabular registry with DPDP consent tracking."""
    page.goto(f"{admin_server}/students")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Student Directory" in content or "Student Registry" in content
    # Verify table headers
    assert "Roll Number" in content or "Student Name" in content or "Aarav" in content


def test_e2e_academic_structure_page(admin_server, page: Page):
    """Academic structure view renders departments and semester terms."""
    page.goto(f"{admin_server}/academic/structure")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Structure" in content or "Department" in content


def test_e2e_academic_offerings_page(admin_server, page: Page):
    """Academic offerings view renders subject allocations."""
    page.goto(f"{admin_server}/academic/offerings")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Offerings" in content or "Subject" in content


def test_e2e_joint_groups_page(admin_server, page: Page):
    """Joint groups view displays merged cross-cohort class configurations."""
    page.goto(f"{admin_server}/academic/joint-groups")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Joint" in content or "Group" in content


def test_e2e_roster_preview_page(admin_server, page: Page):
    """Roster preview displays frozen snapshot validation interface."""
    page.goto(f"{admin_server}/roster-preview")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Roster" in content or "Freeze" in content or "Snapshot" in content


def test_e2e_attendance_reports_denominator_guardrail(admin_server, page: Page):
    """Official attendance report page emphasizes the conducted-unit denominator rule."""
    page.goto(f"{admin_server}/reports/attendance")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Attendance" in content
    # Denominator invariant must be referenced or present in table/legend
    assert "Conducted" in content or "Denominator" in content or "N/A" in content


def test_e2e_audit_logs_privacy_redaction(admin_server, page: Page):
    """Audit ledger browser verifies that biometric vector representations are redacted."""
    page.goto(f"{admin_server}/audit/logs")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Audit" in content or "Ledger" in content
    # Ensure raw biometric vector representations never appear in DOM
    assert "embedding_vector" not in content
    assert "facial_crop_binary" not in content


def test_e2e_system_readiness_page(admin_server, page: Page):
    """System readiness monitors database connectivity and vision model approval."""
    page.goto(f"{admin_server}/system/readiness")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Readiness" in content or "System" in content or "Hardware" in content


def test_e2e_governance_and_privacy_page(admin_server, page: Page):
    """Governance page renders compliance metrics, ephemeral purging controls, and consent register."""
    page.goto(f"{admin_server}/governance")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Data Governance" in content or "Biometric Privacy" in content
    assert "Ephemeral Raw Image Purge" in content
    assert "Student Biometric Consent" in content
    assert "Cryptographic Receipt" in content
    assert "Non-Biometric Alternative" in content


def test_e2e_controlled_pilot_dashboard_page(admin_server, page: Page):
    """Controlled Pilot page displays cohort cards, TAR/FAR metrics, 14-day log, and Gate G7 matrix."""
    page.goto(f"{admin_server}/pilot")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "Controlled Classroom Pilot Dashboard" in content
    assert "Subject Offerings" in content
    assert "CS401: Distributed Systems" in content or "No active subject offerings" in content
    assert "True Accept Rate" in content
    assert "False Accept Rate" in content
    assert "14-Day Pilot Session Schedule" in content
    assert "Gate G7" in content


def test_e2e_404_not_found_recovery(admin_server, page: Page):
    """Visiting an unmapped route renders a friendly 404 boundary with navigation recovery."""
    page.goto(f"{admin_server}/non-existent-sample-route")
    page.wait_for_load_state("networkidle")

    content = page.content()
    assert "404" in content or "Not Found" in content

    # Check recovery link back to home
    return_link = page.locator('a[href="/"]')
    assert return_link.count() >= 1


def test_e2e_responsive_mobile_viewport(admin_server, browser: Browser):
    """Admin console adapts cleanly to mobile viewport (375x667) without horizontal layout breaks."""
    context = browser.new_context(viewport={"width": 375, "height": 667})
    mobile_page = context.new_page()

    mobile_page.goto(f"{admin_server}/")
    mobile_page.wait_for_load_state("networkidle")

    # Document body must be rendered and visible
    body = mobile_page.locator("body")
    assert body.is_visible()

    # Check that main content container fits within viewport width
    box = mobile_page.locator("main").bounding_box()
    if box:
        assert box["width"] <= 380  # Fits within mobile width bounds

    context.close()


def test_e2e_login_screen_and_credential_entry(admin_server, page: Page):
    """Login view renders institutional branding, hidden sidebars, and secure credential entry."""
    page.goto(f"{admin_server}/login")
    page.wait_for_load_state("networkidle")

    # Verify institutional branding
    content = page.content()
    assert "FRS Admin Console" in content
    assert "Kakatiya University" in content
    assert "Sign In to Admin Console" in content

    # Sidebar and top header must be hidden on the clean login screen
    assert page.locator("aside").count() == 0
    assert page.locator("header").count() == 0

    # Verify input fields
    email_input = page.locator('input[type="email"]')
    assert email_input.is_visible()
    password_input = page.locator('input[type="password"]')
    assert password_input.is_visible()

    # Verify manual entry of institutional credentials (demo buttons removed for production hardening)
    email_input.fill("principal.kucet@gmail.com")
    password_input.fill("KucetFaculty@2026")
    assert email_input.input_value() == "principal.kucet@gmail.com"
    assert password_input.input_value() == "KucetFaculty@2026"


def test_e2e_governance_data_status_banner(admin_server, page: Page):
    """Governance page clearly displays the authoritative or offline status banner."""
    page.goto(f"{admin_server}/governance")
    page.wait_for_load_state("networkidle")

    content = page.content()
    # Must indicate either live postgres or offline preview mode cleanly
    assert "Live Control Plane Connected" in content or "Offline Preview Mode" in content


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def live_backend_port():
    return _find_free_port()


def test_e2e_real_fastapi_auth_login_and_students_navigation(admin_server, browser: Browser, live_backend_port):
    """
    Executes true browser authentication through /login against a live local FastAPI backend
    behind a same-origin /api/v1 reverse proxy without mocking browser localStorage tokens.
    """
    backend_port = live_backend_port
    proxy_port = _find_free_port()
    _, db_path = tempfile.mkstemp(prefix="k2_pw_e2e_", suffix=".db")
    backend_proc = None
    proxy_server = None

    try:
        db_url = f"sqlite:///{db_path.replace(os.sep, '/')}"
        env = os.environ.copy()
        env["ENVIRONMENT"] = "test"
        env["DATABASE_URL"] = db_url
        env["SECRET_KEY"] = "playwright_local_e2e_secret_key_min_32_bytes_len"
        env["AUTH_MFA_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")

        # Seed isolated SQLite DB via Alembic/metadata + institutional seeder
        seed_script = (
            "from app.core.database import Base, build_engine; "
            "from sqlalchemy.orm import sessionmaker; "
            "import app.domain.models; "
            "from app.seeds.kucet_seed import seed_kucet_institutional_data; "
            f"eng = build_engine('{db_url}'); "
            "Base.metadata.create_all(bind=eng); "
            "S = sessionmaker(bind=eng); "
            "db = S(); seed_kucet_institutional_data(db); db.commit(); db.close()"
        )
        backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        subprocess.run(
            ["python", "-c", seed_script],
            cwd=backend_dir,
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

        backend_proc = subprocess.Popen(
            [
                "python", "-m", "uvicorn",
                "app.main:create_application", "--factory",
                "--host", "127.0.0.1", "--port", str(backend_port),
            ],
            cwd=backend_dir,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # Wait for backend readiness (allow up to 30s for cold ONNX/OpenCV import under load)
        backend_ready = False
        for _ in range(120):
            if backend_proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{backend_port}/api/v1/health/liveness", timeout=1.0) as resp:
                    if resp.status == 200:
                        backend_ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert backend_ready, "Live FastAPI backend failed to become ready for Playwright auth E2E"

        # Same-origin proxy mirroring Caddy: /api/* & /health/* -> FastAPI, everything else -> Next.js
        class SameOriginProxy(BaseHTTPRequestHandler):
            def do_GET(self): self._forward()
            def do_POST(self): self._forward()
            def do_PATCH(self): self._forward()
            def do_PUT(self): self._forward()
            def do_DELETE(self): self._forward()
            def do_OPTIONS(self): self._forward()
            def log_message(self, fmt, *args): pass

            def _forward(self):
                target_port = backend_port if (self.path.startswith("/api/") or self.path.startswith("/health/")) else TEST_PORT
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length) if length > 0 else None
                fwd_headers = {
                    k: v for k, v in self.headers.items()
                    if k.lower() not in ("host", "connection", "accept-encoding")
                }
                fwd_headers["Host"] = (self.headers["Host"] if target_port == TEST_PORT
                                       else f"127.0.0.1:{target_port}")
                conn = http.client.HTTPConnection("127.0.0.1", target_port, timeout=10)
                try:
                    conn.request(self.command, self.path, body=body, headers=fwd_headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    self.send_response(resp.status)
                    for hk, hv in resp.getheaders():
                        if hk.lower() not in ("transfer-encoding", "connection", "content-encoding"):
                            self.send_header(hk, hv)
                    self.end_headers()
                    self.wfile.write(raw)
                finally:
                    conn.close()

        proxy_server = ThreadingHTTPServer(("127.0.0.1", proxy_port), SameOriginProxy)
        proxy_thread = threading.Thread(target=proxy_server.serve_forever, daemon=True)
        proxy_thread.start()

        proxy_base = f"http://127.0.0.1:{proxy_port}"
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        real_page = context.new_page()

        # 1. Invalid password test against real FastAPI backend
        real_page.goto(f"{proxy_base}/login")
        real_page.wait_for_load_state("networkidle")
        real_page.locator('input[type="email"]').fill("principal.kucet@gmail.com")
        real_page.locator('input[type="password"]').fill("WrongPassword123!")
        real_page.locator('button[type="submit"]').click()
        real_page.wait_for_selector("text=Invalid institutional credentials", timeout=8000)

        # 2. Valid institutional login -> real JWT issued -> redirect to /
        real_page.locator('input[type="password"]').fill("KucetFaculty@2026")
        with real_page.expect_response("**/control-plane/auth/login?*") as login_response:
            real_page.locator('button[type="submit"]').click()
        assert "access_token" not in login_response.value.json()["data"]
        real_page.wait_for_url(f"{proxy_base}/", timeout=10000)
        session_cookie = next(cookie for cookie in context.cookies() if cookie["name"] == "frs_web_session")
        assert session_cookie["httpOnly"] and session_cookie["secure"]
        assert session_cookie["sameSite"] == "Lax"
        assert real_page.evaluate("""() => ![localStorage, sessionStorage].some(
            (storage) => storage.getItem('kucet_frs_auth_token') || storage.getItem('frs_admin_access_token')
        )""")
        forged = context.request.post(
            f"{proxy_base}/control-plane/auth/logout", headers={"Origin": "https://other.example"}
        )
        assert forged.status == 403

        # 3. Authenticated navigation loads real seeded students from FastAPI
        real_page.goto(f"{proxy_base}/students")
        real_page.wait_for_selector("text=Katkam Koushik", timeout=10000)
        assert "00622501" in real_page.content()
        real_page.goto(f"{proxy_base}/account")
        real_page.get_by_text("Current session", exact=True).wait_for(timeout=10000)
        invitation_form = real_page.get_by_role("heading", name="Invite an account").locator("..")
        invitation_form.get_by_label("Institutional email").fill("browser-invite@example.org")
        invitation_form.get_by_label("Full name").fill("Browser Fixture Faculty")
        invitation_form.locator('select[name="department_id"]').select_option(index=1)
        invitation_form.get_by_label("Employee ID").fill("BROWSER-INVITE-01")
        invitation_form.get_by_label("Your current password").fill("KucetFaculty@2026")
        invitation_form.get_by_role("button", name="Issue invitation code").click()
        issued = real_page.get_by_role("region", name="One-time account code").get_by_label("One-time code")
        issued.wait_for()
        invitation_code = issued.input_value()
        real_page.goto(f"{proxy_base}/login/account-code")
        real_page.get_by_label("One-time code").fill(invitation_code)
        real_page.get_by_label("New password").fill("BrowserFixtureSetup2026!")
        real_page.get_by_role("button", name="Set password").click()
        real_page.get_by_text("Password set. You can sign in", exact=False).wait_for()

        real_page.goto(f"{proxy_base}/account")
        authenticator = real_page.get_by_role("heading", name="Authenticator", exact=True).locator("..")
        authenticator.get_by_label("Current password", exact=True).fill("KucetFaculty@2026")
        authenticator.get_by_role("button", name="Generate setup key").click()
        setup_key = authenticator.get_by_label("Authenticator setup key").inner_text()
        code = totp_at_step(b32decode(setup_key), int(time.time()) // 30)
        authenticator.get_by_label("Six-digit authenticator code").fill(code)
        authenticator.get_by_role("button", name="Confirm authenticator").click()
        recovery_code = authenticator.get_by_role("listitem").first.inner_text()
        assert len(recovery_code) == 32
        authenticator.get_by_role("button", name="Return to sign-in").click()
        real_page.wait_for_url(f"{proxy_base}/login")
        real_page.locator('input[type="email"]').fill("principal.kucet@gmail.com")
        real_page.locator('input[type="password"]').fill("KucetFaculty@2026")
        real_page.get_by_role("button", name="Sign In to Admin Console").click()
        real_page.get_by_label("Authenticator or recovery code").fill(recovery_code)
        real_page.get_by_role("button", name="Sign In to Admin Console").click()
        real_page.wait_for_url(f"{proxy_base}/")

        assert real_page.evaluate("""async () => {
            const result = await fetch('/control-plane/auth/logout', {method: 'POST'});
            return result.ok;
        }""")
        assert not any(cookie["name"] == "frs_web_session" for cookie in context.cookies())
        assert context.request.get(f"{proxy_base}/control-plane/auth/me").status == 401
        context.close()
    finally:
        if proxy_server is not None:
            proxy_server.shutdown()
            proxy_server.server_close()
        if backend_proc is not None:
            backend_proc.terminate()
            try:
                backend_proc.wait(timeout=5.0)
            except Exception:
                backend_proc.kill()
        if os.path.exists(db_path):
            try:
                os.remove(db_path)
            except OSError:
                pass


