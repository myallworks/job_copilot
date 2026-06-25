#!/usr/bin/env python3
"""main.py — JobCopilot CLI entry point.

Workflow: search → score with local AI → draft cover letter → open the job
in your real visible browser tab → wait for YOU to click Apply/Submit
yourself → move to the next one when you're ready.

Claude never clicks Apply. Claude never types your password. You are
driving your own logged-in browser the whole time.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

sys.path.insert(0, str(Path(__file__).parent))

from config.loader import load_settings, load_profile, resolve_chrome_profile_dir, get_chrome_profiles, find_profile_by_email
import re
from core.browser import BrowserManager, ProfileLockedError
from core.pacing import Pacer
from core.tracker import Tracker
from core.ollama_client import OllamaClient
from core.scorer import JobScorer
from core.cover_letter import CoverLetterGenerator
from platforms.linkedin import LinkedInSearch
from platforms.indeed import IndeedSearch
from platforms.naukri import NaukriSearch

app = typer.Typer(help="JobCopilot — finds & scores jobs, you click Apply yourself")
console = Console()

PLATFORM_MAP = {
    "linkedin": LinkedInSearch,
    "indeed": IndeedSearch,
    "naukri": NaukriSearch,
}


def setup_logging(cfg: dict) -> logging.Logger:
    Path(cfg["log_file"]).parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(cfg["log_file"])]
    logging.basicConfig(
        level=getattr(logging, cfg.get("level", "INFO")),
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )
    return logging.getLogger("copilot")


@app.command()
def run(
    platform: Optional[str] = typer.Option(None, "--platform", help="Run only this platform"),
    keyword: Optional[str] = typer.Option(None, "--keyword", help="Override search keyword"),
    auto_advance: bool = typer.Option(
        False, "--auto-advance",
        help="Don't pause for Enter between jobs (still never auto-clicks Apply)"
    ),
    select_profile: bool = typer.Option(
        False, "--select-profile",
        help="Interactively choose from available Chrome profiles"
    ),
    settings_path: Optional[str] = typer.Option(None, "--settings"),
    profile_path: Optional[str] = typer.Option(None, "--profile"),
):
    """Search and review jobs. Opens YOUR real Chrome window — you click Apply yourself."""
    asyncio.run(_orchestrate(platform, keyword, auto_advance, settings_path, profile_path, select_profile))



@app.command()
def status():
    """Show recently reviewed jobs."""
    cfg = load_settings()
    tracker = Tracker(cfg["logging"]["db_path"])
    tracker.recent(30)
    tracker.print_summary()


@app.command()
def check_ollama():
    """Verify Ollama is running and the configured model is pulled."""
    async def _check():
        cfg = load_settings()
        client = OllamaClient(cfg["ollama"])
        if not await client.is_available():
            console.print(f"[red]✗ Ollama not reachable at {cfg['ollama']['base_url']}[/red]")
            console.print("Start it with: [bold]ollama serve[/bold]")
            return
        models = await client.list_models()
        pulled = await client.model_is_pulled()
        status_str = "[green]✓ pulled[/green]" if pulled else "[red]✗ NOT pulled[/red]"
        console.print(Panel(
            f"[green]✓ Ollama is running[/green]\n"
            f"Configured model: [bold]{cfg['ollama']['model']}[/bold] — {status_str}\n"
            f"Available models: {', '.join(models) if models else '(none found)'}",
            title="Ollama Status",
        ))
        if not pulled:
            console.print(f"Run: [bold]ollama pull {cfg['ollama']['model']}[/bold]")
    asyncio.run(_check())


@app.command()
def find_profile():
    """Print where this tool will look for your Chrome profile on this OS."""
    cfg = load_settings()
    from config.loader import resolve_chrome_profile_dir
    path = resolve_chrome_profile_dir(cfg["browser"])
    exists = "[green]exists[/green]" if path.exists() else "[red]NOT FOUND[/red]"
    console.print(Panel(
        f"Looking for: [bold]{path}[/bold]\nStatus: {exists}\n\n"
        "To find your real profile path: open Chrome → go to "
        "[bold]chrome://version[/bold] → check the 'Profile Path' row.\n"
        "If it doesn't match, edit config/settings.yaml under 'browser:'.",
        title="Chrome Profile Check",
    ))


# ── core orchestrator ─────────────────────────────────────────────
async def _orchestrate(
    only_platform: Optional[str],
    keyword_override: Optional[str],
    auto_advance: bool,
    settings_path: Optional[str],
    profile_path: Optional[str],
    select_profile: bool = False,
):
    cfg = load_settings(settings_path)
    profile = load_profile(profile_path)
    log = setup_logging(cfg["logging"])

    console.print(Panel(
        "[bold]JobCopilot[/bold] — assistive mode\n"
        "I will open jobs in your real browser and draft cover letters.\n"
        "[yellow]You click every Apply / Submit button yourself.[/yellow]",
        style="blue",
    ))

    # Prompt user for connection mode
    console.print("\n[bold]Select Chrome Connection Mode:[/bold]")
    console.print("  [1] Launch Chrome automatically (using persistent context)")
    console.print("  [2] Connect to an already running Chrome (Remote Debugging port 9222)")
    conn_choice = Prompt.ask("Choose connection mode", choices=["1", "2"], default="1")

    cdp_url = None
    if conn_choice == "2":
        cdp_url = "http://localhost:9222"
        connected = False
        while not connected:
            try:
                import httpx
                response = httpx.get("http://localhost:9222/json/version", timeout=2.0)
                if response.status_code == 200:
                    connected = True
                else:
                    raise Exception("Status code not 200")
            except Exception:
                console.print("\n[red]✗ Could not detect Chrome running on debugging port 9222.[/red]")
                console.print("Please copy and paste the command below in your terminal to start Chrome in debugging mode:")
                console.print("\n  [bold cyan]/Applications/Google\\ Chrome.app/Contents/MacOS/Google\\ Chrome --remote-debugging-port=9222[/bold cyan]\n")
                console.print("[dim]Or open this URL in your desired profile to verify: http://localhost:9222/json/version[/dim]")
                retry = Prompt.ask("Press [bold]Enter[/bold] to retry connection, or type [bold]c[/bold] to cancel and launch automatically", default="")
                if retry.lower().strip() == "c":
                    cdp_url = None
                    break

    # Resolve Chrome user-data-dir and load profiles from Local State
    user_data_dir = resolve_chrome_profile_dir(cfg["browser"])
    profiles = get_chrome_profiles(user_data_dir)
    selected_dir = None
    email_to_match = profile.get("personal", {}).get("email", "")

    if not cdp_url:
        # Try automatic matching if select_profile is not forced
        if not select_profile:
            conf_dir = cfg["browser"].get("profile_directory")
            if conf_dir and (user_data_dir / conf_dir).exists():
                selected_dir = conf_dir
            else:
                matched = find_profile_by_email(profiles, email_to_match)
                if matched:
                    console.print(f"[green]✓ Automatically matched Chrome profile for '{email_to_match}': {matched}[/green]")
                    selected_dir = matched

        # Prompt user if profile is not resolved or select_profile is forced
        if not selected_dir or select_profile:
            if not profiles:
                console.print("[yellow]No Chrome profiles found in Local State. Falling back to default settings.[/yellow]")
                selected_dir = cfg["browser"].get("profile_directory", "Default")
            else:
                console.print("\n[bold]Select Chrome Profile to Use:[/bold]")
                profile_list = list(profiles.items())
                for idx, (folder, info) in enumerate(profile_list, 1):
                    name_str = info.get("name", "")
                    email_str = info.get("email", "")
                    desc = f" ({name_str})" if name_str else ""
                    desc += f" - {email_str}" if email_str else ""
                    console.print(f"  [{idx}] [bold]{folder}[/bold]{desc}")
                
                conf_dir = cfg["browser"].get("profile_directory", "Default")
                default_idx = 1
                for idx, (folder, _) in enumerate(profile_list, 1):
                    if folder == conf_dir:
                        default_idx = idx
                        break
                
                choice = Prompt.ask(
                    f"Choose profile (1-{len(profile_list)})",
                    default=str(default_idx)
                )
                try:
                    choice_idx = int(choice) - 1
                    if 0 <= choice_idx < len(profile_list):
                        selected_dir = profile_list[choice_idx][0]
                    else:
                        selected_dir = conf_dir
                except ValueError:
                    selected_dir = conf_dir
                
                if selected_dir != conf_dir:
                    save_pref = Prompt.ask(
                        f"Would you like to save '{selected_dir}' as your default profile in settings.yaml? (y/n)",
                        default="n"
                    )
                    if save_pref.lower().strip() == "y":
                        try:
                            settings_file = Path(settings_path) if settings_path else (Path(__file__).parent / "config" / "settings.yaml")
                            content = settings_file.read_text(encoding="utf-8")
                            updated_content = re.sub(
                                r"(profile_directory:\s*)\"[^\"]*\"",
                                f'\\g<1>"{selected_dir}"',
                                content
                            )
                            if updated_content == content:
                                updated_content = re.sub(
                                    r"(profile_directory:\s*)[^\s#\n]+",
                                    f'\\g<1>"{selected_dir}"',
                                    content
                                )
                            settings_file.write_text(updated_content, encoding="utf-8")
                            console.print(f"[green]✓ Updated settings.yaml: profile_directory is now \"{selected_dir}\"[/green]")
                        except Exception as e:
                            console.print(f"[yellow]Failed to save profile preference to settings.yaml: {e}[/yellow]")

        cfg["browser"]["profile_directory"] = selected_dir

    pacer = Pacer(cfg["pacing"])
    tracker = Tracker(cfg["logging"]["db_path"])
    ollama = OllamaClient(cfg["ollama"])
    scorer = JobScorer(ollama, profile)
    cover_gen = CoverLetterGenerator(ollama, profile, cfg["output"]["cover_letters_dir"])

    if not await ollama.is_available():
        console.print(
            "[red]Ollama is not running.[/red] Start it in another terminal with: "
            "[bold]ollama serve[/bold]\nThen run [bold]python main.py check-ollama[/bold] to confirm."
        )
        return
    if not await ollama.model_is_pulled():
        console.print(
            f"[red]Model '{cfg['ollama']['model']}' is not pulled.[/red] Run: "
            f"[bold]ollama pull {cfg['ollama']['model']}[/bold]"
        )
        return

    blocked = {c.lower().strip() for c in cfg.get("blocked_companies", [])}
    profile_keywords = profile.get("job_search_keywords")
    if not profile_keywords and "preferences" in profile:
        profile_keywords = profile["preferences"].get("desired_roles")

    keywords = [keyword_override] if keyword_override else (profile_keywords or cfg["search"]["keywords"])
    locations = profile.get("preferences", {}).get("preferred_locations") or cfg["search"]["locations"]
    min_score = cfg["search"]["min_relevance_score"]
    max_results = cfg["search"]["max_results_per_platform"]

    browser = BrowserManager(cfg["browser"])
    try:
        await browser.start(cdp_url=cdp_url)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        return
    except ProfileLockedError as e:
        console.print(f"[red]{e}[/red]")
        return

    platforms_to_run = {
        name: cls
        for name, cls in PLATFORM_MAP.items()
        if (only_platform is None or name == only_platform)
        and cfg["platforms"].get(name, {}).get("enabled", False)
    }
    if not platforms_to_run:
        console.print("[yellow]No enabled platforms match your selection. Check config/settings.yaml[/yellow]")
        await browser.stop()
        return

    jobs_reviewed = 0
    try:
        for platform_name, SearchClass in platforms_to_run.items():
            console.rule(f"[bold]{platform_name.upper()}[/bold]")
            searcher = SearchClass(pacer, max_results)
            page = await browser.context.new_page()

            try:
                logged_in = await searcher.is_logged_in(page)
            except Exception as e:
                log.warning(f"{platform_name}: login check failed: {e}")
                logged_in = False

            if not logged_in:
                console.print(
                    f"[yellow]You don't look logged into {platform_name} in this Chrome "
                    f"profile.[/yellow] Please log in manually in the open window, then press Enter."
                )
                Prompt.ask("Press Enter once you're logged in", default="")

            for kw in keywords:
                for loc in locations:
                    console.print(f"\n[dim]Searching {platform_name}: '{kw}' in '{loc}'…[/dim]")
                    try:
                        jobs = await searcher.search_jobs(page, kw, loc)
                    except Exception as e:
                        log.error(f"{platform_name} search failed for '{kw}'/'{loc}': {e}")
                        console.print(f"[red]Search failed on {platform_name}: {e}[/red]")
                        continue

                    for job in jobs:
                        if job.company.lower().strip() in blocked:
                            tracker.record(job.platform, job.title, job.company, job.url, decision="blocked")
                            continue
                        if tracker.already_seen(job.url):
                            continue

                        try:
                            description = await searcher.open_and_read(page, job)
                        except Exception as e:
                            log.warning(f"Could not read description for {job.title}: {e}")
                            description = ""

                        result = await scorer.score(job.title, job.company, description)

                        if result.score < min_score:
                            tracker.record(
                                job.platform, job.title, job.company, job.url,
                                score=result.score, decision="skipped_low_score",
                            )
                            console.print(
                                f"  [dim]✗ {result.score}/100 — {job.title} @ {job.company} "
                                f"(below threshold, hidden)[/dim]"
                            )
                            continue

                        cover_letter = ""
                        cl_path = None
                        if cfg["output"].get("save_cover_letters", True):
                            try:
                                cover_letter = await cover_gen.generate(job.title, job.company, description)
                                cl_path = str(
                                    Path(cfg["output"]["cover_letters_dir"])
                                    / f"{job.company}_{job.title}.txt"
                                )
                            except Exception as e:
                                log.warning(f"Cover letter generation failed: {e}")

                        tracker.record(
                            job.platform, job.title, job.company, job.url,
                            score=result.score, cover_letter_path=cl_path, decision="shown",
                        )

                        console.print(Panel(
                            f"[bold]{job.title}[/bold] @ {job.company}\n"
                            f"Match score: [bold green]{result.score}/100[/bold green] — {result.reason}\n"
                            + (f"Missing: {', '.join(result.missing)}\n" if result.missing else "")
                            + f"\n[dim]{job.url}[/dim]"
                            + (f"\n\n[bold]Draft cover letter saved to:[/bold] {cl_path}" if cl_path else ""),
                            title=f"{job.platform.upper()} match",
                            border_style="green",
                        ))

                        if cover_letter:
                            console.print(Panel(cover_letter, title="Cover letter draft (edit before using)"))

                        # Open the job for review and auto-apply if enabled
                        review_page = await browser.context.new_page()
                        await review_page.goto(job.url, wait_until="domcontentloaded")

                        apply_cfg = cfg.get("apply", {})
                        enable_auto_apply = apply_cfg.get("enable_auto_apply", False)

                        if enable_auto_apply and hasattr(searcher, "attempt_easy_apply"):
                            from core.apply_assistant import ApplyAssistant
                            assistant = ApplyAssistant(ollama, profile)
                            resume_path = apply_cfg.get("resume_path", "resume/Mahesh_Tripathi_Android_Resume.pdf")
                            auto_submit = apply_cfg.get("auto_submit", False)

                            console.print(f"[cyan]→ Auto-apply enabled. Attempting Apply for {job.title} on {platform_name}...[/cyan]")
                            try:
                                success = await searcher.attempt_easy_apply(
                                    review_page,
                                    resume_path=resume_path,
                                    assistant=assistant,
                                    auto_submit=auto_submit,
                                    job=job,
                                )
                                if success:
                                    console.print(f"[green]✓ Apply flow completed successfully on {platform_name}.[/green]")
                                    tracker.record(
                                        job.platform, job.title, job.company, job.url,
                                        score=result.score, cover_letter_path=cl_path,
                                        decision="applied" if auto_submit else "review_ready"
                                    )
                                    # Auto-advance: skip prompt, move to next job immediately
                                    jobs_reviewed += 1
                                    await pacer.between_jobs()
                                    continue
                                else:
                                    console.print(f"[yellow]⚠ Apply flow paused or was not fully completed automatically on {platform_name}.[/yellow]")
                            except Exception as e:
                                log.error(f"Auto-apply error on {job.title} ({platform_name}): {e}")
                                console.print(f"[red]✗ Auto-apply failed: {e}[/red]")
                        else:
                            console.print(
                                "[yellow]→ Opened in a new tab for you. Review it and click "
                                "Apply / Submit yourself if you want to proceed.[/yellow]"
                            )

                        jobs_reviewed += 1

                        if not auto_advance:
                            choice = Prompt.ask(
                                "  [bold]Enter[/bold]=next job, [bold]s[/bold]=mark skipped, [bold]q[/bold]=quit",
                                default="",
                            )
                            if choice.lower() == "q":
                                raise KeyboardInterrupt
                            if choice.lower() == "s":
                                tracker.update_decision(job.url, "skipped")
                        else:
                            await pacer.between_jobs()

    except KeyboardInterrupt:
        console.print("\n[yellow]Stopped. Your browser stays open — feel free to keep using it.[/yellow]")
    except Exception as e:
        log.exception(f"Unexpected error: {e}")
        console.print(f"[red]Unexpected error: {e}[/red]\n[dim]See logs/copilot.log for details.[/dim]")
    finally:
        tracker.print_summary()
        console.print(
            f"\n[bold green]Session ended.[/bold green] Jobs reviewed: {jobs_reviewed}\n"
            "[dim]Your Chrome window stays open — close it manually whenever you're done.[/dim]"
        )
        # Intentionally do NOT close the browser — it's your real Chrome,
        # closing it from here would be surprising and could lose your tabs.


if __name__ == "__main__":
    app()
