# CODEX Development Tracker

This file is the working memory for building CODEX. `plan.md` is the spec (what to build). This file tracks where the build stands and how the LLM should work with the project owner (Eli).

**Start of every session:** read `plan.md`, then this file. **End of every session or work chunk:** update this file (see "Keeping this file current").

---

## 1. How to Work With Eli

### Ask first (big decisions)

Stop and get approval before doing any of these. Ask one decision at a time, give a short recommendation with the main alternative, and wait.

- Any **structure that is hard to change later**: folder structure, CSV columns and file formats, JSON file schemas, data model changes.
- **Adding a library or dependency** (name it, say what it is for, and say why the standard library is not enough).
- **Changing `plan.md`**: anything that adds, removes, or changes a feature, setting, or rule. Propose the edit, then apply it once approved.
- **Security-relevant choices**: anything touching access control, what the server listens on, how files are written, or what leaves the machine.
- **Deviating from the plan** for any reason, including a better idea you found while building.
- **Destructive actions**: deleting user data, rewriting history, force-pushing, or removing files you did not create.
- **Force-pushing or rewriting history.** Normal pushes follow the Git rules below.
- **Running any shell/terminal commands**: always ask Eli for approval in chat before running commands (including tests, git commands, and restarting the webapp).

### Just do it (small decisions)

Do not ask about these. Make a sensible choice and keep moving. If it is notable, mention it in the session log.

- Function, variable, and file names inside the approved structure.
- Internal code organization, helper functions, refactors within a file.
- CSS details, spacing, wording of UI text, and minor layout choices.
- Default values the plan does not specify (note them in the session log).
- Error message wording, logging, comments, and docstrings.
- Writing tests and fixing bugs.
- Small UI interactions that follow the plan's described behavior.

**If unsure which category something is in:** if reverting it later would take more than a few minutes or would touch stored data, it is a big decision. Otherwise it is small.

### How to ask

- One question per message where possible, with a recommended answer.
- Say what is blocked until it is answered, and meanwhile continue with unrelated work.
- Record every approval in the Decision Log (section 5) once it is given.

---

## 2. Working Rules

- **Approval gates from the plan:** the CSV structure (plan 5.8) must be proposed and approved before any logging code is written. The folder structure (plan section 14) is already approved.
- **All file access goes through `codex/storage/`.** No other code reads or writes data files directly.
- **Never commit data files.** Nothing from `data/`, no CSVs, no `settings.json`, `users.json`, or `presets.json`. The `.gitignore` covers this, so do not weaken it.
- **Keep the layout documented.** `plan.md` section 14 is the canonical approved folder/file map. Update it when the approved structure changes.
- **Same code everywhere:** it must run on macOS (development), Linux (home Docker), and Windows (work script). The work instance cannot use Docker, so everything must also run as a plain Python script. Prefer dependencies that install with plain `pip`.
- **Work in plan phase order** unless Eli says otherwise. Do not start a phase while the previous one has unfinished items, unless the work is independent.
- **Test as you go:** add tests for formulas, matching, file locking, migrations, and bootstrap. Run them (with Eli's approval) before calling a feature done.
- **Restart the webapp after every change:** at the end of each change/chunk (whenever application code, templates, or static files are modified), reboot the local web server (`python3 run.py`, stopping any previously running `run.py` instance) once Eli approves running the command, so the running app stays current.

### Git

- Commit at logical checkpoints with clear messages (one feature or fix per commit), and always commit and push after completing a change and verifying tests pass.
- **Ask Eli for approval before running git commands**, and let any CLI permission prompt proceed after approval. Do not let uncommitted or unpushed work pile up.
- **If a push is declined, accept it.** Do not retry right away, do not look for another way to push, and do not change permission settings. Keep working, and mention the unpushed commits in the session log so they get offered again at the next checkpoint.
- Never force-push.
- Before every commit, confirm no data files (or `.DS_Store`) are staged.

---

## 3. In Progress

Update this section every time work starts, changes, or stops. Only items actually being worked on belong here.

**Current focus:** *No active implementation work. Natural-language task scheduling is implemented and verified in commit `575f353`; publishing is blocked by unavailable GitHub HTTPS credentials.*

| Feature | Plan section | Phase | Started | What is done | Next step | Blocked on |
|---|---|---|---|---|---|---|
| Recent Activity widget | 6 | 9 | 2026-11-27 | Added enable/disable control and internal scroll area capped at twice its 180px minimum height; all 118 tests pass | Push commit when GitHub credentials are available | GitHub HTTPS credentials |
| Default Project deletion | 4, 5.4, 7.3 | 7 | 2026-11-27 | When other Projects exist, deletion promotes the alphabetically first survivor without renaming it and reassigns tasks, presets, and saved project views; the sole Project stays protected | Push commit when GitHub credentials are available | GitHub HTTPS credentials |
| Top-bar divider placement | 9, 9.1 | 11 | 2026-11-27 | Divider is positioned at the horizontal center of the top bar independently of navigation item widths | Push commit when GitHub credentials are available | GitHub HTTPS credentials |
| Task Status controls and levels | 7.1, 9.1 | 7 | 2026-11-27 | Added instance/List/Project availability, editable/reorderable intermediate levels and Project overrides with 10 colors; Completed and Rejected remain fixed terminal states. Fixed N/A reorder-arrow alignment and clipped selected-status outlines; Lists now start 16px inside their side of the centered divider. Commits `e6aa020` and `fda3915` exclude `.DS_Store`. | Push commits when GitHub credentials are available | GitHub HTTPS credentials |

**Rules for this table:**
- Add a row when work on a feature starts. Remove the row (and update the feature board in section 4) when it is finished or paused.
- "Next step" must be concrete enough that a fresh session can pick it up without asking.
- "Blocked on" names the exact approval or answer needed, or is left blank.

---

## 4. Feature Board

Status values: **Not started**, **In progress**, **Waiting on approval**, **Done**, **Deferred**.

| Phase | Feature | Plan section | Status | Notes |
|---|---|---|---|---|
| 1 | Flask skeleton, `run.py`, Waitress | 2, 3 | Done | App factory, top-nav dashboard shell, startup test, and Waitress entry point added |
| 1 | Storage layer: file locking, atomic JSON writes | 3.4 | Done | Cross-platform sidecar locks, atomic same-directory JSON replacement, and focused tests added |
| 1 | Schema versioning and migrations runner | 5.9 | Done | Validates schema versions, applies ordered per-document migrations, and persists upgrades atomically |
| 1 | First-run bootstrap | 3.5 | Done | Creates data directories and approved JSON defaults without overwriting existing files; validates and migrates existing JSON |
| 1 | `.gitignore` in repo | 3.6 | Done | Replaced the misnamed gitignore file with `.gitignore` |
| 1 | Users with stable IDs | 4 | Done | Storage-backed create/list/rename service; UUIDv4 IDs; case-insensitive unique display names; per-user profile files |
| 1 | Basic to-do list: statuses, sections, urgency sort | 7.1 to 7.3 | Done | Storage-backed lists/tasks, validated fields and defaults, derived status sections, urgency sort, and focused tests |
| 2 | IP allow list and host-only mode | 3.3 | Done | Request checks enforce host loopback or exact IP/CIDR allow lists; startup binds to loopback in host-only mode |
| 3 | **CSV structure approval** | 5.8 | Done | Approved Eastern Time ISO 8601 offsets, two-file layout, and append-only add/edit/delete mechanism |
| 3 | Presets, formula and manual points, variants | 5.1, 5.2, 5.4 | Done | Settings can edit presets and assign them to Projects (replacing legacy task folders via `presets.json` schema v5) |
| 3 | CSV logging, Enter-to-log, slide animation, log sound | 5.3, 8 | Done | Append-only logging with an uninterrupted 75/25 task wall, sectioned buttons, right-side details/history, and focused Enter-to-log |
| 4 | Import/export and backups | 5.9 | Done | Settings supports ZIP backup/export and validated replacement restore with safety backup; existing backups are preserved |
| 5 | Workspace usability follow-up | 5.3, 7.5, 9 | Done | Overview has no list-create control; real-list deletion is confirmed and All Tasks is protected; Recent Entries is full-width; overscroll is hard-stopped; first-interaction audio unlock is implemented |
| 5 | Log Points task search | 5.3 | Done | Task-name filter with clear action filters presets and hides empty sections |
| 5 | Preset usual-duration and effort-rate formula | 5.1, 5.4 | Done | Schema v4 stores usual minutes; blank task time uses that estimate and effort multiplier is points/minute |
| 5 | Points-per-minute versus points-per-task clarity | 5.1, 5.4 | Done | Settings and Log Points distinguish effort rate, usual/actual minutes, manual points, variants, and estimated totals |
| 5 | Server-side pending completions, 3-second hold, Undo | 5.7, 7.2 | Done | Persistent expiry metadata, background finalizer, last-write-wins status changes, and cancellation before expiry |
| 5 | Task outcomes log (completed and rejected) | 5.8 | Done | Append-only CSV rows for completed and rejected tasks, including zero-point completions |
| 5 | Completion sound | 8 | Done | Default tone plays when the server-owned completion window expires; configurable WAV and preview remain part of Settings |
| 5 | Matcher, mapping and un-mapping | 5.5 | Done | Token/fuzzy suggestions, one-action map/unmap, list/task enable switches, and selected-variant point logging |
| 6 | Blinders checkbox, tab, Clear Blinders and Undo | 7.4 | Done | Added the task checkbox and tab; tasks are grouped by Project because Lists are saved filters. Clear and exact-set Undo are persisted in task-store schema v3 |
| 7 | Multiple lists, custom columns, per-list rules | 7.5, 7.1 | In progress | Canonical All Tasks, saved filtered Lists, project assignment, and tag/attribute view settings implemented; custom columns and richer per-list rules remain |
| 7 | Compact inline task-row layout | 5.5, 7.1, 7.4, 9 | Done | Moved project label (e.g. Default) and Blinders checkbox inline next to the task name (`.task-title-row`), replaced suggested-preset text with a `132px` current-mapping dropdown directly left of status controls, and tightened task-row padding and gaps |
| 7 | Blinders instance, list, and project disable setting | 7.4, 9 | Done | Added `blinders` (`enabled`, `disabled_list_ids`, `disabled_project_ids`) in `settings.json`, Settings controls, per-view `⋮` toggle, nav/route guards, and tests |
| 7 | User Assignment & Task Criticality | 7.1, 7.4, 9.1 | Done | Added `task_assignment` (`assigned_user_id`, tasks schema v4) and `task_criticality` (exposing `urgency`), both off by default (`enabled: false`) with all/some/none Settings & per-view toggles matching Blinders |
| 7 | Configurable per-project criticality & list creation defaults | 7.1, 7.4, 9.1 | Done | Added instance & per-project criticality level editors (`settings.py`, `criticality.py`, `projects.py`), task-row color tiers & legacy fallback, `default_assigned_user_id` & `default_urgency` list settings/create-task defaults, and verified 105 passing tests |
| 7 | Configurable Task Status | 7.1, 7.4, 9.1 | Done | Added scoped availability, ordered/color-coded intermediate statuses, per-Project overrides, legacy display for removed states, and fixed Completed/Rejected terminal behavior; 119 tests pass |
| 7 | Projects and Assets workspace | 4, 7, 9 | Done | Per-user Projects, Users, Default project, project task views, combined Assets page, requested navigation, and migration are implemented and verified |
| 7 | One-time and recurring task reminders | 7.7 | Done | Existing hidden-until-due and recurring schedules now accept Todoist-like natural-language dates, times, relative phrases, weekdays, and supported recurrence phrases with a live preview. The clock button precedes Add task; recognized text is removed, uncertain/multiple matches stay unchanged, and date-only phrases use 8:00 AM local time. Full suite: 136 tests |
| 8 | Linked (query) lists | 7.6 | Not started | |
| 9 | Dashboard engine, grid, filters, time range | 6 | In progress | Dashboard data includes Project filters, configurable grouping, drag ordering, and per-day series; awaiting validation of full chart/settings behavior |
| 9 | Starter widgets | 6.3 | In progress | Pie chart renders with bottom legend; chart grouping options cover Project, Task Type, User, and Priority |
| 10 | Sanity check | 5.6 | Not started | |
| 11 | Settings page | 9.1 | Done | Far-left sidebar with sections/dividers, Lists & Dashboards hub, dedicated List & Dashboard settings pages, backend settings exposed, and main content centered in the remaining space beside the sidebar |
| 11 | Setup wizard | 9.2 | Not started | |
| 11 | Themes, fonts, background images | 9 | Not started | |
| 12 | Mobile responsive polish | 10 | Not started | |
| 13 | Dockerfile, compose, host networking | 3.2 | Not started | |
| 14 | Polish | 11 | Not started | |

---

## 5. Decision Log

Record every approved big decision here, newest at the bottom.

| Date | Decision | Approved by |
|---|---|---|
| 2026-11-22 | Docker at home, plain script at work; one shared codebase | Eli |
| 2026-11-22 | Two CSV logs: task outcomes (completed and rejected) and points log (everything else) | Eli |
| 2026-11-22 | Folder structure in plan section 14 | Eli |
| 2026-11-22 | No PWA install and no HTTPS in the app; phones use a dedicated browser app | Eli |
| 2026-11-22 | Baseline points: 1 minute of work = 1 point | Eli |
| 2026-11-22 | Presets are shared by all users on an instance | Eli |
| 2026-11-22 | No Today-specific views or preset time ranges anywhere in the app | Eli |
| 2026-11-22 | Clear Blinders unchecks all selected tasks; Undo restores the exact previous set | Eli |
| 2026-11-22 | Bootstrap JSON defaults: host-only settings, setup incomplete, empty users and presets | Eli |
| 2026-11-22 | User IDs are immutable UUIDv4; display names are case-insensitively unique; initial backend supports create/list/rename, no delete | Eli |
| 2026-11-22 | To-do lists use per-user UUIDv4 list files and task IDs, fixed initial fields/statuses, derived sections, urgency sorting, and no default list | Eli |
| 2026-11-23 | CSV structure: points-log.csv and task-outcomes.csv with Eastern Time ISO 8601 offsets; append-only add/edit/delete rows keyed by row_id and entry_id | Eli |
| 2026-11-23 | All Tasks is a derived virtual view; hide choices and IP-to-user mappings are stored per profile/settings | Eli |
| 2026-11-23 | Formula points use minutes entered by the user per task, never elapsed gaps; blank time uses the preset's usual duration | Eli |
| 2026-11-23 | Presets have an optional task-wall section, defaulting to General; Log Points displays large task buttons grouped by section | Eli |
| 2026-11-23 | Settings folders are the task-wall groups; each preset belongs to one folder, and only empty folders can be deleted | Eli |
| 2026-11-23 | Backups and exports use ZIP with JSON, CSV, profiles, and uploads; omit backups and transient files | Eli |
| 2026-11-23 | Restore validates first, creates a safety backup, then replaces current data without merging | Eli |
| 2026-11-23 | Restore archives are limited to 1 GiB compressed and expanded; existing ZIP backups survive restore | Eli |
| 2026-11-23 | Dashboard deletion is available from the dashboard directory with a confirmation prompt | Eli |
| 2026-11-23 | The active top-bar view is highlighted through text color only | Eli |
| 2026-11-23 | Phase 5 must include a sticky top bar, Log Points immediately before Settings, list deletion, full-width Recent Entries below the logging layout, and double-click logging | Eli |
| 2026-11-23 | List deletion must not be available for the derived All Tasks view | Eli |
| 2026-11-23 | Double-clicking a configured task logs its default values; custom tasks still require detail entry | Eli |
| 2026-11-23 | Recent Entries is a full-width section below the task wall and controls | Eli |
| 2026-11-23 | Presets store usual minutes; effort multiplier is points per minute; existing base-value numbers are reinterpreted as usual minutes (schema v4) | Eli |
| 2026-11-23 | List creation is available on the Lists page, not Overview | Eli |
| 2026-11-23 | Scrolling must hard-stop at the top without revealing a white gap above the sticky green navigation bar | Eli |
| 2026-11-24 | Mapped formula completions use usual minutes × effort points/minute × selected variant; manual presets use saved manual points × selected variant; default is standard 1× and variant can be chosen during the undo window | Eli |
| 2026-11-24 | Every task belongs to a per-user Project and defaults to Default; deleting a non-default Project reassigns its tasks and project-filter Lists to Default | Eli |
| 2026-11-27 | Approved Task Scheduling: one-time tasks are saved hidden until their scheduled time; recurring schedules support interval days, daily, selected weekdays, and monthly dates; each occurrence is created independently of completion state; if offline, create only the latest missed occurrence; schedules use instance/server local time | Eli |
| 2026-11-27 | Natural task-name schedule matching supports one-time and supported recurring phrases; remove recognized text from the saved title, leave ambiguous/multiple matches untouched, and use 8:00 AM server-local time when a date has no explicit time. Implement original Todoist-like behavior rather than copying proprietary code | Eli |
| 2026-11-27 | Keep Lists as far left as possible on their side of the centered navigation divider; align N/A reorder arrows with the other status rows and keep selected-status outlines visible in short task rows | Eli |
| 2026-11-24 | Place each task's project label (Default), Blinders checkbox, and mapped/suggested preset hint inline next to the task name with tighter task-row padding and gaps to save Y-axis space | Eli |
| 2026-11-24 | Ask Eli for approval before running any terminal commands; always commit, push to GitHub, and reboot the local `run.py` webapp at the end of each change | Eli |
| 2026-11-24 | Blinders uses a simple enabled/disabled instance setting in `settings.json` plus per-list and per-project disablement (preserved when disabled); replace inline suggested-preset text with a `132px` current-mapping preset dropdown directly left of status controls | Eli |
| 2026-11-24 | Approved 31-item settings list and sidebar-organized Settings layout (`Workspace`, `Points & Tracker`, `System`), dedicated per-List and per-Dashboard settings pages synced with `⋮` menus and Settings → Lists and Dashboards, All Tasks per-view settings parity (isolated from saved Lists), and exposing backend settings (`access_mode`, `allowed_ips`, `ip_users`, user rename, `sanity_check`, `setup_complete`, `undo_window_seconds`, `matcher_min_score`, `log_animation_delay_ms`, `log_sound_enabled`, `complete_sound_enabled`). Phase 10 sanity-check banner and Phase 11 themes/fonts/backgrounds/bullet-mode stay deferred until after these settings | Eli |
| 2026-11-25 | Deleted preset Folders and replaced them with the existing per-user Projects feature: `presets.json` remains shared at schema v5 (`project_id` replacing `folders` and `section`, defaulting to `""` / `Default`); legacy v4 presets migrate to `Default`, Log Points groups task buttons by Project, and deleting a non-default Project moves its presets back to `Default` | Eli |
| 2026-11-25 | Added task User Assignment (`assigned_user_id` in `tasks.json` schema v4) and Task Criticality (exposing existing `urgency` levels `Low`/`Medium`/`High`/`Critical`), both off by default (`enabled: false`) using the same instance + per-list + per-project availability model as Blinders | Eli |
| 2026-11-25 | Made criticality levels configurable instance-wide (`task_criticality.levels` in `settings.json`) and per Project (`criticality_levels` in `projects.json`) with priority ordering and color tiers (`danger`, `warning`, `info`, `neutral`), and added per-list creation defaults (`default_assigned_user_id`, `default_urgency`) in List Settings, `⋮` menus, Settings → Lists and Dashboards, and pre-selected create-task bar controls | Eli |
| 2026-11-27 | Task-outcome CSV rows include `project_id`; existing outcome CSVs migrate by adding that column with blank values, while new completions store the task's Project ID | Eli |
| 2026-11-27 | Dashboard chart widgets group by Project, Task Type, User (all profiles), or Priority; User means the profile that logged the entry, and missing historical/direct-entry Priority is Unspecified. Widget order lives in dashboard JSON; top-bar divider/order lives in per-profile settings; task-outcomes adds a `priority` snapshot with legacy migration | Eli |
| 2026-11-27 | When deleting Default with other Projects present, promote the alphabetically first remaining Project without renaming it and reassign tasks, presets, and saved project views; protect the sole remaining Project | Eli |

---

## 6. Open Questions and Pending Approvals

- **Dashboard widgets beyond the starter set** (plan section 12, item 2).

Move items to the Decision Log when resolved.

---

## 7. Session Log

Newest first. One short entry per work session: what was done, what was decided, anything notable (including small defaults chosen). Keep only the latest 10 entries; older ones can be deleted since the Decision Log and feature board hold what matters.

| Date | Summary |
|---|---|
| 2026-11-27 | Moved the schedule clock before Add task and added an original natural-language parser with live preview and automatic one-time/recurring scheduling. It recognizes common dates/times, relative phrases, weekdays, and supported recurrence rules; removes matched text; leaves ambiguous/multiple matches alone; and uses 8:00 AM local time when no time is given. All 136 tests pass; compile and diff checks pass. Restarted the website and verified the list and schedule-preview endpoints return HTTP 200. Committed as `575f353`; push remains blocked by unavailable GitHub HTTPS credentials. |
| 2026-11-27 | Completed approved time-based task creation (one-time hidden-until-due and interval/daily/weekly/monthly recurrence, offline catch-up, server-local time, independent occurrences, and stop control); aligned N/A controls, fixed clipped Task Status selection, inset Lists from the centered navigation divider, and centered Settings content beside its sidebar. Full suite passed (125 tests). Website was already running and returned HTTP 200 for Settings and CSS. Committed as `9c4a717`; `.DS_Store` remains unrelated and unstaged. Push remains blocked by unavailable GitHub HTTPS credentials. |
| 2026-11-27 | Fixed unequal N/A status editor input width by reserving a consistent controls column. Added Purple, Teal, Orange, Pink, and Indigo to the existing five status colors, including validation, settings dropdowns, and rendered task colors. Added regression assertions; focused test and compile check pass. Updated `plan.md` to v0.41, restarted and verified the site, and committed as `fda3915`. Push remains blocked by unavailable HTTPS credentials. |
| 2026-11-27 | Fixed the navigation divider by separating dashboards and Lists into symmetric grid columns around a centered divider. Added Task Status settings at instance/List/Project scope, editable and reorderable colored intermediate statuses, per-Project overrides, legacy-state display, and fixed Completed/Rejected semantics; custom intermediate states do not create outcomes. Updated `plan.md` to v0.40, verified all 119 tests, restarted the website, and committed as `e6aa020`. GitHub push failed because HTTPS credentials are unavailable; `.DS_Store` remains unrelated and unstaged. |
| 2026-11-27 | Added Recent Activity enable/disable and a scroll area capped at twice its 180px minimum height; enabled deleting Default when another Project exists by promoting the alphabetically first survivor and reassigning references; centered the top-bar divider. Full suite passes (118 tests), website restarted, commit `848346c` created; GitHub push is blocked by unavailable HTTPS credentials. |
| 2026-11-27 | Added Project checkboxes directly to each dashboard `⋮` menu. Only checked Projects contribute to total, recent activity, project totals, timechart, and pie widgets; selecting none returns zero points. The existing all-Projects behavior remains the default. Dashboard tests pass, the website was restarted, and commit `b07fcdf` was created. Push failed because GitHub HTTPS credentials are unavailable. |
| 2026-11-27 | Full suite passed with 109 tests. Commit `63523b7` (`Complete dashboard project widgets and filters`) was created after fixing All-Projects totals, adding task-outcome Project IDs, dashboard section toggles, per-day/per-Project timechart data, and project/task pie data. GitHub push remains blocked by missing HTTPS credentials. |
| 2026-11-27 | Fixed All-Projects point totals, added `project_id` to task outcomes with legacy CSV migration, dashboard Project/time filters, `⋮`-menu section toggles, per-day/per-Project timechart, and project/task pie charts. |
| 2026-11-27 | Verified the dashboard implementation with 107 passing tests and committed it as c40f105 (`Implement dashboard project point filters`). The push could not authenticate with GitHub (`could not read Username for 'https://github.com'`), so the commit remains local until credentials are available. |
| 2026-11-27 | Added real dashboard point aggregation: the engine reads latest add/edit/delete-resolved rows from both approved CSV logs, filters by active profile and Dashboard Project/time settings, resolves preset-backed rows to Projects, and renders Total Points, Recent Activity, and Points by Project. Added Dashboard filter controls and route/storage support plus a project-isolation test. |
| 2026-11-25 | Completed configurable & per-project criticality levels and per-list creation defaults: added instance default and per-project criticality editors in Settings → Task Criticality, fixed task-row criticality options/color tiers/legacy fallback (`list.html`, `app.css`), added `list_known_criticality_levels` for filter dropdowns, added `default_assigned_user_id` & `default_urgency` forms in `⋮` menus & `_list_settings_fields.html` plus pre-selected create-task controls, updated `plan.md` (v0.36) & `DEVELOPMENT.md`, and verified all 105 tests pass. |
| 2026-11-25 | Added inline task User Assignment (`assigned_user_id`, tasks schema v4) and Task Criticality (exposing `urgency` as `Low`/`Medium`/`High`/`Critical`), both off by default (`enabled: false`) and sharing Blinders' scoped availability engine (`workspace.py`, `settings.py`, `settings.html`, `_list_settings_fields.html`, `list.html`, `lists.py`), plus `assigned_user_id`/`urgency` list filter support and unit/route tests. |
| 2026-11-25 | Deleted legacy preset Folders and replaced them with Projects (`plan.md` v0.33). Bumped `presets.json` to schema v5 (migration v4→v5 drops `folders` and `section`, defaulting presets to `project_id: ""` / `Default`), removed folder services/routes/UI/CSS, added `project_id` assignment on Settings → Task Types, grouped Log Points task buttons by active user's Project (`Default` first, fallback to `Default` for `""` or unknown IDs), and updated `delete_project` to move presets back to `Default`. Updated unit and route tests across `test_presets.py`, `test_projects.py`, `test_bootstrap.py`, and `test_app.py`. |
| 2026-11-24 | Fixed `.compact-button` cascade order in `app.css` (placed after `.primary-button` with `width: auto; flex: 0 0 auto; white-space: nowrap`), constrained `.settings-card .inline-create input`, and excluded `[type="checkbox"]` / `.blinders-checkbox-row` from `.stacked-form` full-width grid input rules so checkboxes align cleanly at `16px`. |
| 2026-11-24 | Documented explicit end-of-change server reboot workflow in `development.md`, verified all 102 tests pass, and rebooted local `run.py` server. |
| 2026-11-24 | Chunk 3 (Revamped sidebar Settings page & Lists/Dashboards hub): Rebuilt `settings.html` and `routes/settings.py` with a far-left sidebar divided into `Workspace` (`General & Profiles`, `Lists and Dashboards`, `Blinders`), `Points & Tracker` (`Task Types & Folders`, `Matching & Completion`, `Sanity Check`), and `System` (`Access & Network`, `Backups & Data`). Exposed user rename, IP-to-user mappings, setup flag, runtime info, matching/undo/sound/animation settings (with audio previews), sanity check config, and access/IP allow list. Added `Lists and Dashboards` hub embedding the shared list/dashboard partials. Updated `routes/users.py`, `app.css`, `tests/test_app.py`, and `development.md`. |
| 2026-11-24 | Chunk 2 (Per-list & per-dashboard settings pages + synced `⋮` menus): Created reusable `_list_settings_fields.html` and `_dashboard_settings_fields.html` partials plus `list_settings.html` (`/lists/<id>/settings`, `/lists/all/settings`) and `dashboard_settings.html` (`/dashboards/<id>/settings`, `POST /dashboards/<id>/settings`). Synced `list.html` `⋮` menu (link to settings page, rename, top-bar visibility, preset mapping, All Tasks parity) and added `⋮` menu to `dashboard.html`. Wired `complete_sound_enabled`, `undo_window_seconds`, `log_sound_enabled`, and `log_animation_delay_ms` into templates. Updated `plan.md` §14, `app.css`, and `tests/test_app.py`. |
| 2026-11-24 | Chunk 1 (Settings revamp backend foundation): Updated `plan.md` (v0.32) with approved 31-item settings structure; added `undo_window_seconds`, `matcher_min_score`, `log_animation_delay_ms`, `log_sound_enabled`, `complete_sound_enabled` defaults/validation to `bootstrap.py`; added instance settings updaters, IP-to-user mapping, and All Tasks view parity to `workspace.py`; added `rename_list`, `rename_dashboard`, `get_dashboard`, `POST /users/<id>/rename`, and wired dynamic undo window & matcher threshold into `lists.py`. Added unit/route tests in `tests/test_app.py`. |
| 2026-11-24 | Added Blinders disablement settings in `settings.json` (`enabled`, `disabled_list_ids`, `disabled_project_ids`), Settings page UI (`POST /settings/blinders`), per-view `⋮` toggle (`setting=blinders_enabled`), nav visibility and route/endpoint enforcement (`navigation.html`, `lists.py`), and preserved existing task flags when disabled. Replaced the inline `Suggested preset:` / `Mapped to` text in `.task-title-row` with a searchable `132px` current-mapping dropdown (`.task-inline-mapping-select`, matching the create-task project dropdown width) placed directly to the left of `.task-status-form` in `list.html` and `app.css`. Updated `tests/test_app.py`, `plan.md` (v0.31), and `DEVELOPMENT.md`. |
| 2026-11-24 | Replaced the stacked `.task-meta-row` under each task heading with an inline `.task-title-row` flex container in `codex/templates/list.html` and `codex/static/css/app.css` so the project label (e.g., `Default`), `Blinders` checkbox, optional list label, and mapped/suggested preset hint render beside the task name instead of below it. Tightened `.task-row` vertical padding (`6px 12px`), `.task-table` row gap (`6px`), and Blinders label gap (`4px`) to substantially reduce per-task Y-axis height while keeping wrap fallback for long names and narrow screens. Added a rendered-HTML regression test in `tests/test_app.py` (all 97 tests pass), documented the compact inline layout in `plan.md` (v0.30) and `DEVELOPMENT.md`, and documented the workflow rules to ask before running commands, commit/push on GitHub, and restart the `run.py` webapp after every change. |

---

## 8. Keeping This File Current

At the end of every work chunk:

1. Update the **In Progress** table (add, change, or remove rows).
2. Update the **Feature Board** statuses.
3. Add any approved decisions to the **Decision Log**.
4. Add or resolve items in **Open Questions and Pending Approvals**.
5. Add a line to the **Session Log**.
6. If plan details changed (with approval), update `plan.md` too and keep its version line current.
