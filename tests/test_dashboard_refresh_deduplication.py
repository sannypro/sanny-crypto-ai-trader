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


def _run_refresh_harness(scenario):
    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")

    dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")
    start = dashboard.index("function refreshDashboard(showNotice=false){")
    end = dashboard.index("\n\nasync function connect(){", start)
    refresh_function = dashboard[start:end]

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const refreshFunction = __REFRESH_FUNCTION__;
function makeContext() {
  const pending = [];
  const elements = new Map();
  const renderCounts = { performance: 0, decisions: 0, shadows: 0 };
  const context = {
    connected: true,
    refreshing: false,
    refreshPromise: null,
    dashboardSessionGeneration: 1,
    timer: null,
    Promise,
    Date,
    console,
    request(path) {
      return new Promise((resolve, reject) => pending.push({ path, resolve, reject }));
    },
    $(id) {
      if (!elements.has(id)) {
        elements.set(id, {
          textContent: "",
          classList: { add() {}, remove() {} }
        });
      }
      return elements.get(id);
    },
    setConnection() {},
    setText() {},
    obj(value) { return value && typeof value === "object" ? value : {}; },
    yen(value) { return String(value ?? "—"); },
    safe(value) { return String(value ?? "—"); },
    showToast() {},
    renderPerformance() { renderCounts.performance += 1; },
    renderStrategyAttribution() {},
    renderBot() {},
    renderCycleInsight() {},
    renderToday() {},
    renderPositions() {},
    renderOrders() {},
    renderPositionActivity() {},
    renderDecisions() { renderCounts.decisions += 1; },
    renderShadowTrades() { renderCounts.shadows += 1; },
    clearDecisionDetailSession() {},
    setAuthUI() {},
    pending,
    renderCounts
  };
  vm.createContext(context);
  vm.runInContext(refreshFunction + "\nglobalThis.refreshDashboard = refreshDashboard;", context);
  return context;
}
async function resolveBatch(context, startIndex) {
  const batch = context.pending.slice(startIndex, startIndex + 5);
  assert.equal(batch.length, 5, "each refresh must issue exactly five requests");
  for (const item of batch) item.resolve({});
}
(async () => {
  if (__SCENARIO__ === "single-flight") {
    const context = makeContext();
    const first = context.refreshDashboard(false);
    const second = context.refreshDashboard(true);
    assert.strictEqual(first, second, "overlapping triggers must share the same promise");
    assert.equal(context.pending.length, 5, "overlapping triggers must not duplicate endpoint requests");
    await resolveBatch(context, 0);
    await first;
    assert.equal(context.renderCounts.performance, 1);
    assert.equal(context.renderCounts.decisions, 1);
    assert.equal(context.renderCounts.shadows, 1);
  } else if (__SCENARIO__ === "stale-session") {
    const context = makeContext();
    const oldTask = context.refreshDashboard(false);
    const oldBatchStart = 0;

    // Simulate logout followed by a new authenticated session before old requests finish.
    context.dashboardSessionGeneration += 1;
    context.connected = false;
    context.refreshPromise = null;
    context.refreshing = false;
    context.connected = true;
    context.dashboardSessionGeneration += 1;

    const newTask = context.refreshDashboard(false);
    assert.notStrictEqual(oldTask, newTask);
    assert.strictEqual(context.refreshPromise, newTask);
    assert.equal(context.pending.length, 10);

    await resolveBatch(context, oldBatchStart);
    await oldTask;
    assert.equal(context.renderCounts.performance, 0, "old-session responses must not render");
    assert.strictEqual(context.refreshPromise, newTask, "old task must not clear the new session lock");

    await resolveBatch(context, 5);
    await newTask;
    assert.equal(context.renderCounts.performance, 1, "new-session response should render once");
    assert.equal(context.refreshPromise, null, "current task should release its own lock");
  } else {
    throw new Error("Unknown test scenario");
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""
    harness = harness.replace("__REFRESH_FUNCTION__", json.dumps(refresh_function))
    harness = harness.replace("__SCENARIO__", json.dumps(scenario))
    result = subprocess.run(
        [shutil.which("node"), "-e", harness],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("scenario", ["single-flight", "stale-session"])
def test_dashboard_refresh_single_flight_and_session_invalidation(scenario):
    _run_refresh_harness(scenario)
