import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const monitor = readFileSync(new URL("../monitor.py", import.meta.url), "utf8");
const historyScript = monitor.split("<script>")[1].split("async function refresh()")[0];
const row = { run_id: "round001", started_at: 100 };
const page = (status, rounds = [], next_before = null) =>
  ({ ok: true, json: async () => ({ status, rounds, next_before }) });

function monitorHistory(responses) {
  const more = { textContent: "加载历史", disabled: false };
  const rows = [];
  const calls = [];
  const document = {
    querySelector: (selector) => selector === "#more"
      ? more : { append: (button) => rows.push(button.textContent) },
    createElement: () => ({}),
  };
  const fetch = async (url) => {
    const value = responses[calls.length];
    calls.push(url);
    if (value instanceof Error) throw value;
    return value;
  };
  const load = runInNewContext(historyScript + "\nloadHistory", { document, fetch });
  return { load, more, rows, calls };
}

for (const [label, response, caption] of [
  ["database not started", page("not_started"), "暂无历史，点击重试"],
  ["empty first page", page("ok"), "暂无历史，点击重试"],
  ["database read error", page("error"), "加载失败，点击重试"],
  ["malformed page", { ok: true, json: async () => ({ status: "ok", rounds: [row] }) }, "加载失败，点击重试"],
  ["malformed row", page("ok", [row, null]), "加载失败，点击重试"],
  ["HTTP error", { ok: false }, "加载失败，点击重试"],
  ["network error", new Error("offline"), "加载失败，点击重试"],
]) {
  test("first page can be retried after " + label, async () => {
    const { load, more, rows, calls } = monitorHistory([response, page("ok", [row])]);
    await load();
    assert.equal(more.textContent, caption);
    assert.equal(more.disabled, false);
    assert.equal(rows.length, 0);
    await load();
    await load();
    assert.deepEqual(calls, ["/api/history", "/api/history"]);
    assert.equal(rows.length, 1);
    assert.equal(more.textContent, "已到最早记录");
    assert.equal(more.disabled, true);
  });
}

test("page failure preserves cursor; a double click loads only one page", async () => {
  let resolvePage;
  const pending = new Promise((resolve) => { resolvePage = resolve; });
  const { load, more, rows, calls } = monitorHistory([
    pending, page("error"), page("ok", [{ ...row, run_id: "round002" }]),
  ]);
  const first = load();
  assert.equal(more.disabled, true);
  const duplicate = load();
  resolvePage(page("ok", [row], 42));
  await Promise.all([first, duplicate]);
  assert.deepEqual(calls, ["/api/history"]);
  assert.equal(rows.length, 1);
  assert.equal(more.disabled, false);
  await load();
  assert.equal(more.textContent, "加载失败，点击重试");
  await load();
  await load();
  assert.deepEqual(calls, ["/api/history", "/api/history?before=42", "/api/history?before=42"]);
  assert.equal(rows.length, 2);
  assert.equal(more.disabled, true);
});
