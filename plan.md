# CODEX: Configurable Organizer for Daily Execution

Project plan. A self-hosted to-do list and points tracker. Completing tasks earns points, and common tasks can be logged in one tap. Points feed rechargeable dashboards. Two independent instances run: a Docker instance at home and a script instance at work (Windows). Multiple users per instance, no login, IP allow list for access control.

Status: **Draft v0.22, named CODEX (Configurable Organizer for Daily Execution)**

**Approval gate:** the CSV column structure (5.8) is approved. The folder structure (Section 14) is approved.

---

## 1. Goals

- Log finished work quickly, with points based on effort and time.
- Keep a small set of tasks in focus, using Blinders.
- Manage several customizable to-do lists, including lists that pull from other lists.
- Give satisfying feedback on logging and completion.
- Visualize points on configurable dashboards.
- Remind the user to take a "sanity check" break after a set amount of work.
- Work well on phones as well as desktops.

---

## 2. Stack

- **Language:** Python for all backend and scripting.
- **Web interface:** Flask, serving HTML, CSS, and JS.
- **Production server:** Waitress (works on Windows and Linux). Flask's built-in server is for development only.
- **Data:** CSV for the logs, JSON for everything else.

---

## 3. Deployment

One codebase, two ways to run it.

| | Home (OptiPlex) | Work computer |
|---|---|---|
| OS | Linux (Bazzite) | Windows |
| Runs as | Docker container | Python script |
| Start on boot | Docker restart policy | Not required, start manually |
| Data folder | Mounted volume | Local folder |
| Network | Host networking (see 3.2) | Localhost or LAN |

**Development:** the project is also developed and tested on a Mac. The same code must run on macOS, Linux, and Windows: use `pathlib` for all paths and open CSV files with explicit newline handling.

### 3.1 Docker vs script

**Docker, pros:** same environment every time, restart policy, simple updates, coexists with other OptiPlex services.

**Docker, cons:** needs Docker installed (not possible on the work computer), volume setup, networking trap (see 3.2), one more layer to debug.

**Script, pros:** runs anywhere with Python, files are easy to inspect and back up, simplest to debug, no container overhead.

**Script, cons:** Python and dependencies maintained by hand, environment can drift from the home setup.

**Decision:** Docker at home, script at work. Both run the same Python code. Docker is only a wrapper, so the work script is never a separate rewrite.

### 3.2 IP allow list and Docker networking

Docker's default bridge network hides the real client IP, so the allow list would see every request as coming from the Docker gateway. Fix: run the home container with `network_mode: host`. The OptiPlex runs Linux, so this works.

### 3.3 Access modes

- **Allow list:** a configured list of IPs or CIDR ranges may connect. Everything else gets a 403.
- **Host only:** the server binds to `127.0.0.1`, so only the device it runs on can reach it.
- Mode and list live in `settings.json` and are editable from the app.
- The allow list must include the address the phone's requests arrive from (see Section 10).

### 3.4 Concurrency and file safety

Waitress is multi-threaded, and several users or devices can write at the same time.

- All CSV appends and JSON writes go through a single storage layer that takes a file lock before writing.
- JSON files are written to a temporary file in the same folder and then renamed over the original, so a crash mid-write cannot corrupt the file.
- The locking approach must work on Linux, macOS, and Windows. Test it on Windows in particular, since file locking behaves differently there.
- No other part of the code touches the data files directly.

### 3.5 First-run bootstrap

On every startup, before serving requests, the app checks the data folder and creates anything that is missing:

- The data folder and its subfolders (`users/`, `uploads/`, `backups/`) if absent.
- `settings.json`, `users.json`, and `presets.json`, with a `schema_version`, if absent:
  - `settings.json` starts with `setup_complete: false`, `access_mode: "host_only"`, `allowed_ips: []`, and sanity check disabled with a threshold of 60 and name `"sanity check"`.
  - `users.json` and `presets.json` each start with an empty `users` or `presets` array.
- A new user's folder starts with `settings.json` and `dashboards.json` containing only `schema_version: 1`, plus an empty `lists/` directory.
- `points-log.csv` and `task-outcomes.csv`, containing only their header row, if absent. The headers come from the structure approved in 5.8.
- A user's own folder (settings, lists, dashboards) is created when that user is created.
- **Existing files are never overwritten.** If an existing file cannot be read (corrupt or an unknown version), the app stops with a clear error instead of recreating it, so data is never silently replaced.
- When no users exist yet, or setup has not been completed (a flag in `settings.json`), the app opens the setup wizard (see 9.2).

This behaves the same on a fresh Mac checkout from GitHub, the Docker volume, and the work computer. All file creation goes through the storage layer (3.4).

### 3.6 Source control

- The project lives in a GitHub repository. Code, docs, and tests are committed. Instance data is never committed.
- Config and log files (everything in `data/`, plus any stray `.json` config or `.csv` log) are excluded by the `.gitignore` shipped with the project. Because the app creates these files on startup (3.5), a fresh clone runs with no data files present.
- Test fixtures may be committed from `tests/fixtures/` and must contain no real data.
- Virtual environments, caches, OS junk files (such as `.DS_Store`), and local `.env` files are also excluded.

---

## 4. Users and Access

- Multiple users per instance. Each log entry and task belongs to a user.
- Each user has an immutable **UUIDv4 ID**. The display name is stored separately and must be case-insensitively unique, so renaming a user never breaks history. Logs and lists reference the user ID, never the name.
- The initial user backend supports creating, listing, and renaming users. Deleting users is deferred so existing references are not broken.
- No login. The user picks their name in the UI. Anyone who can reach the server can switch users, so the allow list is the real security boundary.
- Each user has their own lists, settings, and dashboards.
- Tasks and presets also get stable IDs.

---

## 5. Points Tracker

### 5.1 Points calculation

Two modes, selectable per preset:

- **Formula:** points = minutes spent × effort multiplier × variant multiplier. The effort multiplier is points per minute.
- **Manual:** the user types the points value when logging.

**Baseline:** 1 minute of work = 1 point. Each formula preset stores the task's usual duration in minutes. Selecting it pre-fills Minutes spent with that estimate; a blank value uses the estimate. The user may replace it with actual time. Elapsed time between tasks is never inferred.

The UI must distinguish the effort rate (points per minute) from estimated points per task (usual minutes × rate × variant). The preview and logged points must use the same formula.

Some task types will have points assigned manually by the user to reflect effort, not just time.

### 5.2 Difficulty variants

A preset can have variants that multiply its points.

- Preset: **Dishes** (usual duration 2 minutes, effort 1 point/minute)
  - Quick (×1)
  - Above average (×2)
  - Huge (×3)

When logging, the user picks the preset, then an optional variant. A huge load of dishes logs as Dishes, Huge.

### 5.3 Logging a completed task

- Inputs: preset (or custom), optional variant, optional time spent, and manual points when using manual mode.
- A search field filters the task wall by task name and can be cleared to show all tasks.
- Press **Enter** to log. The log sound plays, and about 0.75 seconds later the entry slides off to the right like a typewriter carriage.
- A single click selects a task and prepares its details; double-clicking a configured task logs it immediately with its default values.
- The logging page uses a wall of large task buttons across about 75% of the page and a details/points panel on the right. Selecting a task fills that panel and focuses **Log Points**, so Enter immediately logs it; users may first change its variant, time, or points.
- Recent Entries is a full-width section below the task wall and controls. Logging a new entry must not make other entries overlap or reflow awkwardly; the slide animation ends cleanly and remaining entries stay readable.
- Vertical overscroll at the top must hard-stop so no white gap appears above the sticky green navigation bar.
- The log tone must play fully even on the first log after an idle period.
- Each log entry records: **ID, task, variant, points, timestamp, user ID**, and source (preset, mapped, or manual).
- Entries are appended to the points log (see 5.8).
- Rejected tasks earn no points. They are recorded in the task outcomes log (see 5.8).

### 5.4 Predefined tasks (presets)

- One-tap logging for common tasks.
- Each preset belongs to a named section (default `"General"`); the Log Points task wall groups buttons by section.
- Task folders are managed in Settings and are the same groups used on the Log Points wall. Folders can be renamed; a folder can only be deleted when it is empty.
- Existing presets migrate to schema version 4, with folders created from their task-wall sections and the old base value reinterpreted as usual minutes.
- Settings can edit existing presets without changing their IDs.
- Edit or remove any time. Past log entries keep their recorded points.
- Presets are shared by all users on the instance.

### 5.5 Automatic matching

- A flexible matcher (fuzzy or token-based) proposes a preset when a task is named.
- Completing a mapped task logs points automatically.
- One tap removes a wrong mapping.
- Mapping can be disabled per list or per task.

### 5.6 Sanity check (break reminder)

- Optional, enabled in settings. The name "sanity check" is the default and can be changed.
- Disabled by default. Enable in settings.
- Threshold defaults to 60 points. Since 1 point is roughly 1 minute of work, that is roughly one hour.
- Points count effort as well as time: because some task types have manually assigned points, a demanding task fills the threshold faster than the clock alone would.
- Points are counted since the last break. When the threshold is reached, a banner appears suggesting a break.
- Dismissing the banner or taking a break resets the count.

### 5.7 Completion handling

- **Pending completions live on the server.** Setting a task to Completed creates a pending completion with an expiry (the undo window). The client only displays it. A page refresh, closed tab, or second device cannot lose or double-fire a completion.
- **Undo** cancels the pending completion before it expires. Nothing is logged until it expires.
- **Multiple tabs or devices:** if two clients act on the same task, the last write wins.
- **Every completed task is recorded**, including ones with no preset mapping, which are recorded with 0 points. Completed tasks do not simply vanish after the animation.
- **Rejected tasks** are removed from the list immediately and recorded with 0 points.

### 5.8 Log storage (CSV)

Two CSV files per instance, kept separate so each stays readable as it grows over time:

- **Task outcomes log:** every to-do task that ended as **Completed** or **Rejected**, one row per task. Rejected rows carry 0 points.
- **Points log:** everything else, meaning entries logged directly through presets, custom tasks, or manual points (not from completing a to-do task).

Rules for both files:

- Append-only writes go through the storage layer (3.4).
- Every row has a unique **ID**.
- Rows reference users by **user ID**.
- Users can edit or delete a mistaken entry, and there is a quick "undo" immediately after logging. How edits and deletes are applied to an append-only CSV is decided as part of the structure approval below.
- Dashboards and the sanity check read from both files.

**Approved CSV structure:**

- **points-log.csv** columns: `row_id,timestamp_et,user_id,entry_id,task_name,preset_id,variant,source,points,time_spent_minutes,action`
- **task-outcomes.csv** columns: `row_id,timestamp_et,user_id,entry_id,task_id,task_name,outcome,points,action`
- Timestamps use Eastern Time ISO 8601 with the actual offset, for example `2026-11-23T19:13:12-05:00`.
- `row_id` is unique for each physical CSV row.
- `entry_id` is the stable ID of the logical log entry.
- `action` is `add`, `edit`, or `delete`.
- Edits append a row with the same `entry_id` and revised values; deletes append a row with `action=delete`.
- Dashboards and the sanity check use the latest row for each `entry_id`. Original rows remain for audit.

### 5.9 Schema versioning

- Every JSON file includes a `schema_version` field.
- The app runs migrations on startup when a file's version is older than the code expects.
- Backups and exports use ZIP archives containing the instance JSON files, CSV logs, user profiles, and uploads. The archive excludes `backups/`, sidecar lock files, and temporary files.
- Manual backups are saved under `data/backups/`; exports are downloadable from Settings.
- Restore validates the archive before changing live files, creates a safety backup, then replaces current instance data with the archive. Restore does not merge.
- Restore accepts archives up to 1 GiB compressed and 1 GiB expanded. Existing ZIP backups are kept across a restore.
- The Settings page clearly reports failures; invalid archives must not modify live data.

---

## 6. Dashboards

### 6.1 Concept

A widget-based system, similar in spirit to Splunk dashboards but without queries. Dashboards use a fixed grid.

- **Developer side:** widgets and tables are programmed over time. Each is a Python-defined component that reads the log data and renders a chart or table.
- **User side:** users pick from available widgets, place them on a grid, set a time range, and choose which tasks or task types to include through simple filters.
- The app does not provide any Today-specific view or preset time range.
- Dashboards are per user and saved in JSON.
- Users can create, hide, and delete their dashboards from the dashboard directory. Deletion requires confirmation.
- The widget library is extensible: adding a new widget should not require changes to the dashboard engine.

### 6.2 Data source

- Widgets read from both log files (5.8), filtered by user, time range, and task filters.
- Filters are built from the log columns: task, variant, user, date range, source.

### 6.3 Starter widgets (first set)

- Total points over a time range (number)
- Points per day or week (bar or line chart)
- Points by task type (pie or bar)
- Recent log entries (table)

---

## 7. To-Do Lists

### 7.1 Core task row

Each task is a row, like a spreadsheet.

Lists are stored per user as `lists/<list-id>.json`. A list has an immutable UUIDv4 ID, a non-empty name that is unique case-insensitively for that user, and an ordered array of tasks. Users start with no lists; lists are created explicitly.

Each task has an immutable UUIDv4 ID and the following initial fields: `task_name`, `urgency`, `status`, `blinders`, `notes`, and `link`. Urgency values are `low`, `medium`, `high`, and `critical` (default `low`). Status values are `na`, `in_progress`, `on_hold`, `completed`, and `rejected` (default `na`). Blinders defaults to false; notes and link default to empty strings.

For the initial list backend, sections are derived from status in the order In Progress, N/A, On Hold. Within a section, sort by urgency Critical to Low, keeping insertion order for ties. Custom columns, section configuration, and sorting rules are deferred to Phase 7. Completion/rejection logging and undo behavior remain deferred to Phase 5.

| Column | Type | Notes |
|---|---|---|
| Task name | text | Triggers matching (5.5) |
| Urgency | select | Default: Low, Medium, High, Critical (Critical is top) |
| Status | select | Default: N/A, In Progress, On Hold, Completed, Rejected |
| Blinders | checkbox | Shows the task in the Blinders tab |
| Notes | text | Optional |
| Link | URL | Optional |

Users can add, remove, and rename columns and options. Column types: text, number, select, checkbox, URL, date.

### 7.2 Status behavior

- **In Progress:** top section.
- **N/A:** middle section.
- **On Hold:** bottom section.
- **Completed:** stays visible for **3 seconds** with an **Undo** button (see 5.7). After 3 seconds it plays the completion animation and sound, then is removed. Completed mapped tasks log points at that moment, not before, so Undo cancels cleanly.
- **Rejected:** removed from the list immediately. No points. Recorded in the task outcomes log.

### 7.3 Sorting

- Within each section, tasks are ranked by urgency, highest first (Critical → High → Medium → Low).
- Sections and sort rules are configurable per list.

### 7.4 Blinders

- Tasks with Blinders checked appear in a separate Blinders tab.
- Same section and sort order, grouped by list.
- A **Clear Blinders** button unchecks every currently Blinded task.
- **Undo** restores exactly the set of tasks that was Blinded before clearing.

### 7.5 Multiple lists

- Unlimited lists. Each has a name, columns, sections, and rules.
- Each list can enable or disable point mapping.
- Lists are created from the Lists page, not the Overview page.
- Users can delete a list from the list directory, with a confirmation prompt. The derived All Tasks view cannot be deleted.

### 7.6 Linked (query) lists

- A list can be a filtered live view of another list. Example: "Large Tasks" shows every task from "Master" where Size = Large.
- Filters support AND/OR conditions.
- Linked lists are views, not copies.

---

## 8. Feedback and Sound

- **Log animation (default):** on Enter, the entry slides off to the right like a typewriter carriage, starting about 0.75 seconds after Enter, then the next entry field is ready.
- **Bullet mode (optional, off by default):** instead of sliding, the entry flies off the screen spinning, in a random direction, as if hit by a bullet.
- **Log sound:** configurable WAV, played when a task is logged.
- **Complete sound:** configurable WAV, played when a to-do task finishes its 3-second hold.
- Both sounds and the animation timing are settings. A preview button tests each one.

---

## 9. Appearance and Settings

Stored in `settings.json`.

- Colors, with light and dark modes
- Fonts, per element type
- Layout: density, column widths, section spacing
- Background image (upload or URL), with opacity and blur
- Per-list overrides
- The top bar stays visible while scrolling; the current page is indicated by a text-color change only.
- The Log Points navigation link is at the far right, immediately left of Settings.
- Feedback: log and complete sounds, animation delay (default 0.75 s), log animation style (slide or bullet, default slide), undo window (default 3 s)
- Sanity check: enabled (default off), threshold (default 60 points), name (default "sanity check")
- Access mode and IP allow list

### 9.1 Settings page

A dedicated settings page in the web app that exposes every setting listed above.

- Settings are grouped by topic (appearance, feedback, sanity check, access, users).
- Visual settings (theme, fonts, density, background) show a live preview where possible. Sounds and animation have preview buttons.
- Each group can be reset to its defaults.
- Per-list overrides are reachable from each list as well as from the settings page.
- It works well on a phone.

### 9.2 Setup wizard

A guided first-run setup, shown when the app starts with no users or with setup not completed (see 3.5), and re-runnable from the settings page.

Proposed steps (to be refined during the build):

1. Create the first user or users.
2. Choose the access mode and allow list (proposed default: host only).
3. Pick a starter set of presets, or start empty.
4. Points defaults: the 1 minute = 1 point baseline, and sanity check on or off with its threshold.
5. Appearance: light or dark mode, accent color, and sounds.

Every step is skippable, and every setting has a sensible default, so the app is fully usable with the wizard skipped.

The visual design of the wizard and the settings page is worked out with the implementing LLM during the build. This plan fixes what they must cover, not how they look.

---

## 10. Mobile

- Responsive layout. Table collapses to cards on narrow screens.
- Touch-sized tap targets.
- **Phone setup:** an Android browser app (such as Sept) is set to open the host's address automatically, so it works as a standalone to-do app. How the phone reaches the host is outside the scope of CODEX, which serves plain HTTP and makes no assumptions about the network.
- **No PWA install in v1.** PWA install and service workers need HTTPS, which the app does not provide. The dedicated browser app replaces that need.
- Sound and animation work on mobile browsers, but the first tap may be required to allow audio.

---

## 11. Build Phases

1. **Foundation:** Flask skeleton, storage layer with locking and atomic writes, schema versioning, first-run bootstrap (3.5), `.gitignore`, data files, users with stable IDs, basic to-do list with statuses, sections, and urgency sort. Script run mode on Windows, Linux, and macOS.
2. **Access:** IP allow list, host-only mode.
3. **Points:** presets, formula and manual modes, variants, CSV logging (after structure approval), Enter-to-log with slide animation, log sound.
4. **Data safety:** import/export and backups.
5. **Completion and workspace usability:** server-side pending completions with 3-second hold and Undo, completion sound, matcher, mapping and un-mapping, outcomes log; keep the top bar visible while scrolling, put Log Points immediately left of Settings, allow list deletion, move Recent Entries below the task wall and controls, ensure the log tone plays fully after idle, allow double-click logging for configured tasks, and use preset usual duration with effort measured in points per minute.
6. **Blinders:** checkbox and tab.
7. **Multiple lists and columns:** custom columns, per-list rules.
8. **Linked lists:** query and filter views.
9. **Dashboard engine:** widget framework, grid placement, time range and filter controls, starter widgets.
10. **Sanity check:** threshold, banner, configurable name, effort-aware points.
11. **Settings and setup:** settings page, setup wizard, themes, fonts, background images.
12. **Mobile:** responsive layout polish, dedicated-browser-app setup notes.
13. **Docker:** Dockerfile, compose file, host networking.
14. **Polish.**

---

## 12. Open Questions

1. **Animation and sound tuning:** Defaults are 0.75 s before the slide and a 3 s undo window. Tune by feel once built.
2. **Dashboard widgets:** Anything to add beyond the starter set in 6.3?
3. **Mapped completions:** when a mapped task completes, does it log points from the preset's usual duration and effort rate, or prompt for a variant? And where do points come from for manual-mode presets?

---

## 13. Non-Goals (v1)

- Login and accounts
- Advanced query language for dashboards
- Calendar sync or reminders beyond the sanity check
- Real-time team collaboration
- Native mobile apps and PWA install (phones use a dedicated browser app)
- HTTPS or TLS in the app itself
- Third-party cloud hosting

---

## 14. Folder Structure

*Approved.*

```
codex/
├── plan.md
├── README.md
├── requirements.txt
├── run.py                      # script-mode entry point (Windows, Linux, macOS), starts Waitress
├── Dockerfile
├── docker-compose.yml          # network_mode: host, mounts ./data
├── .dockerignore
├── .gitignore                  # excludes data/, CSVs, config files, caches
│
├── codex/                      # the Python package
│   ├── __init__.py             # Flask app factory
│   ├── config.py               # data folder path, env overrides
│   ├── bootstrap.py            # first-run check: creates missing data files (3.5)
│   ├── access.py               # IP allow list / host-only check
│   │
│   ├── storage/                # the ONLY code that touches data files
│   │   ├── locking.py          # file lock, atomic JSON write
│   │   ├── json_store.py       # read/write JSON, schema_version
│   │   ├── csv_store.py        # append/edit for both CSV logs
│   │   ├── migrations/         # numbered schema migrations
│   │   └── backup.py           # backups, import/export
│   │
│   ├── services/               # logic, no web code
│   │   ├── points.py           # formula, variants
│   │   ├── presets.py          # shared preset registration and calculation
│   │   ├── dashboards.py       # per-user dashboard definitions
│   │   ├── workspace.py        # per-user navigation visibility
│   │   ├── matcher.py          # fuzzy preset matching
│   │   ├── completion.py       # pending completions, undo expiry
│   │   ├── sanity.py           # break reminder
│   │   └── linked_lists.py     # query/filter views
│   │
│   ├── routes/                 # Flask blueprints
│   │   ├── setup.py            # setup wizard
│   │   ├── users.py
│   │   ├── lists.py
│   │   ├── points.py
│   │   ├── dashboards.py
│   │   └── settings.py         # settings page
│   │
│   ├── dashboards/
│   │   ├── engine.py           # grid, filters, time range
│   │   └── widgets/            # one file per widget
│   │       ├── base.py
│   │       ├── total_points.py
│   │       ├── points_over_time.py
│   │       ├── points_by_task.py
│   │       └── recent_entries.py
│   │
│   ├── templates/              # HTML pages
│   │   ├── index.html          # overview
│   │   ├── navigation.html     # shared top bar
│   │   ├── list.html           # individual and All Tasks views
│   │   ├── lists.html          # list directory and visibility
│   │   ├── dashboard.html      # individual dashboard
│   │   ├── dashboards.html     # dashboard directory and visibility
│   │   ├── points.html         # points logging and history
│   │   └── settings.html       # preset registration and settings
│   └── static/
│       ├── css/
│       ├── js/
│       └── sounds/             # default log + complete WAVs
│
├── data/                       # runtime data, never in git; created by bootstrap; the Docker volume
│   ├── settings.json           # access mode, allow list, global defaults
│   ├── users.json              # user IDs and display names
│   ├── presets.json            # shared presets and task folders (schema version 4)
│   ├── points-log.csv
│   ├── task-outcomes.csv
│   ├── users/
│   │   └── <user-id>/
│   │       ├── settings.json
│   │       ├── lists/<list-id>.json
│   │       └── dashboards.json
│   ├── uploads/                # custom sounds, background images
│   └── backups/                # ZIP backups; excluded from exports and restore archives
│
└── tests/                      # formula, matcher, locking, migrations, bootstrap
    └── fixtures/               # sample data for tests only, no real data
```
