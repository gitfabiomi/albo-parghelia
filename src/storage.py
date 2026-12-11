# src/scraper.py
import hashlib
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urljoin
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright


class HyperSicScraper:
    def __init__(self, cfg: Dict[str, Any], logger):
        self.cfg = cfg
        self.logger = logger
        self.base_url = cfg["portal"]["base_url"]
        self.headless = cfg["portal"]["headless"]
        self.delay_min = cfg["portal"]["request_delay_min_sec"]
        self.delay_max = cfg["portal"]["request_delay_max_sec"]
        self.timeout = max(int(cfg["portal"].get("page_timeout_ms", 30000)), 60000)

    def _pause(self) -> None:
        time.sleep(random.uniform(self.delay_min, self.delay_max))

    def _new_context(self, browser):
        return browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 900},
        )

    def _goto_with_retry(self, page: Page, url: str, max_attempts: int = 3) -> None:
        last_err = None
        for attempt in range(1, max_attempts + 1):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
                page.wait_for_selector("table", timeout=self.timeout)
                page.wait_for_timeout(1200)
                return
            except PlaywrightTimeoutError as exc:
                last_err = exc
                self.logger.warning(
                    f"Timeout caricamento portale (tentativo {attempt}/{max_attempts}): {exc}"
                )
                if attempt < max_attempts:
                    time.sleep(5 * attempt)
        raise last_err

    def _accept_cookies_if_present(self, page: Page) -> None:
        try:
            btn = page.get_by_role("button", name="Accetto i cookies")
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(force=True)
                page.wait_for_timeout(400)
        except Exception:
            pass

    def _extract_current_page_rows(self, page: Page) -> List[Dict[str, Any]]:
        rows_data: List[Dict[str, Any]] = []
        rows = page.get_by_role("row")
        count = rows.count()
        for i in range(count):
            cells = rows.nth(i).get_by_role("cell")
            if cells.count() < 6:
                continue
            num_reg = cells.nth(0).inner_text().strip()
            if not num_reg.isdigit():
                continue
            oggetto = " ".join(cells.nth(1).inner_text().split())
            categoria = " ".join(cells.nth(2).inner_text().split())
            ufficio = " ".join(cells.nth(3).inner_text().split())
            pub_inizio = cells.nth(4).inner_text().strip()
            pub_fine = cells.nth(5).inner_text().strip()
            anno = pub_inizio.split("/")[-1] if "/" in pub_inizio else "2026"
            chiave = f"{anno}_{num_reg.zfill(5)}"

            rows_data.append(
                {
                    "chiave_atto": chiave,
                    "anno": anno,
                    "num_registro": num_reg,
                    "oggetto": oggetto,
                    "categoria_orig": categoria,
                    "ufficio": ufficio,
                    "data_pub_inizio": pub_inizio,
                    "data_pub_fine": pub_fine,
                    "row_index": i,
                }
            )
        return rows_data

    def _can_go_next(self, page: Page) -> bool:
        next_li = page.locator("li.page-item").filter(has_text="Pagina successiva")
        if next_li.count() > 0:
            cls = next_li.first.get_attribute("class") or ""
            if "disabled" in cls:
                return False
        next_link = page.locator("a").filter(has_text="Pagina successiva")
        if next_link.count() == 0 or not next_link.first.is_visible():
            return False
        aria_dis = next_link.first.get_attribute("aria-disabled") or ""
        return aria_dis.lower() != "true"

    def _click_next_page(self, page: Page) -> None:
        next_link = page.locator("a").filter(has_text="Pagina successiva").first
        next_link.scroll_into_view_if_needed()
        next_link.click(force=True)
        page.wait_for_load_state("domcontentloaded", timeout=self.timeout)
        page.wait_for_selector("table", timeout=self.timeout)
        page.wait_for_timeout(1200)

    def collect_index(self) -> tuple[int, List[Dict[str, Any]]]:
        """Scorre tutte le pagine dell'Albo e raccoglie l'elenco completo degli atti affissi."""
        all_atti: List[Dict[str, Any]] = []
        seen_keys = set()
        pages_scanned = 0

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = self._new_context(browser)
            page = context.new_page()
            page.set_default_timeout(self.timeout)

            self._goto_with_retry(page, self.base_url)
            self._accept_cookies_if_present(page)

            while True:
                pages_scanned += 1
                page_rows = self._extract_current_page_rows(page)
                for r in page_rows:
                    if r["chiave_atto"] not in seen_keys:
                        seen_keys.add(r["chiave_atto"])
                        r["page_num"] = pages_scanned
                        all_atti.append(r)

                if self._can_go_next(page):
                    first_before = page_rows[0]["chiave_atto"] if page_rows else ""
                    self._click_next_page(page)
                    self._pause()
                    after_rows = self._extract_current_page_rows(page)
                    if not after_rows or after_rows[0]["chiave_atto"] == first_before:
                        break
                else:
                    break

            context.close()
            browser.close()

        return pages_scanned, all_atti

    def _filename_from_response(self, resp, link_text: str, idx: int) -> str:
        cd = resp.headers.get("content-disposition", "")
        m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, flags=re.IGNORECASE)
        if m:
            return Path(m.group(1).strip()).name
        safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", link_text).strip("_")[:50] or f"allegato_{idx}"
        ext = ".pdf.p7m" if "firmato" in link_text.lower() else ".pdf"
        return f"{safe}{ext}"

    def download_atto_attachments(self, atto: Dict[str, Any], dest_tmp_dir: Path) -> List[Path]:
        """Apre il dettaglio tramite dblclick sulla riga e scarica tutti gli allegati getfile.aspx."""
        dest_tmp_dir.mkdir(parents=True, exist_ok=True)
        downloaded_files: List[Path] = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=self.headless)
            context = self._new_context(browser)
            page = context.new_page()
            page.set_default_timeout(self.timeout)

            self._goto_with_retry(page, self.base_url)
            self._accept_cookies_if_present(page)

            for _ in range(atto.get("page_num", 1) - 1):
                if self._can_go_next(page):
                    self._click_next_page(page)
                    self._pause()

            rows = page.get_by_role("row")
            target_opened = False
            for i in range(rows.count()):
                cells = rows.nth(i).get_by_role("cell")
                if cells.count() >= 2 and cells.nth(0).inner_text().strip() == atto["num_registro"]:
                    rows.nth(i).scroll_into_view_if_needed()
                    rows.nth(i).dblclick(force=True)
                    page.wait_for_load_state("domcontentloaded", timeout=self.timeout)
                    page.wait_for_selector("a[href*='getfile.aspx']", timeout=self.timeout)
                    page.wait_for_timeout(1200)
                    target_opened = True
                    break

            if not target_opened:
                context.close()
                browser.close()
                raise RuntimeError(f"Riga non trovata per Reg. {atto['num_registro']}")

            dl_links = page.locator("a[href*='getfile.aspx']")
            total_links = dl_links.count()
            if total_links == 0:
                context.close()
                browser.close()
                raise RuntimeError(f"Nessun allegato getfile.aspx trovato per Reg. {atto['num_registro']}")

            for idx in range(total_links):
                a_el = dl_links.nth(idx)
                href = a_el.get_attribute("href") or ""
                link_txt = (a_el.inner_text() or "").strip()
                full_url = urljoin(page.url, href)
                resp = context.request.get(full_url)
                if not resp.ok:
                    raise RuntimeError(f"HTTP {resp.status} scaricando {full_url}")
                orig_name = self._filename_from_response(resp, link_txt, idx + 1)
                prefixed_name = f"{str(idx + 1).zfill(2)}_{orig_name}"
                save_path = dest_tmp_dir / prefixed_name
                save_path.write_bytes(resp.body())
                downloaded_files.append(save_path)
                time.sleep(0.5)

            context.close()
            browser.close()

        return downloaded_files


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
