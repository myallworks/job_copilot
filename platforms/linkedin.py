"""platforms/linkedin.py — finds jobs on LinkedIn using your already-logged-in session.

This module searches, scores, and auto-applies using LinkedIn Easy Apply.
It fills forms, uploads resume, and clicks through all steps automatically.
"""
from __future__ import annotations
import logging
from pathlib import Path
from urllib.parse import quote_plus

from playwright.async_api import Page

from core.pacing import Pacer
from core.apply_assistant import ApplyAssistant
from platforms.job import Job

log = logging.getLogger("copilot")


class LinkedInSearch:
    BASE = "https://www.linkedin.com"

    def __init__(self, pacer: Pacer, max_results: int):
        self._pacer = pacer
        self._max = max_results

    async def is_logged_in(self, page: Page) -> bool:
        await page.goto(f"{self.BASE}/feed/", wait_until="domcontentloaded")
        await self._pacer.between_actions()
        # If redirected to login/auth wall, global nav won't be present
        nav = await page.query_selector(".global-nav")
        return nav is not None

    async def search_jobs(self, page: Page, keyword: str, location: str) -> list[Job]:
        url = (
            f"{self.BASE}/jobs/search/"
            f"?keywords={quote_plus(keyword)}&location={quote_plus(location)}&sortBy=DD"
        )
        await page.goto(url, wait_until="domcontentloaded")
        await self._pacer.between_actions()
        await self._pacer.gentle_scroll(page, steps=2)

        cards = await page.query_selector_all(".job-card-container")
        log.info(f"LinkedIn: found {len(cards)} cards for '{keyword}' in '{location}'")

        jobs: list[Job] = []
        for card in cards[: self._max]:
            try:
                title_el = await card.query_selector(".job-card-list__title")
                company_el = await card.query_selector(".job-card-container__company-name")
                link_el = await card.query_selector("a.job-card-list__title")
                if not (title_el and link_el):
                    continue
                href = (await link_el.get_attribute("href")) or ""
                url_clean = self.BASE + href.split("?")[0] if href.startswith("/") else href
                jobs.append(Job(
                    platform="linkedin",
                    title=(await title_el.inner_text()).strip(),
                    company=(await company_el.inner_text()).strip() if company_el else "Unknown",
                    url=url_clean,
                ))
            except Exception as e:
                log.debug(f"LinkedIn card parse skipped: {e}")
        return jobs

    async def open_and_read(self, page: Page, job: Job) -> str:
        """Navigate to the job page and read the description. Does not click Apply."""
        await page.goto(job.url, wait_until="domcontentloaded")
        await self._pacer.between_actions()
        el = await page.query_selector(".jobs-description__content")
        if el:
            return (await el.inner_text()).strip()
        return ""

    async def attempt_easy_apply(
        self,
        page: Page,
        resume_path: str,
        assistant: ApplyAssistant,
        auto_submit: bool = True,
        job: "Job | None" = None,
    ) -> bool:
        """Fully automated LinkedIn Easy Apply: click Apply, fill all steps, submit."""

        # ── Step 1: Click the Easy Apply button ─────────────────────────────
        apply_btn = None
        for sel in [
            "button.jobs-apply-button",
            "button[aria-label*='Easy Apply']",
            "button:has-text('Easy Apply')",
        ]:
            apply_btn = await page.query_selector(sel)
            if apply_btn and await apply_btn.is_visible():
                break
            apply_btn = None

        if not apply_btn:
            log.info("LinkedIn: No Easy Apply button found on page.")
            return False

        log.info("LinkedIn: Clicking Easy Apply button...")
        print("[LinkedIn] → Clicking Easy Apply button...")
        await apply_btn.scroll_into_view_if_needed()
        await apply_btn.click()
        await page.wait_for_timeout(2000)

        # ── Step 2: Confirm modal opened ─────────────────────────────────────
        dialog = await page.query_selector(
            "div[role='dialog'], .jobs-easy-apply-modal, [data-test-modal]"
        )
        if not dialog:
            log.warning("LinkedIn: Easy Apply dialog did not open.")
            return False

        # ── Step 3: Multi-step form loop ─────────────────────────────────────
        MODAL = "div[role='dialog']"
        max_steps = 20
        step = 0

        while step < max_steps:
            step += 1
            log.info(f"LinkedIn Easy Apply: step {step}")
            print(f"[LinkedIn] ⟳ Easy Apply step {step}...")
            await page.wait_for_timeout(1200)

            # Detect success page (submitted)
            try:
                body_text = await page.inner_text(MODAL)
            except Exception:
                body_text = ""
            if any(kw in body_text.lower() for kw in [
                "application submitted", "your application was sent",
                "you've applied", "application received"
            ]):
                log.info("LinkedIn: Application submitted successfully!")
                print("[LinkedIn] ✅ Application submitted!")
                # Dismiss any post-submit dialog
                for dismiss_sel in [
                    "button[aria-label*='Dismiss']",
                    "button:has-text('Done')",
                    "button:has-text('Close')",
                ]:
                    d = await page.query_selector(dismiss_sel)
                    if d and await d.is_visible():
                        await d.click()
                        break
                return True

            # ── Fill: text / email / tel / number / textarea ─────────────────
            text_inputs = await page.query_selector_all(
                f"{MODAL} input[type='text'], {MODAL} input[type='email'], "
                f"{MODAL} input[type='tel'], {MODAL} input[type='number'], "
                f"{MODAL} input:not([type]), {MODAL} textarea"
            )
            for el in text_inputs:
                try:
                    if not await el.is_visible():
                        continue
                    if await el.get_attribute("disabled") is not None:
                        continue
                    if await el.get_attribute("readonly") is not None:
                        continue
                    label = await assistant.get_label_text(page, el)
                    val = ""
                    try:
                        val = await el.input_value()
                    except Exception:
                        pass
                    if not val.strip():
                        log.info(f"LinkedIn: filling '{label}'")
                        await assistant.fill_text_field(page, el, label)
                        await page.wait_for_timeout(400)
                except Exception as e:
                    log.debug(f"LinkedIn text input: {e}")

            # ── Fill: select dropdowns ────────────────────────────────────────
            selects = await page.query_selector_all(f"{MODAL} select")
            for el in selects:
                try:
                    if not await el.is_visible():
                        continue
                    if await el.get_attribute("disabled") is not None:
                        continue
                    label = await assistant.get_label_text(page, el)
                    val = ""
                    try:
                        val = await el.input_value()
                    except Exception:
                        pass
                    if not val or not val.strip():
                        log.info(f"LinkedIn: selecting dropdown '{label}'")
                        await assistant.select_dropdown_option(page, el, label)
                        await page.wait_for_timeout(400)
                except Exception as e:
                    log.debug(f"LinkedIn select: {e}")

            # ── Fill: radio / checkbox ────────────────────────────────────────
            for el in await page.query_selector_all(
                f"{MODAL} input[type='radio'], {MODAL} input[type='checkbox']"
            ):
                try:
                    if not await el.is_visible():
                        continue
                    if await el.get_attribute("disabled") is not None:
                        continue
                    label = await assistant.get_label_text(page, el)
                    log.info(f"LinkedIn: radio/checkbox '{label}'")
                    await assistant.select_radio_or_checkbox(page, el, label)
                    await page.wait_for_timeout(250)
                except Exception as e:
                    log.debug(f"LinkedIn radio/checkbox: {e}")

            # ── Upload resume ─────────────────────────────────────────────────
            for fi in await page.query_selector_all(f"{MODAL} input[type='file']"):
                try:
                    log.info("LinkedIn: uploading resume...")
                    print("[LinkedIn] 📄 Uploading resume...")
                    abs_resume = str(Path(resume_path).resolve())
                    await fi.set_input_files(abs_resume)
                    await page.wait_for_timeout(2000)
                except Exception as e:
                    log.warning(f"LinkedIn resume upload: {e}")

            # ── Determine which button to click ───────────────────────────────
            # Priority: Submit > Save > Review > Next > Continue
            submit_btn = None
            for sel in [
                "button[aria-label*='Submit application']",
                f"{MODAL} button:has-text('Submit application')",
                f"{MODAL} button:has-text('Submit')",
            ]:
                b = await page.query_selector(sel)
                if b and await b.is_visible():
                    submit_btn = b
                    break

            if submit_btn:
                if auto_submit:
                    log.info("LinkedIn: Clicking Submit application...")
                    print("[LinkedIn] ✅ Submitting application...")
                    await submit_btn.scroll_into_view_if_needed()
                    await submit_btn.click()
                    await page.wait_for_timeout(4000)
                    # Dismiss confirmation
                    for dismiss_sel in [
                        "button[aria-label*='Dismiss']",
                        "button:has-text('Done')",
                        "button:has-text('Close')",
                    ]:
                        d = await page.query_selector(dismiss_sel)
                        if d and await d.is_visible():
                            await d.click()
                            break
                    return True
                else:
                    log.info("LinkedIn: At final submit step — auto_submit=False, stopping here.")
                    print("[LinkedIn] ⏸ Ready to submit — review and click Submit yourself.")
                    return True

            # Any other navigation button
            next_btn = None
            for sel in [
                f"{MODAL} button[aria-label*='Continue to next step']",
                f"{MODAL} button[aria-label*='next step']",
                f"{MODAL} button[aria-label*='Review your application']",
                f"{MODAL} button:has-text('Review')",
                f"{MODAL} button:has-text('Next')",
                f"{MODAL} button:has-text('Continue')",
                f"{MODAL} button:has-text('Save')",
                f"{MODAL} button:has-text('Save and continue')",
            ]:
                b = await page.query_selector(sel)
                if b and await b.is_visible():
                    next_btn = b
                    break

            if next_btn:
                btn_label = ""
                try:
                    btn_label = (await next_btn.inner_text()).strip()
                except Exception:
                    pass
                log.info(f"LinkedIn: Clicking '{btn_label}' button...")
                print(f"[LinkedIn] → Clicking '{btn_label}'...")
                await next_btn.scroll_into_view_if_needed()
                await next_btn.click()
                await page.wait_for_timeout(2000)

                # Check for validation errors
                error_el = await page.query_selector(
                    ".artdeco-inline-feedback--error, "
                    ".fb-form-element__error-message, "
                    "[data-test-form-element-error]"
                )
                if error_el:
                    err_msg = (await error_el.inner_text()).strip()
                    log.warning(f"LinkedIn: Form error after clicking '{btn_label}': {err_msg}")
                    print(f"[LinkedIn] ⚠ Form error: {err_msg}")
                    return False
            else:
                log.warning("LinkedIn: No navigation button found — form may be stuck or done.")
                break

        log.warning("LinkedIn: Max steps reached without confirmation.")
        return False

