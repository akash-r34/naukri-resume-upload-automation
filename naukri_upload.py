"""Naukri.com daily resume re-upload automation.

Each run:
  1. Builds a dated copy of your master resume named ``Name_Position_DDMMYYYY.ext``.
  2. Logs into Naukri.com with credentials read from ``config.ini`` (never hardcoded).
  3. Uploads the dated copy in the profile resume section, replacing the old one.
  4. Logs everything and, on failure, sends an email alert.

Run manually:      python naukri_upload.py
Run via scheduler: see README.md (Windows Task Scheduler / cron).
"""

from __future__ import annotations

import configparser
import logging
import shutil
import smtplib
import ssl
import sys
import traceback
from datetime import datetime
from email.message import EmailMessage
from logging.handlers import RotatingFileHandler
from pathlib import Path

# --------------------------------------------------------------------------- #
# Configuration constants
# --------------------------------------------------------------------------- #

# Resolve paths relative to this script so the scheduled task works regardless
# of the working directory it is launched from.
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.ini"
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "naukri_upload.log"

# Folder where the persistent browser profile (cookies/session) is stored, so a
# login that cleared OTP/CAPTCHA once is reused on later headless runs. Override
# with [settings] user_data_dir in config.ini.
DEFAULT_PROFILE_DIR = BASE_DIR / ".browser_profile"

# Naukri.com URLs.
LOGIN_URL = "https://www.naukri.com/nlogin/login"
PROFILE_URL = "https://www.naukri.com/mnjuser/profile"

# CSS selectors. Naukri changes its markup occasionally; if the script stops
# working, re-inspect these elements in your browser and update them here.
# See the "If the selectors break" section of README.md.
SEL_USERNAME = "#usernameField"
SEL_PASSWORD = "#passwordField"
SEL_LOGIN_SUBMIT = "button[type='submit']"
SEL_LOGIN_ERROR = ".server-err, .erLbl, .commonErrorMsg"
SEL_RESUME_INPUT = "#attachCV"
SEL_UPLOAD_SUCCESS = ".uploadStatus, .updateOn, .success"

# Generous timeout (ms) for the dynamic, JS-heavy pages.
DEFAULT_TIMEOUT_MS = 60_000

logger = logging.getLogger("naukri_upload")


# --------------------------------------------------------------------------- #
# Custom errors
# --------------------------------------------------------------------------- #


class ConfigError(Exception):
    """Raised when config.ini is missing or incomplete."""


class LoginError(Exception):
    """Raised when login to Naukri fails."""


class UploadError(Exception):
    """Raised when the resume upload cannot be confirmed."""


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #


def setup_logging() -> None:
    """Configure rotating file logging plus console output."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logger.addHandler(console)


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #


def load_config(path: Path = CONFIG_PATH) -> configparser.ConfigParser:
    """Read and validate config.ini, raising ConfigError on any problem."""
    if not path.exists():
        raise ConfigError(
            f"Config file not found: {path}\n"
            "Copy config.example.ini to config.ini and fill in your details."
        )

    cfg = configparser.ConfigParser()
    cfg.read(path, encoding="utf-8")

    required = {
        "credentials": ["username", "password"],
        "profile": ["name", "position"],
        "files": ["master_resume", "output_dir"],
        "settings": ["headless"],
    }
    for section, keys in required.items():
        if not cfg.has_section(section):
            raise ConfigError(f"Missing [{section}] section in config.ini")
        for key in keys:
            if not cfg.get(section, key, fallback="").strip():
                raise ConfigError(f"Missing or empty '{key}' under [{section}] in config.ini")

    return cfg


# --------------------------------------------------------------------------- #
# File handling
# --------------------------------------------------------------------------- #


def _slug(text: str) -> str:
    """Make a filename-safe token: collapse whitespace to single underscores."""
    return "_".join(text.split())


def build_dated_resume(cfg: configparser.ConfigParser) -> Path:
    """Copy the master resume to a dated file named Name_Position_DDMMYYYY.ext.

    Returns the path to the newly created dated copy.
    """
    master = Path(cfg.get("files", "master_resume")).expanduser()
    if not master.exists():
        raise ConfigError(f"Master resume not found: {master}")

    output_dir = Path(cfg.get("files", "output_dir")).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    name = _slug(cfg.get("profile", "name"))
    position = _slug(cfg.get("profile", "position"))
    today = datetime.now().strftime("%d%m%Y")
    ext = master.suffix  # keep the master's extension (.pdf, .docx, ...)

    dated_name = f"{name}_{position}_{today}{ext}"
    dated_path = output_dir / dated_name

    shutil.copy2(master, dated_path)
    logger.info("Created dated resume: %s", dated_path)
    return dated_path


# --------------------------------------------------------------------------- #
# Browser automation
# --------------------------------------------------------------------------- #


def login_and_upload(cfg: configparser.ConfigParser, resume_path: Path) -> None:
    """Log into Naukri (reusing a saved session) and upload the resume."""
    # Imported here so config/file errors are reported even if Playwright
    # is not yet installed.
    from playwright.sync_api import sync_playwright

    headless = cfg.getboolean("settings", "headless", fallback=True)
    profile_dir = Path(
        cfg.get("settings", "user_data_dir", fallback=str(DEFAULT_PROFILE_DIR))
    ).expanduser()
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        # A persistent context keeps cookies/session on disk between runs, so a
        # login that cleared OTP/CAPTCHA once is reused without re-prompting.
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            accept_downloads=False,
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(DEFAULT_TIMEOUT_MS)

        try:
            logger.info("Opening profile page (reusing saved session if any)...")
            page.goto(PROFILE_URL, wait_until="domcontentloaded")

            if not _is_logged_in(page):
                logger.info("No active session. Logging in...")
                _perform_login(cfg, page, headless)
                page.goto(PROFILE_URL, wait_until="domcontentloaded")
                if not _is_logged_in(page):
                    raise LoginError(
                        f"Login did not complete; still at {page.url}. "
                        "Run once with headless = false to log in interactively."
                    )
            else:
                logger.info("Existing session is valid; skipping login.")

            logger.info("Uploading resume...")
            # set_input_files drives the hidden native <input type=file> directly,
            # so no OS file-picker dialog opens (works headless / unattended).
            page.wait_for_selector(SEL_RESUME_INPUT, state="attached")
            page.set_input_files(SEL_RESUME_INPUT, str(resume_path))

            _confirm_upload(page, resume_path)
            logger.info("Resume uploaded successfully: %s", resume_path.name)

        finally:
            context.close()


def _is_logged_in(page) -> bool:
    """True if the current page is an authenticated Naukri profile page."""
    # When not logged in, Naukri redirects profile URLs to the login area.
    return "mnjuser" in page.url and "nlogin" not in page.url


def _perform_login(cfg: configparser.ConfigParser, page, headless: bool) -> None:
    """Fill credentials and submit. Allows time for manual OTP/CAPTCHA when visible."""
    from playwright.sync_api import TimeoutError as PWTimeoutError

    username = cfg.get("credentials", "username")
    password = cfg.get("credentials", "password")

    page.goto(LOGIN_URL, wait_until="domcontentloaded")
    page.fill(SEL_USERNAME, username)
    page.fill(SEL_PASSWORD, password)
    page.click(SEL_LOGIN_SUBMIT)

    # If a visible browser is used, give the user generous time to clear any
    # OTP/CAPTCHA prompt Naukri may show on a new machine.
    wait_ms = 180_000 if not headless else DEFAULT_TIMEOUT_MS
    if not headless:
        logger.info("If Naukri shows an OTP/CAPTCHA, complete it now (up to 3 min)...")
    try:
        page.wait_for_url("**/mnjuser/**", timeout=wait_ms)
    except PWTimeoutError:
        err = _read_login_error(page)
        raise LoginError(
            f"Login did not complete. Still at: {page.url}. "
            f"{('Site message: ' + err) if err else 'Check credentials in config.ini.'}"
        )


def _read_login_error(page) -> str:
    """Return any visible login error text, or empty string."""
    try:
        loc = page.locator(SEL_LOGIN_ERROR).first
        if loc.count() and loc.is_visible():
            return loc.inner_text().strip()
    except Exception:  # pragma: no cover - best-effort diagnostics only
        pass
    return ""


def _confirm_upload(page, resume_path: Path) -> None:
    """Wait for evidence the upload was accepted; raise UploadError otherwise."""
    from playwright.sync_api import TimeoutError as PWTimeoutError

    # Give the AJAX save a chance to commit.
    page.wait_for_timeout(4_000)

    # Best evidence: the uploaded filename now appears somewhere on the page.
    try:
        page.wait_for_function(
            "name => document.body && document.body.innerText.includes(name)",
            arg=resume_path.name,
            timeout=15_000,
        )
        return
    except PWTimeoutError:
        pass

    # Fallback: a success/status element became visible.
    try:
        page.wait_for_selector(SEL_UPLOAD_SUCCESS, state="visible", timeout=10_000)
        return
    except PWTimeoutError:
        raise UploadError(
            "Could not confirm the resume upload. The file input was set but no "
            "success indicator appeared. Re-inspect the selectors (see README)."
        )


# --------------------------------------------------------------------------- #
# Email notification
# --------------------------------------------------------------------------- #


def send_failure_email(cfg: configparser.ConfigParser, subject: str, body: str) -> None:
    """Send a failure-alert email if [email] is enabled. Never raises."""
    if not cfg.has_section("email") or not cfg.getboolean("email", "enabled", fallback=False):
        return
    try:
        host = cfg.get("email", "smtp_host")
        port = cfg.getint("email", "smtp_port", fallback=587)
        user = cfg.get("email", "smtp_user")
        pwd = cfg.get("email", "smtp_pass")
        to_addr = cfg.get("email", "to_addr")

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = user
        msg["To"] = to_addr
        msg.set_content(body)

        context = ssl.create_default_context()
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls(context=context)
            server.login(user, pwd)
            server.send_message(msg)
        logger.info("Failure notification email sent to %s", to_addr)
    except Exception:
        # An alert failure must not mask the original error.
        logger.error("Could not send failure email:\n%s", traceback.format_exc())


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> int:
    setup_logging()
    logger.info("=" * 60)
    logger.info("Naukri resume upload run started.")

    cfg = None
    try:
        cfg = load_config()
        resume_path = build_dated_resume(cfg)
        login_and_upload(cfg, resume_path)
        logger.info("Run finished successfully.")
        return 0
    except Exception as exc:
        logger.error("Run FAILED: %s", exc)
        logger.error("Traceback:\n%s", traceback.format_exc())
        if cfg is not None:
            send_failure_email(
                cfg,
                subject="Naukri resume upload FAILED",
                body=(
                    f"The daily Naukri resume upload failed at "
                    f"{datetime.now():%Y-%m-%d %H:%M:%S}.\n\n"
                    f"Error: {exc}\n\n"
                    f"Full traceback:\n{traceback.format_exc()}\n\n"
                    f"See the log file for details: {LOG_FILE}"
                ),
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
