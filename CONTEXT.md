# CONTEXT.md

Instructions for AI agents that **use** mureo as a tool to operate marketing accounts.

## What is mureo?

mureo is a local-first control plane for AI ad ops. It sits on top of the official
ad-platform MCPs (Meta Ads MCP, Google Ads MCP, etc.), and gives the AI a strategy
to enforce and an auditable decision log to review later. It provides MCP tools,
CLI commands, and workflow commands to manage marketing operations across multiple
platforms. All outputs are structured JSON — designed for machine consumption.

**Supported platforms (built-in):**
- Google Ads
- Meta Ads
- Google Search Console
- ChatGPT Ads (bundled provider)
- Amazon Ads (bundled bridge to Amazon's official MCP server)

**Companion data sources (external MCP):**
- GA4 (via Google's official MCP)
- CRM systems (via third-party MCP)

## Security Rules

**Read these before calling any tool.**

1. **Always confirm before writing.** Any tool that creates, updates, or deletes
   an entity (campaigns, ads, keywords, budgets) modifies a live account.
   Confirm the action with the user before calling write tools.

2. **Budget changes require extra caution.** A budget increase takes effect immediately
   and cannot be undone retroactively. Double-check amounts and currency units
   (Google Ads budget tools take `amount` in currency units, or `amount_micros`; Google Ads bids such as `cpc_bid_micros` are micros; Meta Ads uses the currency's minor unit: cents for USD, yen for JPY).

3. **Pause before delete.** Prefer pausing campaigns/ads over deleting them.
   Deleted entities cannot be restored.

4. **Validate IDs.** Google Ads `customer_id` is a 10-digit numeric string (no hyphens).
   Meta Ads `account_id`: use the `act_` form (a bare numeric id is prefixed).

5. **Respect learning periods.** Smart Bidding campaigns have a learning period.
   Avoid changing bidding strategy, target CPA, or budget during learning.

## Platform Discovery

Before executing any workflow, discover which platforms and data sources are available:

1. Read STATE.json `platforms` dict to find configured ad platforms
2. Read STRATEGY.md `Data Sources` section for additional data sources
3. Check tool namespace availability for external MCPs (GA4, CRM)
4. Scope operations to only the configured/available platforms

**Never hardcode platform assumptions.** Iterate over discovered platforms instead.

**Account IDs are optional in tool calls.** When `customer_id` (Google Ads) or `account_id` (Meta Ads) is omitted, mureo automatically loads it from `~/.mureo/credentials.json`. Run `mureo auth status` to see which accounts the built-in credentials hold; an account configured through a plugin's own tool family is not listed there (a successful read with that tool family is the check).

## Using mureo via MCP

Add to your MCP client configuration:

```json
{
  "mcpServers": {
    "mureo": {
      "type": "stdio",
      "command": "/absolute/path/to/python",
      "args": ["-P", "-m", "mureo.mcp"]
    }
  }
}
```

Set `command` to the absolute path of the Python interpreter mureo is installed in; a bare `python` may resolve to an interpreter without mureo. `-P` keeps the folder the host is opened in off the import path; it needs Python 3.11 or later.

The MCP server exposes tools for Google Ads, Meta Ads, Search Console, and ChatGPT Ads, and (when the bridge is configured) Amazon Ads.

### Google Ads Tools (prefix: `google_ads_`)

Tools covering campaigns, ad groups, ads, keywords, budget, accounts, search terms,
extensions, conversions, targeting, analysis, B2B, creative, monitoring, capture, and assets.

See `skills/_mureo-google-ads/SKILL.md` for the full tool reference.

### Meta Ads Tools (prefix: `meta_ads_`)

Tools covering campaigns, ad sets, ads, insights, analysis, audiences, pixels,
conversions API, creatives, images, catalogs, lead ads, videos, split tests, ad rules,
page posts, and Instagram.

See `skills/_mureo-meta-ads/SKILL.md` for the full tool reference.

### Amazon Ads Tools (official MCP, bridged — Amazon's own names)

When the Amazon bridge is configured, Amazon's tools appear under their own
hyphenated namespaces (`campaign_management-*`, `account_management-*`,
`reporting-*`, `amc-*`, ...) rather than a `mureo` prefix.

See `skills/_mureo-amazon-ads/SKILL.md` for the tool surface and calling
requirements, and `docs/amazon-ads.md` for the setup.

### ChatGPT Ads Tools (prefix: `chatgpt_ads_`)

Bundled provider over OpenAI's Advertiser API, authenticated with one Ads API key per ad
account. Tools covering the account and its spend limits, campaigns, ad groups, ads,
insights, change history, image upload, ad preview, location search, custom audiences,
pixels, conversion events, and conversion reports.

See `skills/_mureo-chatgpt-ads/SKILL.md` for the tool surface and `docs/chatgpt-ads.md`
for the setup.

### Search Console Tools (prefix: `search_console_`)

Tools covering site management, search analytics, URL inspection, sitemaps, and indexing.

See `docs/integrations.md` (Search Console section) for the full tool reference.

## Setup

```bash
# Claude Code users (recommended — does everything in one command)
mureo setup claude-code

# Cursor users (MCP only)
mureo setup cursor

# OpenAI Codex CLI users (MCP + credential guard + workflow/shared skills)
mureo setup codex

# Gemini CLI users (extension manifest + MCP)
mureo setup gemini

# Authentication only (terminal prompts)
mureo auth setup

# Browser-based setup UI (no terminal input — OAuth, credentials, providers, host setup)
mureo configure
```

## Using mureo via CLI

```bash
mureo auth status          # Check authentication status
mureo auth check-google    # Verify Google Ads credentials
mureo auth check-meta      # Verify Meta Ads credentials
```

Ad platform operations are available through MCP tools, not the CLI.

## Output Format

All tools and CLI commands return structured JSON. Example:

```json
{
  "campaigns": [
    {
      "campaign_id": "123456789",
      "campaign_name": "Brand Campaign",
      "status": "ENABLED",
      "bidding_strategy_type": "TARGET_CPA",
      "budget_amount_micros": 50000000
    }
  ]
}
```

## Strategy Context (STRATEGY.md / STATE.json)

mureo uses file-based context instead of a database.

### STRATEGY.md

A Markdown file containing strategic context for the marketing account.
Sections correspond to context types:

```markdown
## Persona
B2B SaaS decision makers, IT managers at mid-size companies.

## USP
Only platform that integrates ad operations with AI agents.

## Target Audience
Companies with 50-500 employees running Google Ads campaigns.

## Brand Voice
Professional but approachable. Data-driven recommendations.

## Market Context
Competitive market with rising CPCs in SaaS vertical.

## Operation Mode
EFFICIENCY_STABILIZE

## Data Sources
- Google Ads: customer_id 1234567890
- Meta Ads: account_id act_123456
- Search Console: example.com
- GA4: available via external MCP

## Goal: CPA < 5,000
- Target: 5000
- Deadline: 2026-06-30
- Current: 5200
- Platform: Google Ads, Meta Ads
- Priority: P0
```

Use `mureo.context.strategy` to parse and write STRATEGY.md programmatically.

### STATE.json

A JSON file tracking campaign state snapshots across platforms:

```json
{
  "version": "2",
  "last_synced_at": "2026-03-29T10:00:00Z",
  "platforms": {
    "google_ads": {
      "customer_id": "1234567890",
      "campaigns": [...]
    },
    "meta_ads": {
      "account_id": "act_123456",
      "campaigns": [...]
    }
  },
  "action_log": [
    {
      "timestamp": "2026-04-01T10:30:00+09:00",
      "action": "Added 15 negative keywords",
      "platform": "google_ads",
      "campaign_id": "12345",
      "command": "/search-term-cleanup",
      "summary": "Excluded informational queries",
      "metrics_at_action": {"cpa": 5200, "conversions": 45, "clicks": 1200},
      "observation_due": "2026-04-15"
    },
    {
      "timestamp": "2026-04-02T09:00:00+09:00",
      "action": "Raised daily budget",
      "platform": "google_ads",
      "campaign_id": "12345",
      "reversible_params": {
        "operation": "google_ads_budget_update",
        "params": {"budget_id": "B1", "amount_micros": 5000000000}
      }
    },
    {
      "timestamp": "2026-04-02T15:00:00+09:00",
      "action": "google_ads_budget_update",
      "platform": "google_ads",
      "campaign_id": "12345",
      "summary": "Rolled back #1: Raised daily budget",
      "rollback_of": 1
    }
  ]
}
```

The `metrics_at_action` and `observation_due` fields enable evidence-based outcome evaluation. See `skills/_mureo-learning/SKILL.md` for the decision framework. The `skills/_mureo-pro-diagnosis/SKILL.md` file contains learned diagnostic insights that grow with use — the agent saves marketing knowledge here when users provide corrections or new insights during operations.

`reversible_params` is an optional, agent-authored hint describing how to reverse the action. Its `operation` must be in the rollback planner's allow-list (`mureo/rollback/planner.py`); destructive verbs (`_delete`, `_remove`, etc.) and unexpected parameter keys are refused. `rollback_of` is set by the rollback executor and points at the index of the entry that was reversed — a later entry with this field constitutes an append-only audit trail and causes a second apply against the same index to be refused. See `docs/mcp-server.md` for the `rollback_plan_get` / `rollback_apply` MCP tools.

Use `mureo.context.state` to parse and write STATE.json programmatically.

## Common Workflows

### 1. Cross-Platform Health Check

```
1. Discover platforms from STATE.json
2. For each platform: run health check / performance analysis
3. If Search Console available: check organic search pulse
4. If GA4 available: correlate on-site behavior
5. Compare metrics across platforms
```

### 2. Search Term & Keyword Hygiene

```
1. For each platform with search term data: review search terms
2. If Search Console available: cross-reference paid vs organic keywords
3. Identify overlap (organic coverage → reduce paid spend)
4. Confirm suggestions with user
5. Execute approved changes on each platform
```

### 3. Multi-Source Diagnosis

```
1. Run platform-specific diagnostics on each configured platform
2. If GA4 available: check if issue is platform-side or site-side
3. If Search Console available: check organic performance context
4. Synthesize cross-platform and cross-source findings
```

### 4. Cross-Platform Reporting

```
1. Gather performance data from all platforms
2. If GA4 available: include website-level metrics
3. If Search Console available: include organic trends
4. Compare efficiency across platforms
5. Present unified Goal progress view
```
