# DayPaw

A private activity logger for macOS and Windows. Every 5 seconds it notes the
app in front, its window title, and how long since you last touched the
keyboard or mouse. Python 3 standard library only. Nothing leaves your machine
unless you connect Accivelle or keep the notes in a synced vault.

## Install (macOS)

DayPaw installs with [Homebrew](https://brew.sh). In Terminal, run these one after the other:

```
brew install m-scudder/tap/daypaw
```

```
daypaw setup
```

`daypaw setup` starts DayPaw and helps with what macOS asks for:

1. **System Events.** macOS asks whether Python may control "System Events". Click OK. It
   asks the same for your browser the first time you use it, and may ask about folders
   such as Documents, where DayPaw looks for your git repositories.
2. **Accessibility.** System Settings and a Finder window open. Drag the Python app from
   Finder into the Accessibility list and switch it on. DayPaw needs this to read window
   titles; it never records keystrokes or screenshots.

It says when DayPaw is recording. A small cat appears in your menu bar: click it to open
your day, pause, or change settings. DayPaw starts by itself at every login.

- **Obsidian:** `daypaw vault "~/My Vault"` sends new notes to your own vault. A vault in
  iCloud Drive, Documents or Desktop needs one more permission; `daypaw setup` helps. You don't
  need Obsidian: `daypaw open` shows the same notes as pages.
- **Better wording (optional):** with [Ollama](https://ollama.com) and a model
  installed, DayPaw rewords your commit messages on your Mac. It works without it.
- **Update:** `daypaw update`
- **Remove:** `daypaw uninstall`, then `brew uninstall daypaw`. Your data stays in
  `~/Library/Application Support/DayPaw` and `~/DayPaw Vault`. Delete those folders to
  remove everything, and switch Python off again under Accessibility.
- **Something wrong?** `daypaw status` shows what is missing, and `daypaw setup` walks
  through the permissions again. Report problems in
  [Issues](https://github.com/m-scudder/daypaw/issues). They are public: `daypaw status`
  contains app names and folder paths but no window titles, so check it before pasting.

**Installed with the older `curl` command?** Move to Homebrew and keep your data, settings and
permissions:

```
brew install m-scudder/tap/daypaw && "$(brew --prefix)/bin/daypaw" setup
```

To run DayPaw from a git checkout instead, use `python3 -m daypaw install` there and update
with `git pull`.

## Everyday use

```
daypaw open                  # the latest day as a page in your browser
daypaw open --week           # the week's recap as a page
daypaw today                 # active time by app and by title (local time)
daypaw today --date yesterday --all
daypaw summarize             # the day's summary, saved to its note
daypaw summarize --dry-run   # the summary without a model, and exactly what a model would get
daypaw week                  # recap of the week so far, or of last week on a Monday
daypaw digest                # the day's facts as text, to read or paste anywhere
daypaw export                # write daily and weekly notes (runs every 30 min)
daypaw export --date yesterday   # rewrite one day's note
daypaw cat on / off / now / demo  # a small cat in the notch, or in the corner
daypaw menu on / off         # the cat in the menu bar
daypaw pause / daypaw resume # stop and restart recording
daypaw pause --for 60        # stop for an hour
daypaw status                # running? paused? permissions OK?
daypaw setup                 # check permissions and help with what's missing
daypaw vault ~/Notes         # keep the notes in another folder
daypaw update                # get the newest version
daypaw install / uninstall   # start at login (on by default after install)
```

## Where things live

| | macOS | Windows |
|---|---|---|
| Data folder | `~/Library/Application Support/DayPaw` | `%APPDATA%\DayPaw` |
| Database | `daypaw.db` (SQLite, times in UTC) | same |
| Settings | `config.json` (created automatically) | same |
| Pause switch | a file named `pause` in the data folder; it may hold the time to start again | same |

### config.json

```json
{
  "excluded_apps": ["1Password"],
  "excluded_title_keywords": ["incognito", "bank"],
  "summary": {"model": "auto", "include_titles": true}
}
```

Matching ignores case; app names match with or without `.exe`/`.app`.
Excluded windows are never written to the database, the log or any output, and
reports check the list again, so adding an exclusion later also hides old data.
DayPaw picks up changes within 5 seconds. While `config.json` is broken, DayPaw
records nothing rather than risk recording something you excluded.

Always left out, whatever the settings: titles and addresses of private and
incognito windows, bank, loan, investing, payment and insurance pages (shown only as "Private
page"), the settings a terminal shows in its title, and passwords,
keys and tokens DayPaw recognizes in a command. Unusual ones can still get
through, so exclude any app you'd rather not have recorded.

Pages on clearly personal sites (travel, streaming, shopping, social) and leave,
payslip and job search pages stay in the note but are left out of the summary.

## Summaries

DayPaw works out the summary itself, so the times are exact and nothing is guessed:

- **Done:** projects with commits that day.
- **In progress:** projects with uncommitted changes. Having a project open doesn't count.
- **Also worked on:** documents, meetings, tickets, reviews and pages, with everything
  about one client or project on one line. Leisure sites, trips, searches, private chats and
  email subjects are left out.
- **Time:** active time and what took the most of it.

A window counts towards a project when its title or page names it, when the open file is
in its folder (macOS), or when the file or terminal folder in its title is one that only
that project changed that day. Other coding time is shown on its own line, not guessed.

A local Ollama model only rewords the commit messages. It gets those messages and
nothing else, not even the project's name. DayPaw checks each sentence and keeps your
own wording when one adds a number or name, or skips part of the work. Without Ollama
you get the same summary with the commit messages as you wrote them.

### Weekly recap

Once a week is over, DayPaw writes `Weekly/2026-W52.md` next to the daily notes, for
Monday to Sunday: what you finished on each project, what is still uncommitted, what
else you worked on, where the time went, and one line per day linking to its note.
It is built like the daily summary and also works without Ollama. The first run
also fills in the last two weeks.

`daypaw week` writes the recap of the week so far. `--last` redoes the last finished
week, `--date` picks any other, and `--dry-run` and `--no-save` work as for
`summarize`. "Still open" shows what is uncommitted when the note is written, so
redoing an old week can change that part.

## Pages

`daypaw open` shows the latest day in your browser: the summary first, then the hours,
with the work log and timeline folded below. `--date` picks a day and `--week` shows
the weekly recap. The pages are files in DayPaw's data folder, made fresh from your
notes each time. They contain no scripts and can't load anything from the internet.

## Daily notes

Every 30 minutes, and at login, DayPaw writes one note per day to
`~/DayPaw Vault/Daily/YYYY-MM-DD.md`. Open that folder in Obsidian with
**Open folder as vault**.

- Today's note is updated through the day. Its summary comes after midnight, or when you
  run `daypaw summarize`.
- Once a day is over, its note gets its summary and is marked `daypaw_status: final`.
  If Ollama isn't available, the note gets the plain summary, is marked
  `needs-summary`, and later runs try again for 3 days. Without Ollama installed, it is
  simply finished. Days missed while the Mac
  was off are caught up, going back up to 14 days.
- Each note has frontmatter (active and idle minutes, top apps, and so on) for
  Dataview, followed by sections for the summary, time by app, window titles,
  a timeline and hours.
- Anything you write under `## My notes` is kept. DayPaw never overwrites a
  file it didn't create.
- Settings live in `config.json` under `"obsidian"`: `vault`, `folder`,
  `summarize` (whether scheduled notes use the model), `lookback_days` and `enabled`.
- By default DayPaw refuses to write to a vault that would send data off the
  Mac: one stored in iCloud Drive, Dropbox, Google Drive or OneDrive, one in
  Documents or Desktop while iCloud syncs those folders, or one with Obsidian
  Sync or a sync plugin turned on. Adding `"allow_synced_vault": true` lifts
  the refusal. Those notes, including window titles and summaries, are then
  uploaded by that sync service, not by DayPaw.

## Accivelle (optional)

Only for people who keep notes in Accivelle. Until you connect, DayPaw never mentions or contacts it.

`daypaw connect` opens Accivelle in the browser. Sign in, keep **Add and edit
notes** ticked and click **Allow**. From then on, a background job copies every
finished day to `DayPaw/YYYY-MM-DD.md` in Accivelle, every 30 minutes and at login.
`daypaw summarize` also copies that day right away, today included. The final
version replaces it after midnight. Weekly notes go to `DayPaw/Weekly/` the same way:
once the week is over, or right away when you run `daypaw week`.

- **Sent:** the whole finished note: summary, work log, commit messages, and page
  and window titles. The first run also sends the finished days already in the vault.
- **Not sent:** today's or this week's note until you run `daypaw summarize` or `daypaw week`, anything under `## My notes`, and files
  DayPaw didn't write.
- A note you edit or delete in Accivelle is left alone from then on. An empty note
  that was already there for a day is filled in.
- Adding an exclusion later doesn't change notes already sent.
- The sign-in key is kept in the macOS Keychain. Accivelle has no write-only
  access, so the key could read other notes; DayPaw only asks for its own.
- `daypaw sync` sends finished days right away. `daypaw uninstall` also ends the connection
  on this Mac.
- `daypaw disconnect` stops the job, deletes the key and cancels it in Accivelle.
  Notes already there stay.
- The folder can be changed with `"accivelle": {"folder": "DayPaw"}` in
  `config.json`. The address is fixed in `daypaw/netguard.py`.

## The menu bar cat (macOS)

The icon shows how DayPaw is doing: awake while recording, asleep while paused, and with a
"!" when something needs you. Its menu shows today's active time and can:

- open today, the latest weekly recap or your notes folder
- pause for an hour, or until you resume
- open `daypaw setup` when something is wrong ("Fix This…")
- turn the desktop cat on or off
- hide the icon (`daypaw menu on` brings it back)

It reads only counts, times and problem flags, never app names or titles, and has no network code.

## The desktop cat (macOS)

`daypaw cat on` brings the cat from the website to your Mac. On a MacBook with a notch it lives
there, with only its tail hanging out. On any other screen it visits the bottom right corner. It has
four moods; `daypaw cat demo` shows them all.

Point at the notch and it opens: how DayPaw is doing, today's active time, **Open Today**, and
**Pause 1 Hour** or **Resume** (or **Fix This…** when something is wrong). It only grows downwards, so
your menu bar stays free. If you use another notch app, `daypaw cat on --corner` keeps the cat out of it.

| When | What it does |
|---|---|
| Something new is logged | Waves, at most every 2 minutes (`--every 10` makes it rarer) |
| 90 minutes of work without a 5-minute break | Stretches, then again every hour until you take one (`--stretch 60`, or `0` for never) |
| You are idle, or DayPaw is paused | Naps until you are back (in the notch: a still tail and a few Z's), but not while a film or call keeps the display awake |
| Something is broken for a minute | Looks worried and says what, then again every hour: not recording, permission missing, broken settings, or Accivelle sync stopped |

- It never takes focus, so it isn't logged itself. Clicks pass through it, except in the opened notch.
- The tail slips away while a film or call keeps the display awake.
- It uses only counts, times and problem flags from `status.json` and
  `accivelle.json`, never app names or titles.
- With Reduce Motion on, it fades in and out instead of moving.
- It asks macOS to stay out of screenshots and screen sharing, but some apps
  may still show it. Use `daypaw cat off` before presenting.
- Both cats are built on your Mac from `daypaw/cat.swift` and `daypaw/menu.swift`.

## Coding and web detail

**Coding (local git).** Each note has a *Coding* section for every repository
you touched that day:
- your commits (time, message, branch, files and +/− lines)
- branch switches, rebases, merges and pulls, from the reflog
- uncommitted changes, in today's note only
- the time spent on the repository: editor and terminal windows whose title
  names it, plus browser pages of its GitHub or GitLab project

Repositories are found under `"git": {"roots": ["~"], "max_depth": 4}`, skipping
`~/Library`, `~/Downloads`, `node_modules` and similar folders. The list is
refreshed every 6 hours. Only commits whose author email matches the repository's
`user.email` (or `"git.author_emails"`) are counted. Git runs read-only with
`protocol.allow=never`, so it can never fetch or push.

**Web.** While a browser is in front (Chrome, Safari, Edge, Brave, Arc, Vivaldi),
DayPaw also records the current tab's address, without its query string or
fragment. The *Web* section groups browser time by service:
- Google Sheets, Docs and Slides, with document names
- GitHub Actions, pull requests and issues
- GitLab pipelines, jobs and merge requests
- Jira issues and boards, and Confluence
- local dev servers and CI tools
- everything else by site

Incognito and private Chrome-family windows are recorded only as "Private
window", with no address; Safari's private windows can't be told apart.
Gmail and Outlook record no subject lines. macOS asks once for permission to
control each browser.

**Open files (macOS).** For other apps, DayPaw records which of your repositories
the front window's open file is in: the repository's folder, not the file's path.

## How recording works

- Unchanged app, title and state: the current session is extended. Any change
  starts a new row. Every tick is its own committed SQLite transaction (WAL),
  so a crash loses at most 5 seconds.
- **Idle**: 5 minutes without input (or a lock screen in front) is idle time.
  The idle session is backdated to your last input, and idle rows store no app
  or title.
- **Sleep and shutdown**: if more than 30 seconds pass between ticks, the
  session ends at the last tick, so gaps never count as activity.
- **Midnight**: sessions are split at local midnight (DST-aware). Storage is
  UTC; reports are local time.

## Privacy and network

- The recorder and the reports install a Python audit hook (PEP 578) that
  refuses every network socket, DNS lookup and URL before it happens, and allows
  only named programs to start (`osascript` on macOS).
- `summarize` and `export` may connect only to `127.0.0.1`/`::1`,
  where Ollama runs. Remote hosts, redirects and proxies are refused, and so are
  Ollama "cloud" models, which forward prompts to ollama.com. If Ollama isn't
  running, DayPaw starts `ollama serve` on 127.0.0.1 for that one request and
  stops it afterwards.
- `daypaw update` hands over to Homebrew (or `install.sh`), which downloads the new version
  from GitHub. It runs only when you ask, and sends nothing about you.
- `sync` runs in its own process and may connect only to Accivelle, on port 443,
  at addresses looked up before the guard starts. `connect` may also use
  `127.0.0.1`, where the browser returns after you approve.
- `tests/test_network.py` checks these rules: no networking imports outside the
  Ollama and Accivelle clients, and the guard blocking real connection attempts.

## OS permissions

**macOS.** App names and idle time need no permission. Window titles need two:

1. **Automation → System Events.** macOS asks once, the first time DayPaw runs.
   Click OK.
2. **Accessibility.** Open System Settings → Privacy & Security → Accessibility,
   click +, and add the Python shown by `daypaw status`. `daypaw setup` opens both.

Until both are granted, DayPaw records app names with empty titles, and
`daypaw status` explains what's missing.

DayPaw tries three ways to read a title: the focused window's accessibility
title, the front window's name, and the first window's name. In browsers it also
reads the tab title directly. Some apps still give nothing, such as Finder with no
window open, or windows without a title. `daypaw status` lists those apps and the
reason, without showing any titles.

**Windows.** No setup. Windows owned by administrator (elevated) processes are
recorded as `unknown (elevated)`.

## Tests

```
python3 -m unittest discover -s tests -t .
```

The tests use synthetic data, temporary folders and mocked OS calls. They never
open your real database. The Windows adapter is tested with mocked `ctypes` and
has not been run on a real Windows machine yet.

## License

[MIT](LICENSE)
