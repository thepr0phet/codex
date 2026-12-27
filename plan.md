# CODEX: Configurable Organizer for Daily Execution

Project plan. A self-hosted to-do list and points tracker. Completing tasks earns points, and common tasks can be logged in one tap. Points feed rechargeable dashboards. Two independent instances run: a Docker instance at home and a script instance at work (Windows). Multiple users per instance, no login, IP allow list for access control.

Status: **Draft v0.66, named CODEX (Configurable Organizer for Daily Execution)**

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

- **Internal networks (default):** requests from private IPv4 networks (RFC 1918), IPv6 unique-local and link-local networks, loopback, Tailscale's IPv4 range (`100.64.0.0/10`), and its IPv6 range (`fd7a:115c:a1e0::/48`, within `fc00::/7`) are allowed; public addresses are denied.
- **Allow list:** a configured list of IPs or CIDR ranges may connect. Everything else gets a 403.
- **Host only:** the server binds to `127.0.0.1`, so only the device it runs on can reach it.
- Mode, allow list, and service port live in `settings.json` and are editable from Settings → Access & Network. The port defaults to `5000`, accepts values from `1` through `65535`, and takes effect after a server restart. The `CODEX_PORT` environment variable overrides the saved port when set.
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
  - `settings.json` starts with `setup_complete: false`, `access_mode: "internal"`, `allowed_ips: []`, `service_port: 5000`, and sanity check disabled with a threshold of 60 and name `"sanity check"`.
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

### 3.7 Safe updates

- Provide a cross-platform update script that can be run directly and triggered from **Settings**. Settings also lets the user check whether a newer GitHub release/update is available without installing it.
- Before changing code, the updater must create and verify a restorable backup of all instance data and configuration. If backup creation or verification fails, stop before applying the update and report the error.
- Updates preserve instance data and local configuration; they update application code only. Never overwrite, reset, or silently discard user files or local changes.
- On a script installation, check and update the configured CODEX GitHub `main` branch using fast-forward-only Git operations. Refuse installation when the checkout has local changes or has diverged from GitHub.
- Docker images are updated from the host checkout and rebuilt/restarted by the user; an ephemeral container must not update its own code.
- The standalone command supports checking, applying, and restoring a saved ZIP backup. The Settings page offers update check/install for script checkouts and clear host-rebuild instructions for Docker.
- Data-format changes, including future structural additions such as subtasks, use the schema-versioned migration system (5.9). Migrations must be ordered, validated, safe to retry, and preserve existing values; an update must not start serving against partially migrated or invalid data. Back up before migration and provide a clear recovery path if an update or migration fails.
- Report the detected/current version, backup location, update result, and any recovery action needed in the script and Settings.
- Before each application-code change is pushed to the configured `main` branch, verify that a disposable checkout can update to it through the safe update script: check for the update, create and verify the pre-update backup, install using fast-forward-only Git operations, and verify recovery from that backup. Never test installation against live instance data.
- For every completed change, document the root cause or requirement, implementation, affected behavior, tests, updater verification, and restart result in `DEVELOPMENT.md`; update this plan whenever the specified behavior changes.
- Review and update the updater for every change so it continues to install and recover the complete checkout safely. Commit and push every verified change to the configured branch; never force-push.
- Restart the CODEX app server after every applied code change, whether or not the request mentions a restart. Restart only the app process, not the host operating system, and verify that the app is responding afterward. For Docker, rebuild and restart from the host checkout.

---

## 4. Users and Access

- Multiple users per instance. Each log entry belongs to a user; tasks live in one instance-wide shared collection and retain creator and assignee profile IDs.
- Each user has an immutable **UUIDv4 ID**. The display name is stored separately and must be case-insensitively unique, so renaming a user never breaks history. Logs and lists reference the user ID, never the name.
- The initial user backend supports creating, listing, and renaming users (renaming is exposed in Settings). Deleting users is deferred so existing references are not broken.
- No login. The user picks their name in the UI. Anyone who can reach the server can switch users, so the allow list is the real security boundary.
- Each user has their own lists, settings, and dashboards.
- Projects are instance-wide and access-controlled by each Project's owner. Every task belongs to one project, defaulting to **Default**.
- The Assets page lists user profiles, allows new profiles to be added, and lets the active browser switch profiles.
- Switching profiles returns the browser to Assets so a profile-specific dashboard or List UUID from the previous profile is not reused.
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

A preset can have optional named size variants that multiply its points. When variants exist, the task selector offers only those variants; the first configured variant is selected by default. Presets without variants use their base points as the standard size.

- Preset: **Dishes** (usual duration 2 minutes, effort 1 point/minute)
  - Quick (×1)
  - Above average (×2)
  - Huge (×3)

When logging, the user picks the preset, then chooses a variant if the preset defines sizes. A huge load of dishes logs as Dishes, Huge.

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
- Each preset belongs to a **Project** (defaulting to **Default**); the Log Points task wall groups buttons by Project.
- Projects are created, renamed, and deleted on **Assets**. Deleting a non-default Project moves its presets back to **Default** (alongside its tasks and project-filter Lists). The Default Project may be deleted when another Project exists; the alphabetically first remaining Project becomes Default without changing its name, and tasks, presets, and project-filter Lists are reassigned to it. The sole remaining Project cannot be deleted.
- Existing presets migrate to schema version 5, dropping legacy task folders and `section` in favor of `project_id` (defaulting migrated presets to **Default**).
- Settings can edit existing presets without changing their IDs.
- Edit or remove any time. Past log entries keep their recorded points.
- Presets are shared by all users on the instance and use the instance-wide Projects catalog; a missing project reference falls back under **Default**.

### 5.5 Automatic matching

- A flexible matcher (fuzzy or token-based) proposes a preset when a task is named, using a configurable minimum similarity threshold (`matcher_min_score`, default `0.4`).
- On each task row, an inline searchable preset-mapping dropdown (matching the width of the new-task project selector, positioned directly to the left of the status buttons/dropdown) displays the task's current mapping (`Unmapped` when unmapped) and saves changes immediately; suggested-preset text hints are not shown inline on the task row.
- When mapping an unmapped task, the preset dropdown includes a search field for task types.
- Completing a mapped task logs points automatically after the undo window expires.
- Formula presets use usual minutes × effort points per minute × the selected variant multiplier. The user can change the selected variant before completion or during the undo window. Presets with configured variants never offer a Standard option; the first configured variant is selected by default. Presets without variants use the base 1× value.
- Manual presets use their saved manual-points value × the selected variant multiplier.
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
- **Every completed task is recorded**, including ones with no active preset mapping, which are recorded with 0 points. Completed tasks do not simply vanish after the animation.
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
- Both **Settings → Activity History** and **Log Points → Recent entries** also show one-time scheduled tasks, generated recurring occurrences, and recurring schedules with removal controls. Removing a recurring schedule preserves its generated tasks; removing one occurrence does not stop the schedule.
- Dashboards and the sanity check read from both files.

**Approved CSV structure:**

- **points-log.csv** columns: `row_id,timestamp_et,user_id,entry_id,task_name,preset_id,variant,source,points,time_spent_minutes,action`
- **task-outcomes.csv** columns: `row_id,timestamp_et,user_id,entry_id,task_id,task_name,outcome,project_id,priority,points,action`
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
- `point-balances.json` stores Point Balances settings, spending items, and transaction history; it is created disabled on fresh instances and included in backups and exports. Restore remains compatible with older archives that do not contain this document.
- Manual backups are saved under `data/backups/`; exports are downloadable from Settings.
- Restore validates the archive before changing live files, creates a safety backup, then replaces current instance data with the archive. Restore does not merge.
- Restore accepts archives up to 1 GiB compressed and 1 GiB expanded. Existing ZIP backups are kept across a restore.
- The Settings page clearly reports failures; invalid archives must not modify live data.

---

## 6. Dashboards

### 6.1 Concept

A widget-based system, similar in spirit to Splunk dashboards but without queries. Dashboards use a fixed grid.

- **Developer side:** widgets and tables are programmed over time. Each is a Python-defined component that reads the log data and renders a chart or table.
- **User side:** users add widget instances (including multiple instances of the same type), drag them to reorder on a fixed-size grid, configure each widget's timeframe independently, and choose Projects and Users to include. Chart widgets can be grouped by Project, Task Type, User, or Priority.
- Point widgets support the current Eastern Time calendar day, ISO week (Monday through Sunday), calendar month, or all time. Legacy rolling 7-day and 30-day ranges remain readable and editable for existing dashboards.
- Timeframes filter point totals, activity, and chart data independently per widget. Tasks widgets show matching tasks and are not time-filtered.
- Dashboards are per user and saved in JSON.
- Users can create, hide, rename, and delete their dashboards from the dashboard directory, from each dashboard's `⋮` menu and dedicated settings page, or from **Settings → Lists and Dashboards**. Deletion requires confirmation.
- The widget library is extensible: adding a new widget should not require changes to the dashboard engine.
- User filters can be enabled per dashboard to limit every widget and total to selected profiles; they combine with Project and time filters. The current profile is labeled **(you)**, and the new filter is off by default to preserve existing dashboards.
- The Tasks widget shows to-do tasks from the dashboard's selected profiles and Projects; each task remains owned by its original profile.

### 6.2 Data source

- Point widgets read from both log files (5.8), filtered by that widget instance's timeframe and the dashboard's selected Projects, and by the active profile unless a dashboard's User filter is enabled.
- When enabled, the User filter applies selected profile IDs consistently to totals, recent entries, breakdowns, and charts.
- Chart grouping dimensions are Project, Task Type, User (profile that logged the entry), and Priority (task Criticality snapshot; missing historical/direct-entry values are Unspecified).

### 6.3 Starter widgets (first set)

- Total points over a time range (number)
- Points per day or week (bar or line chart)
- Points by task type (pie or bar)
- Splunk-style timechart of points per day per Project
- Pie chart of points per Project, task type, user, or priority, with a matching legend
- Each chart widget can be configured to count by Project, Task Type, User, or Priority
- Users can add and remove widget instances, including repeated instances of the same widget type. Each instance has its own timeframe and (for chart widgets) grouping dimension.
- Widgets can be dragged to reorder without changing their dimensions; each Dashboard saves the ordered widget-instance IDs.
- Recent log entries (table); this widget can be disabled, and its entries become an internal scroll list when the widget reaches twice its default minimum height
- Tasks (list); enabled by default and configurable from the dashboard's `⋮` menu

### 6.4 Point Balances

- Add a **Point Balances** page where users can treat earned points as spendable currency.
- The feature is disabled by default on fresh instances. Enable it for the current instance when this feature is implemented.
- **Settings → Points & Tracker → Point Balances** configures whether the feature is enabled, whether its navigation link is hidden while enabled, which users can use it (all or selected profiles), whether balances are combined across users or kept per user, which Projects contribute earned points, and which spending items are available with their point prices. When enabled for a profile, Point Balances is available in its profile menu; users may also opt it into their top bar unless the instance setting hides it.
- Earned points are calculated from the latest active points-log entries and completed task outcomes, filtered by the configured Projects. Purchases and manual adjustments are recorded as transactions so they remain auditable.
- In combined mode, show one **Shared balance** column; in per-user mode, show one column for each enabled user. A user can manually add or subtract a custom number of points; a subtraction or purchase cannot exceed the available balance.
- On the Point Balances page, show each account's balance at the top of its column in large green whole-number text. Below it, provide a dropdown of spending items the account can afford; do not show unaffordable items.
- Selecting an item opens an accessible in-app confirmation dialog, similar to dashboard deletion. Confirming the purchase deducts that item's configured point value. Do not use browser-native popup dialogs.
- Keep each transaction's item name and cost snapshot when the item catalog is later edited or removed.
- Example configuration: a user may set a box of candy to cost 100 points. This is only an example; do not hardcode the item or price.

---

## 7. To-Do Lists

### 7.1 Core task row

Each task is a row, like a spreadsheet. To keep rows aligned and compact, the task name, **Blinders** checkbox, and (when enabled) **Criticality** control stay in the left task column; the Project label and (when enabled) Assignee control occupy fixed-width, right-aligned metadata columns, so those values line up across tasks. Long task names wrap onto additional lines instead of being clipped, including names with no whitespace. The current-mapping preset dropdown sits directly to the left of the status controls, and task rows use tight vertical padding and list gaps.

Tasks are stored once in an instance-wide canonical collection at `data/tasks.json`. All profiles share this collection and may view, edit, assign, and delete any task. Each task retains its creator's profile ID as provenance, separately from its optional assignee. Projects are an instance-wide catalog shared by all profiles; every task has a required project ID, and the instance has a **Default** project. A new Project belongs only to its creator until its owner shares it with selected profiles or Everyone. Existing Projects are migrated into the shared catalog and made available to Everyone. Project ownership controls who can rename, delete, or change sharing.

Lists are saved filters over the shared All Tasks collection, stored per profile as `lists/<list-id>.json`. A list has an immutable UUIDv4 ID and a non-empty name that is unique case-insensitively for that profile. A task may appear in All Tasks and any number of Lists without being copied. Creating a task from a filtered List applies that List's filter. Optional profile-source filters use the task creator's provenance ID; by default new views include tasks from all profiles. Existing per-list task membership migrates to tags, preserving the old views.

When a newly created task is auto-mapped to a task type, it inherits that task type's assigned Project, overriding the originating List's default Project.

Each task has an immutable UUIDv4 ID and the following initial fields: `task_name`, `project_id`, `owner_user_id` (creator provenance), `assigned_user_id`, `urgency`, `status`, `blinders`, `notes`, `link`, tags, and custom attributes. Project defaults to the instance's Default project. `owner_user_id` is set when the task is created and cannot be changed through task editing. `assigned_user_id` defaults to `""` (Unassigned). Urgency (exposed in the UI as **Criticality** when enabled) values are `low`, `medium`, `high`, and `critical` (default `low`). Status defaults to `na`; instance-level intermediate statuses are configurable and Projects can override their names, order, and colors. Status colors include gray, blue, amber, red, green, purple, teal, orange, pink, and indigo. N/A remains required, while Completed and Rejected are fixed terminal states. Custom intermediate states do not complete/reject tasks or create task outcomes. Tasks may have a future `available_at` time so they remain hidden until scheduled. Blinders defaults to false; notes and link default to empty strings. Tags and custom attributes are retained but hidden/disabled by default, and can be enabled in the All Tasks or individual List settings.

For the initial list backend, sections are derived from status in the order In Progress, N/A, On Hold. Within a section, sort by urgency Critical to Low, keeping insertion order for ties. Custom columns, section configuration, and sorting rules are deferred to Phase 7. Completion/rejection logging and undo behavior remain deferred to Phase 5.

| Column | Type | Notes |
|---|---|---|
| Task name | text | Triggers matching (5.5) |
| Project | select | Required; defaults to Default |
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
- A newly created task appears in the current List immediately without a manual reload. Preserve the existing in-place update behavior for task modifications.
- In every task List, provide an **Undo** action after creating, editing (including status changes), or deleting a task. Undoing restores the exact prior task data and visibility, including restoring a rejected task; task changes affect the single canonical task, not copies in individual Lists. This does not change the existing 3-second pending-completion flow.

### 7.3 Sorting

- Within each section, tasks are ranked by urgency, highest first (Critical → High → Medium → Low).
- Sections and sort rules are configurable per list.

### 7.4 Blinders

- Tasks with Blinders checked appear in a separate Blinders tab. On other task views, the Blinders checkbox sits inline beside the task name; on the Blinders page, it appears directly below the task title.
- Blinders can be enabled or disabled across the entire instance from Settings, and can also be disabled per List or per Project (either from Settings or from a view's actions menu). Disabling Blinders hides the UI controls and blocks Blinders updates for disabled scopes while preserving existing task flags.
- **User Assignment & Task Criticality** follow the same availability model (`task_assignment` and `task_criticality` in `settings.json`, configurable for all, some, or no Lists/Projects via Settings and per-view `⋮` / List Settings). Assignment is on by default so tasks can be assigned to any profile; Criticality remains off by default (`enabled: false`). The Assignee selector (`Unassigned` or any user profile) appears in the right-side metadata column; existing task values are preserved when a feature is disabled.
- **Configurable & per-project criticality levels:** `task_criticality.levels` in `settings.json` defines the default ordered criticality levels (default: `Critical` [`danger`], `High` [`warning`], `Medium` [`info`], `Low` [`neutral`]), editable in **Settings → Task Criticality** (add, rename, remove, reorder priority, and pick a color tier). Each Project in `projects.json` can either inherit those defaults or define its own custom ordered `criticality_levels`. Task rows render their Project's active levels and color tier (preserving removed/unknown values as `(legacy)` until reassigned), tasks sort within each status section by their Project's criticality rank (highest first), and list filter selectors list all known levels across the instance and user projects.
- **Per-list creation defaults:** Each saved List can configure `default_project_id`, `default_assigned_user_id`, `default_urgency`, `default_tags` (a list of strings), and `default_attributes` (a name/value mapping) from its dedicated List Settings page. Tasks created in that List inherit these defaults; when Tags or Custom Attributes are enabled, the create-task fields are prefilled and submitted values replace the List defaults for that task. Existing List JSON files without the new fields mean empty defaults. Changing `default_project_id` clears an incompatible `default_urgency`. When User Assignment or Task Criticality is enabled on a view, the create-task bar also pre-selects the list's configured defaults (and updates criticality options when switching projects) for optional per-task override.
- Same section and sort order, grouped by list.
- A **Clear Blinders** button unchecks every currently Blinded task.
- **Undo** restores exactly the set of tasks that was Blinded before clearing.

### 7.5 Multiple lists

- Maintain one instance-wide canonical task collection at `data/tasks.json` (All Tasks). Every profile shares the same tasks and may view, edit, assign, or delete any task. Each task retains `owner_user_id` provenance and optional `assigned_user_id`; task actions never copy a task into another profile's store. Completion/rejection history and points are credited to the active profile that performs the action.
- Every other List is a saved per-profile filter/view of those same tasks, never a separate task collection or copy. New views include tasks from all profiles by default; optional profile-source filters use creator provenance. Existing per-profile task stores are merged with tasks, pending completions, recurring schedules, and undo snapshots into schema v7. A verified backup is created before migration, and old per-profile task files remain unchanged as recovery archives.
- Unlimited saved Lists filter the canonical All Tasks collection by project, tags, task fields, statuses, or custom attributes. A saved List can filter `assigned_user_id` by equality to one selected user profile, showing only tasks assigned to that user. Status filters are matched and applied using canonical status keys; retained legacy display labels such as `N/A` remain supported when matching existing tasks and when creating tasks from the List.
- Each saved List supports up to 20 filter rules and can require all rules to match (AND) or any rule to match (OR). Removing every rule leaves the List unfiltered.
- All Tasks and saved Lists can select the active profile, specific profiles, or all profiles as task sources. Combined views preserve creator provenance; task CRUD is shared, with task-specific project validation using its creator's profile context.
- Each saved List can be renamed, choose the project assigned to new tasks created from that view, enable or disable point mapping, configure status controls/notes/link/tags/attributes, toggle top-bar visibility, and toggle Blinders.
- All Tasks supports per-view toggles (top-bar visibility, Blinders, preset mapping, status control style, notes, link, tags, and custom attributes) stored in the user's `settings.json`, without overriding individual saved Lists.
- Every List (including All Tasks) and Dashboard has its own dedicated settings page, opened directly from its `⋮` button and available from each Assets card and **Settings → Lists and Dashboards**.
- List and Dashboard settings are drafts: one **Save and Return** applies all edited settings, while **Discard and Return** leaves the saved settings unchanged. Deletion remains a separate action with an in-app confirmation.
- Users can create and manage Projects, Dashboards, and Lists together on the Assets page. Overview is removed.
- Deleting a saved List removes only the filter, not its tasks. All Tasks cannot be deleted.
- The Default project cannot be renamed. It can be deleted when another Project exists; the alphabetically first remaining Project becomes Default without changing its name. Tasks, presets, and project-filter Lists are reassigned to the replacement. The sole remaining Project cannot be deleted.

### 7.6 Linked (query) lists

- A list can be a filtered live view of another list. Example: "Large Tasks" shows every task from "Master" where Size = Large.
- Filters support AND/OR conditions.
- Linked lists are views, not copies.

### 7.7 Task reminders

- From All Tasks or any saved List, the task creation bar can add a task immediately, schedule it to appear once, or create a recurring task schedule. If no time is supplied, the task is added to the list immediately, including when **Schedule once** is selected with its date/time left blank. A recognized natural-language date/time still schedules the task even when the date/time control is blank.
- One-time tasks are saved immediately in the canonical task collection with a future availability time and stay hidden from task views until that time.
- Recurring schedules create a new task at each occurrence. They support every N days, daily, selected weekdays, and monthly on a selected date; shorter months use their final day. Each occurrence is a distinct task. For weekly schedules, users can independently select and deselect each day of the week, including any combination of days, without creating duplicate tasks or schedules for each day.
- Task names support Todoist-like natural date/time matching for unambiguous one-time and supported recurring phrases. A live preview shows the resolved server-local schedule; matched text is removed from the saved title. Date-only phrases use 8:00 AM local time. Ambiguous or multiple matches are left unchanged.
- Natural matching includes relative phrases such as “tomorrow” and “in 5 days”, common explicit dates and times, weekdays, and daily/weekly/monthly recurrence patterns. It is an original implementation, not a copy of Todoist's proprietary parser.
- Completing or rejecting an occurrence does not change the schedule. The next occurrence is created at its scheduled time even if earlier occurrences remain open.
- Schedule times use the server/instance local timezone. If the application was offline across multiple occurrences, it creates one task for the latest missed time and resumes at the next future occurrence.
- Recurring schedules can be stopped from a generated task's actions menu. Scheduled visibility works with All Tasks and saved filtered Lists and is separate from the sanity-check break reminder (5.6).
- Add a dedicated **Time-Based Tasks** page beside **Log Points** in the profile dropdown where users can view, add, edit, and remove one-time and recurring schedules and their scheduled tasks. Keep it out of the top bar by default, with a per-profile Settings toggle to opt into a top-bar shortcut. Removing a recurring schedule stops future occurrences but preserves tasks it already generated.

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
- Layout: density, column widths, section spacing, and compact task rows (task metadata inline beside the task name to minimize Y-axis height)
- Background image (upload or URL), with opacity and blur
- Per-list overrides
- The top bar stays visible while scrolling; the current page is indicated by a text-color change only.
- The top bar contains CODEX, the user's visible dashboards and Lists, a flexible divider, Assets, Log Points, Time-Based Tasks, Settings, and the profile control. When Point Balances is enabled, its link may be hidden according to its Point Balances setting.
- Per-user navigation settings can optionally show a divider fixed at the horizontal center of the top bar between Dashboards and Lists and save a drag-and-drop ordering of visible Dashboards and Lists.
- In the split layout, Lists are left-aligned on the right half with a visible inset after the centered divider; navigation groups must not touch the divider.
- Assets combines Projects, Users, Dashboards, and Lists, in that order. The root route opens Assets; Overview is removed.
- The Log Points and Time-Based Tasks pages are adjacent in navigation and immediately left of Settings.
- Feedback: log and complete sound toggles (`log_sound_enabled`, `complete_sound_enabled`), animation delay (`log_animation_delay_ms`, default 750 ms / 0.75 s), undo window (`undo_window_seconds`, default 3 s), and auto-matcher minimum score (`matcher_min_score`, default 0.4). (Custom WAV uploads and bullet-mode log animation are deferred to Phase 11.)
- Sanity check: enabled (default off), threshold (default 60 points), name (default "sanity check") — configurable in Settings; the break banner and live point tracking are deferred to Phase 10.
- Blinders availability: instance-wide enabled/disabled toggle and per-list/per-project disablement (`blinders` in `settings.json`); when disabled instance-wide, Blinders is hidden from the top bar.
- Access mode, IP allow list, IP-to-user browser mappings, user rename, and setup completion flag.

### 9.1 Settings page

A dedicated settings page in the web app organized with a large left navigation bar divided into labeled sections and horizontal dividers:

- **Workspace:** *General & Profiles* (users create/switch/rename, IP-to-user mappings, setup flag, instance info, and a per-user default landing page), *Lists and Dashboards* (links to dedicated settings pages for every existing List, All Tasks, and Dashboard, plus per-profile top-bar shortcuts), *Blinders*, *User Assignment* (off by default), *Task Criticality* (off by default; includes instance default levels and per-project overrides), and *Task Status* (availability at instance/List/Project scope plus configurable ordered, colored intermediate levels and per-Project overrides).
- **Points & Tracker:** *Task Types*, *Matching & Completion* (undo window, matcher threshold, animation delay, sound toggles & previews), *Sanity Check*, and *Point Balances*.
- **System:** *Access & Network* (host-only vs allow-list mode, IP/CIDR allow list, service port), *Backups & Data* (backup, export, restore), and *Updates* (check for and safely install the latest GitHub update).
- **Activity History** and **Log Points → Recent entries** also list one-time scheduled tasks, generated recurring occurrences, and recurring schedules so users can review and remove them alongside recent activity.
- All pages are available from the profile dropdown. New pages go in the dropdown by default and do not appear in the top bar unless the project owner explicitly requests a top-bar shortcut. Existing pages can also provide per-profile top-bar shortcuts; Time-Based Tasks defaults off and Point Balances additionally respects its instance-wide hide setting.
- Center the Settings content column within the available space to the right of the fixed category sidebar, while retaining its readable maximum width.
- Per-list and per-dashboard settings are reachable from each view's `⋮` button, its own settings page, each matching Assets card, and **Settings → Lists and Dashboards**. Changes remain drafts until one **Save and Return**; **Discard and Return** returns without saving. Deletion is a separate in-app-confirmed action.
- Profile themes in Phase 11 use a dedicated **Settings → Themes** page with five preset choices (Legacy plus Coastal, Forest, Sunset, and Midnight), one editable custom theme per profile, locally installed font stacks, button styles, and box/card border controls. Saving a theme immediately applies it to the Settings page and the rest of that profile's pages. It is not a top-bar link. Background images and density controls are explicitly out of scope.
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
- Confirmation prompts must be accessible in-app dialogs, not browser-native `alert()`, `confirm()`, or `prompt()` dialogs; kiosk and embedded browsers may suppress native popups.

---

## 11. Build Phases

1. **Foundation:** Flask skeleton, storage layer with locking and atomic writes, schema versioning, first-run bootstrap (3.5), `.gitignore`, data files, users with stable IDs, basic to-do list with statuses, sections, and urgency sort. Script run mode on Windows, Linux, and macOS.
2. **Access:** internal-network access (default), IP allow list, and host-only mode.
3. **Points:** presets, formula and manual modes, variants, CSV logging (after structure approval), Enter-to-log with slide animation, log sound.
4. **Data safety:** import/export and backups.
5. **Completion and workspace usability:** server-side pending completions with 3-second hold and Undo, completion sound, matcher, mapping and un-mapping, outcomes log; keep the top bar visible while scrolling, put Log Points immediately left of Settings, allow list deletion, move Recent Entries below the task wall and controls, ensure the log tone plays fully after idle, allow double-click logging for configured tasks, and use preset usual duration with effort measured in points per minute.
6. **Blinders:** checkbox and tab.
7. **Multiple lists, columns, and task reminders:** custom columns, per-list rules, and one-time or recurring scheduled task appearances.
8. **Linked lists:** query and filter views.
9. **Dashboard engine:** widget framework, grid placement, time range and filter controls, starter widgets.
9a. **Point Balances (next):** configurable earned-point balances, user/project scope, spending items, manual adjustments, and in-app purchase confirmation.
10. **Sanity check:** threshold, banner, configurable name, effort-aware points.
11. **Settings and setup:** settings page, setup wizard, profile themes and fonts, border/button styling. Background images and density are out of scope.
12. **Mobile:** responsive layout polish, dedicated-browser-app setup notes.
13. **Docker:** Dockerfile, compose file, host networking.
14. **Polish.**

### Next planned additions

1. A safe GitHub update script, runnable directly or from Settings, with update checks, a verified pre-update data/configuration backup, and versioned, recoverable migrations.
2. Selectable individual weekdays for recurring task reminders.
3. A Time-Based Tasks page beside Log Points for viewing, adding, editing, and removing scheduled tasks.
4. Continue completing the canonical master-task-collection architecture: every List is a filter over the same tasks, not a separate copy.
5. Per-List Undo for task creation, edits, and deletion, restoring the exact prior state.
6. Include scheduled tasks and schedules in Activity History wherever recent activity can be reviewed or removed.

---

## 12. Open Questions

1. **Animation and sound tuning:** Defaults are 0.75 s before the slide and a 3 s undo window. Tune by feel once built.
2. **Dashboard widgets (resolved):** Repeated widget instances and per-widget day, week, month, and all-time ranges are specified in Section 6.
3. **Mapped completions (resolved):** formula presets use usual duration × effort rate × the selected variant; manual presets use saved manual points × the selected variant. The user can select a variant before completing or during the undo window. If variants exist, the first is selected by default and Standard is not offered; presets without variants use the base 1× value.

---

## 13. Non-Goals (v1)

- Login and accounts
- Advanced query language for dashboards
- Calendar sync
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
│   │   ├── updates.py          # verified-backup, fast-forward Git updates
│   │   ├── point_balances.py   # earned balances, purchases, and adjustments
│   │   ├── presets.py          # shared preset registration and calculation
│   │   ├── criticality.py      # configurable criticality level normalization and ranking
│   │   ├── dashboards.py       # per-user dashboard definitions
│   │   ├── projects.py         # per-user projects and task grouping
│   │   ├── workspace.py        # per-user navigation visibility
│   │   ├── matcher.py          # fuzzy preset matching
│   │   ├── completion.py       # pending completions, undo expiry
│   │   ├── sanity.py           # break reminder
│   │   └── linked_lists.py     # query/filter views
│   │
│   ├── routes/                 # Flask blueprints
│   │   ├── setup.py            # setup wizard
│   │   ├── users.py
│   │   ├── projects.py
│   │   ├── lists.py
│   │   ├── points.py
│   │   ├── point_balances.py
│   │   ├── dashboards.py
│   │   └── settings.py         # settings page
│   ├── update.py               # command-line update, check, and backup recovery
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
│   │   ├── assets.html         # Projects, Dashboards, and Lists
│   │   ├── navigation.html     # shared top bar
│   │   ├── list.html           # individual and All Tasks views
│   │   ├── list_settings.html  # per-list / All Tasks settings page
│   │   ├── _list_settings_fields.html
│   │   ├── lists.html          # list directory and visibility
│   │   ├── dashboard.html      # individual dashboard
│   │   ├── dashboard_settings.html # per-dashboard settings page
│   │   ├── _dashboard_settings_fields.html
│   │   ├── dashboards.html     # dashboard directory and visibility
│   │   ├── points.html         # points logging and history
│   │   ├── point_balances.html # balances and spending
│   │   ├── time_based_tasks.html # scheduled tasks and recurring schedules
│   │   └── settings.html       # preset registration and settings
│   └── static/
│       ├── css/
│       ├── js/
│       └── sounds/             # default log + complete WAVs
│
├── data/                       # runtime data, never in git; created by bootstrap; the Docker volume
│   ├── settings.json           # access mode, allow list, global defaults
│   ├── users.json              # user IDs and display names
│   ├── presets.json            # shared presets (schema version 5)
│   ├── point-balances.json     # Point Balances settings, items, and transactions
│   ├── projects.json           # shared project catalog
│   ├── tasks.json              # shared canonical task collection (schema v7)
│   ├── shared-task-model.json  # migration state and verified backup reference
│   ├── points-log.csv
│   ├── task-outcomes.csv
│   ├── users/
│   │   └── <user-id>/
│   │       ├── settings.json
│   │       ├── lists/<list-id>.json
│   │       ├── dashboards.json
│   │       └── tasks.json      # preserved migration archive, if present
│   ├── uploads/                # custom sounds, background images
│   └── backups/                # ZIP backups; excluded from exports and restore archives
│
└── tests/                      # formula, matcher, locking, migrations, bootstrap
    └── fixtures/               # sample data for tests only, no real data
```
