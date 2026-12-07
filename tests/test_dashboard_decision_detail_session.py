import json
import shutil
import subprocess
from pathlib import Path

import pytest


DASHBOARD_PATH = (
    Path(__file__).parents[1]
    / "src"
    / "sanny_crypto"
    / "static"
    / "paper_dashboard.html"
)


def test_old_detail_request_cannot_remove_new_session_request():
    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")

    dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")

    clear_start = dashboard.index("function clearDecisionDetailSession(){")
    clear_end = dashboard.index("\nconst decisionPageSize", clear_start)
    clear_function = dashboard[clear_start:clear_end]

    load_start = dashboard.index("async function loadDecisionDetailOnExpand(card){")
    load_end = dashboard.index('\n\n$("expandDecisionsBtn")', load_start)
    load_function = dashboard[load_start:load_end]

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

const clearFunction = __CLEAR_FUNCTION__;
const loadFunction = __LOAD_FUNCTION__;
const auditId = "a".repeat(32);
const pending = [];

const context = {
  connected: true,
  Promise,
  request(path) {
    return new Promise((resolve, reject) => pending.push({ path, resolve, reject }));
  },
  obj(value) {
    return value && typeof value === "object" ? value : {};
  },
  buildDecisionRecords() { return []; },
  renderDecisionExplorer() {},
  document: { querySelectorAll() { return []; } },
  showToast() {}
};

vm.createContext(context);
vm.runInContext(`
  let decisionPageGeneration = 1;
  const decisionDetailCache = new Map();
  const decisionDetailRequests = new Map();
  const decisionAuditRows = [{ audit_id: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" }];
  ${clearFunction}
  ${loadFunction}
  globalThis.clearDecisionDetailSession = clearDecisionDetailSession;
  globalThis.loadDecisionDetailOnExpand = loadDecisionDetailOnExpand;
  globalThis.decisionDetailRequests = decisionDetailRequests;
`, context);

function card() {
  return {
    dataset: { auditId, pair: "btc_jpy" },
    querySelector() {
      return { hidden: true, textContent: "" };
    }
  };
}

(async () => {
  const oldCall = context.loadDecisionDetailOnExpand(card());
  assert.equal(pending.length, 1);
  const oldTask = context.decisionDetailRequests.get(auditId);
  assert.ok(oldTask);

  // Logout/session reset clears the old request registry.
  context.clearDecisionDetailSession();
  assert.equal(context.decisionDetailRequests.has(auditId), false);

  // A new session starts loading the same audit before the old request settles.
  const newCall = context.loadDecisionDetailOnExpand(card());
  assert.equal(pending.length, 2);
  const newTask = context.decisionDetailRequests.get(auditId);
  assert.ok(newTask);
  assert.notStrictEqual(oldTask, newTask);

  pending[0].resolve({ decision: {} });
  await oldCall;

  // The stale task must not delete the newer task's registry entry.
  assert.strictEqual(context.decisionDetailRequests.get(auditId), newTask);

  pending[1].resolve({ decision: {} });
  await newCall;
  assert.equal(context.decisionDetailRequests.has(auditId), false);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    harness = harness.replace(
        "__CLEAR_FUNCTION__", json.dumps(clear_function)
    ).replace("__LOAD_FUNCTION__", json.dumps(load_function))

    result = subprocess.run(
        [shutil.which("node"), "-e", harness],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
