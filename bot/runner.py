"""Selenium bot: sign in to one portal, walk the invoice list, save new PDFs."""
import hashlib
import json
import os
import re
import signal
import time
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import urllib3
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

TRIES = 3
REQUIRED = {"login": ("url", "user_env", "password_env", "user_field", "password_field", "submit"),
            "list": ("url", "row", "empty", "download", "next", "count")}
WAIT_SECONDS = 15


class PortalError(Exception):
    """The portal could not be processed. A screenshot and the HTML are in data/errors."""


class LoginRejected(PortalError):
    """Wrong credentials. Never retried, so the account does not get locked."""


class Temporary(Exception):
    """Worth another try."""


class SessionExpired(Temporary):
    pass


def is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_config(path: Path) -> dict:
    """Fill in ${VARIABLES} and check that every key and the sign-in variables are there."""
    def variable(name):
        if not os.environ.get(name):
            raise PortalError(f"{path.name}: the environment variable {name} is not set")
        return os.environ[name]
    try:
        config = json.loads(re.sub(r"\$\{(\w+)\}", lambda m: variable(m[1]), path.read_text("utf-8-sig")))
    except ValueError as e:
        raise PortalError(f"{path.name} is not valid JSON in UTF-8: {e}") from e

    def value(holder, key):
        return holder.get(key) if isinstance(holder, dict) else None
    missing = [f"{section}.{key}" for section, keys in REQUIRED.items() for key in keys if not is_text(value(value(config, section), key))]
    missing += [] if is_text(value(config, "name")) else ["name"]
    if missing:
        raise PortalError(f"{path.name}: missing {', '.join(missing)} (each must be a text)")
    variable(config["login"]["user_env"])
    variable(config["login"]["password_env"])
    return config


def make_driver():
    options = webdriver.ChromeOptions()
    if os.environ.get("HEADLESS", "1") == "1":
        options.add_argument("--headless=new")
    options.add_argument("--window-size=1280,900")
    if os.environ.get("CHROME_BIN"):  # Docker: Debian's chromium, running as root in the container
        options.binary_location = os.environ["CHROME_BIN"]
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        driver = webdriver.Chrome(options, webdriver.ChromeService(os.environ["CHROMEDRIVER"]))
    else:
        driver = webdriver.Chrome(options)
    driver.set_page_load_timeout(30)
    return driver


class Portal:
    def __init__(self, driver, config, inbox: Path, errors: Path, log=print):
        self.driver, self.config, self.log = driver, config, log
        self.inbox, self.errors = inbox / config["name"], errors
        self.inbox.mkdir(parents=True, exist_ok=True)

    def attempt(self, what, action):
        """Run action up to three times. Sign in again first when the session has expired."""
        for n in range(1, TRIES + 1):
            try:
                return action()
            except (Temporary, WebDriverException, httpx.HTTPError) as e:
                reason = str(e).splitlines()[0][:120] or type(e).__name__
                self.log(f"  {self.config['name']}: {what}: try {n}/{TRIES} failed ({reason})")
                if n == TRIES:
                    raise PortalError(f"{what}: {reason}") from e
                time.sleep(0.5 * 2 ** (n - 1))  # back-off between tries, never used to wait for a page
                if isinstance(e, SessionExpired):
                    self.login()

    def on_login_page(self):
        return urlsplit(self.driver.current_url).path == urlsplit(self.config["login"]["url"]).path

    def check_status(self):
        status = self.driver.execute_script("return performance.getEntriesByType('navigation')[0]?.responseStatus || 0")
        if status >= 500:
            raise Temporary(f"HTTP {status}")

    def wait(self, condition, problem):
        """Wait for a condition. While a page is being replaced, Chrome can answer with errors such as "Node with
        given id does not belong to the document". They mean "ask again", not "this try failed"."""
        try:
            return WebDriverWait(self.driver, WAIT_SECONDS, ignored_exceptions=[WebDriverException]).until(condition)
        except TimeoutException:
            self.driver.title  # raises the real error when Chrome is gone
            raise Temporary(f"{problem}, has the page layout changed?") from None

    def field(self, key):
        selector = self.config["login"][key]
        return self.wait(EC.element_to_be_clickable((By.CSS_SELECTOR, selector)), f"nothing on the sign-in page matches {key} '{selector}'")

    def login(self):
        self.attempt("login", self._login)

    def _login(self):
        cfg = self.config["login"]
        self.driver.get(cfg["url"])
        self.check_status()
        self.field("user_field").send_keys(os.environ[cfg["user_env"]])
        self.field("password_field").send_keys(os.environ[cfg["password_env"]])
        button = self.field("submit")
        button.click()
        self.wait(EC.staleness_of(button), f"nothing happened after a click on submit '{cfg['submit']}'")
        self.wait(lambda d: d.execute_script("return document.readyState") == "complete", "the page after sign-in did not finish loading")
        self.check_status()
        if self.on_login_page():
            # A session that expired right after sign-in also lands here, but then the form shows no 401.
            if self.driver.execute_script("return performance.getEntriesByType('navigation')[0].responseStatus") == 401:
                raise LoginRejected("login: the portal rejected the user name or password")
            raise Temporary("still on the login page")

    def open_list(self, url):
        """Return (download links, next page url, number of invoices the portal says it has)."""
        cfg = self.config["list"]
        self.driver.get(url)
        self.check_status()
        if self.on_login_page():
            raise SessionExpired("session expired")
        self.wait(EC.presence_of_element_located((By.CSS_SELECTOR, f"{cfg['row']}, {cfg['empty']}")),
                  f"no invoice row '{cfg['row']}' and no 'empty' marker '{cfg['empty']}'")
        rows = self.driver.find_elements(By.CSS_SELECTOR, cfg["row"])
        links = [row.find_element(By.CSS_SELECTOR, cfg["download"]).get_attribute("href") for row in rows]
        following = self.driver.find_elements(By.CSS_SELECTOR, cfg["next"])
        count = self.driver.find_elements(By.CSS_SELECTOR, cfg["count"])
        digits = re.sub(r"\D", "", count[0].text) if count else ""
        if not digits:
            raise Temporary(f"no number of invoices in count '{cfg['count']}', has the page layout changed?")
        return links, following[0].get_attribute("href") if following else None, int(digits)

    def download(self, url, target: Path):
        """Fetch with the browser's session cookies: unlike a click, this shows the HTTP status."""
        if urlsplit(url).netloc != urlsplit(self.config["list"]["url"]).netloc:
            raise PortalError(f"download link points to another host: {url}")
        cookies = {c["name"]: c["value"] for c in self.driver.get_cookies()}
        response = httpx.get(url, cookies=cookies, timeout=30)
        if response.is_redirect:
            raise SessionExpired("session expired")
        if response.status_code != 200:
            raise Temporary(f"HTTP {response.status_code}")
        if not response.content.startswith(b"%PDF"):
            raise Temporary("the file is not a PDF")
        part = target.with_suffix(".part")
        part.write_bytes(response.content)
        part.replace(target)  # a crash never leaves half a PDF behind

    def run(self, start: date, end: date):
        """Returns (new files, skipped files). Raises PortalError at the end when some files failed."""
        try:
            self.login()
            new = skipped = 0
            seen, pages, counts, failed, repeated = set(), set(), [], [], 0
            url = self.config["list"]["url"].replace("{from}", start.isoformat()).replace("{to}", end.isoformat())
            while url:
                pages.add(url)
                links, following, count = self.attempt("invoice list", lambda: self.open_list(url))
                if links or not counts:  # a page after the last one can say "0 invoices"
                    counts.append(count)
                if len(pages) > 1 and seen.issuperset(links):
                    break  # the check of the count below finds out if something is missing
                repeated += len(links) - len(set(links))  # two rows on one page can share a PDF
                for link in dict.fromkeys(links):
                    seen.add(link)
                    target = self.inbox / file_name(link)
                    if target.exists():
                        skipped += 1
                        continue
                    try:
                        self.attempt(f"download {target.name}", lambda: self.download(link, target))
                    except LoginRejected:
                        raise
                    except PortalError as e:
                        # One bad file must not block the others. If the whole portal is down, this raises and stops.
                        self.attempt("invoice list", lambda: self.open_list(url))
                        failed.append(str(e))
                        continue
                    new += 1
                    self.log(f"  {self.config['name']}: saved {target.name}")
                # Some portals keep the next button on the last page: "#", "javascript:", this page, or a page with nothing new.
                following = (following or "").removesuffix("#")  # "#page=2" is a real next page
                url = following if following.startswith("http") and following not in pages else None
            if len(set(counts)) > 1:  # rows move between pages then, so the bot may have missed one
                raise PortalError(f"the number of invoices changed from {counts[0]} to {next(c for c in counts if c != counts[0])} while the bot was reading the list,"
                                  f" run it again ({new} new files were saved)")
            if len(seen) + repeated != counts[-1]:
                raise PortalError(f"the portal lists {counts[-1]} invoices but the bot found {len(seen) + repeated}, has the page layout changed?"
                                  f" ({new} new files were saved)")
            if failed:
                raise PortalError(f"{len(failed)} files failed, {new} new files were saved: {'; '.join(failed)}")
            return new, skipped
        except (PortalError, WebDriverException) as e:
            self.save_evidence()
            raise e if isinstance(e, PortalError) else PortalError(str(e).splitlines()[0]) from e

    def save_evidence(self):
        self.errors.mkdir(parents=True, exist_ok=True)
        stem = self.errors / f"{self.config['name']}-{datetime.now():%Y%m%d-%H%M%S}"
        try:
            self.driver.save_screenshot(f"{stem}.png")
            Path(f"{stem}.html").write_text(self.driver.page_source, encoding="utf-8")
            self.log(f"  {self.config['name']}: evidence saved to {stem}.png and .html")
        except (WebDriverException, urllib3.exceptions.HTTPError) as e:
            self.log(f"  {self.config['name']}: could not save evidence ({type(e).__name__})")


def file_name(link: str) -> str:
    """One name per link. The hash keeps ?id=1 and ?id=2 apart."""
    # The link identifies the file. A PDF that a portal replaces behind the same link is not noticed.
    parts = urlsplit(link)
    key = f"{parts.path}?{parts.query}"
    return f"{re.sub(r'[^A-Za-z0-9]+', '-', key).strip('-')[:60]}-{hashlib.sha256(key.encode()).hexdigest()[:8]}.pdf"


def run_portal(config_path: Path, start: date, end: date, data: Path, log=print):
    config = load_config(config_path)
    try:
        driver = make_driver()
    except WebDriverException as e:
        raise PortalError(f"Chrome did not start: {str(e).splitlines()[0]}") from e
    try:
        return Portal(driver, config, data / "inbox", data / "errors", log).run(start, end)
    except urllib3.exceptions.HTTPError as e:  # Selenium talks to chromedriver over HTTP
        with suppress(OSError, KeyError):  # nobody else would close this Chrome now
            os.kill(driver.capabilities["goog:processID"], signal.SIGTERM)
        raise PortalError(f"the connection to chromedriver was lost ({type(e).__name__})") from e
    finally:
        driver.quit()
