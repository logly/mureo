// connection.js — the bar that says the configure server has stopped, and
// the heartbeat that notices when it is running again.
//
// `mureo configure` stops after --timeout-seconds without activity from the
// page: a POST that passed the server's CSRF check. While the page is open it
// posts /api/heartbeat every HEARTBEAT_INTERVAL_MS, which keeps the server
// running and tells this file the server's mureo version. MUREO.postJson
// (app.js) reports every request here (`reachable` / `unreachable`), so a
// button press that finds the server gone raises the bar at once instead of
// waiting for the next heartbeat.
//
// The bar ([data-connection-banner] in app.html) has two states:
//
//   stopped  the server cannot be reached. The heartbeat retries every
//            RETRY_INTERVAL_MS; the operator starts `mureo configure` again.
//   updated  the server answers again, but not as the mureo this page was
//            loaded from (another version, or no heartbeat route at all):
//            the page's own scripts are stale, so it asks for a reload and
//            stays until then.
//
// Back again on the same version, the bar is hidden and a toast says so.
// After a restart of `mureo configure` the page still holds the previous
// server's CSRF token and the new server a default session; postJson
// resyncs both on the first refusal, so the heartbeat that finds the server
// again also gets the page working again. This works when the server comes
// back on the same address; one on another port is a new page.
//
// expectDown(): the page itself asked the server to restart (the About
// tab's restart and upgrade flows, which reload the page once it is back).
// The heartbeat stops and the bar stays hidden. resume(): that flow gave up
// waiting, so the heartbeat starts again at once.
//
// Shipping shape: a plain `<script>`-loaded file publishing ONE global,
// `window.MUREO_CONNECTION`. Loads after app.js and before
// dashboard_about.js; reads MUREO at call time.

(function () {
  "use strict";

  const HEARTBEAT_URL = "/api/heartbeat";
  const HEARTBEAT_INTERVAL_MS = 30000;
  const RETRY_INTERVAL_MS = 3000;

  // `version`: the mureo version of the first heartbeat answer, the one
  // this page's scripts came with. `inFlight` keeps a second heartbeat from
  // starting while one is waiting for its answer.
  const state = {
    started: false,
    down: false,
    updated: false,
    expected: false,
    inFlight: false,
    version: null,
    timer: null,
  };

  function banner() {
    return document.querySelector("[data-connection-banner]");
  }

  // Show the bar in `which` state ("stopped" / "updated"), or hide it (null).
  function show(which) {
    const bar = banner();
    if (!bar) return;
    bar.querySelectorAll("[data-connection-state]").forEach(function (node) {
      node.hidden = node.getAttribute("data-connection-state") !== which;
    });
    bar.hidden = which === null;
    reserveSpace();
  }

  // The bar is fixed above everything, modals included. The page makes room
  // for it through --connection-banner-height (app.css moves the body and
  // the sticky header down by it), so it never covers the header's controls.
  function reserveSpace() {
    const bar = banner();
    const root = document.documentElement;
    if (!bar || !root || !root.style || !root.style.setProperty) return;
    const height = bar.hidden ? 0 : bar.offsetHeight || 0;
    root.style.setProperty("--connection-banner-height", height + "px");
  }

  function stopTimer() {
    if (state.timer !== null) clearTimeout(state.timer);
    state.timer = null;
  }

  function finished() {
    return state.expected || state.updated;
  }

  function schedule() {
    stopTimer();
    if (finished()) return;
    const wait = state.down ? RETRY_INTERVAL_MS : HEARTBEAT_INTERVAL_MS;
    state.timer = setTimeout(beat, wait);
  }

  async function beat() {
    if (state.inFlight || finished()) return;
    stopTimer();
    state.inFlight = true;
    const res = await MUREO.postJson(HEARTBEAT_URL, {});
    state.inFlight = false;
    if (state.expected) return;
    answered(res);
    schedule();
  }

  // The configure server's own answer to a POST route it does not have
  // (``ConfigureHandler.do_POST``): a mureo from before the heartbeat.
  function isMissingRoute(res) {
    return res.status === 404 && Boolean(res.body) && res.body.error === "not_found";
  }

  // A heartbeat answer. Only a mureo that is not the one this page was
  // loaded from means a reload: a heartbeat reporting another version, or a
  // server without the route. An answer that says neither (a 500, a token
  // still refused, another program on the port) leaves the state as it is,
  // so a stopped page keeps retrying. The first version seen is the page's
  // baseline; a page that never got one cannot know its scripts match the
  // server that answers after a stop.
  function answered(res) {
    const outcome = MUREO.postOutcome(res);
    const version =
      outcome.ok && typeof outcome.body.version === "string" ? outcome.body.version : null;
    if (version === null) {
      if (isMissingRoute(res)) markUpdated();
      return;
    }
    if (state.version === null && !state.down) state.version = version;
    if (version !== state.version) markUpdated();
    else reconnected();
  }

  function reconnected() {
    if (!state.down) return;
    state.down = false;
    show(null);
    MUREO.toast(MUREO.t("connection.reconnected"), "success");
  }

  function markUpdated() {
    state.updated = true;
    state.down = false;
    stopTimer();
    show("updated");
  }

  /** A request got an answer (any HTTP status). */
  function reachable() {
    // While stopped, any answer means the server may be back: ask now
    // rather than at the next retry, and let the heartbeat decide.
    if (state.down && !state.inFlight && !finished()) beat();
  }

  /** A request could not reach the server at all. */
  function unreachable() {
    if (finished()) return;
    if (!state.down) {
      state.down = true;
      show("stopped");
    }
    // A request other than the heartbeat: switch to the retry cadence now.
    if (!state.inFlight) schedule();
  }

  /** The page asked the server to stop or restart: no bar, no heartbeat. */
  function expectDown() {
    state.expected = true;
    state.down = false;
    stopTimer();
    show(null);
  }

  /** The stop the page expected did not happen: watch the server again. */
  function resume() {
    state.expected = false;
    state.started = true;
    beat();
  }

  function start() {
    if (state.started) return;
    state.started = true;
    beat();
  }

  function wireReload() {
    const button = document.querySelector("[data-connection-reload]");
    if (!button) return;
    button.addEventListener("click", function () {
      window.location.reload();
    });
  }

  wireReload();
  // The bar's text wraps on a narrow window, which changes its height.
  if (window.addEventListener) window.addEventListener("resize", reserveSpace);
  // app.js fires mureo:ready once the CSRF token is loaded, so the first
  // heartbeat already carries it.
  document.addEventListener("mureo:ready", start);

  window.MUREO_CONNECTION = {
    reachable: reachable,
    unreachable: unreachable,
    expectDown: expectDown,
    resume: resume,
  };
})();
