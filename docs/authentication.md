# Authentication Guide

## Recommended Setup

For most users, the one-command setup is the easiest way to get started:

```bash
# Claude Code users (authentication + MCP + commands + skills + credential guard)
mureo setup claude-code

# Cursor users (authentication + MCP only)
mureo setup cursor

# OpenAI Codex CLI users (MCP + credential guard + workflow skills + shared skills)
mureo setup codex

# Gemini CLI users (extension manifest + MCP)
mureo setup gemini

# CLI-only users (authentication only, terminal prompts)
mureo auth setup

# Browser configuration UI — localhost, no terminal input needed
# (supersedes the removed `mureo auth setup --web`)
mureo configure
```

### `--skip-auth` and non-interactive invocation

Every `mureo setup …` subcommand accepts `--skip-auth`, which installs the MCP config, credential guard, and (where supported) command/skill files without running OAuth. Useful for the double-click installer flow where authentication is handled later via `/onboard` in Claude Code, `$onboard` in Codex, or `mureo auth setup` in a real terminal.

When `mureo setup …` is invoked from an AI agent's subprocess (Claude Code's Bash tool, Codex, etc.) that has no controlling TTY, `--skip-auth` is implied automatically so the command cannot hang on a `typer.confirm` prompt. A banner in stdout tells the operator to finish authentication in `Terminal.app` afterwards.

Each subcommand also exposes explicit `--google-ads/--no-google-ads` and `--meta-ads/--no-meta-ads` flags, so you can specify exactly which platforms to configure without any prompt. Passing them alongside `--skip-auth` (or under a non-TTY) emits a warning and is ignored.

### `mureo configure` — browser configuration UI

> `mureo auth setup --web` was **removed**; its browser credential flow is now part of the unified `mureo configure` UI.

Prefer `mureo configure` when you were pointed to mureo by an AI agent that cannot safely receive terminal input, or you simply want a GUI. It starts a short-lived HTTP server on a random localhost port, opens your browser at it, and — beyond Google Ads / Meta Ads / GA4 credential entry via HTML forms and standard OAuth redirects (every field deep-linked to the right console), plus an **Amazon Ads** tab in the dashboard's *Connection credentials* section whose **Authorize with Amazon** flow obtains the LwA tokens (Amazon's consent has no loopback callback, so it is a guided paste-code flow: mureo opens the consent page and you paste the redirected address back; see [amazon-ads.md](amazon-ads.md)) and a **ChatGPT Ads** tab where you paste an Ads API key (see [chatgpt-ads.md](chatgpt-ads.md)) — also lets you pick the Claude host, run basic setup (MCP server + credential-guard hook + skills), add the official MCP providers, switch each platform between mureo-native and the official MCP, and scaffold Demo/BYOD. Flags: `--no-browser`, `--timeout-seconds N` (idle shutdown, default 600). The same security hardening (CSRF rotation, OAuth `state` re-validation, DNS-rebinding guard, localhost-pinned redirect verification, generic error surface, POST size cap, CSP) applies — see `SECURITY.md`.

The auth step reuses what is already on disk: with a saved Google refresh token (Google Ads and Search Console share one) the Google authorization step is skipped and the UI says so, offering a **Re-authorize Google** button for when you do want to mint a new token. When GA4 is selected and the saved authorization lacks GA4 read-only, the GA4 step offers the same button: the Google step comes in at that point, and when the new authorization carries the scope the GA4 step is filled from it (see [integrations.md](integrations.md)). On Google's consent screen, Search Console and GA4 read-only may be left unticked (mureo logs which scopes Google left out), but the authorization fails when the Google Ads scope is unticked, since the stored token exists for it.

**When something fails in the UI**, the on-screen message is deliberately generic (an error surface must not echo token material). The cause is in the configure log — `~/.mureo/logs/configure.log`, printed on startup and written on every platform — including the ones that are otherwise invisible: a Meta token refresh that failed or could not be persisted, an account listing that was rejected, a `credentials.json` that would not parse. Raise the detail with `MUREO_LOG_LEVEL=DEBUG mureo configure`. No log line at any level carries a token, secret or credential value. See [cli.md — Configure log](cli.md#configure-log).

## How Credentials Work

mureo loads credentials from `~/.mureo/credentials.json`, falling back to environment variables if the file is missing or incomplete.

## credentials.json Format

Create `~/.mureo/credentials.json` with the following structure:

```json
{
  "google_ads": {
    "client_id": "YOUR_OAUTH_CLIENT_ID",
    "client_secret": "YOUR_OAUTH_CLIENT_SECRET",
    "refresh_token": "YOUR_REFRESH_TOKEN",
    "login_customer_id": "1234567890",
    "developer_token": "OPTIONAL_LEGACY_TOKEN"
  },
  "meta_ads": {
    "access_token": "YOUR_ACCESS_TOKEN",
    "app_id": "YOUR_APP_ID",
    "app_secret": "YOUR_APP_SECRET"
  }
}
```

`developer_token` is optional (legacy): Google stopped issuing developer tokens on 2026-09-09; sent if present, ignored by the API — and a future major version of the API is to reject it.

You can include only the platforms you use. For example, if you only use Google Ads, the `meta_ads` section can be omitted.

### Google Ads Fields

| Field | Required | Description |
|-------|----------|-------------|
| `developer_token` | No | Legacy. Google stopped issuing developer tokens on 2026-09-09; sent if present, ignored by the API. |
| `client_id` | Yes | OAuth 2.0 client ID |
| `client_secret` | Yes | OAuth 2.0 client secret |
| `refresh_token` | Yes | OAuth 2.0 refresh token |
| `login_customer_id` | No | Manager account ID (MCC). If omitted, the target `customer_id` is used as fallback. |

### Meta Ads Fields

| Field | Required | Description |
|-------|----------|-------------|
| `access_token` | Yes | Meta Graph API access token (User or System User token) |
| `app_id` | No | Meta App ID |
| `app_secret` | No | Meta App Secret |

## Environment Variable Fallback

If `~/.mureo/credentials.json` is missing or lacks the required fields, mureo falls back to environment variables.

### Google Ads

| Variable | Required | Description |
|----------|----------|-------------|
| `GOOGLE_ADS_DEVELOPER_TOKEN` | No | Legacy. Google stopped issuing developer tokens on 2026-09-09; sent if present, ignored by the API. |
| `GOOGLE_ADS_CLIENT_ID` | Yes | OAuth 2.0 client ID |
| `GOOGLE_ADS_CLIENT_SECRET` | Yes | OAuth 2.0 client secret |
| `GOOGLE_ADS_REFRESH_TOKEN` | Yes | OAuth 2.0 refresh token |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | No | Manager account (MCC) customer ID |
| `GOOGLE_ADS_CUSTOMER_ID` | No | Target `customer_id`. If omitted, `GOOGLE_ADS_LOGIN_CUSTOMER_ID` is used. |

### Meta Ads

| Variable | Required | Description |
|----------|----------|-------------|
| `META_ADS_ACCESS_TOKEN` | Yes | Graph API access token |
| `META_ADS_APP_ID` | No | Meta App ID |
| `META_ADS_APP_SECRET` | No | Meta App Secret |
| `META_ADS_TOKEN_OBTAINED_AT` | No | When the token was obtained (ISO 8601), used by [auto-refresh](#meta-ads-token-auto-refresh) |

### Amazon Ads

| Variable | Required | Description |
|----------|----------|-------------|
| `AMAZON_ADS_CLIENT_ID` | Yes | Login with Amazon (LwA) application client ID |
| `AMAZON_ADS_REFRESH_TOKEN` | Conditional | LwA refresh token — with the client secret, mureo mints and refreshes access tokens for you |
| `AMAZON_ADS_CLIENT_SECRET` | Conditional | LwA application client secret |
| `AMAZON_ADS_ACCESS_TOKEN` | Conditional | LwA access token (expires in ~60 min) |
| `AMAZON_ADS_REGION` | No | `na` / `eu` / `fe` (default `na`) |
| `AMAZON_ADS_ACCOUNT_MODE` | No | `dynamic` / `fixed` (default `dynamic`) |
| `AMAZON_ADS_PROFILE_ID` | No | Fixed account mode only |
| `AMAZON_ADS_ACCOUNT_ID` | No | Fixed account mode only |
| `AMAZON_ADS_MANAGER_ACCOUNT_ID` | No | Fixed account mode only |

"Conditional" means the client ID plus **either** `AMAZON_ADS_ACCESS_TOKEN` **or both** of `AMAZON_ADS_REFRESH_TOKEN` and `AMAZON_ADS_CLIENT_SECRET`. See [amazon-ads.md](amazon-ads.md).

A multi-account backend (a credential store declaring `multi_account_auth`) does not read the `AMAZON_ADS_*` variables; see [amazon-ads.md](amazon-ads.md#3-alternative-environment-variables).

### ChatGPT Ads

| Variable | Required | Description |
|----------|----------|-------------|
| `CHATGPT_ADS_API_KEY` | Yes, when no key is stored | Advertiser API key for your own ad account, created on the Settings page in Ads Manager. One key reads one ad account |

The stored form is the `chatgpt_ads` section of `~/.mureo/credentials.json` with one field, `api_key`, written by the **ChatGPT Ads** card of `mureo configure`. A blank value counts as absent. `OPENAI_API_KEY` is never read for ChatGPT Ads. See [chatgpt-ads.md](chatgpt-ads.md).

A multi-account backend (a credential store declaring `multi_account_auth`) does not read `CHATGPT_ADS_API_KEY`; see [chatgpt-ads.md](chatgpt-ads.md#environment-variable).

**Resolution order**: credentials.json takes priority. Environment variables are only checked if the corresponding section in credentials.json is missing or incomplete.

## What You Create by Hand

Two things, and only two, are created by hand in a platform console:

- **Google** — an **OAuth client**, which gives you a `client_id` and a `client_secret`.
- **Meta** — an **app**, which gives you an `app_id` and an `app_secret`.

Everything else is obtained for you:

- **`refresh_token` (Google) and the access token (Meta's Long-Lived Token) are obtained by mureo.** Enter the pair above in the `mureo configure` browser UI, or in `mureo auth setup`, and mureo runs the consent flow and stores the result with the right scopes. (`mureo auth setup` takes the Google **Client ID** / **Client Secret** and the Meta **App ID** / **App Secret** as its inputs — `auth_setup.py`.)
- **`developer_token` (Google) is no longer needed.** Google stopped issuing developer tokens on 2026-09-09; mureo sends one if it is stored, the API ignores it, and a future major version of the API is to reject it.
- **`login_customer_id` (Google)** only applies when you reach the account through a manager account (MCC).
- On the ad-platform side, what Google Ads requires is that **the Google account you consent with has access to the target ad account**. A Google Ads manager account (MCC) is not required.

One thing the OAuth client does **not** give you: **on the Google side, creating the OAuth client is not enough to touch a production ad account. The Cloud project needs an access level, and that is a separate application.** Enabling the API grants **Test** access, which reaches test accounts only. Production accounts need at least **Explorer**, which you apply for from the Google Ads API **Overview** page and which does not require brand verification — see [Access levels](#access-levels) below.

## Obtaining Google Ads Credentials

### 1. Google Ads API access (Google Cloud Console)

1. Go to the [Google Cloud Console](https://console.cloud.google.com/) and create a new project (or select an existing one).
2. Enable the **Google Ads API** under **APIs & Services > Library**. Enabling it grants the project **Test** access.
3. On the Google Ads API **Overview** page, apply for the access level you actually need — see the table below. No Google Ads manager account is required.
4. The access level belongs to **this project** -- every OAuth client you create in it inherits the project's access level. Since the 2026-09 migration it is a property of the Cloud project that issued the OAuth credentials, not of a developer token.

Applying for and managing API access happens on the Google Ads API **Overview** page in the **Google Cloud Console**. The API Center page of a Google Ads manager account no longer processes access applications; you can still open it to look up your historical developer details, and Google says it will completely sunset in the future ([Developer token — A new API access management experience](https://developers.google.com/google-ads/api/docs/get-started/dev-token#new-api-access-management)).

#### Access levels

| Level | Production accounts | Daily operations limit | How you reach it |
|---|---|---|---|
| **Test** | No — test accounts only | 15,000 | Granted automatically the moment you enable the Google Ads API |
| **Explorer** | **Yes** | **2,880** production / 15,000 test | Apply from the Google Ads API **Overview** page. **Brand verification is not required** |
| **Basic** | Yes | 15,000 (production and test) | **Brand verification of the Cloud project is a prerequisite**; then apply from the **Overview** page |
| **Standard** | Yes | Unlimited | **Brand verification of the Cloud project is a prerequisite**, plus a manual audit — you have to demonstrate compliance with the Required Minimum Functionality |

**Explorer is where most people should start.** It lets the project make Google Ads API requests against both test accounts and production accounts, and Google describes it as sufficient for most developers to get started with the API and build basic automation. It does restrict account creation, user management, planning tools and billing services. For **Basic**, brand verification of the Cloud project comes first; Google may then upgrade the project automatically once you submit the application. A new **Standard** application needs brand verification too, on top of the manual audit ([Developer token — Brand verification is required for Basic and Standard access](https://developers.google.com/google-ads/api/docs/get-started/dev-token#brand-verification)).

**Free Trial and suspended billing.** Google lists as a known issue that Explorer and Basic applications are rejected when the Cloud project is on the Google Cloud Free Trial program or its billing account is suspended or disabled, even after brand verification; as of 2026-10 Google says it has identified the root cause and is working on a fix. Google's workarounds are to upgrade the project to a paid tier, to remove billing from the project (which turns off every other paid Google Cloud service running in it), or to apply from a different project ([Developer token — Known issues](https://developers.google.com/google-ads/api/docs/get-started/dev-token#known-issues)).

Official references:
[Access levels](https://developers.google.com/google-ads/api/docs/access-levels),
[API policy — access levels](https://developers.google.com/google-ads/api/docs/api-policy/access-levels),
[Developer token](https://developers.google.com/google-ads/api/docs/get-started/dev-token).

### 2. OAuth 2.0 Client ID and Secret

1. In the **same project**, navigate to **Google Auth Platform > Clients** ([Google Cloud Help — Manage OAuth Clients](https://support.google.com/cloud/answer/15549257)).
2. Click **Create client**.
3. Select **Desktop app** as the application type.
4. Copy the **Client ID** and **Client Secret**.

> **Leave the publishing status on "Testing" and the refresh token expires in 7 days.**
> A refresh token issued by a Google Cloud project whose OAuth consent screen is
> configured for the **External** user type and whose publishing status is **Testing**
> expires in **7 days** — unless the scopes being requested are a subset of name,
> email address and user profile. mureo requests
> `https://www.googleapis.com/auth/adwords`, which is **not** in that exempt subset,
> so a project left on Testing needs re-authentication every 7 days. This is the
> usual cause of "it worked for a while and then the API stopped going through".
> For production use, set the publishing status to **In production**. The 7-day
> limit does not apply to the **Internal** user type. Official reference:
> [Using OAuth 2.0 to Access Google APIs](https://developers.google.com/identity/protocols/oauth2).

> **Refresh tokens are capped at 100 per Google account per OAuth client.**
> The limit is currently **100** refresh tokens per OAuth 2.0 client ID per Google
> account. When the limit is reached, creating a new refresh token **invalidates the
> oldest one without warning**. Re-authenticating through `mureo auth setup` /
> `mureo configure` mints a new refresh token each time, so repeated re-authentication
> consumes this budget. Official reference:
> [Using OAuth 2.0 to Access Google APIs](https://developers.google.com/identity/protocols/oauth2).

### 3. Refresh Token

Use the `google-auth-oauthlib` library to obtain a refresh token:

```python
from google_auth_oauthlib.flow import InstalledAppFlow

flow = InstalledAppFlow.from_client_config(
    {
        "installed": {
            "client_id": "YOUR_CLIENT_ID",
            "client_secret": "YOUR_CLIENT_SECRET",
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    },
    scopes=["https://www.googleapis.com/auth/adwords"],
)
flow.run_local_server(port=8080)
print("Refresh token:", flow.credentials.refresh_token)
```

Alternatively, use the [Google OAuth Playground](https://developers.google.com/oauthplayground/) with the `https://www.googleapis.com/auth/adwords` scope.

> **Scope matters.** The refresh token *must* carry the Google Ads scope `https://www.googleapis.com/auth/adwords`. Reusing a refresh token minted for a different scope makes Google Ads API calls fail at runtime with `ACCESS_TOKEN_SCOPE_INSUFFICIENT`. `mureo configure` / `mureo auth setup` request this scope (plus Search Console and GA4 read-only, `analytics.readonly`) automatically — prefer them over hand-minted tokens. Official reference: [Google Ads API — OAuth 2.0 scopes](https://developers.google.com/google-ads/api/docs/oauth/overview).

### Existing users (migrating from a developer token)

Google migrated the access level of every Cloud project that made API calls with an approved developer token in the 90 days before 2026-09-09. To confirm your setup:

1. Open the project's **Google Ads API > Overview** page and check the access level shown there.
2. Confirm the developers who work on the integration hold **owner** or **editor** IAM roles on the project.
3. Leave the old `developer_token` in credentials.json or delete it -- mureo no longer needs it.

Basic access applications that were still pending at the migration were all closed. If yours was one of them, apply again from the **Overview** page.

## Obtaining Meta Ads Credentials

### App Review — when it is needed, and when it is not

**Running your own ad accounts needs no App Review.** While the app is in
**development mode**, `ads_management`, `ads_read`, the `pages_*` scopes and
`leads_retrieval` are offered on the consent screen to any user who holds an
**admin**, **developer** or **tester** role on that app. So if what you are doing
is operating your own (your company's) ad accounts with your own app, there is
nothing to submit for review.

Meta's access levels are drawn by role. Every Business app is automatically
approved for **Standard Access** to all permissions, and Standard Access
permissions can only be requested from people who hold a role on the app; per
Access Levels, an app used only by people with a role on it needs nothing more.
**Advanced Access** is what you need when the app is to be used by people who
hold **no role on it**: it is approved per permission through App Review, and
it requires **Business Verification**
([Access Levels](https://developers.facebook.com/docs/graph-api/overview/access-levels/)).

**Meta's own pages disagree about Live mode.**
[App Modes](https://developers.facebook.com/docs/development/build-and-test/app-modes/) says an app in Live mode
can request only permissions approved through App Review, with consumer apps as
the exception that relies on access levels; Access Levels states that it applies
to apps created with an App Type. Before switching the app to Live, check the
access level of each permission under **App Review > Permissions and Features**
in your app's dashboard ([Access Levels](https://developers.facebook.com/docs/graph-api/overview/access-levels/)).

References:
[App Roles](https://developers.facebook.com/docs/development/build-and-test/app-roles),
[Permissions Reference](https://developers.facebook.com/docs/permissions/),
[Access Levels](https://developers.facebook.com/docs/graph-api/overview/access-levels/).

**"No App Review needed" is about permissions, not about everything.** The app's
mode also decides two things described further down this page, so the practical
split is:

| App mode | App Review | localhost OAuth (browser login) | Creating ad creatives | Credential to use |
|---|---|---|---|---|
| **Development** | Not needed | **Works** | **Blocked** — error subcode 1885183 | Long-Lived Token from the browser OAuth flow |
| **Live** | Role holders: usable at Standard Access per Access Levels; App Modes says otherwise — check your app. Users with no role: Advanced Access — App Review + Business Verification | **Does not work** — rejected on the consent page | Works | **System-user token** — Option C under [Access Token](#access-token) |

So a development-mode app is enough if you are only reading data; publishing a new
ad creative needs a Live app and the system-user token of Option C.

### Permissions (OAuth scopes)

`mureo configure` / `mureo auth setup` request the following scopes automatically during sign-in — you do not list them by hand. The full set is the source of truth in `mureo.meta_ads.accounts.META_OAUTH_SCOPES`:

| Scope | Enables |
| --- | --- |
| `ads_management` | Create / edit campaigns, ad sets, ads, budgets, bids |
| `ads_read` | Read ad data and insights |
| `business_management` | Resolve ad accounts reached through a Business Portfolio: mureo lists `/me/businesses`, then each business's `owned_ad_accounts` and `client_ad_accounts`, and unions them with `/me/adaccounts` (a permission warning may appear during sign-in — it is required and safe to accept) |
| `pages_show_list` | List the Facebook Pages you can link |
| `pages_manage_ads` | Manage ads tied to a Page |
| `pages_read_engagement` | Read a Page's posts and photos (list posts for the Boost Post flow, `meta_ads_page_posts_list`; list existing Page photos to pick an Instant Form cover from, `meta_ads_pages_photos_list`) |
| `leads_retrieval` | Retrieve leads from Lead Ads / Instant Forms |

Notes:

- `public_profile` is granted by default on every Facebook Login and does not need to be requested explicitly, so it is not in the list above.
- "Page Public Metadata Access" / "Page Public Content Access" are **not** required — mureo only ever operates on Pages you administer (it resolves a Page Access Token via `/me/accounts` and Business-owned Pages), never arbitrary public Pages.
- `pages_manage_posts` was requested through v0.14.0 and is not requested any more. It existed to upload a Page photo for an Instant Form cover; the cover is now picked from photos the Page already has (`meta_ads_pages_photos_list`), which reads with `pages_read_engagement` + `pages_show_list`. A token issued earlier still carries the granted permission — nothing in mureo calls it, and dropping it needs no action from you.
- After upgrading mureo to a version that adds new scopes, re-run `mureo auth setup` (or re-authenticate in `mureo configure`) so the token is re-issued with the new permissions — an existing token does not gain scopes retroactively. Removing a scope needs no re-auth.

### Access Token

**Option A: Graph API Explorer (for testing)**

1. Go to [Meta Graph API Explorer](https://developers.facebook.com/tools/explorer/).
2. Select your app.
3. Click **Generate Access Token**. For read/write ads, `ads_management` + `ads_read` is the minimum; add the `pages_*` / `leads_retrieval` scopes from the table above to exercise Page, Lead Ads, and Instant Form features.
4. The resulting token is short-lived (1-2 hours).

**Option B: Long-Lived Token (for production)**

1. Obtain a short-lived user token via the Graph API Explorer.
2. Exchange it for a long-lived token (60 days):

```bash
curl -X POST "https://graph.facebook.com/v26.0/oauth/access_token" \
  -d "grant_type=fb_exchange_token" \
  -d "client_id=YOUR_APP_ID" \
  -d "client_secret=YOUR_APP_SECRET" \
  -d "fb_exchange_token=SHORT_LIVED_TOKEN"
```

> **Use POST, not GET.** The Graph `/oauth/access_token` endpoint
> accepts these parameters via the request body, keeping `client_secret`
> and the token out of the URL (and out of any request/proxy logs).
> mureo's own token exchange posts them as a form body for the same
> reason.

**Option C: System User Token (recommended for automation — and required for Live apps)**

For how the app's mode relates to App Review, see **App Review — when it is needed,
and when it is not** above.

A Business Manager **system-user token** is the most robust Meta credential,
and for many operators it is the *only* one that works end to end:

- **Live-mode apps cannot complete OAuth from the localhost configure UI.**
  Facebook rejects the `http://localhost` redirect on its own consent page,
  so the failure happens before mureo's callback is ever reached — the browser
  login simply dead-ends. A system-user token needs no browser redirect.
- **Dev-mode apps cannot create ad creatives.** Uploading the image asset may
  succeed, but publishing a **new** creative to Meta requires a **Live app** —
  a development-mode app is blocked with error subcode **1885183**. A
  system-user token minted on the Live app clears this.

Generate one (4 steps):

1. **Business settings → System users** → create a system user with the
   **Admin** role.
2. Assign the **ad account** (Manage ads) and the **Page** (Manage content) to
   that system user.
3. Generate a token **for your Live app** — pick the **60-day expiry** if you
   want mureo to track and renew it — and select the scopes
   `ads_management`, `ads_read`, `business_management`, `pages_manage_ads`,
   `pages_read_engagement` (add the remaining `pages_*` / `leads_retrieval`
   scopes from the table above for Page / Lead Ads / Instant Form features).
4. Copy the generated token.

**Entering the token in the configure UI.** In the Meta Ads authentication step
of `mureo configure`, open **"Paste a system-user token"** (next to *Log in with
Facebook*), paste the token, click **Validate token** (this reports the granted
vs missing scopes and lists the ad accounts the token can reach), pick the ad
account, then **Save token**.

**Most of these tokens expire.** Business settings offers a **60-day** expiry
for a new system-user token; a token issued without one does not expire at
all. mureo asks Meta's Graph `debug_token` endpoint which of the two it has
and records the answer beside the token — a date as `token_expires_at`, or
Meta's "never" verdict as `token_never_expires`. With a date, the status card
counts the days down and warns you once fewer than **14** remain. With
"never", it says the token does not expire and leaves it alone: mureo never
exchanges a permanent token, because that would trade it for a 60-day one.

**The App ID and App Secret are what make that inspection possible.** Meta
only describes a token to the app that issued it: `debug_token` is a GET
authenticated with an *app access token* (`app_id|app_secret`), and a
system-user token cannot inspect itself. So the card's **optional App ID and
App Secret** do two jobs:

- **read the expiry** — without the pair mureo skips the inspection entirely
  and the card says the expiry is untracked, naming the two fields to fill
  in. That is not an error, and it never blocks the save: the token is
  stored and works either way. If Meta *refuses* the inspection (usually
  because the pair belongs to a different app than the one that issued the
  token), the card says that instead;
- **renew a 60-day token** — a week before it expires, using Meta's
  documented exchange for expiring system-user tokens
  (`grant_type=fb_exchange_token` with `set_token_expires_in_60_days`; see
  [Install Apps, Generate, Refresh, and Revoke
  Tokens](https://developers.facebook.com/docs/business-management-apis/system-users/install-apps-and-generate-tokens)).
  A token issued without an expiry is never renewed, whatever is stored.

Leave the pair blank and nothing breaks — mureo simply cannot show or track
the date. Values already stored are kept when you re-paste a token without
re-entering them, and they are what the inspection uses on that later paste. The card
pre-fills a stored App ID and marks the App Secret ✓ Configured / ✗ Not set,
so you can see whether the pair is already on file.

Prefer that card. Saving `META_ADS_ACCESS_TOKEN` through the Setup tab's
**mureo Credentials (advanced)** form also works — a hand-entered token is
stored as entered and stays off the auto-refresh clock (that write clears
`token_obtained_at`, `token_expires_at`, `token_type` and
`token_never_expires`, because they all describe the token being replaced and
this form makes no Graph call to learn new ones) —
but it writes one field, so it neither validates the token, nor reads its
expiry, nor lets you pick an ad account. The form shows ✓ Configured / ✗ Not set next to
**Value** for whichever field is selected, since a stored value is never
shown back.

### App ID and App Secret

1. Go to [Meta for Developers](https://developers.facebook.com/).
2. Navigate to your app > **Settings > Basic**.
3. Copy the **App ID** and **App Secret**.

These are optional for basic use, but **required for reading a pasted token's expiry** and **required for automatic token refresh** (see below). Meta only describes a token to the app that issued it, so the pair has to belong to that app.

### Redirect URI

mureo's interactive setup tells you to add `http://localhost` to **Valid OAuth
Redirect URIs** under **Products > Facebook Login > Settings** — this is one of the
three prerequisites `mureo auth setup` prints (`setup_meta_ads` in
`mureo/auth_setup.py`). mureo then picks a free port and calls back on
`http://localhost:<port>/callback` (`_generate_meta_auth_url` and `run_meta_oauth`).
This describes what mureo's setup instructs; it is not a statement of how Meta matches
redirect URIs.

## Meta Ads Token Auto-Refresh

mureo can automatically refresh Long-Lived Tokens before they expire, so you never have to manually exchange tokens again.

### How It Works

1. When `mureo auth setup` saves a Meta Ads token, it records a `token_obtained_at` ISO 8601 timestamp in `credentials.json`. The configure UI's paste card additionally records what Meta's `debug_token` reported for that token — `token_expires_at` when it has an expiry, `token_never_expires: true` when it does not. That inspection needs the app ID and secret of the issuing app; without them nothing is recorded and the expiry stays untracked.
2. Each time Meta Ads credentials are loaded, mureo checks whether the token is due.
3. **If `token_never_expires` is set**, the token is never exchanged — whatever else is stored. Meta reported it as permanent, and swapping it for a 60-day token would be a downgrade.
4. **If `token_expires_at` is known**, the token is due **7 days before that date**. This is the only correct clock for a pasted system-user token: it may have been minted at any point in its 60-day life, so its age says little about how long it has left.
5. **If it is not known**, mureo falls back to the token's age: **53+ days old**, a 7-day margin before the ~60-day life of a long-lived user token that mureo minted itself.
6. Either way mureo exchanges it for a fresh token via the Meta Graph API. `set_token_expires_in_60_days=true` is added **only when `token_type` says `SYSTEM_USER`** — Meta documents that parameter for refreshing a system-user token and not for the long-lived user token exchange, and the token's own kind is the only thing that distinguishes the two. The new token, timestamp and expiry are written back to `credentials.json` atomically.
7. This runs on every path that opens a Meta client: the MCP tools and, since #726, the analytics adapters behind `mureo_analytics_run` and the report skills.

### Requirements

| Field | Required | Why |
|-------|----------|-----|
| `app_id` | Yes | Needed to inspect the token (`debug_token`) and for the token exchange API call |
| `app_secret` | Yes | Same — the two form the app access token both calls authenticate with |
| `token_obtained_at` | Auto | Written by `mureo auth setup` and the paste card; can be added manually (ISO 8601 format) |
| `token_expires_at` | Auto | Written by the paste card from Meta's `debug_token`, and by each refresh. When present it replaces the 53-day age rule with "7 days before this date" |
| `token_type` | Auto | Graph's `debug_token` verdict, written by the paste card only. `SYSTEM_USER` selects the system-user refresh; absent or anything else uses the documented user-token exchange |
| `token_never_expires` | Auto | Graph's other `debug_token` verdict (`expires_at: 0`), written by the paste card only. When `true`, mureo never exchanges the token and never warns about an expiry |

If `app_id` or `app_secret` are missing, auto-refresh is silently skipped and the existing token is used as-is.

`token_never_expires` must be a JSON boolean — mureo logs and ignores any other value, including the string `"false"`, and treats the token as one whose expiry it never established.

**If your credentials live outside mureo's own file** — a host that builds `MetaAdsCredentials` itself through a `mureo.runtime_context_factory` plugin — that store has to carry `token_never_expires` through for the "never renewed" guarantee to apply. Without it the field defaults to `False`, and a permanent token stored alongside an app ID and secret can still be exchanged for a 60-day one. That is the pre-#740 behaviour, never worse than it, but it is not the fix either.

### credentials.json with auto-refresh fields

```json
{
  "meta_ads": {
    "access_token": "YOUR_ACCESS_TOKEN",
    "app_id": "YOUR_APP_ID",
    "app_secret": "YOUR_APP_SECRET",
    "token_obtained_at": "2025-12-01T00:00:00Z",
    "token_expires_at": "2026-01-30T00:00:00Z",
    "token_type": "SYSTEM_USER"
  }
}
```

### When the refresh does not happen

Auto-refresh runs on credential load, so a mureo that has not been used for two
months, or an exchange Meta keeps rejecting, leaves an aging token on disk. The
dashboard's **mureo integrations** list watches for exactly that: past 53 days
the Meta row shows how old the token is and why that matters, next to a
**Re-authenticate** button that opens the system-user token card in place — no
need to re-run the setup wizard.

That age warning only fires for a token mureo could have exchanged: without
`app_id` / `app_secret` there is no exchange to have missed, and a token saved
without a `token_obtained_at` stamp has an age mureo cannot know.

The **expiry** warning is separate and carries no such condition. Whenever
`token_expires_at` is on disk, the Meta row shows the days remaining and warns
below 14 — precisely because the install that *cannot* auto-extend is the one
that most needs the notice. `/daily-check` reports the same countdown as a
**Watch** finding, and an already-expired token as **Action needed**, so it
reaches you in the morning report rather than in a failed run.

### Safety Features

- **Concurrent protection** -- an `asyncio.Lock` prevents multiple simultaneous refresh attempts.
- **Atomic file write** -- credentials are written to a temp file first, then renamed, to prevent corruption.
- **0600 permissions** -- the credentials file is restricted to the owner only.
- **Graceful fallback** -- if the refresh fails for any reason (network error, expired app secret, etc.), mureo continues with the existing token and logs a warning. No tool calls are blocked.

## Interactive Setup Wizard

`mureo auth setup` (also called as part of `mureo setup claude-code`) walks you through authentication interactively:

1. **Google Ads OAuth** -- Enter Client ID/Secret (developer token optional), open browser for OAuth, select account.
2. **Meta Ads OAuth** -- Enter App ID/Secret, open browser for OAuth, obtain Long-Lived Token, select account.
3. **MCP configuration** -- Choose global (Claude Code user scope, `~/.claude.json`) or project-level (`.mcp.json`).
4. **Credential guard** -- Installs the PreToolUse hook that blocks AI agents from reading `~/.mureo/credentials.json`.

Amazon Ads has no terminal prompt; the wizard points you to the Amazon Ads card in `mureo configure`.

### Project-Level MCP Configuration (`.mcp.json`)

If you choose project-level placement, `mureo auth setup` creates a `.mcp.json` file in your project root:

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

`command` is the absolute path of the Python interpreter mureo is installed in. A bare `python` would resolve to whatever is on the AI agent's own `PATH`, which may not have mureo, and the MCP server would fail to start. `-P` keeps the folder the host is opened in off the import path; it needs Python 3.11 or later.

AI agents that support `.mcp.json` (e.g., Claude Code) will automatically discover and connect to the mureo MCP server when working in that project directory.

## Verifying Credentials

Use the `mureo auth` commands to verify your setup:

```bash
# Show authentication status for Google, Meta and Amazon Ads
mureo auth status

# Check Google Ads credentials (shows masked values)
mureo auth check-google

# Check Meta Ads credentials (shows masked values)
mureo auth check-meta

# Check Amazon Ads credentials (shows masked values)
mureo auth check-amazon

# Re-authenticate Google to add Search Console and GA4 read-only access
mureo auth upgrade-google
```

Example output for `mureo auth status`:

```
=== Authentication Status ===

Google Ads: Authenticated (customer_id: 0000000000)
Meta Ads: Authenticated (account_id: act_0000000000)
Amazon Ads: Not authenticated

These lines cover only the built-in Google Ads / Meta Ads / Amazon Ads credentials. An account configured through a plugin's own tool family is not listed here; a successful read with that tool family is the check.
```

`mureo auth status` covers only the built-in Google Ads / Meta Ads / Amazon Ads credentials (the active credential store, with the environment-variable fallback). An account configured through a plugin's own tool family (a plugin can serve a built-in platform under its own tool prefix) is not listed, so a "Not authenticated" line there does not mean the MCP tools cannot reach the account. A successful read with the tool family that serves the platform is the check.

Example output for `mureo auth check-google`:

```json
{
  "developer_token": "***************abcd",
  "client_id": "YOUR_CLIENT_ID.apps.googleusercontent.com",
  "client_secret": "***************wxyz",
  "refresh_token": "***************efgh",
  "login_customer_id": "0000000000",
  "customer_id": "0000000000"
}
```

`developer_token` is `null` unless a legacy token is stored; a stored one is shown masked, as above.

Secrets are masked, showing only the last 4 characters. This lets you verify the right credentials are loaded without exposing them.
