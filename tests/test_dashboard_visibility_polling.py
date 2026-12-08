"""Deterministic visibility-polling regression test for the dashboard.

This Node.js DOM shim tests the real dashboard polling code; it is not a
substitute for authenticated browser/mobile testing.
"""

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


def test_dashboard_pauses_polling_when_hidden_and_refreshes_when_visible():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")

    dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")
    start = dashboard.index("let timer = null;")
    end = dashboard.index("let manualRunCooldownUntil = 0;", start)
    polling_source = dashboard[start:end]

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

const listeners = new Map();
const intervals = new Map();
const cleared = [];
let nextInterval = 1;
let refreshCalls = 0;

const document = {
  visibilityState: "visible",
  addEventListener(name, callback) {
    listeners.set(name, callback);
  }
};

function setInterval(callback, delay) {
  const id = nextInterval++;
  intervals.set(id, { callback, delay });
  return id;
}

function clearInterval(id) {
  cleared.push(id);
  intervals.delete(id);
}

function refreshDashboard() {
  refreshCalls += 1;
}

const context = {
  document,
  setInterval,
  clearInterval,
  refreshDashboard,
  Promise
};
vm.createContext(context);
vm.runInContext(
  __POLLING_SOURCE__ +
  "\nglobalThis.startDashboardPolling = startDashboardPolling;",
  context
);

const onVisibilityChange = listeners.get("visibilitychange");
assert.equal(typeof onVisibilityChange, "function");

vm.runInContext("connected = true;", context);
context.startDashboardPolling();
assert.equal(intervals.size, 1, "visible connected dashboard starts polling");
assert.equal([...intervals.values()][0].delay, 30000);

document.visibilityState = "hidden";
onVisibilityChange();
assert.equal(intervals.size, 0, "hidden dashboard stops its interval");
assert.deepEqual(cleared, [1]);

document.visibilityState = "visible";
onVisibilityChange();
assert.equal(intervals.size, 1, "visible dashboard restarts its interval");
assert.equal([...intervals.values()][0].delay, 30000);
assert.equal(refreshCalls, 1, "returning to the tab triggers one immediate refresh");

document.visibilityState = "hidden";
onVisibilityChange();
assert.equal(intervals.size, 0);
assert.deepEqual(cleared, [1, 2]);

vm.runInContext("connected = false;", context);
document.visibilityState = "visible";
onVisibilityChange();
assert.equal(intervals.size, 0, "disconnected dashboard does not restart polling");
assert.equal(refreshCalls, 1, "disconnected dashboard does not refresh");
"""

    harness = harness.replace(
        "__POLLING_SOURCE__",
        json.dumps(polling_source),
    )
    result = subprocess.run(
        [node, "-e", harness],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
