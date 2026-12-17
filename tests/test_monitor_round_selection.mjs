import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

// Run the exact dashboard script with synthetic fetch ordering; no live server.
const script = fs.readFileSync(new URL("../monitor.py", import.meta.url), "utf8")
  .split("<script>")[1].split("</script>")[0];
const makeDashboard = new Function("document", "fetch", "setInterval",
  script.replace("refresh();setInterval(refresh,2000);", "return { refresh, loadHistory };"));
const runs = ["aaaaaaaa", "bbbbbbbb"];
const row = (run_id) => ({ run_id, started_at: 1, at: 1, phase: "done" });
const response = (body) => Promise.resolve({ ok: true, json: async () => body });

async function setup() {
  const node = () => ({
    children: [], textContent: "",
    replaceChildren() { this.children = []; },
    append(child) { this.children.push(child); },
  });
  const nodes = Object.fromEntries(["#state", "#events", "#history", "#detail", "#more"]
    .map((id) => [id, node()]));
  const pending = new Map();
  const document = { querySelector: (id) => nodes[id], createElement: node };
  const fetch = (url) => {
    if (url === "/api/status") return response({});
    if (url === "/api/events") return response({ events: runs.map(row) });
    if (url === "/api/history") return response({ rounds: runs.map(row) });
    const id = new URL(url, "http://unused.invalid").searchParams.get("run_id");
    return new Promise((resolve, reject) => pending.set(id, {
      success: () => resolve({ ok: true, json: async () => row(id) }),
      failure: () => reject(new Error("offline")),
    }));
  };
  const dashboard = makeDashboard(document, fetch, () => {});
  await dashboard.refresh();
  await dashboard.loadHistory();
  return {
    click(source, i) {
      return source === "recent" ? nodes["#events"].children[i].children[0].onclick()
        : nodes["#history"].children[i].onclick();
    },
    finish(id) { pending.get(id).success(); },
    fail(id) { pending.get(id).failure(); },
    detail() { return nodes["#detail"].textContent; },
    selected() { return JSON.parse(nodes["#detail"].textContent).run_id; },
  };
}

for (const [first, second] of [["recent","recent"],["history","history"],["recent","history"],["history","recent"]]) {
  test(`latest selected round remains visible: ${first} to ${second}`, async () => {
    const p = await setup();
    const a = p.click(first, 0);
    const b = p.click(second, 1);
    p.finish(runs[1]);
    await b;
    assert.equal(p.selected(), runs[1]);
    p.finish(runs[0]);
    await a;
    assert.equal(p.selected(), runs[1]);
  });
}

test("one selection still displays normally", async () => {
  const p = await setup();
  const result = p.click("history", 0);
  p.finish(runs[0]);
  await result;
  assert.equal(p.selected(), runs[0]);
});

test("late stale network failure leaves the new detail intact", async () => {
  const p = await setup();
  const a = p.click("recent", 0);
  const b = p.click("history", 1);
  p.finish(runs[1]);
  await b;
  p.fail(runs[0]);
  await a;
  assert.equal(p.selected(), runs[1]);
});

test("latest network failure is not overwritten by older success", async () => {
  const p = await setup();
  const a = p.click("recent", 0);
  const b = p.click("history", 1);
  p.fail(runs[1]);
  await b;
  assert.equal(p.detail(), "读取轮次失败");
  p.finish(runs[0]);
  await a;
  assert.equal(p.detail(), "读取轮次失败");
});
