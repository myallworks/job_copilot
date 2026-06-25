from __future__ import annotations
import logging
from pathlib import Path

from playwright.async_api import Page

from core.pacing import Pacer
from core.apply_assistant import ApplyAssistant
from platforms.job import Job

log = logging.getLogger("copilot")


class NaukriSearch:
    BASE = "https://www.naukri.com"

    def __init__(self, pacer: Pacer, max_results: int):
        self._pacer = pacer
        self._max = max_results

    async def is_logged_in(self, page: Page) -> bool:
        await page.goto(f"{self.BASE}/mnjuser/homepage", wait_until="domcontentloaded")
        await self._pacer.between_actions()
        return "nlogin" not in page.url

    async def search_jobs(self, page: Page, keyword: str, location: str) -> list[Job]:
        kw_slug = keyword.lower().replace(" ", "-")
        loc_slug = location.lower().replace(" ", "-")
        url = f"{self.BASE}/{kw_slug}-jobs-in-{loc_slug}"
        await page.goto(url, wait_until="domcontentloaded")
        await self._pacer.between_actions()
        await self._pacer.gentle_scroll(page, steps=3)

        cards = await page.query_selector_all(".jobTuple, .srp-jobtuple-wrapper")
        log.info(f"Naukri: found {len(cards)} cards for '{keyword}' in '{location}'")

        jobs: list[Job] = []
        for card in cards[: self._max]:
            try:
                title_el = await card.query_selector("a.title")
                company_el = await card.query_selector(".companyInfo a, .comp-name")
                if not title_el:
                    continue
                href = (await title_el.get_attribute("href")) or ""
                jobs.append(Job(
                    platform="naukri",
                    title=(await title_el.inner_text()).strip(),
                    company=(await company_el.inner_text()).strip() if company_el else "Unknown",
                    url=href,
                ))
            except Exception as e:
                log.debug(f"Naukri card parse skipped: {e}")
        return jobs

    async def open_and_read(self, page: Page, job: Job) -> str:
        await page.goto(job.url, wait_until="domcontentloaded")
        await self._pacer.between_actions()
        el = await page.query_selector(".job-desc, .JDC__dang-inner-html")
        if el:
            return (await el.inner_text()).strip()
        return ""

    async def attempt_easy_apply(self, page: Page, resume_path: str, assistant: ApplyAssistant, auto_submit: bool = False) -> bool:
        """Automate the Naukri Apply flow."""
        apply_btn = await page.query_selector("button.apply-button, #apply-button, .applyBtn, button:has-text('Apply')")
        if not apply_btn:
            log.info("No Naukri Apply button found.")
            return False

        btn_text = (await apply_btn.inner_text()).strip()
        if "applied" in btn_text.lower():
            log.info("Already applied to this Naukri job.")
            return True

        log.info("Found Naukri Apply button. Clicking it...")
        await apply_btn.click()
        await page.wait_for_timeout(3000)

        # Naukri sometimes completes automatically or opens a popup/drawer
        form_el = await page.query_selector("form, .modal, .chatbot, .apply-drawer")
        if form_el:
            # Fill inputs if any
            inputs = await page.query_selector_all("input[type='text'], textarea")
            for input_el in inputs:
                label = await assistant.get_label_text(page, input_el)
                try:
                    val = await input_el.input_value()
                except Exception:
                    val = ""
                if not val.strip():
                    await assistant.fill_text_field(page, input_el, label)

            # Upload resume if file inputs are found
            file_inputs = await page.query_selector_all("input[type='file']")
            for file_el in file_inputs:
                abs_resume = str(Path(resume_path).resolve())
                await file_el.set_input_files(abs_resume)
                await page.wait_for_timeout(2000)

            # Click submit/continue
            submit_btn = await page.query_selector("button[type='submit'], button:has-text('Submit'), button:has-text('Save')")
            if submit_btn and auto_submit:
                await submit_btn.click()
                await page.wait_for_timeout(2000)
        return True

