// The hosted Connect control (hosted_connect.js): TikTok's official MCP on
// Codex. Pressing Connect posts /api/providers/connect; on `ok` the control
// asks /api/providers/hosted-status every 3 s (for at most 10 minutes, the
// server's sign-in limit) until the provider reads connected. The poll
// belongs to the provider, not to one control, so a redraw between the
// click and the sign-in keeps it. `manual` shows the steps for the Codex
// app's own settings screen with the endpoint to paste; a name conflict and
// a switched-off server are inline notes.
//
// Timers are a fake queue the test runs by hand; assertions are on keys and
// data attributes, never on wording (the harness's MUREO.t returns the key).

const test = require("node:test");
const assert = require("node:assert/strict");

const { loadDashboardPage, settle } = require("./dom_harness");

const TIKTOK = "tiktok-ads-official";
const TIKTOK_URL = "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer";

/**
 * A page whose POSTs are answered by `answer(url, payload)` and whose
 * timers wait in `timers` until `runTimer` fires the oldest.
 */
function setUp(answer) {
  const page = loadDashboardPage({});
  const posts = [];
  const toasts = [];
  const timers = [];
  page.sandbox.MUREO.postJson = function (url, payload) {
    posts.push([url, payload]);
    return answer(url, payload);
  };
  page.sandbox.MUREO.toast = (msg, kind) => toasts.push([msg, kind]);
  page.sandbox.setTimeout = (fn, ms) => timers.push({ fn: fn, ms: ms });
  async function runTimer() {
    const next = timers.shift();
    assert.ok(next, "a timer must be pending");
    next.fn();
    await settle();
  }
  return { page, posts, toasts, timers, runTimer };
}

function ok(body) {
  return Promise.resolve({ ok: true, status: 200, body: body });
}

function refused(code) {
  return Promise.resolve({ ok: false, status: 400, body: { error: code } });
}

/** Answers connect with `connectAnswer` and hosted-status from `connected`. */
function router(connectAnswer, connected) {
  return function (url) {
    if (url === "/api/providers/connect") return connectAnswer();
    if (url === "/api/providers/hosted-status") {
      return ok({ hosted_connected: { [TIKTOK]: connected.shift() === true } });
    }
    return ok({});
  };
}

function mount(env, opts) {
  const node = env.page.sandbox.MUREO_HOSTED_CONNECT.build(TIKTOK, opts);
  env.page.document.body.appendChild(node);
  return node;
}

function noteKey(node) {
  return node.querySelector("[data-hosted-connect-note]").getAttribute("data-i18n");
}

function button(node) {
  return node.querySelector("[data-hosted-connect-button]");
}

/** `value` rebuilt in this realm: the page's objects have its prototypes. */
function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

function urls(env) {
  return env.posts.map((p) => p[0]);
}

test.describe("the hosted Connect control", () => {
  test("starts idle with a note and a Connect button", () => {
    const env = setUp(() => ok({}));
    const node = mount(env, { host: "codex" });

    assert.equal(node.getAttribute("data-hosted-connect"), TIKTOK);
    assert.equal(noteKey(node), "connector.tiktok_codex_idle");
    assert.equal(button(node).getAttribute("data-i18n"), "connector.tiktok_codex_button");
    assert.ok(button(node).classList.contains("btn"));
    assert.deepEqual(env.posts, []);
  });

  test("is not built for a provider it cannot connect", () => {
    const env = setUp(() => ok({}));

    assert.equal(env.page.sandbox.MUREO_HOSTED_CONNECT.build("meta-ads-official", {}), null);
  });

  test("posts the provider and host, with the button disabled meanwhile", async () => {
    let release;
    const pending = new Promise((resolve) => (release = resolve));
    const env = setUp(() => pending);
    const node = mount(env, { host: "codex" });

    button(node).click();
    await settle();
    assert.deepEqual(plain(env.posts), [
      ["/api/providers/connect", { provider_id: TIKTOK, host: "codex" }],
    ]);
    assert.equal(button(node).disabled, true);

    release({ ok: true, status: 200, body: { status: "ok", detail: TIKTOK } });
    await settle();
    assert.equal(button(node).disabled, false);
  });

  test("on ok tells the user to finish in the browser and polls every 3 s", async () => {
    const env = setUp(router(() => ok({ status: "ok", detail: TIKTOK }), []));
    const node = mount(env, { host: "codex" });

    button(node).click();
    await settle();

    assert.equal(noteKey(node), "connector.tiktok_codex_started");
    assert.equal(button(node).getAttribute("data-i18n"), "connector.tiktok_codex_again");
    assert.deepEqual(env.timers.map((t) => t.ms), [3000]);
  });

  test("stops polling and calls onConnected once the provider reads connected", async () => {
    const connected = [];
    const env = setUp(router(() => ok({ status: "ok" }), [false, true]));
    const node = mount(env, { host: "codex", onConnected: (pid) => connected.push(pid) });

    button(node).click();
    await settle();
    await env.runTimer();
    assert.deepEqual(connected, []);
    assert.deepEqual(env.timers.map((t) => t.ms), [3000]);
    await env.runTimer();

    assert.deepEqual(connected, [TIKTOK]);
    assert.equal(env.timers.length, 0);
    assert.equal(noteKey(node), "connector.tiktok_codex_connected");
    assert.equal(button(node), null);
    assert.deepEqual(urls(env), [
      "/api/providers/connect",
      "/api/providers/hosted-status",
      "/api/providers/hosted-status",
    ]);
  });

  test("keeps the sign-in through a redraw and finishes on the new control", async () => {
    const calls = [];
    const env = setUp(router(() => ok({ status: "ok" }), [false, true]));
    const first = mount(env, { host: "codex", onConnected: () => calls.push("first") });

    button(first).click();
    await settle();
    await env.runTimer();
    // A redraw (language switch, dashboard refresh) replaces the control.
    first.remove();
    const second = mount(env, { host: "codex", onConnected: () => calls.push("second") });
    assert.equal(noteKey(second), "connector.tiktok_codex_started");
    assert.equal(button(second).getAttribute("data-i18n"), "connector.tiktok_codex_again");
    assert.equal(env.timers.length, 1, "the poll goes on, and only once");
    await env.runTimer();

    assert.deepEqual(calls, ["second"]);
    assert.equal(noteKey(second), "connector.tiktok_codex_connected");
    assert.equal(env.timers.length, 0);
  });

  test("a control built while no sign-in runs is idle", async () => {
    const env = setUp(router(() => ok({ status: "noop" }), []));
    const first = mount(env, { host: "codex" });
    button(first).click();
    await settle();

    const second = mount(env, { host: "codex" });

    assert.equal(noteKey(second), "connector.tiktok_codex_idle");
  });

  test("gives up after ten minutes of polling and says it is not confirmed", async () => {
    const env = setUp(router(() => ok({ status: "ok" }), []));
    const node = mount(env, { host: "codex" });

    button(node).click();
    await settle();
    let polls = 0;
    while (env.timers.length) {
      await env.runTimer();
      polls += 1;
      assert.ok(polls <= 201, "the loop must end");
    }

    const statusPosts = urls(env).filter((u) => u === "/api/providers/hosted-status");
    assert.equal(statusPosts.length, 200);
    assert.equal(noteKey(node), "connector.tiktok_codex_timeout");
    assert.equal(button(node).getAttribute("data-i18n"), "connector.tiktok_codex_again");
    const rebuilt = mount(env, { host: "codex" });
    assert.equal(noteKey(rebuilt), "connector.tiktok_codex_idle");
  });

  test("runs one poll loop however often the sign-in is reopened", async () => {
    const env = setUp(router(() => ok({ status: "ok" }), []));
    const node = mount(env, { host: "codex" });

    button(node).click();
    await settle();
    button(node).click();
    await settle();

    assert.equal(urls(env).filter((u) => u === "/api/providers/connect").length, 2);
    assert.equal(env.timers.length, 1);
  });

  test("on noop reads connected at once", async () => {
    const connected = [];
    const env = setUp(router(() => ok({ status: "noop", detail: "already_connected" }), []));
    const node = mount(env, { host: "codex", onConnected: (pid) => connected.push(pid) });

    button(node).click();
    await settle();

    assert.deepEqual(connected, [TIKTOK]);
    assert.equal(noteKey(node), "connector.tiktok_codex_connected");
    assert.equal(env.timers.length, 0);
  });

  test("on manual shows the app's own steps with the endpoint to copy", async () => {
    const env = setUp(router(() => ok({ status: "manual", detail: TIKTOK }), []));
    const node = mount(env, { host: "codex" });

    button(node).click();
    await settle();

    assert.equal(noteKey(node), "connector.tiktok_codex_manual");
    assert.equal(button(node), null);
    const rows = node.querySelectorAll(".connector-url-row");
    assert.equal(rows.length, 1);
    assert.equal(rows[0].querySelector("code").textContent, TIKTOK_URL);
    assert.equal(env.timers.length, 0);
  });

  for (const c of [
    { code: "server_name_conflict", key: "connector.tiktok_codex_conflict" },
    { code: "server_disabled", key: "connector.tiktok_codex_disabled" },
  ]) {
    test(c.code + " is an inline note and Connect stays", async () => {
      const env = setUp(router(() => refused(c.code), []));
      const node = mount(env, { host: "codex" });

      button(node).click();
      await settle();

      assert.equal(noteKey(node), c.key);
      assert.equal(button(node).getAttribute("data-i18n"), "connector.tiktok_codex_button");
      assert.deepEqual(env.toasts, []);
    });
  }

  for (const c of [
    { name: "a refusal", answer: () => refused("connect_not_supported") },
    {
      name: "a failure",
      answer: () =>
        Promise.resolve({ ok: false, status: 500, body: { error: "signin_start_failed" } }),
    },
    { name: "a rejected request", answer: () => Promise.reject(new Error("offline")) },
  ]) {
    test(c.name + " is the generic failure toast", async () => {
      const env = setUp(router(c.answer, []));
      const node = mount(env, { host: "codex" });

      button(node).click();
      await settle();

      assert.deepEqual(env.toasts, [["app.toast_operation_failed", "error"]]);
      assert.equal(noteKey(node), "connector.tiktok_codex_idle");
      assert.equal(button(node).disabled, false);
    });
  }
});

test.describe("the Setup tab's TikTok row on Codex", () => {
  test("turns to ✓ after the sign-in, with a toast and no ✗ while it refetches", async () => {
    // hosted-status answers: the first draw, then the poll; the refetch
    // after the redraw is held until the test releases it.
    let releaseRefetch;
    const refetch = new Promise((resolve) => (releaseRefetch = resolve));
    const answers = [
      { "meta-ads-official": true, [TIKTOK]: false },
      { "meta-ads-official": true, [TIKTOK]: true },
    ];
    const env = setUp(function (url) {
      if (url === "/api/providers/connect") return ok({ status: "ok" });
      if (url !== "/api/providers/hosted-status") return ok({});
      const next = answers.shift();
      return next ? ok({ hosted_connected: next }) : refetch;
    });
    env.page.sandbox.MUREO.t = (key) => "text of " + key;
    const status = { host: "codex", providers_installed: {}, mureo_disable: {} };
    env.page.sandbox.MUREO.state.status = status;
    const rowOf = (pid) => env.page.root.querySelector('[data-platform="' + pid + '"]');

    env.page.sandbox.MUREO_DASHBOARD_SETUP.renderProvidersSection(status);
    await settle();
    assert.ok(rowOf(TIKTOK).querySelector(".mark-no"));
    button(rowOf(TIKTOK)).click();
    await settle();
    assert.deepEqual(plain(env.posts[1]), [
      "/api/providers/connect",
      { provider_id: TIKTOK, host: "codex" },
    ]);
    await env.runTimer();

    // Redrawn before the refetch answers: both hosted rows keep ✓.
    assert.ok(rowOf(TIKTOK).querySelector(".mark-ok"));
    assert.ok(rowOf("meta-ads-official").querySelector(".mark-ok"));
    assert.equal(rowOf(TIKTOK).querySelector("[data-hosted-connect]"), null);
    assert.deepEqual(env.toasts, [["text of connector.tiktok_codex_connected", "success"]]);
    assert.equal(urls(env).filter((u) => u === "/api/providers/hosted-status").length, 3);

    releaseRefetch({
      ok: true,
      status: 200,
      body: { hosted_connected: { "meta-ads-official": true, [TIKTOK]: true } },
    });
    await settle();
    assert.ok(rowOf(TIKTOK).querySelector(".mark-ok"));
    assert.equal(urls(env).filter((u) => u === "/api/providers/hosted-status").length, 3);
  });

  for (const host of ["claude-code", "claude-desktop"]) {
    test("is a note, not the Connect control, on " + host, async () => {
      const env = setUp(router(() => ok({}), [false]));
      env.page.sandbox.MUREO.t = (key) => "text of " + key;
      const status = { host: host, providers_installed: {}, mureo_disable: {} };
      env.page.sandbox.MUREO.state.status = status;

      env.page.sandbox.MUREO_DASHBOARD_SETUP.renderProvidersSection(status);
      await settle();
      const li = env.page.root.querySelector('[data-platform="' + TIKTOK + '"]');

      assert.equal(li.querySelector("[data-hosted-connect]"), null);
      assert.equal(li.querySelectorAll(".dashboard-provider-hosted-note").length, 1);
    });
  }
});
