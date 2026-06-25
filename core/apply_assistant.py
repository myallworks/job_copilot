"""core/apply_assistant.py — Automates form field matching and filling using user profile & Ollama."""
from __future__ import annotations
import logging
import json
import re
from pathlib import Path
from playwright.async_api import Page, ElementHandle
from core.ollama_client import OllamaClient

log = logging.getLogger("copilot")

class ApplyAssistant:
    def __init__(self, ollama_client: OllamaClient, profile: dict):
        self.ollama = ollama_client
        self.profile = profile

    async def get_label_text(self, page: Page, input_el: ElementHandle) -> str:
        """Find the label text associated with the input element."""
        # 1. Check id and matching label for="id"
        input_id = await input_el.get_attribute("id")
        if input_id:
            label_el = await page.query_selector(f"label[for='{input_id}']")
            if label_el:
                text = await label_el.inner_text()
                if text.strip():
                    return text.strip()

        # 2. Check parent/ancestor text or aria-label
        aria_label = await input_el.get_attribute("aria-label")
        if aria_label:
            return aria_label.strip()

        placeholder = await input_el.get_attribute("placeholder")
        if placeholder:
            return placeholder.strip()

        # 3. Look for adjacent or parent header elements in the form row
        parent = await input_el.evaluate_handle("el => el.closest('.fb-form-element, .jobs-easy-apply-form-section__grouping, .jobs-easy-apply-form-element')")
        if parent:
            # Try to get text of label inside parent
            label_el = await parent.query_selector("label")
            if label_el:
                text = await label_el.inner_text()
                if text.strip():
                    return text.strip()
            # Fallback to parent text (excluding input value)
            text = await parent.inner_text()
            # Clean up the text (strip excess lines)
            lines = [line.strip() for line in text.split("\n") if line.strip()]
            if lines:
                return " ".join(lines[:2]) # return first 2 lines as potential label/context

        return ""

    async def answer_question(self, question: str, field_type: str = "text") -> str:
        """Formulate an answer to a question based on profile info and Ollama."""
        q_lower = question.lower()

        # Standard heuristics first to avoid hitting LLM for obvious fields
        if "first name" in q_lower:
            return self.profile.get("personal", {}).get("full_name", "").split(" ")[0]
        if "last name" in q_lower:
            parts = self.profile.get("personal", {}).get("full_name", "").split(" ")
            return parts[-1] if len(parts) > 1 else ""
        if "full name" in q_lower or "name" in q_lower and not ("company" in q_lower or "school" in q_lower or "university" in q_lower):
            return self.profile.get("personal", {}).get("full_name", "")
        if "email" in q_lower:
            return self.profile.get("personal", {}).get("email", "")
        if "phone" in q_lower or "mobile" in q_lower or "contact number" in q_lower:
            return self.profile.get("personal", {}).get("phone", "")
        if "linkedin" in q_lower:
            return self.profile.get("personal", {}).get("linkedin_url", "")
        if "github" in q_lower:
            return self.profile.get("personal", {}).get("github_url", "")
        if "address" in q_lower or "city" in q_lower or "location" in q_lower:
            return self.profile.get("personal", {}).get("location", "")

        # Check pre-defined form answers
        form_answers = self.profile.get("form_answers", {})
        for key, val in form_answers.items():
            key_clean = key.replace("_", " ")
            if key_clean in q_lower:
                return str(val)

        # Ask local Ollama to resolve the answer based on profile
        profile_summary = json.dumps({
            "personal": self.profile.get("personal"),
            "summary": self.profile.get("summary"),
            "skills": self.profile.get("skills"),
            "experience_summary": [
                {"title": exp.get("title"), "company": exp.get("company"), "duration": exp.get("duration")}
                for exp in self.profile.get("experience", [])
            ],
            "form_answers": form_answers
        }, indent=2)

        prompt = f"""
You are an assistant filling out a job application form.
Here is the applicant's profile data:
{profile_summary}

Question to answer: "{question}"
Field type requested: {field_type}

Please provide a concise, accurate answer to this question on behalf of the applicant based strictly on their profile details.
Rules:
1. For numeric or experience questions, specify the number (e.g. "4").
2. For yes/no, output exactly "Yes" or "No".
3. For text questions, provide the exact direct response. Do not include introductory text like "Based on the profile...".
4. If the info is not in the profile, provide a sensible default or "Yes" if it asks about authorization/visa to work in their home country, or "No" if it asks if they require visa sponsorship (assuming they are applying locally).

Response:"""
        
        try:
            ans = await self.ollama.generate(prompt=prompt, system="You are a precise form-filling assistant. Output only the final value/answer, with no surrounding explanations.")
            ans_clean = ans.strip().strip('"').strip("'")
            log.info(f"Ollama answered question '{question}' with: '{ans_clean}'")
            return ans_clean
        except Exception as e:
            log.error(f"Error getting answer from Ollama: {e}")
            return "Yes" if "authorized" in q_lower or "legally" in q_lower else "4"

    async def fill_text_field(self, page: Page, input_el: ElementHandle, label: str):
        """Fill a text input or textarea."""
        ans = await self.answer_question(label, "text")
        await input_el.click()
        # Select all and delete to clear existing text
        await page.keyboard.press("Meta+A" if "darwin" in page.context.browser.version.lower() else "Control+A")
        await page.keyboard.press("Backspace")
        await input_el.type(ans, delay=50)

    async def select_dropdown_option(self, page: Page, select_el: ElementHandle, label: str):
        """Select an option from a <select> dropdown."""
        options = await select_el.query_selector_all("option")
        opt_texts = []
        for opt in options:
            val = await opt.get_attribute("value")
            text = await opt.inner_text()
            if val and val != "":
                opt_texts.append((val, text.strip()))

        if not opt_texts:
            return

        # Use Ollama to choose the best option
        options_list_str = "\n".join([f"- Value: '{val}', Text: '{txt}'" for val, txt in opt_texts])
        prompt = f"""
Choose the best matching dropdown option for the question: "{label}".
Options:
{options_list_str}

Based on the applicant's details, return only the EXACT value of the selected option from the list above. No other text.
Response:"""
        try:
            chosen = await self.ollama.generate(prompt=prompt, system="Output only the exact value attribute value of the selected option, nothing else.")
            chosen = chosen.strip().strip('"').strip("'")
            # Verify if chosen is one of the values
            valid_values = [v for v, _ in opt_texts]
            if chosen in valid_values:
                await select_el.select_option(value=chosen)
                log.info(f"Selected dropdown '{label}' with value '{chosen}'")
            else:
                # Fallback to first non-empty option
                await select_el.select_option(value=opt_texts[0][0])
        except Exception as e:
            log.error(f"Dropdown selection failed: {e}")

    async def select_radio_or_checkbox(self, page: Page, input_el: ElementHandle, label: str):
        """Decide whether to check a checkbox or click a radio button."""
        input_type = await input_el.get_attribute("type")
        ans = await self.answer_question(label, input_type or "radio")
        ans_lower = ans.lower()

        # For checkboxes, check if the response indicates agreement
        if input_type == "checkbox":
            is_checked = await input_el.is_checked()
            should_check = "yes" in ans_lower or "true" in ans_lower or "agree" in ans_lower or "accept" in ans_lower
            if should_check and not is_checked:
                await input_el.check()
            elif not should_check and is_checked:
                await input_el.uncheck()
        else:
            # Radio button
            # For radios, click if the label matches our answer (e.g. Yes/No) or if it's the correct option
            is_checked = await input_el.is_checked()
            if not is_checked:
                # Get the text next to this specific radio button
                radio_id = await input_el.get_attribute("id")
                radio_label_text = ""
                if radio_id:
                    lbl = await page.query_selector(f"label[for='{radio_id}']")
                    if lbl:
                        radio_label_text = (await lbl.inner_text()).lower().strip()
                
                if not radio_label_text:
                    parent_lbl = await input_el.evaluate_handle("el => el.closest('label')")
                    if parent_lbl:
                        radio_label_text = (await parent_lbl.inner_text()).lower().strip()

                if ans_lower in radio_label_text or radio_label_text in ans_lower:
                    await input_el.click()
                elif "yes" in ans_lower and ("yes" in radio_label_text or "agree" in radio_label_text or "true" in radio_label_text):
                    await input_el.click()
                elif "no" in ans_lower and ("no" in radio_label_text or "disagree" in radio_label_text or "false" in radio_label_text):
                    await input_el.click()
