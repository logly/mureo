// The basic-setup credential-guard row on Codex says the hooks need trusting.
//
// Run with:  node --test tests/js/*.test.js
//
// Codex runs a hook only after the user has trusted it in Codex (/hooks), so
// a guard that is on disk is not yet a guard that runs. The row says so on
// Codex, the same way it notes that Claude Desktop has no hook surface.
//
// MUREO.t here returns the KEY, so these assertions are about which string
// was chosen, never about wording; the wording is pinned in
// tests/test_web_assets_codex_hook_trust.py, in both locales.

const test = require("node:test");
const assert = require("node:assert/strict");

const { loadDashboardPage } = require("./dom_harness.js");

const TRUST_KEY = "wizard.basic.auth_hook_codex_trust";
const DESKTOP_KEY = "wizard.basic.auth_hook_desktop_na";

function hookRow(host) {
  const status = {
    host: host,
    setup_parts: { mureo_mcp: true, auth_hook: true, skills: true },
  };
  const page = loadDashboardPage({});
  page.sandbox.MUREO.state.status = status;
  page.sandbox.MUREO_DASHBOARD_SETUP.renderBasicSection(status);
  const rows = page.root
    .querySelector("[data-dashboard-basic-list]")
    .querySelectorAll("li");
  const row = rows.find((li) => li.textContent.includes("wizard.basic.auth_hook"));
  assert.ok(row, "the credential-guard row must render");
  return row;
}

test.describe("the credential-guard row names the Codex trust step", function () {
  test.it("annotates the row on Codex", function () {
    const row = hookRow("codex");
    assert.ok(row.textContent.includes(TRUST_KEY), row.textContent);
    assert.ok(!row.textContent.includes(DESKTOP_KEY), row.textContent);
    // The guard can be installed and removed on Codex like anywhere else.
    assert.ok(row.querySelector('[data-basic-remove="auth_hook"]'));
  });

  test.it("does not annotate the row on Claude Code", function () {
    const row = hookRow("claude-code");
    assert.ok(!row.textContent.includes(TRUST_KEY), row.textContent);
  });

  test.it("keeps the Desktop note on Claude Desktop", function () {
    const row = hookRow("claude-desktop");
    assert.ok(row.textContent.includes(DESKTOP_KEY), row.textContent);
    assert.ok(!row.textContent.includes(TRUST_KEY), row.textContent);
  });
});
