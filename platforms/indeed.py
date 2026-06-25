from __future__ import annotations
import logging
import asyncio
from urllib.parse import quote_plus
from pathlib import Path

from playwright.async_api import Page, Frame

from core.pacing import Pacer
from core.apply_assistant import ApplyAssistant
from platforms.job import Job

log = logging.getLogger("copilot")

# ─────────────────────────────────────────────────────────────────────────────
# Selectors for the Indeed "Apply" button (right panel & modal)
# ─────────────────────────────────────────────────────────────────────────────
APPLY_BUTTON_SELECTORS = [
    # Indeed Easy Apply / IndeedApply component
    "button.ia-IndeedApplyButton",
    "#indeedApplyButton",
    "[data-testid='IndeedApplyButton']",
    "button[id*='indeedApplyButton']",
    # Generic "Apply now" variants on right panel
    "button:has-text('Apply now')",
    "a:has-text('Apply now')",
    "button:has-text('Apply with Indeed')",
    "a:has-text('Apply with Indeed')",
    # Localized / simplified variants
    "button:has-text('Easily apply')",
    "[data-testid='applyButton']",
    "[aria-label*='Apply']",
]

NEXT_BUTTON_SELECTORS = [
    "button:has-text('Continue')",
    "button:has-text('Next')",
    "button[type='submit']",
    "button:has-text('Review')",
    "button:has-text('Submit')",
]


class IndeedSearch:
    BASE = "https://in.indeed.com"

    def __init__(self, pacer: Pacer, max_results: int):
        self._pacer = pacer
        self._max = max_results

    # ─── Cloudflare guard ────────────────────────────────────────────────────

    async def _check_cloudflare(self, page: Page):
        try:
            cf_detected = False
            while True:
                title = await page.title()
                cf_active = (
                    "Just a moment" in title
                    or await page.query_selector("#challenge-running")
                    or await page.query_selector("#turnstile-wrapper")
                )
                if cf_active:
                    if not cf_detected:
                        cf_detected = True
                        log.warning("Indeed: Cloudflare challenge detected! Pausing for user resolution.")
                        print(
                            "\n[Indeed] ⚠ Cloudflare verification detected! "
                            "Please solve the Turnstile checkbox in the Chrome window..."
                        )
                    await page.wait_for_timeout(2000)
                else:
                    if cf_detected:
                        log.info("Indeed: Cloudflare resolved. Resuming...")
                        print("[Indeed] ✓ Cloudflare resolved. Resuming...")
                    break
        except Exception as e:
            log.warning(f"Error checking for Cloudflare: {e}")

    # ─── Login check ─────────────────────────────────────────────────────────

    async def is_logged_in(self, page: Page) -> bool:
        await page.goto(f"{self.BASE}/myjobs", wait_until="domcontentloaded")
        await self._check_cloudflare(page)
        await self._pacer.between_actions()
        return "account/login" not in page.url

    # ─── Search ──────────────────────────────────────────────────────────────

    async def search_jobs(self, page: Page, keyword: str, location: str) -> list[Job]:
        url = f"{self.BASE}/jobs?q={quote_plus(keyword)}&l={quote_plus(location)}&fromage=7"
        await page.goto(url, wait_until="domcontentloaded")
        await self._check_cloudflare(page)
        await self._pacer.between_actions()
        await self._pacer.gentle_scroll(page, steps=3)

        cards = await page.query_selector_all('[data-testid="slider_item"]')
        log.info(f"Indeed: found {len(cards)} cards for '{keyword}' in '{location}'")

        jobs: list[Job] = []
        for card in cards[: self._max]:
            try:
                link_el = await card.query_selector("a.jcs-JobTitle")
                if not link_el:
                    link_el = await card.query_selector("h2.jobTitle a")
                if not link_el:
                    link_el = await card.query_selector("a[data-jk]")

                if not link_el:
                    continue

                # Store the data-jk job key for panel-based apply (crucial!)
                jk = await link_el.get_attribute("data-jk")
                href = (await link_el.get_attribute("href")) or ""
                url_clean = self.BASE + href if href.startswith("/") else href

                title = (await link_el.inner_text()).strip()
                if not title:
                    title_el = await card.query_selector("h2.jobTitle span")
                    if title_el:
                        title = (await title_el.inner_text()).strip()
                if not title:
                    title = ((await link_el.get_attribute("title")) or "").strip()
                if not title:
                    continue

                company = "Unknown"
                for sel in [
                    '[data-testid="company-name"]',
                    "span.companyName",
                    ".company_location .companyName",
                    "span.css-63ocbo",
                    "span.css-1xiehca",
                ]:
                    company_el = await card.query_selector(sel)
                    if company_el:
                        company = (await company_el.inner_text()).strip()
                        break

                jobs.append(Job(
                    platform="indeed",
                    title=title,
                    company=company,
                    url=url_clean,
                    extra={"jk": jk, "search_url": url},
                ))
            except Exception as e:
                log.debug(f"Indeed card parse skipped: {e}")
        return jobs

    # ─── Read description ────────────────────────────────────────────────────

    async def open_and_read(self, page: Page, job: Job) -> str:
        """Navigate to the job page and read the description."""
        await page.goto(job.url, wait_until="domcontentloaded")
        await self._check_cloudflare(page)
        await self._pacer.between_actions()
        el = await page.query_selector("#jobDescriptionText")
        if el:
            return (await el.inner_text()).strip()
        # Also try the right-panel description that appears on search page
        el2 = await page.query_selector("[data-testid='jobDescriptionText']")
        if el2:
            return (await el2.inner_text()).strip()
        return ""

    # ─── Main apply entry ────────────────────────────────────────────────────

    async def attempt_easy_apply(
        self,
        page: Page,
        resume_path: str,
        assistant: ApplyAssistant,
        auto_submit: bool = False,
        job: Job | None = None,
    ) -> bool:
        """
        Core Indeed apply strategy:
        1. Navigate to the search results page for this job (using its search_url),
           then click the card to load the right-panel with the Apply button.
        2. OR navigate to the viewjob page (in.indeed.com/viewjob?jk=...) which
           shows the Apply button in an iframe.
        3. Click Apply → handle the multi-step Easy Apply modal.
        4. Fill all fields, upload resume, proceed through steps, and submit.
        """
        jk = (job.extra or {}).get("jk") if job else None
        search_url = (job.extra or {}).get("search_url") if job else None

        apply_page: Page | Frame = page

        # Strategy A: navigate to the viewjob page which has the right panel embedded
        if jk:
            viewjob_url = f"{self.BASE}/viewjob?jk={jk}"
            log.info(f"Indeed: navigating to viewjob page: {viewjob_url}")
            await page.goto(viewjob_url, wait_until="domcontentloaded")
            await self._check_cloudflare(page)
            await page.wait_for_timeout(2000)

        apply_btn = await self._find_apply_button(page)

        # Strategy B: if not found on viewjob, try via search results panel
        if not apply_btn and search_url:
            log.info("Indeed: Apply button not on viewjob page. Trying search results panel approach...")
            apply_btn, page = await self._find_apply_in_search_panel(page, search_url, jk, job)

        if not apply_btn:
            log.warning("Indeed: No 'Apply' button found on any page variant. Cannot auto-apply.")
            return False

        # ── Click Apply and handle what opens ───────────────────────────────
        log.info("Indeed: Clicking Apply button...")
        print(f"\n[Indeed] → Clicking Apply button...")

        apply_modal_page: Page | Frame = page
        try:
            async with page.context.expect_page(timeout=6000) as new_page_event:
                await apply_btn.scroll_into_view_if_needed()
                await apply_btn.click()
            apply_modal_page = await new_page_event.value
            await apply_modal_page.wait_for_load_state("domcontentloaded")
            log.info("Indeed: Apply opened in a new tab/window.")
        except Exception:
            # No new tab — stays on same page (modal or inline form)
            log.info("Indeed: Apply opened inline (no new tab). Checking for modal...")
            await page.wait_for_timeout(2000)
            apply_modal_page = page

        await self._check_cloudflare(apply_modal_page)

        # ── Fill multi-step form ─────────────────────────────────────────────
        return await self._fill_apply_form(
            apply_modal_page, resume_path, assistant, auto_submit
        )

    # ─── Find apply button ───────────────────────────────────────────────────

    async def _find_apply_button(self, page: Page):
        """Try all known selectors on page and its iframes."""
        # First on the main frame
        for sel in APPLY_BUTTON_SELECTORS:
            try:
                btn = await page.query_selector(sel)
                if btn and await btn.is_visible():
                    log.info(f"Indeed: Found Apply button with selector '{sel}' on main frame")
                    return btn
            except Exception:
                pass

        # Then in sub-iframes (Indeed often embeds the apply button in an iframe)
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            for sel in APPLY_BUTTON_SELECTORS:
                try:
                    btn = await frame.query_selector(sel)
                    if btn and await btn.is_visible():
                        log.info(f"Indeed: Found Apply button in iframe '{frame.name}' with selector '{sel}'")
                        return btn
                except Exception:
                    pass

        log.info("Indeed: Apply button not found on current page.")
        return None

    # ─── Find apply via search results right panel ───────────────────────────

    async def _find_apply_in_search_panel(self, page: Page, search_url: str, jk: str | None, job: Job | None):
        """
        Navigate to the search results page and click the job card to load
        its detail in the right panel, then find the Apply button there.
        """
        try:
            await page.goto(search_url, wait_until="domcontentloaded")
            await self._check_cloudflare(page)
            await page.wait_for_timeout(2000)

            # Find and click the job card that matches our job key
            clicked = False
            if jk:
                card_link = await page.query_selector(f"a[data-jk='{jk}']")
                if not card_link:
                    card_link = await page.query_selector(f"a[href*='jk={jk}']")
                if card_link:
                    await card_link.scroll_into_view_if_needed()
                    await card_link.click()
                    await page.wait_for_timeout(2500)
                    clicked = True

            if not clicked and job:
                # Fallback: find by title text
                cards = await page.query_selector_all("h2.jobTitle a, a.jcs-JobTitle")
                for c in cards:
                    txt = (await c.inner_text()).strip().lower()
                    if job.title.lower()[:20] in txt:
                        await c.scroll_into_view_if_needed()
                        await c.click()
                        await page.wait_for_timeout(2500)
                        clicked = True
                        break

            if clicked:
                apply_btn = await self._find_apply_button(page)
                if apply_btn:
                    return apply_btn, page
        except Exception as e:
            log.warning(f"Indeed: search panel strategy failed: {e}")

        return None, page

    # ─── Fill multi-step form ────────────────────────────────────────────────

    async def _fill_apply_form(
        self,
        apply_page,
        resume_path: str,
        assistant: ApplyAssistant,
        auto_submit: bool,
    ) -> bool:
        """Fill each step of the Indeed Easy Apply form and navigate through."""
        max_steps = 20
        step = 0
        last_url = ""

        while step < max_steps:
            step += 1
            log.info(f"Indeed Apply: processing step {step}")
            print(f"[Indeed] ⟳ Apply step {step}...")

            # Wait for any dynamic loading
            await apply_page.wait_for_timeout(1500)

            # Detect if we landed on a success / confirmation page
            try:
                cur_url = apply_page.url
                page_text = await apply_page.inner_text("body")
            except Exception:
                log.warning("Indeed: lost page context during apply.")
                return False

            if any(kw in page_text.lower() for kw in [
                "application submitted", "you've applied", "application received",
                "successfully applied", "your application was sent"
            ]):
                log.info("Indeed: Application submitted successfully!")
                print("[Indeed] ✅ Application submitted successfully!")
                return True

            # ── Resume / File upload ─────────────────────────────────────────
            await self._handle_file_upload(apply_page, resume_path)

            # ── Text inputs & textareas ──────────────────────────────────────
            await self._handle_text_inputs(apply_page, assistant)

            # ── Select dropdowns ─────────────────────────────────────────────
            await self._handle_selects(apply_page, assistant)

            # ── Radio buttons & checkboxes ───────────────────────────────────
            await self._handle_radios_checkboxes(apply_page, assistant)

            # ── Find and click the next/continue/submit button ───────────────
            next_btn = None
            for sel in NEXT_BUTTON_SELECTORS:
                try:
                    btn = await apply_page.query_selector(sel)
                    if btn and await btn.is_visible():
                        next_btn = btn
                        break
                except Exception:
                    pass

            if not next_btn:
                log.warning("Indeed Apply: No next/submit button found. Checking if done...")
                # Maybe the form finished without explicit confirmation
                break

            btn_text = ""
            try:
                btn_text = (await next_btn.inner_text()).strip().lower()
            except Exception:
                pass

            is_final = any(kw in btn_text for kw in ["submit", "apply", "send application", "finish"])

            if is_final:
                if auto_submit:
                    log.info(f"Indeed: Clicking final submit button: '{btn_text}'")
                    print(f"[Indeed] ✅ Submitting application (auto_submit=True)...")
                    await next_btn.click()
                    await apply_page.wait_for_timeout(4000)
                    return True
                else:
                    log.info(f"Indeed: Reached final submit step. auto_submit=False — stopping here.")
                    print(
                        f"[Indeed] ⏸ Application filled up to the final step.\n"
                        f"  auto_submit is OFF. Please review and click '{btn_text}' yourself."
                    )
                    return True
            else:
                log.info(f"Indeed: Clicking '{btn_text}' to go to next step...")
                new_url = apply_page.url
                await next_btn.scroll_into_view_if_needed()
                await next_btn.click()
                await apply_page.wait_for_timeout(2500)

                # If URL didn't change and we aren't making progress, bail
                if apply_page.url == last_url and apply_page.url == new_url:
                    log.warning("Indeed Apply: URL didn't change after click — may be stuck.")
                    break
                last_url = apply_page.url

        log.warning("Indeed Apply: Max steps reached or flow ended without confirmation.")
        return False

    # ─── Field helpers ───────────────────────────────────────────────────────

    async def _handle_file_upload(self, page, resume_path: str):
        file_inputs = await page.query_selector_all("input[type='file']")
        for fi in file_inputs:
            try:
                if not await fi.is_visible():
                    continue
                log.info("Indeed: Uploading resume...")
                print("[Indeed] 📄 Uploading resume...")
                abs_resume = str(Path(resume_path).resolve())
                await fi.set_input_files(abs_resume)
                await page.wait_for_timeout(2000)
            except Exception as e:
                log.warning(f"Indeed: File upload error: {e}")

    async def _handle_text_inputs(self, page, assistant: ApplyAssistant):
        inputs = await page.query_selector_all(
            "input[type='text'], input[type='email'], input[type='tel'], "
            "input[type='number'], input:not([type]), textarea"
        )
        for el in inputs:
            try:
                if not await el.is_visible():
                    continue
                if await el.get_attribute("disabled") is not None:
                    continue
                if await el.get_attribute("readonly") is not None:
                    continue
                label = await assistant.get_label_text(page, el)
                try:
                    val = await el.input_value()
                except Exception:
                    val = ""
                if not val.strip():
                    log.info(f"Indeed: Filling text field '{label}'")
                    await assistant.fill_text_field(page, el, label)
                    await page.wait_for_timeout(400)
            except Exception as e:
                log.debug(f"Indeed text input error: {e}")

    async def _handle_selects(self, page, assistant: ApplyAssistant):
        selects = await page.query_selector_all("select")
        for el in selects:
            try:
                if not await el.is_visible():
                    continue
                if await el.get_attribute("disabled") is not None:
                    continue
                label = await assistant.get_label_text(page, el)
                try:
                    val = await el.input_value()
                except Exception:
                    val = ""
                if not val or not val.strip():
                    log.info(f"Indeed: Selecting dropdown for '{label}'")
                    await assistant.select_dropdown_option(page, el, label)
                    await page.wait_for_timeout(400)
            except Exception as e:
                log.debug(f"Indeed select error: {e}")

    async def _handle_radios_checkboxes(self, page, assistant: ApplyAssistant):
        elements = await page.query_selector_all("input[type='radio'], input[type='checkbox']")
        for el in elements:
            try:
                if not await el.is_visible():
                    continue
                if await el.get_attribute("disabled") is not None:
                    continue
                label = await assistant.get_label_text(page, el)
                log.info(f"Indeed: Handling radio/checkbox '{label}'")
                await assistant.select_radio_or_checkbox(page, el, label)
                await page.wait_for_timeout(250)
            except Exception as e:
                log.debug(f"Indeed radio/checkbox error: {e}")
