# CLI Guide

mureo provides a command-line interface for setup, authentication, and environment configuration. Ad platform operations are handled through MCP tools used by AI agents, not through the CLI.

## Installation

```bash
pip install mureo
```

## Command Structure

```
mureo <subcommand-group> <command> [options]
```

| Group | Description |
|-------|-------------|
| `setup` | Environment setup (Claude Code, Cursor, Codex, Gemini) |
| `auth` | Authentication management |
| `configure` | Open the local web configuration UI (credential entry + host setup) |
| `open` | Bring an already-running configure dashboard to the front |
| `service` | Install / inspect / remove the always-on configure service |
| `upgrade` | Upgrade mureo and its plugins (also re-deploys skills and refreshes hooks and MCP registrations) |
| `byod` | Bring Your Own Data — analyse ad-account data locally, no OAuth |
| `demo` | Scaffold a self-contained demo workspace |
| `providers` | Install / list / confirm / remove official MCP providers (Google Ads, Meta, GA4, TikTok Ads). `add` injects the stored credential env into the provider's MCP entry, prints which names are still missing when it cannot authenticate yet, and leaves the native tools active until then |
| `amazon` | Amazon Ads official-MCP bridge setup |
| `install-desktop` | Wire mureo into Claude Desktop chat (macOS) |
| `learn` | Append insights to the diagnostic knowledge base |
| `journal` | Show the append-only journal of MCP tool calls |
| `rollback` | Inspect reversible actions recorded in STATE.json |
| `repair` | Repair STATE.json problems mureo can fix without guessing |
| `version` | Show the mureo version (same as `mureo --version`) |

Run `mureo --help` to see all available groups.

## Setup Commands

### Claude Code (recommended)

```bash
mureo setup claude-code
```

One-command setup that handles:
1. Google Ads / Meta Ads authentication (OAuth)
2. MCP server configuration (`~/.claude/settings.json`)
3. Credential guard (blocks AI agents from reading secrets)
4. Workflow commands as native slash skills (`~/.claude/skills/`)
5. Skills (`~/.claude/skills/`) — bundled operational + shared skills, plus any plugin-provided native slash skills discovered via the `mureo.native_skills` entry-point group (#439)

`mureo configure` (the browser UI) deploys the same skills — bundled and plugin native — when it runs basic setup.

Use `--skip-auth` to install commands, skills, MCP config, and credential guard without running OAuth:

```bash
mureo setup claude-code --skip-auth
```

### Cursor

```bash
mureo setup cursor
```

Sets up authentication and MCP configuration for Cursor. Cursor does not support workflow commands or skills.

### OpenAI Codex CLI

```bash
mureo setup codex
```

Full parity with Claude Code. Installs:

1. MCP server configuration as a tagged `[mcp_servers.mureo]` block in `~/.codex/config.toml` (append-only). Whether mureo is registered is decided from the `[mcp_servers.mureo]` table, not from the tag comments: `codex mcp add` / `codex mcp remove` rewrite the file and drop comments, so an existing table (a trailing comment on its header allowed) counts as installed and nothing is appended next to it, while tag lines left without a table get the block appended again.

   `mureo configure` finds a block without its tag comments by its `[mcp_servers.<id>]` header and does not re-render it. The native/official toggle adds, replaces or deletes the one `MUREO_DISABLE_<platform>` line in its `[mcp_servers.<id>.env]` sub-table (adding the sub-table when there is none), removal deletes the table with its sub-tables, and a provider install replaces the table with a tagged block only when the table holds nothing but `command`, `args` and env keys the install sets. Every other line of the file is kept as it is. mureo refuses to write, and changes nothing, when such a table has a line it cannot classify (a multi-line string or array, a dotted key), is split around another table, keeps its env as an inline `env = { … }` the change would touch, or holds more than an install would write; it also refuses when a tagged block's header appears a second time, and for any write to a server whose table header the file also spells another way (`[mcp_servers."mureo".env]`, `[ mcp_servers.mureo ]`), since mureo reads only the `[mcp_servers.<id>]` spelling. Edit the table by hand or remove it, then retry. `mureo setup codex` counts such a differently spelled `mureo` header as installed.
2. Credential guard — PreToolUse hooks in `~/.codex/hooks.json` (Read + Bash) that block any tool call that would touch `~/.mureo/credentials*`. On macOS and Linux each hook names the interpreter mureo is installed under (the same line as in Claude Code); on Windows it is a PowerShell line naming that interpreter. Either way the hook blocks the call (exit 2, with a message on stderr) when the interpreter cannot run. **Codex runs a hook only after you trust it**: open Codex, run `/hooks`, and trust the two mureo credential guard hooks. Until then the guard does not run in Codex, and Codex asks again whenever the hooks change (for example after `mureo upgrade` rewrites them). `mureo setup codex` prints this reminder every time, because mureo cannot see whether the hooks are trusted.
3. Workflow commands as **Codex skills** at `~/.codex/skills/<command>/SKILL.md` with YAML frontmatter. Users invoke them with `$daily-check`, `$onboard`, … or via the `/skills` picker. (Codex CLI 0.117.0+ no longer surfaces `~/.codex/prompts/`, per [openai/codex#15941](https://github.com/openai/codex/issues/15941); re-running `mureo setup codex` also deletes stale prompt files that mureo owns, while leaving user-authored prompts alone.)
4. Shared mureo skills at `~/.codex/skills/mureo-*/`.

`--skip-auth` is supported and is auto-implied under a non-TTY subprocess (e.g. an AI agent's Bash tool) so the command can never hang on a confirm prompt.

### Gemini CLI

```bash
mureo setup gemini
```

Registers mureo as a Gemini CLI extension at `~/.gemini/extensions/mureo/gemini-extension.json` with `mcpServers.mureo` and `contextFileName: CONTEXT.md`. Operator-added top-level keys (`excludeTools`, renamed `contextFileName`) and extra `mcpServers` entries are preserved across reinstall. Gemini CLI does not support PreToolUse hooks or the `.md` command format, so those layers are not installed.

### Per-platform flags (all `setup …` subcommands)

Every setup subcommand accepts:

- `--skip-auth` — install MCP config (+ guard / commands / skills, where supported) without running OAuth. Auto-implied under a non-TTY invocation.
- `--google-ads` / `--no-google-ads` — override the "configure Google Ads?" prompt.
- `--meta-ads` / `--no-meta-ads` — override the "configure Meta Ads?" prompt.

Passing the platform flags alongside `--skip-auth` (or under a non-TTY) emits a warning and is ignored.

## Authentication Commands

```bash
# Show authentication status of the built-in Google Ads / Meta Ads / Amazon Ads
# credentials (an account a plugin's own tool family reaches is not listed)
mureo auth status

# Check Google Ads credentials (masked output)
mureo auth check-google

# Check Meta Ads credentials (masked output)
mureo auth check-meta

# Check Amazon Ads credentials (masked output)
mureo auth check-amazon

# Interactive authentication wizard (terminal prompts)
mureo auth setup

# Re-authorize Google with the stored client id/secret, adding the
# Search Console and GA4 read-only scopes to an older authorization
mureo auth upgrade-google

# Browser configuration UI (no terminal input needed) — supersedes the
# removed `mureo auth setup --web`
mureo configure
```

Credential entry has two front doors:

- **`mureo auth setup` (terminal, default)** — walks you through Google Ads / Meta Ads setup via stdin prompts. Best when you're comfortable pasting secrets into a terminal.
- **`mureo configure` (browser)** — starts a local UI on `http://127.0.0.1:<random-port>/` and opens your browser. It does the same credential entry (HTML forms + standard OAuth redirects, each field deep-linked to the right console) **and** the rest of Claude setup: pick the host, run basic setup, add official MCP providers, edit the active workspace's Guardrails — the account currency and every other rule, each with a readable name and description (Advanced → Guardrails card), scaffold Demo/BYOD. Recommended when an AI agent (Claude Code, etc.) pointed you here, or you just prefer a GUI. (The old `mureo auth setup --web` was removed and folded into `mureo configure`.)

Both end at the same destination: `~/.mureo/credentials.json` is populated and Claude (or any other MCP client) picks up mureo after a restart.

See [authentication.md](authentication.md) for details on credentials.

## Amazon Ads Commands

`mureo amazon` sets up the Amazon Ads official-MCP bridge. Enter the Amazon credentials first — in the **Amazon Ads** tab of the **Connection credentials** section of `mureo configure` (recommended), via the `AMAZON_ADS_*` environment variables, or by hand in the `amazon_ads` section of `~/.mureo/credentials.json`. The tab also carries the **Authorize with Amazon** flow, which obtains the tokens for you: Amazon has no loopback callback, so it is a guided paste-code flow — mureo opens Amazon's consent page and you paste the redirected address back.

```bash
# Discover Amazon's MCP tools and (re)write amazon_tools.json beside
# your credentials file (~/.mureo/amazon_tools.json by default)
mureo amazon refresh-manifest
```

`refresh-manifest` connects once, authenticated, lists the official Amazon Ads MCP's tools, and writes the local manifest the mureo MCP server reads at start. Re-run it when Amazon's tool surface changes or after you re-authorize; a routine access-token refresh is handled automatically and needs no CLI action.

See [amazon-ads.md](amazon-ads.md) for the full walkthrough.

## Provider Commands

`mureo providers` wires official MCP servers into Claude Code (`~/.claude/settings.json`). Run `mureo providers list` for the catalog ids.

```bash
mureo providers list                          # every catalog entry and its install status
mureo providers add google-ads-official       # install one (--all for every entry, --dry-run to preview)
mureo providers confirm meta-ads-official     # once a hosted connector shows Connected, switch the overlapping native tools off
mureo providers remove google-ads-official    # remove the settings entry (does not uninstall the package)
```

## Demo Commands

```bash
mureo demo list                               # registered demo scenarios
mureo demo init                               # ./mureo-demo with the default scenario (seasonality-trap), imported into ~/.mureo/byod/
mureo demo init ./my-demo --scenario halo-effect --skip-import
```

`--force` overwrites a non-empty target and replaces conflicting BYOD data.

## Claude Desktop Command

```bash
mureo install-desktop                         # workspace defaults to ~/mureo
mureo install-desktop --workspace ~/ads --with-demo seasonality-trap
mureo install-desktop --dry-run               # show what would be written
```

`--force` overwrites an existing `mureo` entry without prompting; a timestamped backup of the Claude Desktop config is always saved first.

## Learn Commands

```bash
mureo learn add "<insight markdown>"          # append to the operator tier (default --scope operator)
mureo learn add "<insight markdown>" --scope workspace
mureo learn tiers                             # which knowledge tiers are configured (read-only)
```

`--scope workspace` exits non-zero with a hint when no workspace tier is configured.

## Configure UI & Always-On Service

`mureo configure` normally runs the browser UI on demand and stops when idle: after `--timeout-seconds` (default 600) without activity from the page. An open page keeps it running: it reports in every 30 seconds, so a `--timeout-seconds` below about a minute can stop the server while the page is open. If it does stop, the page says so; run `mureo configure` again and the open page reconnects by itself when the server comes back on the same address (it asks you to reload if mureo was updated in between). A server on a different port (`--port 0`, or the fallback when the fixed port is taken) opens a new page instead. To keep it running across reboots — so the dashboard (including the read-only **Reports** tab) is always reachable — register it as a user-level auto-start service.

```bash
# Open the configure UI (or surface the already-running one)
mureo configure
mureo open                 # bring an already-running configure UI to the front
mureo open --url-only      # print the dashboard URL without opening a browser
mureo configure --no-browser          # start the UI without opening a browser tab
mureo configure --timeout-seconds 1200  # auto-stop after this long without activity (default 600; ignored under --serve;
                                        # an open page reports in every 30 s, so keep it above about a minute)

# Run headless as a long-lived daemon (no browser, no idle timeout).
# This is what the service backend invokes; you rarely run it by hand.
mureo configure --serve --port 7613

# Auto-start service (user-level: launchd on macOS, systemd --user on
# Linux, Task Scheduler on Windows — never root/admin daemon).
mureo service install      # register + start now (runs at every login)
mureo service status       # show installed / running state + the URL
mureo service restart      # restart in place to pick up a new version
mureo service uninstall    # remove the auto-start registration
```

Notes:

- **Windows**: `mureo service install` registers an on-logon Scheduled Task limited to your own user account, so a normal (non-elevated) shell is enough, and the task runs at logon with your normal rights. The task may start on battery, is not stopped when the computer switches to battery, and has no run-time limit. If an earlier version was installed from an elevated shell and `mureo service uninstall` or `mureo service install` fails with an access-denied error, run `mureo service uninstall` once from a PowerShell opened via *Run as administrator*, then `mureo service install` from a normal shell.
- After upgrading mureo, run `mureo service restart` so the running daemon picks up the new code (Task Scheduler and the supervisors do not relaunch a cleanly-exited process automatically on every platform).
- The service definition records the `PATH` of the shell that ran `mureo service install`, so the daemon finds `pipx`, `npm` and other tools the way your shell does. If you install such a tool later, or `mureo configure` reports that one is not found, run `mureo service install` again: it overwrites the definition and restarts the daemon on macOS and Linux. `mureo service restart` alone keeps the old definition. The recorded `PATH` is a snapshot: entries that disappear later (a removed virtualenv or version-manager shim directory) are not followed, so run `mureo service install` again after such changes.
- The configure dashboard's **About** tab also has a **Restart configure** button that does the same thing from the browser: a managed service restarts via its supervisor, while an interactive `mureo configure` restarts itself in place. The page waits for the server to come back and reloads once it is back; if it is not back within a minute, the page says the restart could not be confirmed and goes back to watching the server.

### Configure log

Every configure run — interactive, `--serve`, or started by the auto-start service — writes to:

```
~/.mureo/logs/configure.log        # (%USERPROFILE%\.mureo\logs\configure.log on Windows)
```

`mureo configure` prints the path on startup. The file is rotated at 1 MiB and keeps 3 older generations (`configure.log.1` … `.3`), so it is bounded at ~4 MiB no matter how long the daemon runs. It is created owner-only (`0600`) on macOS/Linux.

What goes in it: the server's own lifecycle (bound URL, single-instance reuse, shutdown), credential *operations* (which env var name was written into which file, which plugin credential keys were accepted — never a value), and the failures the UI deliberately shows only as a generic message — a Meta token refresh that failed or could not be persisted, an account listing that failed, a credential file that would not parse. Warnings and errors also still go to the terminal.

Platform failures are recorded as a status code plus the platform's own error *identifiers*, not its response body: a failed Meta token refresh, for instance, logs `HTTP 400 from Meta Graph (… | code=190 | subcode=460)` — enough to look the error up or quote it in a support ticket, without writing an unbounded, vendor-authored blob to your disk. Quote the whole line in a bug report; it carries no credential value.

Raise the level with an environment variable (`DEBUG`, `INFO`, `WARNING`, `ERROR`; default `INFO`):

```bash
MUREO_LOG_LEVEL=DEBUG mureo configure
```

For the always-on service, add it to the unit rather than the shell: `Environment=MUREO_LOG_LEVEL=DEBUG` in `~/.config/systemd/user/mureo-configure.service`, or an `EnvironmentVariables` entry in `~/Library/LaunchAgents/io.mureo.configure.plist`, then `mureo service restart`.

`DEBUG` adds every HTTP request line the local UI served. Query strings are redacted before they are written (an OAuth callback carries an authorization code in its query), and no log line at any level contains a token, secret or credential value — but a debug log does reveal which accounts and files you touched, so read it before you attach it to a bug report.

Only mureo's own log records go to this file. Third-party libraries (the Google Ads SDK among them) keep whatever logging your environment gives them, so raising `MUREO_LOG_LEVEL` cannot make an SDK dump request payloads into it.

> **macOS only:** `~/.mureo/configure.log` and `~/.mureo/configure.err` (note: no `logs/`) are a different thing — the raw stdout/stderr of the LaunchAgent, captured by launchd itself. They hold startup lines and any traceback that escaped the server. The rotated `logs/configure.log` above is the application log and is the one to read first.

## Maintenance Commands

`mureo upgrade` upgrades mureo and its plugins inside the current (pipx) venv in one pip invocation — `pipx upgrade mureo` only touches the primary package, leaving same-venv plugins behind.

Before the packages, `mureo upgrade` upgrades pip itself (`python -m pip install --upgrade pip`): pip < 26.2.2 reads its own bundled certifi regardless of the OS trust store, so the pip that resolves the upgrade must itself be current (#910). If the pip self-upgrade fails, the command says so on stderr and upgrades the packages with the pip already installed.

Installs made before this release: upgrade pip once by hand first — `python -m pip install --upgrade pip` with the venv's python (for a pipx install: `pipx upgrade-shared`), then run `mureo upgrade`; from this release on `mureo upgrade` and the configure UI's update do it before every package install. The first `mureo upgrade` on such an install still runs the old code, which does not upgrade pip. The optional `creative` extra's Chromium (installed by playwright) has its own trust store and is outside the certifi / grpcio floors.

```bash
mureo upgrade              # upgrade mureo itself
mureo upgrade --all        # upgrade mureo + every installed `mureo-*` plugin
mureo upgrade mureo-foo    # upgrade named package(s); a pinned spec (`mureo-foo==1.2.3`) also works
mureo upgrade --dry-run    # print the pip commands without running them
mureo upgrade --no-refresh # upgrade the package(s) only; skip the post-upgrade refresh
mureo version              # show the installed version (also `mureo --version`)
```

After a successful upgrade, mureo runs a **post-upgrade refresh** so the new code actually takes effect: it re-deploys the bundled skills into `~/.claude/skills/` and any plugin-provided native slash skills (the `mureo.native_skills` entry-point group, #439) into both `~/.claude/skills/` and `~/.codex/skills/`, upgrades the installed credential-guard hooks, rewrites the mureo MCP registrations an earlier release wrote (see below), and restarts the always-on service. The hooks and registrations are rewritten by a new Python process of the same venv, so they come from the release that was just installed rather than from the one that started the upgrade; that process does not import modules from the directory `mureo upgrade` is run from. An install older than 0.56.4 still rewrites them from the release that started the upgrade, so after its first `mureo upgrade` a changed guard is picked up by the next `mureo upgrade`, the next start of `mureo configure`, or `mureo setup claude-code --skip-auth` (`mureo setup codex --skip-auth` for Codex). The hooks are rewritten only in `~/.claude/settings.json` and `~/.codex/hooks.json`, and only where a tagged mureo guard hook in the file is not the current one: a file whose guard hooks are all current, or that has none, is left as it is, so a guard hook you removed is not brought back by a refresh with nothing to rewrite. A rewrite replaces each tagged entry as a whole and writes both hooks. On macOS and Linux, in Claude Code and in Codex, each hook names the interpreter mureo is installed under, falls back to `python3` on PATH only when that interpreter's file is gone or not executable, and blocks the call with a message on stderr (exit 2) when the interpreter it picked cannot run the payload. On Windows, Claude Code starts that interpreter directly, with no shell (`"command": "<python>", "args": ["-ISc", "<payload>", "[mureo-credential-guard]"]`), and Codex gets a PowerShell line that runs it and exits 2 with the message when it cannot. The shell-free hook needs Claude Code 2.1.139 or newer (the release that added `args` on command hooks), and its `onFailure` takes effect from Claude Code 2.1.295; an older Claude Code does not run the hook as written. The Claude Code hooks carry `"onFailure": "block"`, so Claude Code blocks the call when the hook cannot start or times out. The Codex hooks do not, because Codex records trust against a hook's definition and its releases differ in whether they read the key, so the key could change the trusted definition when only Codex is updated. When mureo cannot tell which interpreter it runs under, the hook is `python3 -ISc "<payload>" # [mureo-credential-guard]`, which runs the `python3` found on PATH; on Windows that line carries no `onFailure`, as `python3` is often not a command there. A hook written for another interpreter, in another form, or in the `python3 -ISc` form, is not current and is rewritten for the interpreter mureo runs from. Codex does not run a rewritten hook until you trust it again (`/hooks` in Codex), so a rewrite of `~/.codex/hooks.json` is followed by that reminder. Because the hooks name mureo's interpreter, uninstalling mureo (or deleting its venv) without removing the guard first makes the hosts block the guarded tools (file tools and Bash): on Windows in Codex, and in Claude Code 2.1.295 or newer; on macOS and Linux wherever no working `python3` is on PATH for the fallback; remove the hooks with **Remove auth hook** on the credential-guard row of the configure UI's **Setup** tab (`mureo configure`, once per host) before uninstalling, or delete the tagged entries from `~/.claude/settings.json` and `~/.codex/hooks.json` by hand afterwards. A file that cannot be read or parsed is reported on stderr and left as it is. A hook entry copied by hand into another settings file is not rewritten; replace `python3 -c` with `python3 -ISc` there. The refresh only touches a host that already has a skills directory, so it never force-installs skills you removed on purpose. Pass `--no-refresh` to upgrade the package(s) alone.

Registrations written before this release start the server as `<python> -m mureo.mcp`, which imports from the folder the AI host is opened in. The refresh changes only the `args` of the `mureo` entry, to `-P -m mureo.mcp` (on Python 3.10, a `-c` program that drops that folder from the import path), in Claude Code's user scope (`~/.claude.json`), Claude Desktop, Codex (`~/.codex/config.toml`, the `args` line only) and the Gemini CLI extension, and only when the entry's `command` is the interpreter running mureo. A registration in the form of the other Python generation (the 3.10 `-c` program under 3.11+, or `-P` under 3.10, after the interpreter at that path was replaced) is rewritten the same way. It prints one line per rewritten host and one per host it could not rewrite. Not rewritten: project-scope `.mcp.json` files, registrations made with another interpreter, and hand-written registrations in other places — add `-P` before `-m mureo.mcp` there by hand (Python 3.11+). From a release before 0.56.4 the first `mureo upgrade` runs the old refresh; the rewrite happens on the next `mureo upgrade`, or when `mureo setup claude-code` or `mureo setup gemini` is re-run (both always rewrite their entry; the Claude Desktop and Codex setups keep an existing entry, so remove the `mureo` entry before re-running them). `mureo configure` runs the same rewrite, and the same refresh of the installed credential-guard hooks, each time it starts, so an install upgraded from the configure UI or with `pip install -U` is covered once the configure UI is started again.

The same refresh, and the same start of `mureo configure`, rewrite the registrations of the two pipx providers (`google-ads-official`, `ga4-official`) that an earlier release wrote. Those had `pipx` as the command, which the AI host starts in the folder it was opened in, where pipx runs or imports files it finds (a file named like the app, `__pypackages__/<X.Y>/lib/bin/<app>` where `<X.Y>` is the version of the Python pipx itself runs on, and depending on the pipx version `sysconfig.py`, `json.py`, a `pip/` package), with the entry's environment (credential values and paths). The refresh gives them this release's form: the interpreter mureo runs on as the command, with `-I -c` and a one-line program that changes to that interpreter's installation folder (`sys.prefix`) and then starts `pipx run --python <python> --spec <package> <app>`. It rewrites the entry in Claude Code's user scope (`~/.claude.json`, through the `claude` CLI when it is installed), Claude Desktop and Codex (`~/.codex/config.toml`, the `command` and `args` lines only), only when it is exactly the released form with an absolute interpreter path made of printable characters, and it changes only `command` and `args`, keeping the interpreter the entry names: `type`, `env` and every other key and line stay as they are.

On Claude Code each `claude` call gets 15 seconds, and the file is checked afterwards: when it does not hold the new entry (the entry is missing, unchanged, or changed to something else), the entry is written into `~/.claude.json` directly, through the same writer `mureo providers add` uses when the `claude` CLI is not installed (it rewrites the whole JSON file and creates a `.claude.json.lock` file next to it), and the registration is reported only when that write fails too. After one call runs out of time, the rest of the run skips the CLI. A Codex block that starts `pipx` but cannot be edited safely is reported; a Codex entry in inline-table, dotted-key, commented or quoted-header (`[mcp_servers."ga4-official"]`) spelling is left as it is without a message. For a config that cannot be read at all, the only line printed is the one from the refresh of the mureo entry, and the provider entries in that file are not rewritten until it can be read. The refresh prints one line per host it rewrote and one per host and reason it could not. That line says, for every host, that if the entry is still there it starts pipx in the folder the host is opened in, and to set its `command` and `args` to the ones `mureo providers add <id> --dry-run` prints (which installs and writes nothing), or to add the provider again. `mureo providers add` and the provider install of `mureo configure` run `pipx install` from mureo's installation folder too.

Limits: pipx itself is still looked up on PATH; an entry now needs the interpreter mureo was installed under to exist, as that interpreter is its command; an interpreter whose installation folder is inside the folder the AI host is opened in (mureo installed in that project's own venv) is not protected, as pipx still runs there; Claude Code project-scope and local-scope entries and project `.mcp.json` files are not rewritten; and on Claude Code the rewritten entry gets `"type": "stdio"` when it had no `type`. An entry in any other form, or a copy in another config, is left alone; `mureo providers add <id> --dry-run` prints the entry to copy there.

Upgrading the package **by itself does not update the deployed workflow skills** — they are copies, and only an install rewrites them. `pip install -U mureo` (or `pipx upgrade mureo`) therefore leaves them behind, as does the refresh above for a host it does not deploy the bundle to. Re-install them with `mureo setup claude-code --skip-auth` (`mureo setup codex --skip-auth` for Codex); it is safe to re-run and needs no OAuth. `mureo upgrade` closes each run by naming the state of every host skills directory it finds — `up to date`, `stale (<old> installed, <new> shipped)` or `incomplete` — and the configure UI's **Setup** tab flags a stale set on the workflow-skills row with the same command (#728).

The configure UI's **About mureo** tab surfaces the same capability for GUI users: it shows installed versions, checks the index for newer mureo / plugin releases in the background, and offers a one-click "update all" button. That button also upgrades pip itself before the packages (#910); if the pip self-upgrade fails, the failure is logged and the update still runs.

## Rollback Commands

`mureo rollback` lets an operator inspect reversible actions recorded in `STATE.json`. The commands are read-only — executing a rollback still goes through the MCP dispatcher so it re-enters the same policy gate as forward actions.

```bash
# List every state-changing action log entry with the planner's verdict.
mureo rollback list

# Limit to one platform.
mureo rollback list --platform google_ads

# Inspect a specific entry (index as shown by `list`).
mureo rollback show 3

# Point at a non-default STATE.json location.
mureo rollback list --state-file /path/to/STATE.json
```

`list` output:

```
  #  timestamp            platform    status           action
------------------------------------------------------------------------
  0  2026-04-15T10:00:00  google_ads  supported        update_budget
  2  2026-04-13T12:00:00  meta_ads    partial       *  update_status
  3  2026-04-12T08:00:00  google_ads  not_supported    update_budget
```

`*` marks entries with caveats (e.g. "spend during pause is not refundable"); run `mureo rollback show <#>` for the full detail.

`show` emits JSON for scripting:

```json
{
  "index": 0,
  "source_timestamp": "2026-04-15T10:00:00",
  "source_action": "update_budget",
  "platform": "google_ads",
  "status": "supported",
  "operation": "google_ads_budget_update",
  "params": {"budget_id": "222", "amount_micros": 10000000000},
  "caveats": [],
  "notes": ""
}
```

A rollback entry only appears when the agent wrote a `reversible_params` hint at the time of the original action. Operations outside the planner's allow-list, or hints that smuggle unexpected parameter keys, are rejected at plan time — see [architecture.md](architecture.md#defense-in-depth-for-ai-agents) for the threat model.

### Applying a rollback

Execution is not a CLI command — it is the `rollback_apply` MCP tool. The CLI is intentionally read-only; applying a rollback from the CLI would bypass the authentication, rate-limiting, and input-validation gate that every forward action passes through. To apply a rollback, ask the agent to call `rollback_apply` with the index shown by `mureo rollback list`:

```
You: "Roll back action #0."
Agent: rollback_plan_get → previews the reversal.
Agent: rollback_apply({index: 0, confirm: true}) → dispatches.
```

`confirm` must be the literal boolean `true` (truthy non-booleans are refused). On success the executor appends a new log entry tagged `rollback_of=<index>`; a second apply of the same index is refused. `state_file` resolves strictly inside the MCP server's current working directory — `..`-traversal and symlink escape are refused so an attacker-crafted `STATE.json` elsewhere on disk cannot be used as the reversal source.

### Reverting a whole bulk change

A bulk pass wrapped in a batch (`mureo_batch_begin` / `mureo_batch_end`) is planned as one unit by `rollback_plan_get` with `batch_id` instead of `index` — it reports every member, overall and per-platform coverage (`full` / `partial` / `none`), and the reason each member it cannot reverse. That surface is **MCP-only**: `mureo rollback list` / `show` still work entry by entry, and neither the batch tools nor batch planning has a CLI command today. Ask the agent for the batch plan before applying anything; a batch where only some members can be restored will say so there.

## Journal Commands

`mureo journal` reads back the append-only record of **every** MCP tool call — including the ones that were denied, refused or failed, which never reach `action_log`. Read-only: the file is never rewritten by this command (the MCP server rotates it by size — see below). See [`mcp-server.md`](mcp-server.md#journal-journaljsonl) for the record schema and where the file lives.

```bash
mureo journal                          # the last 50 calls, as a plain table
mureo journal --last 200               # a longer tail
mureo journal --failures               # only outcome != ok (denied/refused/failed)
mureo journal --mutations              # only calls classified as mutations
mureo journal --tool meta_ads_campaigns_update
mureo journal --since 2026-09-01       # UTC date, inclusive
mureo journal --json                   # raw records, one JSON object per line
mureo journal --path ./JOURNAL.jsonl   # read a specific file
mureo journal --all                    # include the rotated files, oldest first
mureo journal --verify                 # check the hash chain over all of them
```

The last column reads `reason/rationale`: for a non-`ok` call it is why the call failed, and for a successful one it is the `reason` the agent passed — why the change was made. `--json` carries both in full, under their own keys.

Filters combine, and `--last` applies **after** filtering — `--failures --last 20` means the last 20 failures, not the failures among the last 20 calls. A missing journal is not an error (`no journal at <path>`, exit 0): a workspace where no tool has run yet, or an operator who set `MUREO_DISABLE_JOURNAL=1`, simply has none. Unparseable lines — a half-written final line after a crash — are skipped and counted on stderr rather than failing the read.

**Rotated files (#758 phase 6).** A full journal is renamed to `JOURNAL.<UTC stamp>.jsonl` and a fresh one started. The default view still reads only the live file and notes on stderr how many rotated ones it left out; `--all` reads them too, oldest first, with the filters and `--last` applied to the combined result. `--all` is **bounded**: each rotated file can be as large as the live one was allowed to get, so it reads the last 20 000 lines across the whole set (newest file first) — the same budget `mureo_history_query` spends — and says so on stderr (`(scanned the last 20000 lines; older records not shown)`) when that budget ran out.

**`--verify`** walks the live file and its rotated siblings as one hash chain, prints a line per file (`<name>: <n> records`) and then the verdict — `chain ok`, `chain BROKEN at <file>:<line> (<why>)` (`prev_mismatch` / `hash_mismatch` / `unparseable`), plus a count of `unchained` records written before the chain existed. It **ignores the filter flags** — a chain is a property of the file, not of a selection from it. `--json` prints the report as one object instead. Exit codes: **0** the chain holds, **1** it is broken, **2** there is no journal to check. What the chain cannot prove — a truncated tail — is stated in [`mcp-server.md`](mcp-server.md#the-hash-chain-758-phase-6). If you delete or move a rotated file by hand, expect `prev_mismatch` at line 1 of the oldest file still there: the chain cannot tell a file you pruned from one somebody removed, and mureo never deletes a rotated file itself.

## Repair Commands

`mureo repair` fixes the STATE.json problems mureo can fix **without guessing**. Today that is one: a `platforms` entry filed under a key that names no advertising platform at all — an agent writing snapshots under `acme_ads` when the bridge's provider is `acme_ads_context`, for instance. Both keys then carry the same ad account, and the dashboard reports the spend, conversions and CPA as double-counted.

### What is actually removed, and what is only reported

"mureo cannot resolve this key" is a fact about **the machine running the repair** — which plugin bridges are installed on it right now — not about the entry. The same STATE.json is judged differently on two machines, so unresolvability on its own selects nothing. An entry is offered for removal only when the **document itself** shows it is wrong:

- **it duplicates a key mureo can resolve** holding the same ad account — the record survives under the key the account is really stored under; or
- **it is an empty stub** — no campaigns, no `totals`, no stored periods, no settings of your own and no `not_collected` note. Note that an empty `account_id` does *not* make a stub: an entry that never said which account it describes can still hold every figure a platform has. A **note is not nothing** either: a platform that failed on its very first collection has no figures at all, so the note is the whole entry — and it is the only thing in the document saying why that platform has none. Nothing re-derives it (a later run that succeeds retires it; one that fails again writes a new note about a new attempt), so an entry holding only a note is reported and handed back rather than removed as empty — and the block that refuses to delete it names the note as what would be lost, not figures the entry does not have.

Everything else it finds is **reported and handed back to you**, with the reason under each block:

- **a duplicate whose two keys both name real platforms** — which of two sets of partial figures is true is a question about money that only you can answer. Once you have answered it, `--drop-duplicate` is how you say so (see below);
- **an unresolvable entry that duplicates nothing and carries figures** — it may be the only record of that spend, and the key may belong to a plugin that is simply not installed on this machine. mureo will not delete it on a guess;
- **any entry carrying `conversion_action_types`** — the conversion allow-list you declared by hand with `mureo_state_set_conversion_events`. Every figure in an entry can be re-fetched from the platform; that setting cannot, because nothing on the platform side knows it. mureo refuses to remove such an entry rather than asking you to confirm a loss — a second prompt would be skipped by `--yes`, which is exactly how the whole-machine sweep is run. To remove it anyway: declare those action types on the entry you are keeping, clear them here, then run the command again.

```bash
# Show what mureo would do. Changes nothing — this is the default.
mureo repair platform-key

# Make the change. Asks for confirmation first.
mureo repair platform-key --apply

# Skip the prompt (scripts, or when you have already read the dry run).
mureo repair platform-key --apply --yes

# Narrow it to one key, or point at another workspace's STATE.json.
mureo repair platform-key --key acme_ads
mureo repair platform-key --state-file /path/to/STATE.json

# Remove the half of a duplicate YOU decided is wrong, even though mureo
# can resolve its key. Dry run first, as always.
mureo repair platform-key --key plugin:mureo-acme-bridge --drop-duplicate
mureo repair platform-key --key plugin:mureo-acme-bridge --drop-duplicate --apply

# Survey every client on this machine instead of one workspace.
mureo repair platform-key --all
mureo repair platform-key --all --apply
```

The dry run names the key, the ad account, how many campaigns the entry carries, whether it holds a `totals` rollup, which windows it covers with each window's fetch time, and any `not_collected` note — for the entry being removed **and** for every other entry holding the same ad account, whether or not mureo can resolve those — then states why it can go and exactly what would change:

```
  acme_ads — mureo cannot resolve this key.
    It is not one of mureo's own platform names, no plugin installed here
    registers it, and it is not a plugin:<distribution>:<provider> key.

    Why it can go: the same ad account is stored under acme_ads_context, which
    mureo CAN resolve — so this entry duplicates a record that survives, and
    holds nothing a sync cannot refill.

    This entry holds:
      ad account:  1234567890
      campaigns:   1
      totals:      stored, covering LAST_30_DAYS, fetched 2026-08-01T03:00:00+00:00
      periods:     LAST_30_DAYS (fetched 2026-08-01T03:00:00+00:00)

    The same ad account is also stored under:
      acme_ads_context — mureo CAN resolve this key; it stays.
        campaigns:   1
        totals:      stored, covering LAST_30_DAYS, fetched 2026-08-12T03:00:00+00:00
        periods:     none stored

    Would change: the whole acme_ads entry is removed from STATE.json.
    Would NOT change: no figures are added together, moved or edited, and every
    other platform entry is left exactly as it is.
    Afterwards: the next sync refills acme_ads_context from the platform itself.
```

Nothing is ever merged or summed: two partial entries added together over-count exactly as much as dropping one under-counts. The unresolvable entry is **removed**, and the next sync refills the key the account is really stored under.

**When one run removes two or more entries**, the "would NOT change" line is scoped to the entries outside the plan and the plan is listed, so no block claims the others are untouched:

```
    Would NOT change: no figures are added together, moved or edited. Every
    platform entry other than the 2 this run removes is left exactly as it is.
    This run removes: acme_ads, acme_adz.
```

**When every entry for one ad account is in the plan**, both blocks say so before the confirmation, rather than each describing its own removal in isolation:

```
    The same ad account is also stored under:
      acme_adz — this run removes this entry too.
        ...

    Afterwards: this run removes every entry for ad account 1234567890
    (acme_ads, acme_adz), so STATE.json will hold NO record of that account at all.
    The figures stay in the backup; re-sync the platform under its real
    key once you know what that is.
```

**An entry mureo will not remove** is shown in the same shape, with `Would change: nothing.` and what to do about it:

```
  acme_ads — mureo cannot resolve this key, and will NOT remove it.
    It is not one of mureo's own platform names, no plugin installed here
    registers it, and it is not a plugin:<distribution>:<provider> key.

    Why it stays: it carries conversion_action_types — a conversion allow-list
    you declared by hand. Every figure here can be re-fetched from the platform;
    that setting cannot, because nothing on the platform side knows it. Removing
    the entry would take it with it, so mureo refuses rather than asking you to
    confirm a loss it can avoid.

    This entry holds:
      ad account:  1234567890
      campaigns:   0
      totals:      stored, covering LAST_30_DAYS, fetched 2026-08-13T23:10:00Z
      periods:     none stored
      conversions: 1 conversion_action_type you declared — no sync restores this
                   offsite_conversion.custom.90210

    Would change: nothing.
    Yours to decide: declare those action types on the entry you are keeping,
    clear them here, then run this command again.
```

**An entry that failed to collect** carries a `not_collected` note (#638) and nothing else, and the note is stated among what it holds — it is why that platform shows no figures, and no sync brings it back:

```
    This entry holds:
      ad account:  1234567890
      campaigns:   0
      totals:      none stored
      periods:     none stored
      collection:  FAILED 2026-08-13T04:00:00+00:00 — no sync restores this note
                   the access token expired
```

A note does not make an entry unremovable the way `conversion_action_types` does — an entry that duplicates a key mureo can resolve is still a duplicate. It does change what the block claims: "holds nothing a sync cannot refill" is replaced by *"every figure in it is re-fetchable. The collection note below is not: no sync brings that back, and removing this entry removes it."*

`--apply` backs STATE.json up first, timestamped, and prints the command that restores it:

```
Backed up STATE.json to /path/to/STATE.json.bak.1786664790525084000
If this turns out wrong, put it back with:
  cp "/path/to/STATE.json.bak.1786664790525084000" "/path/to/STATE.json"
```

That backup is the undo. The repair is not recorded in `action_log`: that log records changes made to an *ad platform* and feeds the rollback planner, and a local-file edit has neither a platform operation to name nor one to reverse. With no TTY — an AI agent's shell, a CI runner — `--apply` declines rather than proceeding, so nothing destructive happens where the question could not be asked.

A STATE.json mureo cannot read — bad JSON, or valid JSON that does not satisfy the schema — is reported as an error and repaired not at all, on both paths. The single-workspace run names the file and the reason:

```
Error: mureo cannot read STATE.json: /path/to/STATE.json
       decision record is missing required field 'recorded_at'
       Nothing was changed. This command will not repair a document it cannot
       read in full: writing it back would drop whatever the read skipped.
```

`--all` reports the same reason under `Could not be read` and carries on with the other clients. The repair deliberately refuses a document it can only parse *tolerantly*: writing back a tolerant parse would silently drop whatever that parse skipped, which is a bigger loss than the one you came to fix.

The same finding is flagged on the configure UI's Reports cards, which now name this command.

### When both keys are real: `--drop-duplicate`

One ad account stored under two keys that **both** name real platforms is the case mureo will not decide — and the dashboard does not merely warn about it, it *withholds that client's totals* until it is gone. So the command reports it, names both keys, and prints exactly what to run once you have decided which entry holds the right figures:

```
One ad account (1234567890) is stored under platform keys that
BOTH name real platforms (plugin:mureo-acme-bridge, acme_ads_context), so its spend,
conversions and CPA are counted twice.
What each entry holds:
  plugin:mureo-acme-bridge
    campaigns:   0
    totals:      stored, covering LAST_30_DAYS, fetched 2026-07-07
    periods:     YESTERDAY (fetched 2026-08-17T10:17:42+09:00)
  acme_ads_context
    campaigns:   3
    totals:      none stored
    periods:     YESTERDAY (fetched 2026-08-13); LAST_30_DAYS (fetched 2026-08-13)

mureo does not choose between them: the two entries usually hold different
partial figures, so dropping either under-counts as much as adding them
together over-counts. Decide which entry holds the right figures, then
remove the other by naming it:
  mureo repair platform-key --key <the key to remove> --drop-duplicate
That shows what it would do and changes nothing until you add --apply.
```

**Both entries are described in the block that asks for the decision**, through the same helpers every other block uses, so the decision and its evidence are on one screen. Asking which entry holds the right figures while showing neither entry's figures left an operator with nothing to weigh; naming either key without `--apply` did print the comparison, but nothing said so.

`--drop-duplicate` is **your decision, recorded** — it is not mureo choosing, and it is not a general "delete this platform entry" command:

- it needs `--key`, and removes only that entry. `--key` on its own still just narrows the plan, so scoping a run can never silently delete the entry you meant to keep;
- the document must show the duplicate: another entry has to hold the same ad account. If none does, nothing is removed and the command exits non-zero saying so — a misspelt key deletes nothing;
- an entry carrying `conversion_action_types` is still refused (#617). Naming it does not override that: what you decided is which figures are right, not that a setting no sync restores may be lost;
- everything else is unchanged — dry run by default, the confirmation still asks, and the timestamped backup is still taken before the write.

It is **not accepted with `--all`**. The decision is made by reading one document; a sweep would carry it into every client's STATE.json, including the ones you have never opened. `--all` still reports each such client under *Need your decision*, with the per-client command to run.

### Every client at once: `--all`

A bad key is rarely one directory's problem. It is written by an agent, and an agent that ran against every client on the machine wrote it into every client's STATE.json. `--all` sweeps them all and **leads with the summary**, so you can see how many of how many need work without scrolling:

```
=== mureo repair platform-key --all ===

Surveyed 7 clients.

  Need repair (2 of 7):
    acme (Acme Co) — acme_ads
    beta (Beta Ltd) — acme_ads

  Need your decision (2 of 7):
    epsilon (Epsilon GmbH) [archived] — one ad account under two real platform keys (see below)
    theta (Theta AB) — mureo cannot resolve acme_ads_v2, and will not remove it (see below)

  Clean (2 of 7):
    gamma (Gamma KK)
    zeta (Zeta SA) — no STATE.json yet

  Could not be read (1 of 7):
    delta (Delta Inc) — Failed to parse JSON in STATE.json: /clients/delta/STATE.json
```

The per-client detail follows, in the same shape as the single-workspace run, for every client that has a finding. Then:

- **Dry run is still the default.** `--all` on its own changes nothing.
- **`Need your decision` is its own group, not a footnote under `Clean`.** An ad account stored under two keys that *both* name real platforms is still double-counted; mureo simply will not choose which entry to drop, because the two usually hold different partial figures. The same group holds the entries mureo *can* see are unresolvable but will not remove — one that duplicates nothing and carries figures, or one holding a `conversion_action_types` override. None of those is a repair this command makes, and none of them is clean either, so they are counted separately rather than qualified after an em dash in a line you would skim. A client whose only finding is one of these is **never** counted under `Need repair`: the sweep would not touch it, and `Need repair (N of M)` has to be the number of clients `--apply` will actually change.
- **`--all --apply` asks once**, with the whole list in view — not once per client. A prompt per client teaches you to hold down `y`, which is the opposite of what a confirmation is for. Every repaired client is still backed up individually, and the `cp` that restores it is printed per client.
- **One client failing does not stop the sweep.** An unparseable STATE.json, a lock it cannot take, a permission error — that client is named in the summary and under `Could not be read`, the rest are repaired, and the command exits non-zero so a script notices. A *finding* is not a failure: a dry run that reports work to do exits `0`.
- **`--all` and `--state-file` are refused together.** One says "every client", the other says "this one file".
- **`--all --key <key>` is allowed** and narrows the sweep to that key across every client — the reported incident used one invented key everywhere. A client that does not carry it is simply clean.

Which clients exist comes from the same optional `StateStore` capabilities the configure UI's Reports tab reads (`list_clients()` / `state_store_for_client(slug)` — see [`docs/plugin-authoring.md`](plugin-authoring.md)). A store that declares neither — every OSS install — yields exactly one client, the active workspace, and `--all` reports `Surveyed 1 client.` and repairs it. That count is worth reading: if you run twelve clients and are told one, the client registry is what is broken, not the sweep.

**Archived clients are swept too**, and labelled `[archived]`. Archiving means "stop collecting this client's figures" — a decision about what to fetch next, not a statement that what is already stored is correct. Skipping them would leave the bad key in place to reappear the day the client is restored, on a machine whose operator has no reason to run the sweep again.

## BYOD Commands (Bring Your Own Data)

Analyse your ad-account data locally without OAuth or a developer token. The importer accepts a single XLSX produced by either the mureo Google Ads Script (`scripts/sheet-template/google-ads-script.js`) or a Meta Ads Manager Saved Report. Activated automatically when `~/.mureo/byod/manifest.json` registers a platform — no `--byod` flag exists. Adapter dispatch is by workbook header signature, so no `--google-ads / --meta-ads` flags on `import` are needed. See [`docs/byod.md`](byod.md) for the full walkthrough.

| Command | Description |
|---|---|
| `mureo byod import <file>.xlsx` | Import a Sheet bundle. Aborts if any platform present in the workbook is already imported. |
| `mureo byod import <file>.xlsx --replace` | Overwrite existing BYOD data for any platform present in the bundle. |
| `mureo byod status` | Show per-platform mode (BYOD / Live API / not configured); warns about stale entries from older mureo versions. Live API and "not configured" reflect only whether the built-in credentials file exists; an account configured through a plugin or a per-workspace credential store is not reflected. |
| `mureo byod remove --google-ads` / `--meta-ads` | Remove BYOD data for one platform. |
| `mureo byod clear` | Wipe `~/.mureo/byod/` (prompts for confirmation). |
| `mureo byod clear --yes` | Skip the confirmation prompt. |

### Per-platform routing

The MCP server checks each platform independently at every tool dispatch. With `google_ads` imported but `meta_ads` not, a single `/daily-check` call uses the BYOD CSVs for Google Ads and the live API for Meta Ads. `mureo byod status` shows the active mix.

GA4 and Search Console are **not** part of the BYOD bundle pipeline — they remain on the Live API OAuth path.

### Read-only guarantee

BYOD mode rejects every mutation tool. Methods whose name starts with `create_`, `update_`, `delete_`, `remove_`, `add_`, `send_`, `upload_`, `pause_`, `resume_`, `enable_`, `disable_`, `apply_`, `publish_`, `submit_`, `attach_`, `detach_`, `approve_`, `reject_`, `cancel_`, `set_`, `patch_`, `replace_`, `boost_`, `end_`, `duplicate_`, or `export_` return:

```json
{
  "status": "skipped_in_byod_readonly",
  "operation": "<name>",
  "note": "BYOD mode is analysis-only. This call would have written to a real ad account."
}
```

The agent can analyse and recommend, but never writes.

## Output Format

Authentication check commands output JSON to stdout:

```bash
mureo auth check-google | jq .
```

```json
{
  "developer_token": null,
  "client_id": "123456789.apps.googleusercontent.com",
  "client_secret": "***************wxyz",
  "refresh_token": "***************efgh",
  "login_customer_id": "1234567890",
  "customer_id": "1234567890"
}
```

`developer_token` is `null` unless a legacy token is stored; a stored one is shown masked (`"***************abcd"`).

Secrets are masked, showing only the last 4 characters.

## Ad Platform Operations

Ad platform operations (listing campaigns, creating ads, analyzing performance, etc.) are available through **MCP tools**, not the CLI. AI agents (Claude Code, Cursor, Codex, Gemini) call these tools directly.

See [mcp-server.md](mcp-server.md) for the full tool reference.
