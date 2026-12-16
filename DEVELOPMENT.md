# CODEX Development Tracker

This file is the working memory for building CODEX. `plan.md` is the spec (what to build). This file tracks the project's progress and decisions.

**Start of every session:** read `plan.md`, then this file. **End of every session or work chunk:** update this file (see "Keeping this file current").

---

## 1. How to Work With the Project Owner

### Ask first (big decisions)

Stop and get approval before doing any of these. Ask one decision at a time, give a short recommendation with the main alternative, and wait.

- Any **structure that is hard to change later**: folder structure, CSV columns and file formats, JSON file schemas, data model changes.
- **Adding a library or dependency** (name it, say what it is for, and say why the standard library is not enough).
- **Changing `plan.md`**: anything that adds, removes, or changes a feature, setting, or rule. Propose the edit, then apply it once approved.
- **Security-relevant choices**: anything touching access control, what the server listens on, how files are written, or what leaves the machine.
- **Deviating from the plan** for any reason, including a better idea you found while building.
- **Destructive actions**: deleting user data, rewriting history, force-pushing, or removing files you did not create.
- **Force-pushing or rewriting history.** Normal pushes follow the Git rules below.
- **Running any shell/terminal commands**: get the project owner's approval in chat before running commands (including tests, git commands, and restarting the webapp).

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
- **Confirmation UI:** use accessible in-app dialogs for confirmations. Never use browser-native `alert()`, `confirm()`, or `prompt()`; embedded and kiosk browsers may suppress them.
- **Navigation default:** add new pages to the profile dropdown only. Do not put new pages in the top bar unless the project owner explicitly requests a top-bar shortcut.
- **Work in plan phase order** unless otherwise directed by the project owner. Do not start a phase while the previous one has unfinished items, unless the work is independent.
- **Test as you go:** add tests for formulas, matching, file locking, migrations, and bootstrap. Run them with project-owner approval before calling a feature done.
- **Update-script compatibility:** before pushing each application-code change to `main`, verify using a disposable checkout that `python -m codex.update` can check for it, create and verify the pre-update backup, install it with fast-forward-only Git operations, and recover from that backup. Never test installation against live instance data.
- **Restart the webapp after every change:** at the end of each change/chunk (whenever application code, templates, or static files are modified), reboot the local web server (`python3 run.py`, stopping any previously running `run.py` instance) after getting project-owner approval, so the running app stays current.

### Request-scoped storage caching

- Repeated JSON and CSV reads may be cached only for the lifetime of one HTTP request. Cached values are defensive copies, so callers cannot mutate the stored snapshot.
- JSON writes, deletions, CSV appends, and CSV header migrations invalidate cached values for the affected file immediately. A later request always starts with an empty cache.
- Bootstrap validation still runs on application startup and at most once per HTTP request. Service and test calls outside a request retain their existing uncached behavior.
- This optimization must not persist a cache, change locking guarantees, alter data formats, or remove functionality.

### Git

- Commit at logical checkpoints with clear messages (one feature or fix per commit), and always commit and push after completing a change and verifying tests pass.
- **Get the project owner's approval before running git commands**, and let any CLI permission prompt proceed after approval. Do not let uncommitted or unpushed work pile up.
- **If a push is declined, accept it.** Do not retry right away, do not look for another way to push, and do not change permission settings. Keep working, and mention the unpushed commits in the session log so they get offered again at the next checkpoint.
- Never force-push.
- Before every commit, confirm no data files (or `.DS_Store`) are staged.

---

## 3. In Progress

Update this section every time work starts, changes, or stops. Only items actually being worked on belong here.

**Current focus:** Windows request-path performance — reduce repeated file locking and JSON/CSV parsing with request-scoped caching, reuse List task-view results, and verify that storage writes invalidate cached reads. Preserve all features, data formats, and the safe-update workflow.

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
| 2 | Internal network access mode | 3.3, 9.1 | Done | Includes RFC 1918, Tailscale CGNAT/IPv6 ULA, link-local, and loopback; default is enabled for the local instance. 54 focused tests pass and the app responds over IPv4 and IPv6. |
| 3 | **CSV structure approval** | 5.8 | Done | Approved Eastern Time ISO 8601 offsets, two-file layout, and append-only add/edit/delete mechanism |
| 3 | Presets, formula and manual points, variants | 5.1, 5.2, 5.4 | Done | Settings can edit presets and assign them to Projects (replacing legacy task folders via `presets.json` schema v5) |
| 3 | CSV logging, Enter-to-log, slide animation, log sound | 5.3, 8 | Done | Append-only logging with an uninterrupted 75/25 task wall, sectioned buttons, right-side details/history, and focused Enter-to-log |
| 4 | Import/export and backups | 5.9 | Done | Settings supports ZIP backup/export and validated replacement restore with safety backup; existing backups are preserved |
| 5 | Workspace usability follow-up | 5.3, 7.5, 9 | Done | Overview has no list-create control; real-list deletion is confirmed, submits correctly, and All Tasks is protected; Recent Entries is full-width; overscroll is hard-stopped; first-interaction audio unlock is implemented |
| 5 | Log Points task search | 5.3 | Done | Task-name filter with clear action filters presets and hides empty sections |
| 5 | Preset usual-duration and effort-rate formula | 5.1, 5.4 | Done | Schema v4 stores usual minutes; blank task time uses that estimate and effort multiplier is points/minute |
| 5 | Points-per-minute versus points-per-task clarity | 5.1, 5.4 | Done | Settings and Log Points distinguish effort rate, usual/actual minutes, manual points, variants, and estimated totals |
| 5 | Server-side pending completions, 3-second hold, Undo | 5.7, 7.2 | Done | Persistent expiry metadata, background finalizer, last-write-wins status changes, and cancellation before expiry. Status buttons submit their selected status natively; rejection has regression coverage without JavaScript |
| 5 | Task outcomes log (completed and rejected) | 5.8 | Done | Append-only CSV rows for completed and rejected tasks, including zero-point completions |
| 5 | Completion sound | 8 | Done | Default tone plays when the server-owned completion window expires; configurable WAV and preview remain part of Settings |
| 5 | Matcher, mapping and un-mapping | 5.5 | Done | Token/fuzzy suggestions, one-action map/unmap, list/task enable switches, selected-variant point logging, and auto-mapped new tasks inheriting their task type's assigned Project |
| 6 | Blinders checkbox, tab, Clear Blinders and Undo | 7.4 | Done | Added the task checkbox and tab; tasks are grouped by Project because Lists are saved filters. Clear and exact-set Undo are persisted in task-store schema v3 |
| 7 | Canonical master task collection and filtered List views | 7.5, 7.1 | Done | All profiles share `data/tasks.json`; Lists are saved filters, and migration preserves the original profile stores after a verified backup |
| 7 | Instance-wide shared tasks and assignment | 4, 7.1, 7.5 | Done | All profiles share, edit, assign, and delete tasks; creator provenance is retained, assignments are enabled by default, and completion/rejection is credited to the active profile |
| 7 | Multiple lists, custom columns, per-list rules | 7.5, 7.1 | In progress | Lists support up to 20 AND/OR filter rules; custom columns and richer per-list rules remain |
| 7 | Compact inline task-row layout | 5.5, 7.1, 7.4, 9 | Done | Keeps Blinders beside the task name except on the Blinders page, where it is rendered in a separate row directly below the title; moves Project and Assignee into aligned right-side metadata columns, wraps long task names instead of clipping them, and keeps the `132px` mapping dropdown directly left of status controls |
| 7 | Blinders instance, list, and project disable setting | 7.4, 9 | Done | Added `blinders` (`enabled`, `disabled_list_ids`, `disabled_project_ids`) in `settings.json`, Settings controls, per-view `⋮` toggle, nav/route guards, and tests |
| 7 | User Assignment & Task Criticality | 7.1, 7.4, 9.1 | Done | `task_assignment` (`assigned_user_id`) is enabled by default for shared task assignment; `task_criticality` (exposing `urgency`) remains off by default. Both retain all/some/none Settings and per-view controls |
| 7 | Configurable per-project criticality & list creation defaults | 7.1, 7.4, 9.1 | Done | Added instance & per-project criticality level editors (`settings.py`, `criticality.py`, `projects.py`), task-row color tiers & legacy fallback, and per-List `default_assigned_user_id`, `default_urgency`, `default_tags`, and `default_attributes`; create-task fields inherit and can override configured defaults |
| 7 | Configurable Task Status | 7.1, 7.4, 9.1 | Done | Added scoped availability, ordered/color-coded intermediate statuses, per-Project overrides, legacy display for removed states, and fixed Completed/Rejected terminal behavior; 119 tests pass |
| 7 | Shared Projects and Assets workspace | 4, 5.4, 7, 9 | Done | Instance-wide project catalog with owner-controlled sharing; legacy projects migrate as Everyone-shared. Assets manages sharing. Lists and dashboard Tasks widget aggregate tasks from selected profiles while preserving per-profile task ownership. |
| 7 | One-time and recurring task reminders | 7.7 | Done | Existing hidden-until-due and recurring schedules accept natural-language dates, times, relative phrases, weekdays, and supported recurrence phrases with a live preview. An explicit one-time schedule with no date/time now creates the task immediately; recurring schedules still require a start time. Recognized text is removed, uncertain/multiple matches stay unchanged, and date-only phrases use 8:00 AM local time. |
| 7 | Selectable weekdays for recurring reminders | 7.7 | Done | Existing Schedule task popover has independent Monday–Sunday checkboxes; any non-empty combination is normalized and saved on one weekly schedule, with validation for none selected |
| 7 | Time-Based Tasks management page | 7.7, 9 | Done | Added dropdown navigation, optional per-profile top-bar shortcut (off by default), one-time schedule CRUD, recurring schedule edit/removal, generated-task visibility, and preservation of existing occurrences on schedule removal |
| 7 | Undo task creation, edits, and deletion | 7.2, 7.5 | Done | Schema v6 keeps an exact one-step snapshot for task creation, field/status edits, or deletion; stale snapshots are invalidated, deletion restores pending rejection state, and completion retains its timed Undo |
| 8 | Linked (query) lists | 7.6 | Not started | |
| 9 | Dashboard engine, grid, filters, time range | 6 | In progress | Dashboard data includes Project and optional User filters, configurable grouping, drag ordering, per-day series, a Tasks widget, and independently timed/repeatable widget instances |
| 9 | Starter widgets | 6.3 | In progress | Pie chart renders with bottom legend; chart grouping options cover Project, Task Type, User, and Priority; each widget instance has independent calendar or all-time filtering |
| 9 | Dashboard widget titles, custom date ranges, and website-side dropdowns | 6.1–6.3 | Done | Widget instances support optional titles and inclusive custom date ranges; timechart data honors scoped and custom periods; dynamically added selector controls are enhanced by the shared in-app custom-select |
| 9a | Point Balances page and settings | 6.4, 9.1 | Done | Added the versioned `point-balances.json` document, disabled fresh-instance default, per-user/shared balances, Project-filtered earnings, configurable spending items, auditable purchases and adjustments, settings, navigation controls, and in-app purchase confirmation |
| 11 | Profile-menu shortcuts and optional top-bar links | 9.1 | Done | Assets, Log Points, Time-Based Tasks, Settings, and eligible Point Balances are profile-menu links; Time-Based Tasks can opt into the top bar per profile and is off by default, while Point Balances also respects its instance-wide hide setting |
| 10 | Sanity check | 5.6 | Not started | |
| 11 | Settings page | 9.1 | Done | Far-left sidebar with sections/dividers; dedicated List/Dashboard settings pages use one Save and Return or Discard and Return action, with entry points from each view, Assets, and the settings hub. |
| 11 | Activity History settings page | 5.8, 9.1 | Done | Active profiles can revise or delete their logged points and completed/rejected task outcomes from Settings; corrections append audit rows and rejected outcomes stay at zero points. |
| 11 | Scheduled tasks in Activity History | 7.7, 9.1 | Done | Settings → Activity History and Log Points → Recent entries both review/remove one-time tasks, recurring occurrences, and schedules; deleting schedules preserves generated tasks |
| 11 | Safe GitHub update script and Settings controls | 3.7, 5.9, 9.1 | Done | `python -m codex.update` checks, applies fast-forward-only updates from the pinned GitHub main branch, verifies the data backup first, and restores backups; validate every app-code change before pushing using a disposable checkout; Settings provides the controls and Docker host-rebuild guidance |
| 11 | Setup wizard | 9.2 | Not started | |
| 11 | Profile themes and visual controls | 9 | Done | Dedicated Settings → Themes page (no top-bar link); five choices—Legacy, Coastal, Forest, Sunset, and Midnight—plus one editable custom theme per profile; Legacy preserves the old appearance, and only Custom can remove borders; locally installed font stacks and button styles apply reliably outside Legacy |
| 12 | Mobile responsive polish | 10 | In progress | Fixed Task Types variant-field overlap and narrow-screen task-name wrapping; custom select menus are portaled to the document layer, clamped to the visible viewport, and flipped vertically when needed |
| 13 | Dockerfile, compose, host networking | 3.2 | Not started | |
| 14 | Polish | 11 | In progress | New task creation replaces the visible task list immediately without a reload; HTML responses use gzip when accepted to reduce page transfers; modifications retain their existing in-place update behavior; profile switching resets to Assets instead of retaining a previous profile's UUID URL; task status/priority sorting is deferred until page revisit; broader polish remains |
| 14 | Windows request-path performance | 3.4, 7.5 | In progress | Add request-scoped JSON/CSV read caching with write invalidation, avoid repeated bootstrap checks, and reuse enriched List task views. No persistent cache, data-format change, or feature reduction. Complete regression and updater verification before push. |

---

## 5. Decision Log

Record every approved big decision here, newest at the bottom.

| Date | Decision | Approved by |
|---|---|---|
| 2026-12-14 | On the Blinders page, place the Blinders checkbox directly under each task title; keep it inline on other task views | Project owner |
| 2026-12-14 | Newly created tasks appear in the current List immediately without a manual reload; preserve the existing update behavior for task modifications | Project owner |
| 2026-12-14 | Long task names wrap onto additional lines rather than being clipped, including names without whitespace | Project owner |
| 2026-12-12 | Removing a recurring schedule stops future occurrences but preserves tasks already generated by it; one-time scheduled tasks can be rescheduled or removed from the Time-Based Tasks page | Project owner |
| 2026-12-12 | Safe updater behavior: use fast-forward-only updates from `thepr0phet/codex` main, refuse local changes/divergence, verify a full data backup before installing, and update Docker from the host checkout followed by an image rebuild | Project owner |
| 2026-12-12 | Approved the next planned additions: safe GitHub updates with verified backup and migrations; selectable recurring weekdays; a Time-Based Tasks management page; continued canonical master-task/filter-List architecture; Undo for task create/edit/delete; and scheduled-task review/removal in Activity History | Project owner |
| 2026-12-12 | Tasks use one instance-wide store; every profile may view, edit, assign, and delete any task. Preserve creator provenance, create a verified backup before migration, retain old profile task files, enable assignment by default, and credit completion/rejection to the active profile performing the action | Project owner |
| 2026-12-12 | Approved focused and full test runs, restarting the local app for a smoke test, and committing/pushing the verified shared-task changes | Project owner |
| 2026-12-12 | Themes are selected and customized per profile; five presets total include Legacy, which preserves the original appearance. Custom themes can remove their box borders; presets keep their designed borders. Themes live in Settings and do not change layout or top-bar navigation | Project owner |
| 2026-12-12 | Approved full tests, restarting the local app, and committing/pushing the theme feature | Project owner |
| 2026-11-22 | Docker at home, plain script at work; one shared codebase | Project owner |
| 2026-11-22 | Two CSV logs: task outcomes (completed and rejected) and points log (everything else) | Project owner |
| 2026-11-22 | Folder structure in plan section 14 | Project owner |
| 2026-11-22 | No PWA install and no HTTPS in the app; phones use a dedicated browser app | Project owner |
| 2026-11-22 | Baseline points: 1 minute of work = 1 point | Project owner |
| 2026-11-22 | Presets are shared by all users on an instance | Project owner |
| 2026-11-22 | No Today-specific views or preset time ranges anywhere in the app (superseded 2026-12-07 by per-widget dashboard calendar ranges) | Project owner |
| 2026-11-22 | Clear Blinders unchecks all selected tasks; Undo restores the exact previous set | Project owner |
| 2026-11-22 | Bootstrap JSON defaults: host-only settings, setup incomplete, empty users and presets | Project owner |
| 2026-11-22 | User IDs are immutable UUIDv4; display names are case-insensitively unique; initial backend supports create/list/rename, no delete | Project owner |
| 2026-11-22 | To-do lists use per-user UUIDv4 list files and task IDs, fixed initial fields/statuses, derived sections, urgency sorting, and no default list | Project owner |
| 2026-11-23 | CSV structure: points-log.csv and task-outcomes.csv with Eastern Time ISO 8601 offsets; append-only add/edit/delete rows keyed by row_id and entry_id | Project owner |
| 2026-11-23 | All Tasks is a derived virtual view; hide choices and IP-to-user mappings are stored per profile/settings | Project owner |
| 2026-11-23 | Formula points use minutes entered by the user per task, never elapsed gaps; blank time uses the preset's usual duration | Project owner |
| 2026-11-23 | Presets have an optional task-wall section, defaulting to General; Log Points displays large task buttons grouped by section | Project owner |
| 2026-11-23 | Settings folders are the task-wall groups; each preset belongs to one folder, and only empty folders can be deleted | Project owner |
| 2026-11-23 | Backups and exports use ZIP with JSON, CSV, profiles, and uploads; omit backups and transient files | Project owner |
| 2026-11-23 | Restore validates first, creates a safety backup, then replaces current data without merging | Project owner |
| 2026-11-23 | Restore archives are limited to 1 GiB compressed and expanded; existing ZIP backups survive restore | Project owner |
| 2026-11-23 | Dashboard deletion is available from the dashboard directory with an in-app confirmation dialog | Project owner |
| 2026-11-23 | The active top-bar view is highlighted through text color only | Project owner |
| 2026-11-23 | Phase 5 must include a sticky top bar, Log Points immediately before Settings, list deletion, full-width Recent Entries below the logging layout, and double-click logging | Project owner |
| 2026-11-23 | List deletion must not be available for the derived All Tasks view | Project owner |
| 2026-11-23 | Double-clicking a configured task logs its default values; custom tasks still require detail entry | Project owner |
| 2026-11-23 | Recent Entries is a full-width section below the task wall and controls | Project owner |
| 2026-11-23 | Presets store usual minutes; effort multiplier is points per minute; existing base-value numbers are reinterpreted as usual minutes (schema v4) | Project owner |
| 2026-11-23 | List creation is available on the Lists page, not Overview | Project owner |
| 2026-11-23 | Scrolling must hard-stop at the top without revealing a white gap above the sticky green navigation bar | Project owner |
| 2026-11-24 | Mapped formula completions use usual minutes × effort points/minute × selected variant; manual presets use saved manual points × selected variant; default is standard 1× and variant can be chosen during the undo window | Project owner |
| 2026-11-24 | Every task belongs to a per-user Project and defaults to Default; deleting a non-default Project reassigns its tasks and project-filter Lists to Default | Project owner |
| 2026-12-04 | Projects are an instance-wide catalog managed in Assets. New Projects default to their creator; owners may share them with selected profiles or Everyone. Existing Projects migrate as Everyone-shared, while tasks remain profile-owned and views may aggregate selected profiles | Project owner |
| 2026-12-04 | All confirmations, including deletion and data restore, use accessible in-app dialogs; do not use browser-native popup dialogs because the Android kiosk app may suppress them | Project owner |
| 2026-12-07 | Switching profiles always returns to Assets rather than reusing a profile-specific referring URL. Dashboards may contain repeated widget instances, each with its own day, week, month, or all-time point timeframe; the dedicated dashboard settings page manages these instances | Project owner |
| 2026-12-07 | Dashboard widget instances may store an optional display name and an inclusive custom start/end date range; custom dates use the Eastern Time calendar | Project owner |
| 2026-12-07 | Point Balances uses `data/point-balances.json` for settings, spending items, and transaction history; fresh instances default disabled, combined mode has one Shared balance column, and earned points can be scoped to selected Projects and users | Project owner |
| 2026-11-27 | Approved Task Scheduling: one-time tasks are saved hidden until their scheduled time; recurring schedules support interval days, daily, selected weekdays, and monthly dates; each occurrence is created independently of completion state; if offline, create only the latest missed occurrence; schedules use instance/server local time | Project owner |
| 2026-11-27 | Natural task-name schedule matching supports one-time and supported recurring phrases; remove recognized text from the saved title, leave ambiguous/multiple matches untouched, and use 8:00 AM server-local time when a date has no explicit time. Implement original Todoist-like behavior rather than copying proprietary code | Project owner |
| 2026-11-27 | Keep Lists as far left as possible on their side of the centered navigation divider; align N/A reorder arrows with the other status rows and keep selected-status outlines visible in short task rows | Project owner |
| 2026-11-24 | Place each task's project label (Default), Blinders checkbox, and mapped/suggested preset hint inline next to the task name with tighter task-row padding and gaps to save Y-axis space | Project owner |
| 2026-11-24 | Get approval before running terminal commands; commit, push to GitHub, and reboot the local `run.py` webapp at the end of each change | Project owner |
| 2026-11-24 | Blinders uses a simple enabled/disabled instance setting in `settings.json` plus per-list and per-project disablement (preserved when disabled); replace inline suggested-preset text with a `132px` current-mapping preset dropdown directly left of status controls | Project owner |
| 2026-11-24 | Approved 31-item settings list and sidebar-organized Settings layout (`Workspace`, `Points & Tracker`, `System`), dedicated per-List and per-Dashboard settings pages synced with `⋮` menus and Settings → Lists and Dashboards, All Tasks per-view settings parity (isolated from saved Lists), and exposing backend settings (`access_mode`, `allowed_ips`, `ip_users`, user rename, `sanity_check`, `setup_complete`, `undo_window_seconds`, `matcher_min_score`, `log_animation_delay_ms`, `log_sound_enabled`, `complete_sound_enabled`). Phase 10 sanity-check banner and Phase 11 themes/fonts/backgrounds/bullet-mode stay deferred until after these settings | Project owner |
| 2026-11-25 | Deleted preset Folders and replaced them with the existing per-user Projects feature: `presets.json` remains shared at schema v5 (`project_id` replacing `folders` and `section`, defaulting to `""` / `Default`); legacy v4 presets migrate to `Default`, Log Points groups task buttons by Project, and deleting a non-default Project moves its presets back to `Default` | Project owner |
| 2026-11-25 | Added task User Assignment (`assigned_user_id` in `tasks.json` schema v4) and Task Criticality (exposing existing `urgency` levels `Low`/`Medium`/`High`/`Critical`), originally both off by default. Assignment's default was superseded on 2026-12-12 to support shared tasks; Criticality remains off by default | Project owner |
| 2026-11-25 | Made criticality levels configurable instance-wide (`task_criticality.levels` in `settings.json`) and per Project (`criticality_levels` in `projects.json`) with priority ordering and color tiers (`danger`, `warning`, `info`, `neutral`), and added per-list creation defaults (`default_assigned_user_id`, `default_urgency`) in List Settings, `⋮` menus, Settings → Lists and Dashboards, and pre-selected create-task bar controls | Project owner |
| 2026-11-27 | Task-outcome CSV rows include `project_id`; existing outcome CSVs migrate by adding that column with blank values, while new completions store the task's Project ID | Project owner |
| 2026-11-27 | Dashboard chart widgets group by Project, Task Type, User (all profiles), or Priority; User means the profile that logged the entry, and missing historical/direct-entry Priority is Unspecified. Widget order lives in dashboard JSON; top-bar divider/order lives in per-profile settings; task-outcomes adds a `priority` snapshot with legacy migration | Project owner |
| 2026-11-27 | Dashboard User filters are per-dashboard and disabled by default; when enabled, selected profile IDs filter totals, recent activity, breakdowns, and charts across both points logs. The active profile is labeled “you” | Project owner |
| 2026-11-27 | When deleting Default with other Projects present, promote the alphabetically first remaining Project without renaming it and reassign tasks, presets, and saved project views; protect the sole remaining Project | Project owner |
| 2026-11-29 | Add Internal Networks access mode for RFC 1918, Tailscale IPv4/IPv6, IPv6 ULA/link-local, and loopback addresses; make it the default and enable it for this instance | Project owner |
| 2026-11-30 | Keep task names, Blinders, and Criticality in the left column; align Project and Assignee in right-side metadata columns and truncate long names | Project owner |
| 2026-12-04 | Saved Lists may have up to 20 filter rules, combined with configurable all/AND or any/OR matching. Existing single-filter Lists remain compatible | Project owner |
| 2026-12-04 | List, All Tasks, and Dashboard settings are edited as drafts on dedicated pages. One Save and Return applies edits; Discard and Return applies none. Open settings from each view's three-dot button, Assets, and Settings → Lists and Dashboards. Deletion remains separate and uses an in-app confirmation | Project owner |
| 2026-12-04 | Saved Lists may store optional `default_tags` (string list) and `default_attributes` (name/value mapping); existing files missing either field use empty defaults. Created-task form values replace the saved defaults for that task | Project owner |

---

## 6. Open Questions and Pending Approvals

No pending approvals.

---

## 7. Session Log

Newest first. One short entry per work session: what was done, what was decided, anything notable (including small defaults chosen). Keep only the latest 10 entries; older ones can be deleted since the Decision Log and feature board hold what matters.

| Date | Summary |
|---|---|
| 2026-12-14 | Found that the List page was about 383 KB uncompressed (about 19 KB with gzip); added negotiated gzip compression for HTML responses. All 200 tests and the disposable updater check/backup/install/restore pass. |
| 2026-12-14 | Rendered each Blinders checkbox in a separate row directly under its task title; preserved the inline layout elsewhere. Both focused task-row tests and the disposable updater check/backup/install/restore pass. |
| 2026-12-14 | Updated task creation to replace the current rendered task list immediately while leaving task-modification updates unchanged. The focused regression test and disposable updater check/backup/install/restore pass. |
| 2026-12-14 | Changed task headings to wrap long and unbroken names instead of clipping them; the regression test and disposable updater check/backup/install/restore pass. Updated the plan to match. |
| 2026-12-14 | Fixed confirmed List deletion by calling `requestSubmit()` without passing the invalid `type="button"` submitter. Added a regression check; all 198 tests and the disposable update-check, verified-backup, fast-forward-install, and restore flow pass. Made disposable-checkout updater verification an explicit pre-push requirement. |
| 2026-12-14 | Fixed dropdown option scrolling by skipping menu-internal scroll events during viewport repositioning. Documented that every published app update must remain installable through the safe updater, with compatibility checked in a disposable checkout. |
| 2026-12-12 | Fixed theme button shapes being overridden by component CSS, made Square truly square, and clarified that Legacy keeps its original button shapes. All 195 tests pass; the restarted Settings page returns HTTP 200. |
| 2026-12-12 | Refined theme switching so the Custom font selector appears immediately and inherits the selected preset's font alongside its palette. Confirmed saving redirects to Settings with the newly saved theme already applied; plan updated to specify immediate application. All 195 tests pass, compile/diff checks are clean, and the restarted app serves Settings with HTTP 200. |
| 2026-12-12 | Added per-profile Settings → Themes with five presets including visually unchanged Legacy and an editable Custom theme. Custom alone can remove borders. The full suite passes (195 tests, 36 subtests); the restarted app serves Assets, Themes, and the theme stylesheet with HTTP 200. |
| 2026-12-12 | Fixed the On Hold List returning no tasks when its status filter used the display label `On Hold` instead of stored key `on_hold`; the filter now normalizes separators. The saved List matches 5 tasks after its assignee filter; 83 focused tests pass and the restarted app responds with HTTP 200. |
| 2026-12-12 | Migrated the existing profile stores into shared schema v7 after verifying an automatic backup; retained both source stores (16 tasks, 1 schedule), passed all 189 tests, and restarted the app (`/assets` 200, `/` 302). Fixed dynamic List filter rows to initialize the in-app dropdown. |
| 2026-12-12 | Completed the six requested additions: safe GitHub updates with verified backups; confirmed existing selectable weekday support; added Time-Based Tasks management in the profile dropdown with a per-profile top-bar opt-in (off by default); confirmed canonical tasks and filtered Lists already work; added exact one-step Undo for task create/edit/delete and intermediate status changes; and added schedule review/removal to both Activity History and Log Points Recent entries. The full suite passes (185 tests). |
| 2026-12-12 | Added the requested next-feature backlog to `plan.md` and this tracker: safe GitHub update/check with verified backup and migrations, selectable recurring weekdays, Time-Based Tasks management, canonical master-task/filter Lists, Undo for task create/edit/delete, and scheduled-task management in Activity History. |
| 2026-12-11 | Added Settings → Activity History for active-profile points and task outcomes, with append-only edits/deletes and in-app deletion confirmation. Rejected outcomes remain at zero points. All 15 focused completion/settings tests pass; restarted the local app and verified `/assets` responds with HTTP 200. |
| 2026-12-07 | Corrected a remaining off-screen dropdown case by portaling every custom select menu to the document layer while open, then clamping its measured position within the visible viewport. JavaScript syntax check and all 165 tests pass; restarted the app. |
| 2026-12-07 | Made custom select menus clamp to the visible viewport, flip above their trigger when needed, and reposition on scrolling/resizing. JavaScript syntax check and all 165 tests pass; restarted the app and verified task lists, settings, Assets, and the script return HTTP 200. Browser automation was unavailable for a visual mobile check. |
| 2026-12-07 | Moved Assets, Log Points, Settings, and enabled Point Balances into the profile menu, added per-profile top-bar shortcuts, tightened Point Balances checkbox alignment/size, and allowed cent-value item costs and adjustments. All 165 tests pass; restarted the app and verified the menu, navigation settings, and Point Balances pages return HTTP 200. |
| 2026-12-07 | Implemented Point Balances with per-user/shared accounts, Project-filtered earnings, configurable spending items, manual adjustments, purchase ledger and in-app confirmation; enabled it for this instance. New auto-mapped tasks inherit their task type's Project instead of the List default. All 164 tests pass; restarted the app and verified Assets, Point Balances settings, and Point Balances return HTTP 200. |
---

## 8. Keeping This File Current

At the end of every work chunk:

1. Update the **In Progress** table (add, change, or remove rows).
2. Update the **Feature Board** statuses.
3. Add any approved decisions to the **Decision Log**.
4. Add or resolve items in **Open Questions and Pending Approvals**.
5. Add a line to the **Session Log**.
6. If plan details changed (with approval), update `plan.md` too and keep its version line current.
