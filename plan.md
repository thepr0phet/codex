# CODEX: Configurable Organizer for Daily Execution

Project plan. A self-hosted to-do list and points tracker. Completing tasks earns points, and common tasks can be logged in one tap. Points feed rechargeable dashboards. Two independent instances run: a Docker instance at home and a script instance at work (Windows). Multiple users per instance, no login, IP allow list for access control.

Status: **Draft v0.6, named CODEX (Configurable Organizer for Daily Execution)**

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
- **Data:** CSV for the points log, JSON for everything else.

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

---

## 4. Users and Access

- Multiple users per instance. Each log entry and task belongs to a user.
- No login. The user picks their name in the UI. Anyone who can reach the server can switch users, so the allow list is the real security boundary.
- Each user has their own lists, settings, and dashboards.

---

## 5. Points Tracker

### 5.1 Points calculation

Two modes, selectable per preset:

- **Formula:** points = base value × effort multiplier × time factor. The user sets the formula and multipliers.
- **Manual:** the user types the points value when logging.

### 5.2 Difficulty variants

A preset can have variants that multiply its points.

- Preset: **Dishes** (base 2 points)
  - Quick (×1)
  - Above average (×2)
  - Huge (×3)

When logging, the user picks the preset, then an optional variant. A huge load of dishes logs as Dishes, Huge.

### 5.3 Logging a completed task

- Inputs: preset (or custom), optional variant, optional time spent.
- Press **Enter** to log. The log sound plays, and about 0.75 seconds later the entry slides off to the right like a typewriter carriage.
- Each log entry records: **task, variant, points, timestamp, user**, and source (preset, mapped, or manual).
- Entries are appended to `points-log.csv`.
- Only completed tasks log points. Rejected tasks log nothing.

### 5.4 Predefined tasks (presets)

- One-tap logging for common tasks.
- Edit or remove any time. Past log entries keep their recorded points.

### 5.5 Automatic matching

- A flexible matcher (fuzzy or token-based) proposes a preset when a task is named.
- Completing a mapped task logs points automatically.
- One tap removes a wrong mapping.
- Mapping can be disabled per list or per task.

### 5.6 Sanity check (break reminder)

- Optional, enabled in settings. The name "sanity check" is the default and can be changed.
- Disabled by default. Enable in settings.
- Threshold defaults to 60 points, roughly one hour of work.
- Points are counted since the last break. When the threshold is reached, a banner appears suggesting a break.
- Dismissing the banner or taking a break resets the count.

---

## 6. Dashboards

### 6.1 Concept

A widget-based system, similar in spirit to Splunk dashboards but without queries. Dashboards use a fixed grid.

- **Developer side:** widgets and tables are programmed over time. Each is a Python-defined component that reads the points data and renders a chart or table.
- **User side:** users pick from available widgets, place them on a grid, set a time range, and choose which tasks or task types to include through simple filters.
- Dashboards are per user and saved in JSON.
- The widget library is extensible: adding a new widget should not require changes to the dashboard engine.

### 6.2 Data source

- All widgets read from `points-log.csv`, filtered by user, time range, and task filters.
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
- **Completed:** stays visible for **3 seconds** with an **Undo** button. After 3 seconds it plays the completion animation and sound, then is removed. Completed mapped tasks log points at that moment, not before, so Undo cancels cleanly.
- **Rejected:** removed from the list immediately. No points.

### 7.3 Sorting

- Within each section, tasks are ranked by urgency, highest first (Critical → High → Medium → Low).
- Sections and sort rules are configurable per list.

### 7.4 Blinders

- Tasks with Blinders checked appear in a separate Blinders tab.
- Same section and sort order, grouped by list.

### 7.5 Multiple lists

- Unlimited lists. Each has a name, columns, sections, and rules.
- Each list can enable or disable point mapping.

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
- Feedback: log and complete sounds, animation delay (default 0.75 s), log animation style (slide or bullet, default slide), undo window (default 3 s)
- Sanity check: enabled (default off), threshold (default 60 points), name (default "sanity check")
- Access mode and IP allow list

---

## 10. Mobile

- Responsive layout. Table collapses to cards on narrow screens.
- Touch-sized tap targets.
- Installable as a PWA.
- Sound and animation work on mobile browsers, but the first tap may be required to allow audio.

---

## 11. Build Phases

1. **Foundation:** Flask skeleton, data files, users, basic to-do list with statuses, sections, and urgency sort. Script run mode on Windows and Linux.
2. **Access:** IP allow list, host-only mode.
3. **Points:** presets, formula and manual modes, variants, CSV logging, Enter-to-log with slide animation, log sound.
4. **Completion:** 3-second hold with Undo, completion sound, matcher, mapping and un-mapping.
5. **Blinders:** checkbox and tab.
6. **Multiple lists and columns:** custom columns, per-list rules.
7. **Linked lists:** query and filter views.
8. **Dashboard engine:** widget framework, grid placement, time range and filter controls, starter widgets.
9. **Sanity check:** threshold, banner, configurable name.
10. **Appearance:** settings, themes, fonts, background images.
11. **Mobile:** responsive layout, PWA install.
12. **Docker:** Dockerfile, compose file, host networking.
13. **Polish:** import/export, backups.

---

## 12. Open Questions

1. **Animation and sound tuning:** Defaults are 0.75 s before the slide and a 3 s undo window. Tune by feel once built.
2. **Dashboard widgets:** Anything to add beyond the starter set in 6.3?

---

## 13. Non-Goals (v1)

- Login and accounts
- Advanced query language for dashboards
- Calendar sync or reminders beyond the sanity check
- Real-time team collaboration
- Native mobile apps (PWA only)
- Third-party cloud hosting
