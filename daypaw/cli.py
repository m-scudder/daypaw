"""Command line: python -m daypaw <command>  (or just `daypaw <command>` after install)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from . import netguard, __version__
from .paths import Paths

LOG_MAX_BYTES = 1_000_000


def _parse_day(text: Optional[str]) -> date:
    if not text or text == "today":
        return date.today()
    if text == "yesterday":
        return date.today() - timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise SystemExit(f"daypaw: --date must be YYYY-MM-DD, 'today' or 'yesterday', not {text!r}")


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _file_logger(path: Path):
    try:
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            os.replace(path, path.with_suffix(".log.old"))
    except OSError:
        pass
    to_tty = sys.stderr is not None and sys.stderr.isatty()

    def log(message: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        if to_tty:
            print(line, file=sys.stderr, flush=True)

    return log


def _open_report_inputs(paths: Paths):
    from .config import ConfigError, load_config
    from .store import Store

    try:
        cfg = load_config(paths.config)
    except ConfigError as e:
        raise SystemExit(f"daypaw: {e}")
    return Store(paths.db), cfg


# -- commands ----------------------------------------------------------------

def cmd_run(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE, ["/usr/bin/osascript"])
    from .adapters import UnsupportedPlatform, get_adapter
    from .config import ConfigWatcher
    from .gitwork import ProjectFinder
    from .recorder import Recorder
    from .service import BREW_ROOT, AlreadyRunning, SingleInstance
    from .store import Store

    log = _file_logger(paths.log)
    try:
        lock = SingleInstance(paths.lock).acquire()
    except AlreadyRunning as e:
        _say(f"daypaw: {e}")
        return 1
    try:
        try:
            adapter = get_adapter(ProjectFinder(paths.root / "repos.json"))
        except (UnsupportedPlatform, Exception) as e:
            log(f"Cannot start: {e}")
            _say(f"daypaw: {e}")
            return 1
        stop = {"flag": False}

        def _stop(*_):
            stop["flag"] = True

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        store = Store(paths.db)
        recorder = Recorder(adapter, store, ConfigWatcher(paths.config), paths.pause,
                            status_path=paths.status, log=log, code=BREW_ROOT)
        recorder.run(interval=args.interval, should_stop=lambda: stop["flag"])
        store.close()
        return 0
    finally:
        lock.release()


def cmd_today(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE)
    from .report import build_day_report, format_today

    store, cfg = _open_report_inputs(paths)
    report = build_day_report(store, cfg, _parse_day(args.date))
    print(format_today(report, max_titles=0 if args.all else args.titles))
    return 0


def cmd_digest(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE, _git_allow())
    from .report import build_day_report, format_digest

    store, cfg = _open_report_inputs(paths)
    day = _parse_day(args.date)
    report = build_day_report(store, cfg, day)
    include_titles = not args.no_titles and bool(cfg.summary.get("include_titles", True))
    coding = _coding(report, cfg, paths, day == date.today())
    print(format_digest(report, include_titles=include_titles, coding=coding))
    return 0


def cmd_summarize(args, paths: Paths) -> int:
    from .llm import find_ollama
    from .obsidian import write_summary
    from .report import build_day_report, tidy_summary, title_coverage
    from .summary import PLAIN, SYSTEM, build_plan, for_terminal

    if args.dry_run:
        netguard.install(netguard.OFFLINE, _git_allow())
    else:
        from .service import LAUNCHCTL

        netguard.install(netguard.LOOPBACK, [p for p in [find_ollama()] if p] + _git_allow() + [LAUNCHCTL])
    from .llm import summarize

    store, cfg = _open_report_inputs(paths)
    day = _parse_day(args.date)
    report = build_day_report(store, cfg, day)
    if not report.active_seconds:
        print(f"No active time recorded for {day.isoformat()}; nothing to summarize.")
        return 0
    include_titles = not args.no_titles and bool(cfg.summary.get("include_titles", True))
    plan = build_plan(report, _coding(report, cfg, paths, day == date.today()), include_titles)
    coverage = title_coverage(report)
    if include_titles and coverage < 50:
        _say(f"Note: window titles are known for only {coverage}% of this day's active time, so "
             "the summary can name apps but not much about what you did in them. "
             "Run `daypaw status` to check permissions.")
    if args.dry_run:
        print("What DayPaw writes by itself:\n")
        print(for_terminal(plan.render()))
        prompt = plan.prompt()
        print("\n" + ("This exact text would be sent to the local model, to reword the commit messages "
                      f"(nothing is sent in --dry-run):\n\n{SYSTEM}\n\n{prompt}" if prompt
                      else "Nothing would be sent to the local model: there are no commit messages to reword."))
        return 0
    model, text, error = write_summary(plan, lambda prompt, system: summarize(prompt, system, cfg.summary,
                                                                              args.model, log=_say))
    if error is not None:
        _say(f"Commit messages are shown as they were written: {error}\n")
    text = tidy_summary(text)
    print(f"DayPaw summary · {day.strftime('%A %d %b %Y')}{'' if model == PLAIN else f' · {model} (local)'}\n")
    print(for_terminal(text))
    if not args.no_save and _save_summary(cfg, store, paths, day, model, text):
        _send_to_accivelle(cfg, paths, day.isoformat())
    return 0


def _send_to_accivelle(cfg, paths: Paths, name: str, wait: float = 40) -> None:
    """Have the background job copy the note now. This process stays offline."""
    from .accivelle import LEFT_ALONE, fingerprint, load_state, note_to_send
    from .obsidian import notes_dir
    from .service import sync_now

    if not load_state(paths.accivelle).get("connected"):
        return
    try:
        text = note_to_send(notes_dir(cfg.obsidian) / f"{name}.md")
    except OSError as e:
        sync_now()  # the background job has its own access to the vault
        _say(f"Couldn't check the copy to Accivelle: {e.strerror or e}. See `daypaw status`.")
        return
    if text is None:
        return
    wanted, start, kicked, before = fingerprint(text), time.monotonic(), None, None
    while True:
        state = load_state(paths.accivelle)
        there = state["days"].get(name, {})
        if there.get("result") == LEFT_ALONE:
            print("Not copied to Accivelle: you changed or deleted that note there, so DayPaw leaves it alone.")
            return
        if there.get("hash") == wanted:
            print("Copied to Accivelle.")
            return
        now = time.monotonic()
        ended = (state.get("last_sync"), state.get("last_failure"))
        failed = kicked is not None and state.get("problem") and ended != before
        if failed or now - start > wait:
            why = f": {state['problem']}" if state.get("problem") else ""
            _say(f"Not in Accivelle yet{why}. DayPaw tries again every 30 minutes.")
            return
        if kicked is None or now - kicked > 12:  # a sync already under way may have missed this note
            before = ended
            if not sync_now():
                _say("Not copied to Accivelle: its background job isn't running. Run `daypaw connect`.")
                return
            kicked = now
        time.sleep(0.5)


def _save_summary(cfg, store, paths: Paths, day, model: str, text: str) -> bool:
    """Put the summary just shown into that day's note."""
    from .obsidian import VaultError, export_day, notes_dir

    if not cfg.obsidian.get("enabled", True):
        return False
    try:
        status = export_day(store, cfg, day, summarizer=None, written=(model, text),
                            in_progress=day >= date.today(), force=True,
                            log=_file_logger(paths.log), git_cache=paths.root / "repos.json")
    except VaultError as e:
        _say(f"\nNote not saved: {e}")
        return False
    except OSError as e:
        _say(f"\nNote not saved: {e.strerror or e}")
        return False
    if status:
        print(f"\nSaved to {notes_dir(cfg.obsidian) / (day.isoformat() + '.md')}")
    else:
        _say("\nNote not saved: a note with that name exists that DayPaw didn't write.")
    return bool(status)


def cmd_week(args, paths: Paths) -> int:
    """The week containing yesterday, so on a Monday it is the week that just ended."""
    from .llm import find_ollama
    from .obsidian import WEEKLY, VaultError, write_summary
    from .service import LAUNCHCTL
    from .summary import PLAIN, SYSTEM, for_terminal
    from .weekly import export_week, monday, plan_week, week_label, week_name, week_path

    if args.dry_run:
        netguard.install(netguard.OFFLINE, _git_allow())
    else:
        netguard.install(netguard.LOOPBACK, [p for p in [find_ollama()] if p] + _git_allow() + [LAUNCHCTL])
    from .llm import summarize

    store, cfg = _open_report_inputs(paths)
    first = monday(_parse_day(args.date or "yesterday"))
    if args.last:
        first = monday(date.today()) - timedelta(days=7)
    plan = plan_week(store, cfg, first, git_cache=paths.root / "repos.json",
                     include_titles=bool(cfg.summary.get("include_titles", True)))
    if plan is None:
        print(f"Nothing recorded for the week of {week_label(first)}.")
        return 0
    if args.dry_run:
        prompt = plan.prompt()
        print("What DayPaw writes by itself:\n\n" + for_terminal(plan.render()))
        print("\nThis exact text would be sent to the local model (nothing is sent in --dry-run):\n\n"
              f"{SYSTEM}\n\n{prompt}" if prompt else "\nNothing would be sent to the local model.")
        return 0
    model, text, error = write_summary(plan, lambda prompt, system: summarize(prompt, system, cfg.summary,
                                                                              args.model, log=_say))
    if error is not None:
        _say(f"Commit messages are shown as they were written: {error}\n")
    print(f"DayPaw week · {week_label(first)}{'' if model == PLAIN else f' · {model} (local)'}\n")
    print(for_terminal(text))
    if args.no_save or not cfg.obsidian.get("enabled", True):
        return 0
    try:
        status = export_week(store, cfg, first, date.today(), force=True, plan=plan, written=(model, text),
                             log=_file_logger(paths.log))
    except (VaultError, OSError) as e:
        _say(f"\nNote not saved: {getattr(e, 'strerror', None) or e}")
        return 1
    if status:
        print(f"\nSaved to {week_path(cfg.obsidian, first)}")
        _send_to_accivelle(cfg, paths, f"{WEEKLY}/{week_name(first)}")
    else:
        _say("\nNote not saved: a note with that name exists that DayPaw didn't write.")
    return 0


def _git_allow() -> list:
    from .gitwork import find_git

    return [p for p in [find_git()] if p]


def _coding(report, cfg, paths: Paths, today: bool):
    from .gitwork import for_report

    return for_report(report, cfg, cache_path=paths.root / "repos.json", with_uncommitted=today)


def cmd_export(args, paths: Paths) -> int:
    from .llm import find_ollama

    netguard.install(netguard.LOOPBACK, [p for p in [find_ollama()] if p] + _git_allow())
    from .llm import installed, summarize
    from .obsidian import VaultError, export_day, export_days, notes_dir
    from .weekly import export_weeks

    log = _file_logger(paths.log)
    store, cfg = _open_report_inputs(paths)
    if not cfg.obsidian.get("enabled", True):
        print('Daily notes are turned off ("obsidian": {"enabled": false} in config.json).')
        return 0
    from .service import is_export_job

    notes, in_background = notes_dir(cfg.obsidian), is_export_job()
    summarizer = None
    if not args.no_summary and installed(cfg.summary):
        def summarizer(prompt, system):
            return summarize(prompt, system, cfg.summary, args.model, log=log)
    try:
        if notes.exists():
            os.listdir(notes)  # fails here if macOS blocks the folder
        if in_background:
            _save_notes_state(paths, False)
        if args.date:
            day = _parse_day(args.date)
            status = export_day(store, cfg, day, summarizer=summarizer,
                                in_progress=day >= date.today(), force=True, log=log,
                                git_cache=paths.root / "repos.json")
            if status is None:
                print(f"Nothing written for {day.isoformat()} (no active time, or the file isn't DayPaw's).")
        else:
            for export in (export_days, export_weeks):
                export(store, cfg, date.today(), summarizer=summarizer, log=log,
                       git_cache=paths.root / "repos.json")
    except VaultError as e:
        log(str(e))
        _say(f"daypaw: {e}")
        return 1
    except PermissionError as e:
        if in_background and e.errno:  # none when DayPaw's own guard refused something
            _save_notes_state(paths, True)
        msg = (f"macOS blocked access to {notes}. Allow this app (Terminal, or "
               "Python for the background job) under System Settings > Privacy & Security > "
               "Files and Folders or Full Disk Access.")
        log(msg)
        _say(f"daypaw: {msg}")
        return 1
    if sys.stdout.isatty():
        print(f"Daily notes are in {notes_dir(cfg.obsidian)}")
    return 0


def _save_notes_state(paths: Paths, blocked: bool) -> None:
    try:
        paths.notes.write_text(json.dumps({"checked": int(time.time()), "blocked": blocked}), encoding="utf-8")
    except OSError:
        pass


def _notes_state(paths: Paths) -> dict:
    try:
        state = json.loads(paths.notes.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _accivelle(addresses):
    from .accivelle import Http, Keychain, PinnedHTTPS, SignIn

    web = Http(lambda: PinnedHTTPS(netguard.ACCIVELLE_HOST, addresses))
    return web, SignIn(web, Keychain())


def cmd_connect(args, paths: Paths) -> int:
    """Approve DayPaw in the browser once, then start the background sync."""
    if sys.platform != "darwin":
        raise SystemExit("daypaw: connecting to Accivelle is supported on macOS only")
    from .accivelle import OPEN, SECURITY, AccivelleError, load_state, open_in_browser, save_state
    from .service import LAUNCHCTL, start_sync

    addresses = netguard.install(netguard.ACCIVELLE_SIGN_IN, [SECURITY, OPEN, LAUNCHCTL])
    _, sign_in = _accivelle(addresses)
    print("Opening Accivelle in your browser. Sign in if asked, then click Allow.", flush=True)
    try:
        sign_in.connect(open_in_browser)
    except AccivelleError as e:
        _say(f"daypaw: {e}")
        return 1
    state = load_state(paths.accivelle)
    state["problem"], state["needs_you"] = None, False
    state["connected"] = True
    save_state(paths.accivelle, state)
    try:
        start_sync(paths.root)
    except RuntimeError as e:
        _forget_accivelle(paths)
        _say(f"daypaw: {e}")
        return 1
    print("Connected. Finished days are copied to Accivelle now, and every 30 minutes from here on.")
    return 0


def cmd_disconnect(args, paths: Paths) -> int:
    if sys.platform != "darwin":
        raise SystemExit("daypaw: connecting to Accivelle is supported on macOS only")
    from .accivelle import SECURITY, load_state, save_state
    from .service import LAUNCHCTL, stop_sync

    addresses = netguard.install(netguard.ACCIVELLE, [SECURITY, LAUNCHCTL])
    stop_sync()
    cancelled = _accivelle(addresses)[1].disconnect()
    state = load_state(paths.accivelle)
    state["connected"] = False
    save_state(paths.accivelle, state)
    print("Disconnected. Notes already in Accivelle stay there.")
    if not cancelled:
        print("Accivelle couldn't be told, so also remove DayPaw there under Connect AI apps.")
    return 0


def cmd_sync(args, paths: Paths) -> int:
    from .accivelle import SECURITY, AccivelleError, Notes, SignInNeeded, load_state, save_state, sync
    from .config import ConfigError, load_config
    from .obsidian import notes_dir
    from .service import AlreadyRunning, SingleInstance

    addresses = netguard.install(netguard.ACCIVELLE, [SECURITY])
    log = _file_logger(paths.log)
    if not load_state(paths.accivelle).get("connected"):
        print("DayPaw isn't connected to Accivelle. Run `daypaw connect`.")
        return 0
    try:
        lock = SingleInstance(paths.sync_lock).acquire()
    except AlreadyRunning:
        _say("daypaw: a sync is already running")
        return 0
    try:
        cfg = load_config(paths.config)
        web, sign_in = _accivelle(addresses)
        done = sync(Notes(web, sign_in, cfg.accivelle["folder"]), notes_dir(cfg.obsidian), paths.accivelle, log)
    except (AccivelleError, ConfigError, OSError) as e:
        problem = str(e) if not isinstance(e, OSError) else f"Could not read the notes ({type(e).__name__})"
        state = load_state(paths.accivelle)
        state["problem"], state["last_failure"] = problem, time.time()
        # Being offline for a while is normal. A lost sign-in, or a day without a sync, isn't.
        state["needs_you"] = isinstance(e, SignInNeeded) or time.time() - state.get("last_sync", 0) > 86400
        save_state(paths.accivelle, state)
        log(f"Accivelle: {problem}")
        _say(f"daypaw: {problem}")
        return 1
    finally:
        lock.release()
    if sys.stdout is not None and sys.stdout.isatty():
        print(f"{len(done)} note{'' if len(done) == 1 else 's'} updated in Accivelle.")
    return 0


def _forget_accivelle(paths: Paths) -> None:
    """Without its background job, this Mac isn't connected any more."""
    from .accivelle import load_state, save_state

    state = load_state(paths.accivelle)
    if state.get("connected"):
        save_state(paths.accivelle, {**state, "connected": False, "problem": None, "needs_you": False})


def _accivelle_status(paths: Paths) -> str:
    """'' unless connected: most people have never heard of Accivelle."""
    from .accivelle import LEFT_ALONE, SENT, load_state

    state = load_state(paths.accivelle)
    if not state.get("connected"):
        return ""
    results = [d.get("result") for d in state["days"].values()]
    text = f"connected, {results.count(SENT)} notes sent"
    if results.count(LEFT_ALONE):
        text += f", {results.count(LEFT_ALONE)} left alone because you changed them there"
    if state.get("last_sync"):
        text += time.strftime(", last sync %d %b %H:%M", time.localtime(state["last_sync"]))
    return text + (f"\n               Problem: {state['problem']}" if state.get("problem") else "")


def cmd_cat(args, paths: Paths) -> int:
    if sys.platform != "darwin":
        raise SystemExit("daypaw: the cat lives on macOS only")
    from . import service

    netguard.install(netguard.OFFLINE, [service.LAUNCHCTL, service.XCRUN])
    if args.action == "off":
        print("The cat has gone home." if service.stop_cat() else "The cat wasn't here.")
    elif args.action == "now":
        if not service.call_cat("SIGUSR1"):
            _say("daypaw: the cat isn't here yet. Run `daypaw cat on`.")
            return 1
    elif args.action == "demo":
        if not service.call_cat("SIGUSR2"):
            _say("daypaw: the cat isn't here yet. Run `daypaw cat on`.")
            return 1
    else:
        if args.every < 0 or args.stretch < 0:
            raise SystemExit("daypaw: --every and --stretch must be 0 or more minutes")
        try:
            service.start_cat(paths, round(args.every * 60), round(args.stretch * 60), args.corner)
        except RuntimeError as e:
            _say(f"daypaw: {e}")
            return 1
        print(f"The cat visits when DayPaw logs something new, at most every {args.every:g} min.")
    return 0


def cmd_menu(args, paths: Paths) -> int:
    if sys.platform != "darwin":
        raise SystemExit("daypaw: the menu bar cat lives on macOS only")
    from . import service

    netguard.install(netguard.OFFLINE, [service.LAUNCHCTL, service.XCRUN])
    if args.action == "off":
        paths.menu_off.touch()
        print("The menu bar cat is hidden." if service.stop_menu() else "The menu bar cat wasn't here.")
        return 0
    try:
        service.start_menu(paths)
    except RuntimeError as e:
        _say(f"daypaw: {e}")
        return 1
    print("The cat is in your menu bar. Click it for DayPaw's menu.")
    return 0


def cmd_show(args, paths: Paths) -> int:
    """For the menu bar cat: show what it left in open.txt, then remove that so the cat knows it's done."""
    try:
        return _show(paths)
    finally:
        paths.wanted.unlink(missing_ok=True)


def _show(paths: Paths) -> int:
    """Nobody sees a Terminal here, so problems become a page."""
    import contextlib
    import io
    import subprocess
    from types import SimpleNamespace

    try:
        what = paths.wanted.read_text(encoding="utf-8").strip()
    except OSError:
        what = "today"
    if what == "folder":
        netguard.install(netguard.OFFLINE, ["/usr/bin/open"])
        folder = _notes_folder(paths)
        if folder.is_dir():
            return subprocess.run(["/usr/bin/open", str(folder)]).returncode
        said = "There are no notes yet. DayPaw writes the first one within 30 minutes of recording."
    else:
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                if cmd_open(SimpleNamespace(date=None, week=what == "week", no_open=False), paths) == 0:
                    return 0
            said = out.getvalue()
        except SystemExit as e:
            said = str(e.code).replace("daypaw: ", "", 1)
    from .page import page

    pages = paths.root / "pages"
    pages.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = pages / "message.html"
    target.write_text(page(f"\n---\n# Nothing to show yet\n\n{said.strip()}\n"), encoding="utf-8")
    target.chmod(0o600)
    return subprocess.run(["/usr/bin/open", str(target)]).returncode


def _paused_until(paths: Paths) -> str:
    try:
        return time.strftime(" until %H:%M", time.localtime(float(paths.pause.read_text(encoding="utf-8"))))
    except (OSError, ValueError, OverflowError):
        return ""


def cmd_pause(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE)
    minutes = getattr(args, "minutes", None)
    if minutes is not None:
        if not 0 < minutes <= 7 * 24 * 60:
            raise SystemExit("daypaw: --for must be between 1 minute and a week (10080)")
        paths.pause.write_text(str(int(time.time() + minutes * 60)), encoding="utf-8")
        print(f"Paused{_paused_until(paths)}. Run `daypaw resume` to continue sooner.")
        return 0
    paths.pause.write_text("", encoding="utf-8")
    print(f"Paused. DayPaw records nothing while {paths.pause} exists. Run `daypaw resume` to continue.")
    return 0


def cmd_resume(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE)
    try:
        paths.pause.unlink()
        print("Resumed. Recording continues within 5 seconds.")
    except FileNotFoundError:
        print("DayPaw was not paused.")
    return 0


def cmd_status(args, paths: Paths) -> int:
    netguard.install(netguard.OFFLINE, ["/bin/launchctl"])
    from .adapters.base import problem_help
    from .obsidian import notes_dir, sync_problem, vault_dir
    from .service import EXPORT_LABEL, mac_is_loaded, recorder_running

    running = recorder_running(paths.lock)
    print(f"DayPaw {__version__}")
    print(f"Data folder:   {paths.root}")
    print(f"Recorder:      {'running' if running else 'not running'}")
    if sys.platform == "darwin":
        print(f"Login item:    {'installed' if mac_is_loaded() else 'not installed (run: daypaw install)'}")
    print(f"Paused:        {'yes' + _paused_until(paths) if paths.pause.exists() else 'no'}")
    try:
        from .config import load_config

        ob = load_config(paths.config, create=False).obsidian
        if not ob.get("enabled", True):
            print("Notes:         off")
        else:
            problem = sync_problem(vault_dir(ob))
            sched = (" (every 30 min)" if sys.platform == "darwin" and mac_is_loaded(EXPORT_LABEL)
                     else " (run: daypaw export)")
            if problem and ob.get("allow_synced_vault") is True:
                print(f"Notes:         {notes_dir(ob)}{sched}")
                print(f"               synced off this Mac ({problem}); allowed in config.json")
            else:
                print(f"Notes:         {notes_dir(ob)}" + (f"  REFUSED: {problem}" if problem else sched))
            if _notes_state(paths).get("blocked"):
                print("               BLOCKED: macOS doesn't let Python open this folder, so no notes are "
                      "written. Run: daypaw setup")
    except Exception:
        pass
    try:
        status = json.loads(paths.status.read_text(encoding="utf-8"))
        age = int(time.time()) - int(status.get("last_tick_utc", 0))
        print(f"Last tick:     {age}s ago ({status.get('last_result')})")
        problems = status.get("problems") or []
        for code in problems:
            print("Permission:    " + problem_help(code))
        if not problems and running and status.get("last_result") != "paused":
            print("Permissions:   OK (app, window title and idle time readable)")
        seen, missing = status.get("titles_seen", 0), status.get("titles_missing", 0)
        if seen:
            since = time.strftime("%H:%M", time.localtime(status.get("title_gaps_since") or 0))
            print(f"Titles:        {100 - round(100 * missing / seen)}% of active readings had a "
                  f"window title (since {since})")
            print(f"Projects:      {status.get('projects_seen', 0)} of {seen} readings had an open file "
                  "in a known project")
            why_text = {"no-window": "app had no window open", "no-title": "window has no title",
                        "unknown": "no title"}
            for g in status.get("title_gaps") or []:
                if g.get("missing", 0) * 100 < seen:  # under 1% of readings: not worth showing
                    continue
                print(f"               {g['app']}: missing {g['missing_pct']}% of the time "
                      f"({why_text.get(g['reason'], g['reason'])})")
    except (OSError, ValueError):
        print("Last tick:     none yet")
    accivelle = _accivelle_status(paths)
    if accivelle:
        print(f"Accivelle:     {accivelle}")
    print("Network:       recorder and reports: none. Summaries: Ollama on 127.0.0.1 only"
          + (f". Accivelle sync: {netguard.ACCIVELLE_HOST} only" if accivelle else ""))
    return 0


def cmd_check(args, paths: Paths) -> int:
    """One live reading to test permissions. Prints whether each value is readable, never the values."""
    netguard.install(netguard.OFFLINE, ["/usr/bin/osascript"])
    from .adapters import AdapterError, UnsupportedPlatform, get_adapter
    from .adapters.base import problem_help

    try:
        sample = get_adapter().sample(int(time.time()))
    except (UnsupportedPlatform, AdapterError) as e:
        print(f"Cannot read the active window: {e}")
        return 1
    print(f"App name:     {'readable' if sample.app and sample.app != 'unknown' else 'not readable'}")
    print(f"Window title: {'readable' if sample.title else 'empty or not readable'}")
    print(f"Idle time:    readable ({int(sample.idle_seconds)}s since last input)")
    for code in sample.problems:
        print(problem_help(code))
    return 0


def cmd_permissions(args, paths: Paths) -> int:
    """macOS: open the Accessibility pane and show what to add."""
    netguard.install(netguard.OFFLINE, ["/usr/bin/open"])
    from .adapters.base import permission_target

    if sys.platform != "darwin":
        print("No permissions are needed on this platform.")
        return 0
    import subprocess

    subprocess.run(["/usr/bin/open",
                    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
    print("System Settings > Accessibility is open. Click +, press Cmd+Shift+G, paste this, choose Open:")
    print(f"  {permission_target()}")
    print("Then make sure its switch is on. DayPaw picks it up within a few seconds.")
    return 0


def cmd_install(args, paths: Paths) -> int:
    from . import service

    if sys.platform == "darwin":
        netguard.install(netguard.OFFLINE, [service.LAUNCHCTL, service.XCRUN])
        if not service.mac_plist_path(service.SYNC_LABEL).exists():
            _forget_accivelle(paths)
        notes = service.install_mac(paths.root)
    elif sys.platform == "win32":
        netguard.install(netguard.OFFLINE, [service.windows_pythonw()])
        notes = service.install_windows(paths.root)
    else:
        raise SystemExit("daypaw: install supports macOS and Windows only")
    from .config import load_config

    load_config(paths.config)  # create default config.json now
    for n in notes:
        print(n)
    print(f"Data folder: {paths.root}")
    return 0


def cmd_setup(args, paths: Paths) -> int:
    """Guide a new user through the macOS permissions, until window titles are readable."""
    from . import service
    from .adapters.base import NO_ACCESSIBILITY, permission_target, problem_help

    if sys.platform != "darwin":
        print("Nothing to set up on this platform.")
        return 0
    netguard.install(netguard.OFFLINE, ["/usr/bin/open", service.LAUNCHCTL, service.XCRUN])
    import subprocess

    if service.BREW_ROOT and (not service.mac_is_loaded() or service.installed_copy()
                              != {"root": str(service.PROJECT_ROOT), "version": __version__}):
        print("Starting DayPaw…", flush=True)  # Homebrew can't add login items itself
        try:
            cmd_install(args, paths)
        except RuntimeError as e:
            _say(f"daypaw: {e}")
            return 1

    def reading() -> Optional[dict]:
        """The recorder's latest state, once it has made a reading since setup started."""
        try:
            status = json.loads(paths.status.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return status if status.get("last_tick_utc", 0) >= started else None

    started, opened, told = int(time.time()), False, None
    deadline = time.monotonic() + args.wait
    print("Checking permissions. If macOS asks to let Python control \"System Events\" or your browser, click OK.")
    while time.monotonic() < deadline:
        status = reading()
        problems = (status or {}).get("problems") or []
        if status and status.get("last_result") == "paused":
            print("DayPaw is installed but paused. Run `daypaw resume` to start recording.")
            return 0
        if status and status.get("last_result") == "recorded" and not problems:
            if not _notes_allowed(paths, deadline):
                break
            print("\nDayPaw is recording. See your day with `daypaw open`. Each day's note is kept in:")
            print(f"  {_notes_folder(paths)}")
            return 0
        if NO_ACCESSIBILITY in problems and not opened:
            opened = True
            target = permission_target()
            subprocess.run(["/usr/bin/open", "-R", target])
            subprocess.run(["/usr/bin/open",
                            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
            print("\nOne step for you: DayPaw needs Accessibility permission to read window titles.")
            print("Two windows opened. Drag the Python app from Finder into the Accessibility list,")
            print("and make sure its switch is on. (Or click +, press Cmd+Shift+G and paste this:")
            print(f"  {target} )")
            print("Waiting for it…", flush=True)
        for code in problems:
            if code != NO_ACCESSIBILITY and code != told:
                told = code
                print("\n" + problem_help(code), flush=True)
        time.sleep(1)
    print("\nNot finished yet. DayPaw keeps recording what it can meanwhile. Run `daypaw setup` to continue,")
    print("or `daypaw status` to see what is missing.")
    return 1


def _notes_allowed(paths: Paths, deadline: float) -> bool:
    """Can the background job open the notes folder? iCloud Drive, Documents and Desktop need permission."""
    from . import service
    from .adapters.base import files_permission_target
    import subprocess

    def blocked() -> bool:
        asked = int(time.time())
        service.export_now()
        limit = min(deadline, time.monotonic() + 15)
        while time.monotonic() < limit:
            state = _notes_state(paths)
            if state.get("checked", 0) >= asked:
                return bool(state.get("blocked"))
            time.sleep(0.5)
        return False  # still busy with an earlier run; `daypaw status` tells later

    if not blocked():
        return True
    target = files_permission_target()
    name = Path(target).stem
    subprocess.run(["/usr/bin/open", "-R", target])
    subprocess.run(["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"])
    print("\nOne step for you: macOS doesn't let Python open your notes folder:")
    print(f"  {_notes_folder(paths)}")
    if name != "Python":
        print(f"This Mac uses the Python inside {name}, so macOS asks for permission for {name}.")
    print(f"Two windows opened. Drag {name} from Finder into the Full Disk Access list and")
    print("switch it on. (Or click +, press Cmd+Shift+G and paste this:")
    print(f"  {target} )")
    print("To avoid this permission, keep the notes in your home folder: daypaw vault \"~/DayPaw Vault\"")
    print("Waiting for it…", flush=True)
    while time.monotonic() < deadline:
        time.sleep(3)
        if not blocked():
            return True
    return False


def _notes_folder(paths: Paths) -> Path:
    from .config import load_config
    from .obsidian import notes_dir

    return notes_dir(load_config(paths.config).obsidian)


def cmd_update(args, paths: Paths) -> int:
    """Hand over to install.sh, a separate program, so DayPaw's own code never downloads anything."""
    from . import service

    if service.BREW_ROOT:
        brew = service.BREW_ROOT.parents[2] / "bin" / "brew"
        sys.stdout.flush()
        os.execv("/bin/sh", ["/bin/sh", "-c", '"$1" update && "$1" upgrade daypaw && exec "$2" setup', "daypaw",
                             str(brew), str(service.command_path())])
    script = service.PROJECT_ROOT / "install.sh"
    if sys.platform != "darwin" or service.PROJECT_ROOT != service.installed_app().resolve() or not script.exists():
        print(f"This copy runs from {service.PROJECT_ROOT}. Update it there with git pull, then run `daypaw install`.")
        return 1
    sys.stdout.flush()
    os.execv("/bin/bash", ["/bin/bash", str(script)])


def cmd_open(args, paths: Paths) -> int:
    """Show a day or week as a page in the browser."""
    opener = "/usr/bin/open"
    netguard.install(netguard.OFFLINE, _git_allow() + [opener])
    from .obsidian import VaultError, export_day, notes_dir
    from .page import write_pages
    from .report import build_day_report
    from .summary import build_plan

    store, cfg = _open_report_inputs(paths)
    if not cfg.obsidian.get("enabled", True):
        print('Notes are turned off ("obsidian": {"enabled": false} in config.json), so there is no page to show.')
        return 1
    today, notes, fallback = date.today(), notes_dir(cfg.obsidian), {}
    day = _parse_day(args.date) if args.date else None
    try:
        if day in (None, today):
            report = build_day_report(store, cfg, today)
            if report.active_seconds:
                coding = _coding(report, cfg, paths, True)
                export_day(store, cfg, today, summarizer=None, in_progress=True, log=_file_logger(paths.log),
                           coding=coding)
                plan = build_plan(report, coding, bool(cfg.summary.get("include_titles", True)))
                fallback[today.isoformat()] = plan.render() + "\n\n*So far today.*"
        names = write_pages(notes, paths.root / "pages", fallback)
    except VaultError as e:
        raise SystemExit(f"daypaw: {e}")
    except OSError as e:
        raise SystemExit(f"daypaw: cannot read the notes in {notes}: {e.strerror or e}")
    if args.week:
        y, w, _ = (day or today).isocalendar()
        wanted = f"{y}-W{w:02d}"
    else:
        wanted = day.isoformat() if day else None
    same = [n for n in names if ("W" in n) == args.week]
    if wanted not in same:
        if day or not same:
            print(f"There is no note for {wanted or 'any day'} yet. DayPaw writes them every 30 minutes"
                  + (", and weekly ones once the week is over (or with `daypaw week`)." if args.week else "."))
            return 1
        wanted = same[-1]
    target = paths.root / "pages" / f"{wanted}.html"
    print(f"Opening {target}")
    if not args.no_open:
        if sys.platform == "darwin":
            import subprocess

            subprocess.run([opener, str(target)])
        elif os.name == "nt":
            os.startfile(target)
    return 0


def cmd_vault(args, paths: Paths) -> int:
    """Show or change where the notes go."""
    netguard.install(netguard.OFFLINE)
    from .config import ConfigError, load_config, parse_config
    from .obsidian import notes_dir, sync_problem

    try:
        load_config(paths.config)
        if not args.folder:
            print(f"Notes go to {_notes_folder(paths)}")
            return 0
        folder = Path(args.folder).expanduser().resolve()
        if folder.exists() and not folder.is_dir():
            raise SystemExit(f"daypaw: {folder} is not a folder")
        problem = sync_problem(folder)
        if problem and not args.allow_sync:
            raise SystemExit(f"daypaw: {problem}, so your activity would leave this Mac. "
                             "Choose another folder, or add --allow-sync to accept that.")
        data = json.loads(paths.config.read_text(encoding="utf-8"))
        settings = data.setdefault("obsidian", {})
        settings["vault"] = str(folder)
        settings["allow_synced_vault"] = bool(problem)
        cfg = parse_config(data)
    except ConfigError as e:
        raise SystemExit(f"daypaw: {e}")
    tmp = paths.config.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, paths.config)
    print(f"Notes now go to {notes_dir(cfg.obsidian)}. Older notes stay where they are.")
    if sys.platform == "darwin":
        print("Run `daypaw setup` to check that DayPaw may write there.")
    return 0


def cmd_uninstall(args, paths: Paths) -> int:
    from . import service

    if sys.platform == "darwin":
        netguard.install(netguard.OFFLINE, [service.LAUNCHCTL])
        _forget_accivelle(paths)  # first: uninstalling removes this program's own files
        notes = service.uninstall_mac()
    elif sys.platform == "win32":
        netguard.install(netguard.OFFLINE)
        notes = service.uninstall_windows()
    else:
        notes = ["Nothing to uninstall on this platform."]
    for n in notes:
        print(n)
    print(f"Your data is kept in {paths.root}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="daypaw", description="Private activity logger.")
    p.add_argument("--data-dir", help="folder for the database, config.json and pause file")
    p.add_argument("--version", action="version", version=f"DayPaw {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    r = sub.add_parser("run", help="record activity every 5 seconds (foreground)")
    r.add_argument("--interval", type=float, default=5.0, help=argparse.SUPPRESS)
    r.set_defaults(func=cmd_run)

    t = sub.add_parser("today", help="active time by app and title for a day")
    t.add_argument("--date", help="YYYY-MM-DD, 'today' (default) or 'yesterday'")
    t.add_argument("--titles", type=int, default=20, help="number of titles to show (default 20)")
    t.add_argument("--all", action="store_true", help="show every title")
    t.set_defaults(func=cmd_today)

    d = sub.add_parser("digest", help="print the day's privacy-filtered facts as text (no model)")
    d.add_argument("--date")
    d.add_argument("--no-titles", action="store_true", help="leave window titles out")
    d.set_defaults(func=cmd_digest)

    s = sub.add_parser("summarize", help="end-of-day summary from your local Ollama model")
    s.add_argument("--date")
    s.add_argument("--model", help="Ollama model name (default: best installed local model)")
    s.add_argument("--no-titles", action="store_true", help="send app names only, no window titles")
    s.add_argument("--dry-run", action="store_true", help="show exactly what would be sent, send nothing")
    s.add_argument("--no-save", action="store_true", help="print only; don't write it into the day's note")
    s.set_defaults(func=cmd_summarize)

    w = sub.add_parser("week", help="recap of the week so far (on a Monday: of the week that just ended)")
    w.add_argument("--last", action="store_true", help="the last finished week")
    w.add_argument("--date", help="the week containing this day: YYYY-MM-DD")
    w.add_argument("--model", help="Ollama model name (default: best installed local model)")
    w.add_argument("--dry-run", action="store_true", help="show exactly what would be sent, send nothing")
    w.add_argument("--no-save", action="store_true", help="print only; don't write the weekly note")
    w.set_defaults(func=cmd_week)

    e = sub.add_parser("export", help="write daily and weekly notes (runs every 30 min after install)")
    e.add_argument("--date", help="rewrite one day's note: YYYY-MM-DD, 'today' or 'yesterday'")
    e.add_argument("--model", help="Ollama model name (default: as in config.json)")
    e.add_argument("--no-summary", action="store_true", help="skip the model summary")
    e.set_defaults(func=cmd_export)

    # Accivelle: for its own users, so these work but aren't listed. See the README.
    sub.add_parser("connect").set_defaults(func=cmd_connect)
    sub.add_parser("sync").set_defaults(func=cmd_sync)
    sub.add_parser("disconnect").set_defaults(func=cmd_disconnect)
    c = sub.add_parser("cat", help="macOS: a small cat that visits your screen when something is logged")
    c.add_argument("action", choices=["on", "off", "now", "demo"], help="demo shows every mood")
    c.add_argument("--stretch", type=float, default=90,
                   help="minutes of work before it suggests a break (default 90, 0 for never)")
    c.add_argument("--every", type=float, default=2, help="least minutes between visits (default 2)")
    c.add_argument("--corner", action="store_true",
                   help="with `on`: stay at the bottom right of the screen, not in the notch")
    c.set_defaults(func=cmd_cat)
    m = sub.add_parser("menu", help="macOS: the cat in the menu bar (on after install)")
    m.add_argument("action", choices=["on", "off"])
    m.set_defaults(func=cmd_menu)
    sub.add_parser("show").set_defaults(func=cmd_show)  # for the menu bar cat
    z = sub.add_parser("pause", help="stop recording until `resume`")
    z.add_argument("--for", dest="minutes", type=float, metavar="MINUTES", help="start again by itself after this long")
    z.set_defaults(func=cmd_pause)
    sub.add_parser("resume", help="continue recording").set_defaults(func=cmd_resume)
    sub.add_parser("status", help="is the recorder running, permissions").set_defaults(func=cmd_status)
    sub.add_parser("check", help="test OS permissions with one reading (values not shown)").set_defaults(func=cmd_check)
    sub.add_parser("permissions", help="macOS: open the Accessibility settings DayPaw needs").set_defaults(func=cmd_permissions)
    u = sub.add_parser("setup", help="macOS: check the permissions and help with what's missing")
    u.add_argument("--wait", type=float, default=300, help=argparse.SUPPRESS)
    u.set_defaults(func=cmd_setup)
    o = sub.add_parser("open", help="show a day as a page in your browser")
    o.add_argument("--date", help="YYYY-MM-DD, 'today' or 'yesterday' (default: the latest day)")
    o.add_argument("--week", action="store_true", help="show the week's recap instead")
    o.add_argument("--no-open", action="store_true", help="only write the page and print where it is")
    o.set_defaults(func=cmd_open)
    v = sub.add_parser("vault", help="show or change the folder your notes go to")
    v.add_argument("folder", nargs="?", help="a folder, or your Obsidian vault")
    v.add_argument("--allow-sync", action="store_true", help="accept a folder that iCloud or another service uploads")
    v.set_defaults(func=cmd_vault)
    sub.add_parser("update", help="macOS: get the newest version").set_defaults(func=cmd_update)
    sub.add_parser("install", help="start recording at login, now and on every login").set_defaults(func=cmd_install)
    sub.add_parser("uninstall", help="stop recording at login (keeps your data)").set_defaults(func=cmd_uninstall)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    paths = Paths(Path(args.data_dir).expanduser() if args.data_dir else None)
    return int(args.func(args, paths) or 0)
