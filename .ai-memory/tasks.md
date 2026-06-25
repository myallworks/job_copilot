# Tasks

- [x] Clear partial/corrupted download files from `/Users/mahesh/Models/blobs/` and re-pull
- [x] Pull `llama3` again using `ollama pull llama3`
- [x] Verify the pull completed successfully
- [x] Fix syntax error in `profiles/my_profile.yaml` (`p```yaml` stray text)
- [x] Improve browser launch handling in `core/browser.py` to catch active Chrome profiles and raise `ProfileLockedError`
- [x] Find and configure Chrome profile matching `maheshtripathi.dev@gmail.com` (`Profile 7`)
- [x] Resolve Playwright's hardcoded `--profile-directory=Default` limitation by using a temporary directory with a symlink pointing to the real `Profile 7`
- [x] Parse Chrome's Local State to retrieve profiles and emails
- [x] Match profile directory automatically using the configured email in the user profile
- [x] Implement CLI interactive profile selection and settings persistence
- [x] Add CDP connection support to BrowserManager in `core/browser.py`
- [x] Add interactive connection mode prompt (Launch vs CDP) at startup in `main.py`
- [x] Verify both connection modes (Launch and CDP) work correctly
- [x] Add automation detection bypass options to launch_persistent_context in `core/browser.py`
- [x] Verify Google sign-in works without triggering security blocks
- [x] Load search keywords and preferred locations dynamically from `profiles/my_profile.yaml` instead of hardcoding python developer/backend engineer from `settings.yaml`
- [ ] Direct launch_persistent_context to the real Chrome User Data Directory with --profile-directory arg
- [ ] Verify Chrome sessions and cookies are fully preserved without logout
- [x] Create implementation plan and obtain approval for LinkedIn Easy Apply automation
- [x] Implement settings additions for `apply:enable_auto_apply` and `apply:resume_path`
- [x] Create `core/apply_assistant.py` for form filling logic using profile details
- [x] Integrate Easy Apply flow in `platforms/linkedin.py` and `main.py`
- [x] Implement Indeed Apply automation in `platforms/indeed.py`
- [x] Implement Naukri Apply automation in `platforms/naukri.py`
- [x] Enhance Indeed Easy Apply form-filling functionality (add support for selects, radios, checkboxes, and number fields)
- [ ] Verify Indeed Easy Apply flow works end-to-end

