// hosted_connect.js — the Connect control for a hosted MCP the host can
// register itself: TikTok's official MCP on Codex. One component, used by
// the setup wizard's TikTok card (wizard_install_slots.js) and the Setup
// tab's TikTok row (dashboard_setup.js); loaded before both, which read
// window.MUREO_HOSTED_CONNECT at call time. The wizard's completed step
// (wizard.js) reads it too, to drop the TikTok reminder once connected.
//
// Pressing Connect asks the server (POST /api/providers/connect) to run the
// host's own `mcp add` / `mcp login`, which opens the provider's sign-in in
// the browser. The page then asks /api/providers/hosted-status until the
// host reports a stored credential; fetchStatus is also the Setup tab's one
// reader of that route. When mureo finds no executable to run (`manual`),
// the steps for the host app's own settings screen are shown with the
// endpoint to paste instead.
//
// The poll belongs to the provider, not to one control: a redraw (language
// switch, dashboard refresh) between the click and the end of the sign-in
// builds a new control, which picks the running poll up, and the poll
// reports to whichever control was built last.

(function () {
  "use strict";

  // How often, and for how long, the page asks whether the sign-in is done.
  // POLL_LIMIT_MS equals the server's sign-in limit (_SIGNIN_TIMEOUT_S in
  // mureo/providers/hosted_signin.py, 10 minutes): a sign-in finished at
  // any point before the server ends it is still seen. Keep them equal.
  const POLL_INTERVAL_MS = 3000;
  const POLL_LIMIT_MS = 10 * 60 * 1000;
  const POLL_COUNT = Math.ceil(POLL_LIMIT_MS / POLL_INTERVAL_MS);

  // The providers this control can connect: the endpoint (also shown by the
  // other hosts' setup cards) and the prefix of the control's i18n keys.
  const PROVIDERS = {
    "tiktok-ads-official": {
      url: "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer",
      keys: "connector.tiktok_codex_",
    },
  };

  // The note of each refusal the control explains itself.
  const REFUSAL_NOTES = {
    server_name_conflict: "conflict",
    server_disabled: "disabled",
  };

  // Per provider: the running poll ({ left, active }) and the control built
  // last (the one a poll reports to).
  const polls = {};
  const latest = {};

  function endpointUrl(providerId) {
    const entry = PROVIDERS[providerId];
    return entry ? entry.url : null;
  }

  function setText(el, key) {
    el.textContent = MUREO.t(key);
    el.setAttribute("data-i18n", key);
  }

  function key(ctx, name) {
    return PROVIDERS[ctx.providerId].keys + name;
  }

  function pollActive(providerId) {
    return Boolean(polls[providerId] && polls[providerId].active);
  }

  function build(providerId, opts) {
    if (!PROVIDERS[providerId]) return null;
    const node = document.createElement("div");
    node.className = "hosted-connect";
    node.setAttribute("data-hosted-connect", providerId);
    const note = document.createElement("p");
    note.className = "dashboard-provider-hosted-note";
    note.setAttribute("data-hosted-connect-note", "");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary";
    btn.setAttribute("data-hosted-connect-button", "");
    node.appendChild(note);
    node.appendChild(btn);
    const ctx = { providerId: providerId, options: opts || {}, node: node, note: note, btn: btn };
    latest[providerId] = ctx;
    const running = pollActive(providerId);
    setText(note, key(ctx, running ? "started" : "idle"));
    setText(btn, key(ctx, running ? "again" : "button"));
    btn.addEventListener("click", function () {
      connect(ctx);
    });
    return node;
  }

  async function connect(ctx) {
    ctx.btn.disabled = true;
    let res = null;
    try {
      res = await MUREO.postJson("/api/providers/connect", {
        provider_id: ctx.providerId,
        host: ctx.options.host,
      });
    } catch (_e) {
      res = null;
    }
    ctx.btn.disabled = false;
    const outcome = MUREO.postOutcome(res);
    const status = outcome.ok ? outcome.body.status : null;
    if (status === "ok") return showStarted(ctx);
    if (status === "noop") return showConnected(ctx);
    if (status === "manual") return showManual(ctx);
    if (REFUSAL_NOTES[outcome.code]) {
      return setText(ctx.note, key(ctx, REFUSAL_NOTES[outcome.code]));
    }
    MUREO.toast(MUREO.t("app.toast_operation_failed"), "error");
  }

  function showStarted(ctx) {
    setText(ctx.note, key(ctx, "started"));
    setText(ctx.btn, key(ctx, "again"));
    startPoll(ctx.providerId);
  }

  // One loop per provider: a second press only refills `left`.
  function startPoll(providerId) {
    const poll = polls[providerId] || (polls[providerId] = { left: 0, active: false });
    poll.left = POLL_COUNT;
    if (poll.active) return;
    poll.active = true;
    schedule(providerId);
  }

  function schedule(providerId) {
    setTimeout(function () {
      tick(providerId);
    }, POLL_INTERVAL_MS);
  }

  // Ends on connected or once the attempts run out; either way it reports
  // to the control built last, wherever that is now.
  async function tick(providerId) {
    const poll = polls[providerId];
    poll.left -= 1;
    if (await readConnected(providerId)) {
      poll.active = false;
      return showConnected(latest[providerId]);
    }
    if (poll.left > 0) return schedule(providerId);
    poll.active = false;
    const ctx = latest[providerId];
    setText(ctx.note, key(ctx, "timeout"));
  }

  // The hosted providers' connected state, `{provider_id: bool}`, as the
  // host's own listing reports it. Never rejects: a failed request reads
  // `{}`, which shows every hosted row as not connected.
  async function fetchStatus() {
    try {
      const res = await MUREO.postJson("/api/providers/hosted-status", {});
      return (res && res.body && res.body.hosted_connected) || {};
    } catch (_e) {
      return {};
    }
  }

  async function readConnected(providerId) {
    return (await fetchStatus())[providerId] === true;
  }

  // Remove `node` from the page once the provider reads connected; a status
  // that cannot be read leaves it in place.
  function dropWhenConnected(providerId, node) {
    readConnected(providerId).then(function (connected) {
      if (connected && node.parentNode) node.parentNode.removeChild(node);
    });
  }

  function showConnected(ctx) {
    setText(ctx.note, key(ctx, "connected"));
    if (ctx.btn.parentNode) ctx.btn.parentNode.removeChild(ctx.btn);
    const onConnected = ctx.options.onConnected;
    if (typeof onConnected === "function") onConnected(ctx.providerId);
  }

  function showManual(ctx) {
    setText(ctx.note, key(ctx, "manual"));
    if (ctx.btn.parentNode) ctx.btn.parentNode.removeChild(ctx.btn);
    if (ctx.node.querySelector(".connector-url-row")) return;
    ctx.node.appendChild(
      window.MUREO_CONNECTOR_ROW.buildEndpointCopyRow(endpointUrl(ctx.providerId))
    );
  }

  window.MUREO_HOSTED_CONNECT = {
    build: build,
    endpointUrl: endpointUrl,
    fetchStatus: fetchStatus,
    dropWhenConnected: dropWhenConnected,
  };
})();
