# Project Context

This is the job_copilot workspace.
1. The user encountered an issue while pulling `llama3` via Ollama, which was resolved by clearing partial blobs.
2. The user encountered a YAML parsing syntax error in `profiles/my_profile.yaml` at line 140 due to a stray `p```yaml` markdown block indicator. We successfully removed it.
3. The user encountered a Playwright startup error because Google Chrome was already running on the host machine using the targeted profile. We improved `core/browser.py` to catch this and raise a clean `ProfileLockedError`.
4. Configured Chrome profile selection to target the folder corresponding to `maheshtripathi.dev@gmail.com` which is `Profile 7`.
5. Reworked browser manager to link `Profile 7` as the default profile in a temporary User Data Dir to bypass Playwright's hardcoding.
6. Fixed job search flow to prioritize search keywords and locations configured in `profiles/my_profile.yaml` (e.g. Android Developer, Kotlin, Delhi NCR, Remote) instead of defaults (Python Developer, Backend Engineer) from `settings.yaml`.
7: Implemented optional LinkedIn, Indeed, and Naukri Easy Apply automation and form filling using ApplyAssistant (leveraging user profile details and local Ollama model context for custom questions) and automatic resume PDF uploading.

