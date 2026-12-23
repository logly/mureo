// TikTok's hosted MCP on Codex.
//
// TikTok supports OAuth dynamic client registration, so Codex registers it
// itself; the Connect control (hosted_connect.js) has it do so. The wizard
// ends on a pending reminder pointing at that control, and the provider row
// shows the control until /api/providers/hosted-status reads ✓. Meta has no
// dynamic client registration and stays unavailable on Codex.
//
// Assertions are on keys and data attributes, never on wording: the
// harness's MUREO.t returns the key it was handed.

const test = require("node:test");
const assert = require("node:assert/strict");

const { loadDashboardPage, loadWizardPage, settle } = require("./dom_harness");

/** The wizard on its completed step, for `host`, with `patch` applied. */
function completedStep(host, patch) {
  const page = loadWizardPage({});
  const wizard = page.sandbox.MUREO_WIZARD;
  wizard.hydrateStateFromStatus({});
  wizard.state.host = host;
  Object.assign(wizard.state.platforms, patch.platforms);
  Object.assign(wizard.state.providerChoice, patch.choice || {});
  wizard.state.stepIndex = wizard.effectiveSteps().indexOf("completed");
  wizard.render();
  return page;
}

function reminderKeys(page) {
  return page.root
    .querySelectorAll(".wizard-pending-reminder")
    .map((reminder) => reminder.querySelector("span").getAttribute("data-i18n"));
}

function summaryKeys(page) {
  const summary = page.root.querySelector(".wizard-completed-summary");
  if (!summary) return [];
  return summary
    .querySelectorAll("[data-i18n]")
    .map((el) => el.getAttribute("data-i18n"));
}

test.describe("the completed step for TikTok", () => {
  const cases = [
    { host: "claude-code", key: "wizard.completed.pending_tiktok" },
    { host: "claude-desktop", key: "wizard.completed.pending_tiktok" },
    { host: "codex", key: "wizard.completed.pending_tiktok_codex" },
  ];
  for (const c of cases) {
    test("on " + c.host + " shows the " + c.key + " reminder", () => {
      const page = completedStep(c.host, { platforms: { tiktok_ads: true } });

      assert.deepEqual(reminderKeys(page), [c.key]);
      assert.ok(!summaryKeys(page).includes("wizard.platforms.tiktok_ads"));
    });
  }
});

test.describe("the completed step after TikTok was connected on Codex", () => {
  /** The completed step on Codex, with hosted-status answering `answer`. */
  async function completedWithStatus(host, answer) {
    const page = completedStep(host, { platforms: { tiktok_ads: true } });
    const posts = [];
    page.sandbox.MUREO.postJson = function (url) {
      posts.push(url);
      return answer();
    };
    page.sandbox.MUREO_WIZARD.render();
    await settle();
    return Object.assign(page, { posts: posts });
  }

  test("drops the TikTok reminder once the hosted status reads connected", async () => {
    const page = await completedWithStatus("codex", () =>
      Promise.resolve({ ok: true, body: { hosted_connected: { "tiktok-ads-official": true } } })
    );

    assert.deepEqual(reminderKeys(page), []);
    assert.deepEqual(page.posts, ["/api/providers/hosted-status"]);
  });

  for (const c of [
    { name: "not connected", answer: () => Promise.resolve({ ok: true, body: { hosted_connected: {} } }) },
    { name: "unreadable", answer: () => Promise.reject(new Error("offline")) },
  ]) {
    test("keeps the TikTok reminder when the status is " + c.name, async () => {
      const page = await completedWithStatus("codex", c.answer);

      assert.deepEqual(reminderKeys(page), ["wizard.completed.pending_tiktok_codex"]);
    });
  }

  test("does not ask on the other hosts", async () => {
    const page = await completedWithStatus("claude-code", () =>
      Promise.resolve({ ok: true, body: { hosted_connected: { "tiktok-ads-official": true } } })
    );

    assert.deepEqual(reminderKeys(page), ["wizard.completed.pending_tiktok"]);
    assert.deepEqual(page.posts, []);
  });
});

test.describe("the completed step for official Meta on Codex", () => {
  test("stays a saved row with no connector reminder", () => {
    const page = completedStep("codex", {
      platforms: { meta_ads: true },
      choice: { meta_ads: "official" },
    });

    assert.deepEqual(reminderKeys(page), []);
    assert.ok(summaryKeys(page).includes("wizard.platforms.meta_ads"));
  });
});

/** The Setup tab provider rows for `host`, after the hosted probe answers. */
async function providerRows(host, hostedConnected) {
  const page = loadDashboardPage({});
  // The row drops a note whose translation echoes its key (a missing
  // string), so translate every key to something other than itself.
  page.sandbox.MUREO.t = (key) => "text of " + key;
  const posts = [];
  page.sandbox.MUREO.postJson = function (url, payload) {
    posts.push([url, payload]);
    const body = url === "/api/providers/hosted-status"
      ? { hosted_connected: hostedConnected }
      : {};
    return Promise.resolve({ ok: true, status: 200, body: body });
  };
  const status = { host: host, providers_installed: {}, mureo_disable: {} };
  page.sandbox.MUREO.state.status = status;
  page.sandbox.MUREO_DASHBOARD_SETUP.renderProvidersSection(status);
  await settle();
  return Object.assign(page, { posts: posts });
}

function row(page, pid) {
  const li = page.root.querySelector('[data-platform="' + pid + '"]');
  assert.ok(li, pid + " row must render");
  return li;
}

function noteKeys(li) {
  return li
    .querySelectorAll(".dashboard-provider-hosted-note")
    .map((el) => el.getAttribute("data-i18n"));
}

test.describe("the TikTok provider row on Codex", () => {
  test("shows ✓ and no Connect control once Codex reports it signed in", async () => {
    const page = await providerRows("codex", {
      "meta-ads-official": false,
      "tiktok-ads-official": true,
    });
    const li = row(page, "tiktok-ads-official");

    assert.deepEqual(noteKeys(li), []);
    assert.equal(li.querySelector("[data-hosted-connect]"), null);
    assert.ok(li.querySelector(".mark-ok"));
    assert.deepEqual(
      page.posts.map((p) => p[0]),
      ["/api/providers/hosted-status"]
    );
  });

  test("reads ✗ with the Connect control while not signed in", async () => {
    const page = await providerRows("codex", { "tiktok-ads-official": false });
    const li = row(page, "tiktok-ads-official");

    assert.ok(li.querySelector(".mark-no"));
    assert.equal(li.querySelector(".mark-ok"), null);
    assert.ok(li.querySelector('[data-hosted-connect="tiktok-ads-official"]'));
  });
});

test.describe("the hosted connected state follows the host", () => {
  test("is fetched again when the host changes, and not otherwise", async () => {
    const page = loadDashboardPage({});
    page.sandbox.MUREO.t = (key) => "text of " + key;
    // The server answers for the session's host; the page only sees the
    // answers in order: Claude Code first, then Codex.
    const answers = [
      { "tiktok-ads-official": true },
      { "tiktok-ads-official": false },
    ];
    const posts = [];
    page.sandbox.MUREO.postJson = function (url) {
      posts.push(url);
      const body = url === "/api/providers/hosted-status"
        ? { hosted_connected: answers[posts.length - 1] }
        : {};
      return Promise.resolve({ ok: true, status: 200, body: body });
    };
    const render = async (host) => {
      const status = { host: host, providers_installed: {}, mureo_disable: {} };
      page.sandbox.MUREO.state.status = status;
      page.sandbox.MUREO_DASHBOARD_SETUP.renderProvidersSection(status);
      await settle();
      return row(page, "tiktok-ads-official");
    };

    assert.ok((await render("claude-code")).querySelector(".mark-ok"));
    assert.ok((await render("claude-code")).querySelector(".mark-ok"));
    assert.equal(posts.length, 1);

    const codexRow = await render("codex");
    assert.deepEqual(posts, [
      "/api/providers/hosted-status",
      "/api/providers/hosted-status",
    ]);
    assert.ok(codexRow.querySelector(".mark-no"));
    assert.ok(codexRow.querySelector("[data-hosted-connect]"));
  });
});

test.describe("the Meta provider row on Codex", () => {
  test("keeps the hosted-not-available note", async () => {
    const page = await providerRows("codex", { "meta-ads-official": false });
    const li = row(page, "meta-ads-official");

    assert.deepEqual(noteKeys(li), ["dashboard.provider_codex_hosted_na_note"]);
    assert.ok(li.querySelector(".mark-no"));
  });
});
