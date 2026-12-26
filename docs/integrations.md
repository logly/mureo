# External Tool Integration Guide

mureo's core value is orchestration — knowing *what* to do, *when*, and *why* across multiple marketing platforms. mureo includes built-in integrations for Google Ads, Meta Ads, and Google Search Console, plus official-MCP platforms it brings in itself: **Amazon Ads** (bridged through mureo) and **TikTok Ads** (hosted connector), and a bundled provider for **ChatGPT Ads** that calls OpenAI's Advertiser API directly. For analytics and CRM data that mureo does not cover directly, you can connect third-party MCP servers alongside mureo in the same client. This guide explains how.

## How It Works

MCP clients (Claude Code, Cursor, Codex, Gemini, Claude Desktop) can connect to multiple MCP servers simultaneously. Each server exposes its own set of tools. When mureo's workflow commands run, the AI agent **discovers all configured platforms at runtime** and adapts its behavior accordingly — calling tools from any connected MCP server in the same session.

### Platform Discovery

Every mureo workflow command follows this pattern:

1. Read STATE.json `platforms` dict to find configured ad platforms
2. Check for built-in data sources (Search Console credentials)
3. Probe for external MCP availability (GA4, CRM) by checking tool namespaces
4. Execute operations across all discovered platforms — no hardcoded assumptions

**Key principle**: No mureo command requires any specific platform. Commands adapt to whatever is configured. At minimum, one ad platform is needed. All additional data sources (Search Console, GA4, CRM) are additive, never blocking.

## GA4 (Google Analytics 4)

### Status: Official MCP — first-class mureo support

Google publishes an official **Analytics MCP** (`analytics-mcp` on PyPI, repo [github.com/googleanalytics/google-analytics-mcp](https://github.com/googleanalytics/google-analytics-mcp)). mureo ships it as an official provider (`ga4-official`), so you don't wire it by hand — add it from `mureo configure` (both the dashboard and the setup wizard list GA4) or with the CLI. It provides **read-only** access to the GA4 Reporting and Admin APIs.

### Configuration

Add the provider with the CLI:

```bash
mureo providers add ga4-official
```

mureo installs the official server via `pipx` (`pipx install analytics-mcp`) and registers it in your MCP client config alongside mureo — no `.mcp.json` hand-editing required. The registered command is the interpreter mureo runs on (`<python>`) with `-I -c` and a one-line program that changes to that interpreter's installation folder and then starts `pipx run --python <python> --spec analytics-mcp analytics-mcp`: the AI host starts the server in the folder it was opened in, and pipx started there runs or imports files it finds in it. To copy the entry into another config, take it from `mureo providers add ga4-official --dry-run`. `mureo configure` walks you through the same step from the dashboard or the setup wizard.

Re-running `mureo configure` lists GA4 on the setup wizard's platform step under every credential backend, including a multi-account one. When the credential store already holds a complete `ga4` section (both the credential file path and the project id; for example one written by a credential provider's `on_oauth_persisted` hook, see #939), the wizard skips the credential-path and project-id inputs and goes straight to the install step. A provider that wrote that section can remove it again in its `on_oauth_disconnected` hook when the operator disconnects the provider (#985).

### What GA4 Data Adds to mureo Workflows

| mureo Command | GA4 Data Value |
|---------------|----------------|
| `/daily-check` | LP conversion rates, bounce rates, session quality — correlate with ad performance |
| `/search-term-cleanup` | LP bounce rates for keyword quality signals |
| `/creative-refresh` | LP engagement metrics (time on page, scroll depth) to inform creative direction |
| `/goal-review` | Website conversion data for holistic goal tracking |
| `/budget-rebalance` | Conversion quality by traffic source to inform allocation decisions |
| `/competitive-scan` | Brand/direct traffic trends — competitor mind share signals |
| `/rescue` | Site-side vs platform-side diagnosis before making ad changes |
| `/tracking-health` | Ads-reported conversions vs GA4 conversions cross-check (>20% divergence flagged) |
| `/weekly-report` | Website-level metrics for holistic cross-platform reporting |
| `/onboard` | Site conversion metric baseline |
| `/sync-state` | Connectivity verification |

### Authentication

The official GA4 MCP authenticates through Google's Application Default Credentials (ADC), read-only.

**From the Google authorization.** When Google was authorized through mureo (`mureo configure`, `mureo auth setup` or `mureo auth upgrade-google`), mureo also requests the `https://www.googleapis.com/auth/analytics.readonly` scope. When Google grants it, mureo writes an `authorized_user` ADC file beside the credential store, named `<store name>-ga4-adc.json` (`credentials-ga4-adc.json` for the default store; owner-only, holding a copy of the Google refresh token because the official MCP cannot read the store) and fills the `ga4` section from it, with the OAuth client's Cloud project number as the project id. `ga4-official` is then credentialed with nothing to enter. Requirements:

- the Google Analytics Data API and the Google Analytics Admin API are enabled on the OAuth client's Cloud project (API quota is attributed to that project);
- the Google account you authorized with has access to the GA4 property;
- the OAuth consent screen lists the `analytics.readonly` scope.

A `ga4` section that points at any other credential file is left alone, and a project id already stored in the derived section is kept (set your own quota project there and a re-authorization will not replace it). Editing the Google client id, client secret or refresh token, or the GA4 project id, on the dashboard re-writes the derived file; pointing `GOOGLE_APPLICATION_CREDENTIALS` at a file of your own removes it. Removing `google_ads` from the dashboard also removes the derived GA4 file and the `ga4` section that points at it; removing `ga4` removes the file. A re-authorization that no longer grants `analytics.readonly`, or whose client id carries no Cloud project number, removes the derived file and its section too. An authorization made before mureo requested this scope lacks it, and so does one where `analytics.readonly` was unticked on Google's consent screen (mureo logs which scopes Google left out): re-authorize once with `mureo auth upgrade-google`, or press **Re-authorize Google** on the configure wizard's GA4 step, which authorizes Google right there and then continues with GA4.

**With a credential file of your own.** The MCP needs two environment variables, stored in the `ga4` section of the credential store. The `mureo configure` wizard (or the dashboard's env-var rows) collects them; both `mureo configure` and `mureo providers add ga4-official` inject the stored values into the provider's MCP entry. When a required value is not stored yet, `mureo providers add` still registers the provider, and prints which names are missing; GA4 data stays unavailable until the provider can authenticate:

- `GOOGLE_APPLICATION_CREDENTIALS` — path to an ADC credential file that can authenticate with the `https://www.googleapis.com/auth/analytics.readonly` scope. It does not have to be a service account: a service-account key, the `authorized_user` file written by `gcloud auth application-default login`, or an `external_account` configuration all work. The identity behind the file must be granted access to the GA4 property.
- `GOOGLE_PROJECT_ID` — the Google Cloud project id. mureo also emits it as `GOOGLE_CLOUD_PROJECT`, the name the upstream README documents.

The GA4 property id is passed per request, not via an environment variable. A credential file of your own is separate from mureo's Google Ads credentials.

## Google Search Console

### Status: Built into mureo

Search Console is built into mureo as a first-party integration. It reuses the same Google OAuth2 credentials as Google Ads -- when Google Ads is connected through mureo's built-in integration, no additional authentication or configuration is required. When it is not (Google Ads connected through a plugin credential provider, or not selected), the Setup wizard collects the Google OAuth credentials on the Search Console step. They are stored in the Google Ads credentials section, so the built-in Google Ads row on the Setup tab also reads configured.

### What It Provides

- **Organic vs paid keyword overlap** -- identify keywords where you rank organically and can reduce paid spend
- **SEO/SEM coordination** -- adjust bidding strategy based on organic ranking changes
- **Search appearance data** -- understand how your pages appear in organic results alongside paid ads
- **Indexing status** -- inspect URLs for indexing issues via the URL Inspection API
- **Sitemap management** -- list and submit sitemaps

### Tools

| Tool | Description |
|------|-------------|
| `search_console_sites_list` | List verified sites |
| `search_console_sites_get` | Get site details |
| `search_console_analytics_query` | Query search analytics data |
| `search_console_analytics_top_queries` | Get top search queries |
| `search_console_analytics_top_pages` | Get top pages by clicks/impressions |
| `search_console_analytics_device_breakdown` | Get performance breakdown by device |
| `search_console_analytics_compare_periods` | Compare search performance across time periods |
| `search_console_sitemaps_list` | List sitemaps for a site |
| `search_console_sitemaps_submit` | Submit a sitemap |
| `search_console_url_inspection_inspect` | Inspect a URL for indexing status |

### Workflow Integration

mureo ships 20 workflow commands; the ones that draw on Search Console data are summarized below. Key use cases:

| Command | Search Console Value |
|---------|---------------------|
| `/daily-check` | Organic ranking drops needing paid coverage |
| `/search-term-cleanup` | Paid/organic keyword overlap matrix — reduce paid spend on strong organic terms |
| `/competitive-scan` | Organic competitive landscape alongside paid auction insights |
| `/creative-refresh` | Top organic queries as ad copy inspiration |
| `/budget-rebalance` | Organic coverage data to inform paid budget allocation |
| `/rescue` | Identify terms better served by organic instead of paid |
| `/goal-review` | Organic metrics for SEO-related goals |
| `/weekly-report` | Organic trend summary (WoW changes) |
| `/monthly-report` | Organic search trend (clicks/impressions/CTR MoM) and paid/organic overlap shifts |
| `/onboard` | Organic baseline establishment |
| `/sync-state` | Site access verification |

## CRM / Marketing Automation (HubSpot, Salesforce)

### Status: Community MCPs available

Community-maintained MCP servers exist for HubSpot and Salesforce. Quality and completeness vary.

### What They Would Add

- **Lead quality tracking** -- connect ad campaigns to downstream lead quality (MQL/SQL rates)
- **LTV data** -- inform `/goal-review` and `/budget-rebalance` with actual customer lifetime value
- **Pipeline attribution** -- map ad spend to revenue pipeline for B2B accounts
- **Audience sync** -- verify that ad targeting audiences match CRM segments

### Configuration Example

```json
{
  "mcpServers": {
    "mureo": {
      "command": "python",
      "args": ["-P", "-m", "mureo.mcp"]
    },
    "hubspot": {
      "command": "npx",
      "args": ["@hubspot/mcp-server"],
      "env": {
        "HUBSPOT_ACCESS_TOKEN": "your-token-here"
      }
    }
  }
}
```

`-P` keeps the folder the host is opened in off the import path; it needs Python 3.11 or later.

> **Note**: The HubSpot package name above is a placeholder. Check the official HubSpot or community MCP documentation for the correct package name and configuration.

## TikTok Ads

### Status: Official MCP — first-class mureo support

TikTok publishes an official **TikTok for Business MCP Server** (a hosted HTTP MCP). mureo ships it as an official provider (`tiktok-ads-official`): `mureo configure` (both the dashboard and the setup wizard list TikTok) and the CLI print the steps to add it. It offers **read + write** across campaign management, reporting, catalogs, creatives, audiences, and Business Center.

mureo points at TikTok's **Progressive Disclosure** endpoint `https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer` — ~40 core tools load up front and the rest are discovered on demand — rather than the ~400-tool full-surface (`tt-ads-mcp-flat`) endpoint, to keep the exposed tool count manageable.

### Configuration

TikTok's MCP supports OAuth **Dynamic Client Registration**, so it can be added directly as a remote HTTP MCP server and authenticated in the browser on first connect — no developer token, API key, or `.mcp.json` hand-editing required:

```bash
claude mcp add --transport http tiktok-ads \
  https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer
```

Then run `/mcp` in Claude Code, select `tiktok-ads`, choose **Authenticate**, and sign in with your **TikTok for Business** account. `mureo configure` and `mureo providers add tiktok-ads-official` do not register it locally; they print the steps to add it as a Claude.ai custom connector instead (requires a paid Claude plan), and the dashboard reflects the connected state. `claude mcp add` above is the manual alternative.

On **Codex**, Codex registers it itself. When `mureo configure` runs for Codex, the setup wizard's TikTok card and the dashboard's TikTok row have a **Connect** button: mureo runs `codex mcp add tiktok-ads --url https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer` (or `codex mcp login <name>` when the endpoint is already registered under some name), Codex opens the TikTok for Business sign-in in your browser, and the row turns to connected once `codex mcp list --json` reports a stored credential. Restart Codex afterwards so it loads the TikTok tools. Pressing the button again reopens the sign-in; a sign-in left unfinished is ended after 10 minutes, and the page stops waiting at the same time and says it could not confirm the sign-in (reload the page if you did finish it). If Codex already has a different server named `tiktok-ads`, mureo leaves it alone and asks you to remove or rename it first; if the `tiktok-ads` server is turned off in Codex, mureo leaves it off and asks you to turn it on in Codex's MCP server settings first.

mureo looks for the `codex` executable on `PATH` and, on macOS, also inside the desktop app (`/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`, or the same path under `~/Applications`), so an install of the desktop app alone works too. The app's bundled location on Windows is not looked up. When no executable is found, the button shows the steps for the Codex app's own screen instead: **Settings → MCP servers → Add server**, name `tiktok-ads`, **Streamable HTTP**, the URL above, save and restart, then **Authenticate** next to `tiktok-ads`. The desktop app, the CLI and the IDE extension share `~/.codex/config.toml`, so a server added in any of them is seen by the others. From a terminal, the same is:

```bash
codex mcp add tiktok-ads \
  --url https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer
```

If that sign-in was interrupted, run `codex mcp login tiktok-ads`.

> **Note**: The official TikTok MCP is in beta; its tool surface may change. On **Claude Desktop**, add it via **Settings → Connectors → Add custom connector** with the URL above.

### Authentication

Interactive browser OAuth via your TikTok for Business account on first connect. mureo never stores or handles a TikTok token — the AI host brokers the sign-in: Claude Code or a Claude.ai custom connector, or Codex itself on Codex. These credentials are separate from your other platform credentials.

## Amazon Ads

### Status: Official MCP — first-class mureo support (mureo-mediated bridge)

Amazon publishes an official **Amazon Ads MCP**. Unlike TikTok's, it is not registered with your AI host: mureo connects to it **on your behalf**, so the request path is

```
Claude  →  local mureo MCP  →  Amazon hosted MCP endpoint
```

Two things follow from that. Your Login with Amazon (LwA) credentials stay in the `amazon_ads` section of `~/.mureo/credentials.json` and **never enter the host's own MCP configuration**; and because mureo is in the path, it can mint and **auto-refresh** the short-lived LwA access token for you (one exchange per dispatch, never a loop). The trade-off is that Amazon's tools are available only while the mureo MCP server is running.

Every Amazon call rides mureo's normal safety layer — audit, throttling, strategy gating, and `action_log` promotion for mutations (`platform=plugin:mureo-amazon-ads-bridge:amazon_ads`) with an observation window.

### Configuration

1. Obtain a Login with Amazon app and Amazon Ads API access: `client_id`, plus (recommended) `refresh_token` + `client_secret`.
2. Enter them in the **Amazon Ads** tab of the **Connection credentials** section of the `mureo configure` dashboard — or set the `AMAZON_ADS_*` environment variables, or edit the `amazon_ads` section of `~/.mureo/credentials.json` by hand.
3. Build the local tool manifest, then restart the MCP server:

```bash
mureo amazon refresh-manifest
```

Amazon's tools then appear under **Amazon's own names** (e.g. `campaign_management-*`, `account_management-*`) — mureo does not remap official-MCP tool names.

> **Note**: Amazon's consent has no loopback callback, so the configure card's **Authorize with Amazon** flow is a guided paste-code one — mureo opens Amazon's consent page and you paste the redirected address back; it then stores both tokens and refreshes the tool list. LwA refresh tokens issued on/after 2026-07-30 expire 365 days after consent; the dashboard nudges you to re-authorize at 335 days.

### Authentication

`client_id` plus **either** `access_token` **or both** of `refresh_token` and `client_secret`. With the pair, mureo mints the access token before the first forwarded call and refreshes it once on expiry, persisting it atomically at `0600`. Full walkthrough, environment-variable table, and caveats: [`amazon-ads.md`](amazon-ads.md).

> **Scope**: mureo's deep per-platform analytics (anomaly baselines, `result_indicator` CV-mismatch, RSA audit) are not available for Amazon yet — tracked in issue #120. Treat Amazon read findings as advisory. Amazon is also not part of BYOD by design.

## ChatGPT Ads

### Status: Bundled provider — read + write (mureo calls the API directly)

ChatGPT Ads is read and changed through OpenAI's **Advertiser API** by a provider that ships inside mureo. There is no separate MCP server to register: mureo calls the API itself, so the request path is

```
Claude  →  local mureo MCP  →  https://api.ads.openai.com/v1
```

The Ads API key stays in the `chatgpt_ads` section of `~/.mureo/credentials.json` and never enters the host's MCP configuration. Every call rides mureo's plugin safety layer (audit trail, per-tool throttle, and for changes an `action_log` entry with a reversal and the STRATEGY.md caps on the amounts each tool declares; see `docs/chatgpt-ads.md` for which caps read which amounts). Ten read tools cover the ad account, its spending limits, campaigns, ad groups, ads, insights and the change history; eleven change tools pause and activate, rename, reschedule, and set budgets, bids and the account daily spending limit. Further tools create campaigns, ad groups and ads (always paused, with an idempotency key) and archive them, upload images, preview ads and search locations; creates, archives and uploads are recorded without a reversal. Further tools create custom audiences and add or remove their members from a local file (emails and phone numbers are hashed on the machine, never passed as arguments), set up pixels and conversion events, and report conversions; audience, pixel and event creates and membership changes are recorded without a reversal. The STATE.json platform key is `plugin:mureo-chatgpt-ads:chatgpt_ads`.

### Configuration

1. Create an Ads API key on the Settings page in Ads Manager, for your own ad account. One key reads one ad account.
2. Paste it on the **ChatGPT Ads** card of `mureo configure` (the **ChatGPT Ads** tab of the dashboard's **Connection credentials** section), or set `CHATGPT_ADS_API_KEY`.
3. The `chatgpt_ads_*` tools are listed by default, with or without a key, and the key is read on each call, so saving it needs no server restart. `MUREO_DISABLE_CHATGPT_ADS=1` leaves the tools out.

### Authentication

One field, `api_key` (secret, required), sent as a bearer token. A missing key is reported as `auth_error` with `auth_cause: no_credentials`, a rejected one (401, or a 403 that is not a feature gate) as `token_invalid`. Full walkthrough, units, data freshness, limits and the points not yet exercised against a live account: [`chatgpt-ads.md`](chatgpt-ads.md).

> **Scope**: mureo's deep per-platform analytics (anomaly baselines, `result_indicator` CV-mismatch, RSA audit) do not exist for ChatGPT Ads. Treat its findings as advisory. ChatGPT Ads is not part of BYOD.

## Future Platforms

The following platforms are planned for integration as their official or community MCP servers mature:

| Platform | Status | Expected Value |
|----------|--------|----------------|
| LinkedIn Ads | Planned | B2B audience targeting coordination, ABM campaign alignment |
| Microsoft Ads | Planned | Search campaign coordination alongside Google Ads |

**Pattern**: As official MCPs become available from these platforms, add them to your `.mcp.json` alongside mureo. mureo's workflow commands will incorporate the additional data opportunistically -- no code changes required.

## Best Practices

### Start with mureo alone

You do not need any external MCP to use mureo effectively. The workflow commands work fully with Google Ads and Meta Ads data alone. Add external MCPs only when you need the additional data.

### One server per platform

Each MCP server should cover one platform. Do not try to combine multiple platforms into a single custom MCP server. The MCP protocol is designed for multiple specialized servers working together.

### Credential isolation

Each MCP server manages its own credentials independently. mureo credentials (`~/.mureo/credentials.json`) are never shared with other MCP servers.

### Validate before trusting

When an external MCP returns data, the AI agent should cross-reference it with mureo's own data where possible. For example, compare GA4 conversion counts with Google Ads conversion counts to identify tracking discrepancies.
