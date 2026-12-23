// When the configure server stops, the page says so and picks itself back up.
//
// `mureo configure` stops after a spell without activity from the page. A
// request that finds it gone resolves (it does not throw) with the code
// `server_unreachable`, so every caller's failure branch runs; the bar at the
// top of the page (connection.js) says the server has stopped and the
// heartbeat retries every 3 s. When `mureo configure` is run again the page
// still holds the old server's CSRF token: postJson reloads it on the first
// `csrf_invalid` and sends the request once more. Back on the same version
// the bar goes away with a toast; on another version it asks for a reload.
//
// postJson and its pieces are the real app.js functions (dom_harness's
// appFunction); fetch and the timers are fakes the test drives by hand. As
// everywhere in these tests, MUREO.t returns the key.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const {
  appFunction,
  loadAuthWizardPage,
  loadDashboardPage,
  settle,
} = require("./dom_harness");

const WEB = path.join(__dirname, "..", "..", "mureo", "_data", "web");

function answer(status, body) {
  return { ok: status >= 200 && status < 300, status: status, json: () => Promise.resolve(body) };
}

const CSRF_REFUSAL = () => Promise.resolve(answer(403, { error: "csrf_invalid" }));
const GONE = () => Promise.reject(new TypeError("Failed to fetch"));

function heartbeat(version) {
  return () => Promise.resolve(answer(200, { status: "ok", version: version }));
}

/**
 * The real postJson over a scripted fetch: each POST takes the next entry of
 * `script` (a function returning the fetch promise); GET /api/csrf hands out
 * a fresh token. The resync's own POSTs (/api/locale, /api/host) answer from
 * `options.resyncAnswer` (200 by default) and never consume the script.
 * `options.status` is the page's status snapshot (`{host: "codex"}` unless
 * given; `null` for a page that has none).
 */
function buildPostJson(window, script, options) {
  const opts = options || {};
  const STATE = {
    csrfToken: "old-token",
    locale: "ja",
    status: "status" in opts ? opts.status : { host: "codex" },
  };
  const calls = [];
  let tokens = 0;
  function fetch(url, init) {
    const body = init && init.body ? JSON.parse(init.body) : null;
    calls.push({ url: url, token: init && init.headers && init.headers["X-CSRF-Token"], body });
    if (url === "/api/csrf") {
      tokens += 1;
      return Promise.resolve(answer(200, { csrf_token: "token-" + tokens }));
    }
    if (url === "/api/locale" || url === "/api/host") {
      return (opts.resyncAnswer || (() => Promise.resolve(answer(200, body))))(url);
    }
    const next = script.shift();
    assert.ok(next, "unexpected request to " + url);
    return next(url, init);
  }
  const console = { error() {} };
  const RESYNC = { pending: null };
  const loadCsrf = appFunction("loadCsrf", { fetch, STATE, console });
  const reportConnection = appFunction("reportConnection", { window });
  const sendJson = appFunction("sendJson", { fetch, STATE, reportConnection, JSON });
  const runResync = appFunction("runResync", { loadCsrf, sendJson, STATE });
  const resync = appFunction("resync", { RESYNC, runResync });
  const postJson = appFunction("postJson", { sendJson, resync, RESYNC, STATE });
  return { postJson, calls, STATE, csrfLoads: () => tokens };
}

/** The URLs fetched, GETs and the resync's POSTs included, in order. */
function fetched(net) {
  return net.calls.map((c) => c.url);
}

/**
 * The page with connection.js running in it, on fake timers. The auth-wizard
 * bundle is the page's script set because none of it answers mureo:ready,
 * so the heartbeat is the only request the event starts.
 */
function setUp(script) {
  const page = loadAuthWizardPage({});
  const timers = [];
  let nextId = 1;
  page.sandbox.setTimeout = (fn, ms) => {
    const id = nextId++;
    timers.push({ id: id, fn: fn, ms: ms });
    return id;
  };
  page.sandbox.clearTimeout = (id) => {
    const at = timers.findIndex((t) => t.id === id);
    if (at !== -1) timers.splice(at, 1);
  };
  const toasts = [];
  page.sandbox.MUREO.toast = (msg, kind) => toasts.push([msg, kind]);
  const reloads = [];
  page.sandbox.location = { reload: () => reloads.push(true) };
  const net = buildPostJson(page.sandbox, script);
  page.sandbox.MUREO.postJson = net.postJson;
  vm.runInContext(fs.readFileSync(path.join(WEB, "connection.js"), "utf-8"), page.sandbox);

  async function ready() {
    page.document.dispatchEvent({ type: "mureo:ready" });
    await settle();
  }
  async function runTimer() {
    const next = timers.shift();
    assert.ok(next, "a timer must be pending");
    next.fn();
    await settle();
  }
  return { page, timers, toasts, reloads, net, ready, runTimer };
}

function bar(env) {
  return env.page.document.querySelector("[data-connection-banner]");
}

function shownState(env) {
  const node = bar(env);
  if (node.hidden) return null;
  const shown = node
    .querySelectorAll("[data-connection-state]")
    .filter((n) => !n.hidden)
    .map((n) => n.getAttribute("data-connection-state"));
  assert.equal(shown.length, 1, "exactly one state is shown");
  return shown[0];
}

function waits(env) {
  return env.timers.map((t) => t.ms);
}

function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

test.describe("postJson when the server is gone or restarted", () => {
  test("resolves with server_unreachable instead of throwing", async () => {
    const reports = [];
    const window = {
      MUREO_CONNECTION: {
        reachable: () => reports.push("reachable"),
        unreachable: () => reports.push("unreachable"),
      },
    };
    const net = buildPostJson(window, [GONE]);

    const res = await net.postJson("/api/byod/clear", {});

    assert.deepEqual(plain(res), { ok: false, status: 0, body: { error: "server_unreachable" } });
    const postOutcome = appFunction("postOutcome");
    assert.equal(postOutcome(res).code, "server_unreachable");
    assert.deepEqual(reports, ["unreachable"]);
  });

  test("reports any answer, an HTTP error included, as reachable", async () => {
    const reports = [];
    const window = { MUREO_CONNECTION: { reachable: () => reports.push("reachable") } };
    const net = buildPostJson(window, [() => Promise.resolve(answer(500, { error: "x" }))]);

    const res = await net.postJson("/api/byod/clear", {});

    assert.equal(res.status, 500);
    assert.deepEqual(reports, ["reachable"]);
  });

  test("works without the connection module on the page", async () => {
    const net = buildPostJson({}, [GONE]);

    const res = await net.postJson("/api/byod/clear", {});

    assert.equal(res.body.error, "server_unreachable");
  });

  test("after csrf_invalid: token, locale, host, then the request once more", async () => {
    const net = buildPostJson({}, [CSRF_REFUSAL, heartbeat("1.0")]);

    const res = await net.postJson("/api/heartbeat", {});

    assert.deepEqual(plain(res), { ok: true, status: 200, body: { status: "ok", version: "1.0" } });
    assert.deepEqual(
      net.calls.map((c) => [c.url, c.token || null, c.body]),
      [
        ["/api/heartbeat", "old-token", {}],
        ["/api/csrf", null, null],
        ["/api/locale", "token-1", { locale: "ja" }],
        ["/api/host", "token-1", { host: "codex" }],
        ["/api/heartbeat", "token-1", {}],
      ]
    );
  });

  test("skips the host when the page has no status snapshot", async () => {
    const net = buildPostJson({}, [CSRF_REFUSAL, heartbeat("1.0")], { status: null });

    await net.postJson("/api/heartbeat", {});

    assert.deepEqual(fetched(net), [
      "/api/heartbeat",
      "/api/csrf",
      "/api/locale",
      "/api/heartbeat",
    ]);
  });

  test("still sends the request once more when the resync itself fails", async () => {
    const net = buildPostJson({}, [CSRF_REFUSAL, heartbeat("1.0")], {
      resyncAnswer: () => Promise.resolve(answer(500, { error: "internal_error" })),
    });

    const res = await net.postJson("/api/heartbeat", {});

    assert.equal(res.status, 200);
    assert.equal(fetched(net).filter((u) => u === "/api/heartbeat").length, 2);
  });

  test("returns the second csrf_invalid rather than trying again", async () => {
    const net = buildPostJson({}, [CSRF_REFUSAL, CSRF_REFUSAL]);

    const res = await net.postJson("/api/heartbeat", {});

    assert.deepEqual(plain(res), { ok: false, status: 403, body: { error: "csrf_invalid" } });
    assert.equal(net.calls.filter((c) => c.url === "/api/heartbeat").length, 2);
    assert.equal(net.csrfLoads(), 1);
  });

  test("two refused requests at once share one resync", async () => {
    const net = buildPostJson({}, [
      CSRF_REFUSAL,
      CSRF_REFUSAL,
      () => Promise.resolve(answer(200, { status: "ok", n: 1 })),
      () => Promise.resolve(answer(200, { status: "ok", n: 2 })),
    ]);

    const both = await Promise.all([
      net.postJson("/api/byod/clear", {}),
      net.postJson("/api/byod/remove", {}),
    ]);

    assert.deepEqual(both.map((r) => r.status), [200, 200]);
    assert.equal(net.csrfLoads(), 1);
    assert.equal(fetched(net).filter((u) => u === "/api/locale").length, 1);
    assert.equal(fetched(net).filter((u) => u === "/api/host").length, 1);
  });

  test("a request started during a resync waits for it", async () => {
    let releaseLocale;
    const heldLocale = new Promise((resolve) => (releaseLocale = resolve));
    const net = buildPostJson(
      {},
      [CSRF_REFUSAL, heartbeat("1.0"), () => Promise.resolve(answer(200, { status: "ok" }))],
      {
        resyncAnswer: (url) =>
          url === "/api/locale"
            ? heldLocale.then(() => answer(200, {}))
            : Promise.resolve(answer(200, {})),
      }
    );

    const first = net.postJson("/api/heartbeat", {});
    await settle();
    const second = net.postJson("/api/byod/clear", {});
    await settle();
    assert.ok(!fetched(net).includes("/api/byod/clear"), "sent before the resync ended");

    releaseLocale();
    const [, late] = await Promise.all([first, second]);

    assert.equal(late.status, 200);
    const order = fetched(net);
    assert.ok(order.indexOf("/api/host") < order.indexOf("/api/byod/clear"));
    const clear = net.calls.find((c) => c.url === "/api/byod/clear");
    assert.equal(clear.token, "token-1");
  });

  test("does not retry any other refusal", async () => {
    const net = buildPostJson({}, [
      () => Promise.resolve(answer(403, { error: "host_not_allowed" })),
    ]);

    const res = await net.postJson("/api/heartbeat", {});

    assert.equal(res.body.error, "host_not_allowed");
    assert.equal(net.csrfLoads(), 0);
  });
});

test.describe("the connection bar", () => {
  test("starts hidden and beats right away, then every 30 s", async () => {
    const env = setUp([heartbeat("1.0"), heartbeat("1.0")]);
    assert.equal(shownState(env), null);

    await env.ready();
    assert.deepEqual(env.net.calls.map((c) => c.url), ["/api/heartbeat"]);
    assert.deepEqual(waits(env), [30000]);

    await env.runTimer();
    assert.equal(env.net.calls.length, 2);
    assert.deepEqual(waits(env), [30000]);
    assert.equal(shownState(env), null);
  });

  test("says the server has stopped and retries every 3 s", async () => {
    const env = setUp([heartbeat("1.0"), GONE, GONE]);
    await env.ready();

    await env.runTimer();
    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);

    await env.runTimer();
    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
    assert.deepEqual(env.toasts, []);
  });

  test("names the command in its own code element", () => {
    const env = setUp([]);
    const stopped = bar(env).querySelector('[data-connection-state="stopped"]');
    const code = stopped.querySelector("code");

    assert.equal(code.textContent, "mureo configure");
    assert.equal(bar(env).getAttribute("role"), "status");
    assert.equal(stopped.querySelectorAll("button").length, 0);
  });

  test("a failed button press raises it at once and switches to the retry cadence", async () => {
    const env = setUp([heartbeat("1.0"), GONE]);
    await env.ready();

    const res = await env.page.sandbox.MUREO.postJson("/api/byod/clear", {});
    await settle();

    assert.equal(res.body.error, "server_unreachable");
    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
  });

  test("goes away with a toast when the same mureo is back, with a new token", async () => {
    const env = setUp([heartbeat("1.0"), GONE, CSRF_REFUSAL, heartbeat("1.0")]);
    await env.ready();
    await env.runTimer();
    assert.equal(shownState(env), "stopped");

    await env.runTimer();

    assert.equal(shownState(env), null);
    assert.deepEqual(env.toasts, [["connection.reconnected", "success"]]);
    assert.equal(env.net.STATE.csrfToken, "token-1");
    assert.deepEqual(waits(env), [30000]);
  });

  test("asks right away when another request gets an answer while stopped", async () => {
    const env = setUp([
      heartbeat("1.0"),
      GONE,
      () => Promise.resolve(answer(200, { status: "ok" })),
      heartbeat("1.0"),
    ]);
    await env.ready();
    await env.runTimer();
    assert.equal(shownState(env), "stopped");

    await env.page.sandbox.MUREO.postJson("/api/byod/clear", {});
    await settle();

    assert.equal(env.net.calls[env.net.calls.length - 1].url, "/api/heartbeat");
    assert.equal(shownState(env), null);
    assert.deepEqual(env.toasts, [["connection.reconnected", "success"]]);
    assert.deepEqual(waits(env), [30000]);
  });

  test("asks for a reload when another version answers, and stays", async () => {
    const env = setUp([heartbeat("1.0"), GONE, heartbeat("1.1"), GONE]);
    await env.ready();
    await env.runTimer();

    await env.runTimer();

    assert.equal(shownState(env), "updated");
    assert.deepEqual(env.toasts, []);
    assert.deepEqual(waits(env), []);
    await env.page.sandbox.MUREO.postJson("/api/byod/clear", {});
    await settle();
    assert.equal(shownState(env), "updated");

    bar(env).querySelector("[data-connection-reload]").click();
    assert.equal(env.reloads.length, 1);
  });

  test("asks for a reload when the server that is back has no heartbeat", async () => {
    const env = setUp([
      heartbeat("1.0"),
      GONE,
      () => Promise.resolve(answer(404, { error: "not_found" })),
    ]);
    await env.ready();
    await env.runTimer();

    await env.runTimer();

    assert.equal(shownState(env), "updated");
  });

  test("a 500 while stopped is not an update: it stays stopped and retries", async () => {
    const env = setUp([
      heartbeat("1.0"),
      GONE,
      () => Promise.resolve(answer(500, { error: "internal_error" })),
    ]);
    await env.ready();
    await env.runTimer();

    await env.runTimer();

    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
  });

  test("a csrf_invalid that survives the resync stays stopped and retries", async () => {
    const env = setUp([heartbeat("1.0"), GONE, CSRF_REFUSAL, CSRF_REFUSAL]);
    await env.ready();
    await env.runTimer();

    await env.runTimer();

    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
  });

  test("another program's 404 on the port is not an update", async () => {
    const env = setUp([
      heartbeat("1.0"),
      GONE,
      () => Promise.resolve(answer(404, { message: "Not Found" })),
    ]);
    await env.ready();
    await env.runTimer();

    await env.runTimer();

    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
  });

  test("asks for a reload when the first answer it ever gets comes after a stop", async () => {
    // The page never learned which mureo its scripts came with.
    const env = setUp([GONE, heartbeat("1.0")]);
    await env.ready();
    assert.equal(shownState(env), "stopped");

    await env.runTimer();

    assert.equal(shownState(env), "updated");
    assert.deepEqual(env.toasts, []);
  });

  test("reserves the bar's height at the top of the page while it shows", async () => {
    const env = setUp([heartbeat("1.0"), GONE, heartbeat("1.0")]);
    const set = [];
    env.page.document.documentElement.style.setProperty = (name, value) =>
      set.push([name, value]);
    bar(env).offsetHeight = 48;
    await env.ready();

    await env.runTimer();
    assert.deepEqual(set[set.length - 1], ["--connection-banner-height", "48px"]);

    await env.runTimer();
    assert.deepEqual(set[set.length - 1], ["--connection-banner-height", "0px"]);
  });

  test("resume after expectDown beats at once and raises the bar again", async () => {
    const env = setUp([heartbeat("1.0"), GONE]);
    await env.ready();
    env.page.sandbox.MUREO_CONNECTION.expectDown();
    assert.deepEqual(waits(env), []);

    env.page.sandbox.MUREO_CONNECTION.resume();
    await settle();

    assert.equal(fetched(env.net).filter((u) => u === "/api/heartbeat").length, 2);
    assert.equal(shownState(env), "stopped");
    assert.deepEqual(waits(env), [3000]);
  });

  test("stays hidden and stops beating once the page expects the server down", async () => {
    const env = setUp([heartbeat("1.0"), GONE]);
    await env.ready();

    env.page.sandbox.MUREO_CONNECTION.expectDown();
    assert.deepEqual(waits(env), []);

    await env.page.sandbox.MUREO.postJson("/api/byod/clear", {});
    await settle();
    assert.equal(shownState(env), null);
    assert.deepEqual(waits(env), []);
  });

  test("expectDown hides a bar that was already up", async () => {
    const env = setUp([heartbeat("1.0"), GONE]);
    await env.ready();
    await env.runTimer();
    assert.equal(shownState(env), "stopped");

    env.page.sandbox.MUREO_CONNECTION.expectDown();

    assert.equal(shownState(env), null);
    assert.deepEqual(waits(env), []);
  });
});

test.describe("the About tab's restart flows expect the server down", () => {
  function aboutPage(routes, postAnswer) {
    const page = loadDashboardPage(routes);
    const expected = [];
    page.sandbox.MUREO_CONNECTION = { expectDown: () => expected.push(true) };
    page.sandbox.MUREO.postJson = () => Promise.resolve(postAnswer);
    // The restart poll sleeps between pings; those sleeps never end here.
    page.sandbox.setTimeout = () => 0;
    return { page, expected };
  }

  test("restart", async () => {
    const env = aboutPage({}, { ok: true, status: 200, body: { status: "ok" } });
    await env.page.sandbox.MUREO_DASHBOARD_ABOUT.renderAbout();
    env.page.document.querySelector("[data-about-restart-button]").onclick();
    await settle();

    assert.equal(env.expected.length, 1);
  });

  test("a restart poll that gives up hands the page back to the heartbeat", async () => {
    const env = aboutPage({}, { ok: true, status: 200, body: { status: "ok" } });
    const resumed = [];
    env.page.sandbox.MUREO_CONNECTION.resume = () => resumed.push(true);
    // Every sleep ends at once and moves the clock 10 s on, so the poll's
    // 60 s deadline passes after a few pings that never show a restart.
    let now = 0;
    env.page.sandbox.Date = { now: () => now };
    env.page.sandbox.setTimeout = (fn) => {
      now += 10000;
      Promise.resolve().then(fn);
      return 0;
    };
    await env.page.sandbox.MUREO_DASHBOARD_ABOUT.renderAbout();
    env.page.document.querySelector("[data-about-restart-button]").onclick();
    await settle(40);

    assert.equal(env.expected.length, 1);
    assert.equal(resumed.length, 1);
    const status = env.page.document.querySelector("[data-about-restart-status]");
    assert.equal(status.getAttribute("data-i18n"), "dashboard.about_restart_failed");
  });

  test("a restart the server refused does not", async () => {
    const env = aboutPage({}, { ok: false, status: 500, body: { error: "restart_failed" } });
    await env.page.sandbox.MUREO_DASHBOARD_ABOUT.renderAbout();
    env.page.document.querySelector("[data-about-restart-button]").onclick();
    await settle();

    assert.equal(env.expected.length, 0);
  });

  test("an upgrade the service restarts itself after", async () => {
    const updates = {
      status: "ok",
      any_update: true,
      packages: [{ name: "mureo", installed: "1.0", latest: "1.1" }],
    };
    const env = aboutPage(
      { "/api/updates": updates },
      { ok: true, status: 200, body: { status: "ok", restarting: true } }
    );
    await env.page.sandbox.MUREO_DASHBOARD_ABOUT.renderUpdates();
    env.page.document.querySelector("[data-about-update-button]").onclick();
    await settle();

    assert.equal(env.expected.length, 1);
  });
});

test.describe("a request that could not reach the server, in words", () => {
  const t = (key) => key;
  const failureCodeText = appFunction("failureCodeText", { t });

  test("server_unreachable reads as a sentence", () => {
    assert.equal(failureCodeText("server_unreachable"), "connection.unreachable");
  });

  test("any other code is shown as it is", () => {
    assert.equal(failureCodeText("file_path_not_found"), "file_path_not_found");
  });
});

test.describe("the Meta connector's confirm when the server is gone", () => {
  test("toasts as before and keeps the affirm button it had revealed", async () => {
    const page = loadAuthWizardPage({});
    const answers = [
      { ok: true, status: 200, body: { status: "manual" } },
      { ok: false, status: 0, body: { error: "server_unreachable" } },
    ];
    const toasts = [];
    page.sandbox.MUREO.postJson = () => Promise.resolve(answers.shift());
    page.sandbox.MUREO.toast = (msg, kind) => toasts.push([msg, kind]);
    const wrap = page.document.createElement("div");
    page.sandbox.MUREO_AUTH_META.showManualSetup(
      wrap,
      { host: "claude-desktop" },
      "meta-ads-official"
    );
    const buttons = wrap.querySelectorAll("button").filter((b) => {
      const key = b.getAttribute("data-i18n");
      return key === "connector.finalize" || key === "connector.finalize_affirm";
    });
    const [finalize, affirm] = buttons;

    finalize.click();
    await settle();
    assert.equal(affirm.hidden, false);

    affirm.click();
    await settle();

    assert.deepEqual(toasts, [["connector.finalize_failed", "error"]]);
    assert.equal(affirm.hidden, false);
    assert.equal(finalize.disabled, false);
    assert.equal(affirm.disabled, false);
  });
});
