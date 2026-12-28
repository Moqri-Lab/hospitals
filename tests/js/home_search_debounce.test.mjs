import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const homeSrc = fs.readFileSync(path.join(root, "assets", "js", "home.js"), "utf8");

test("search input updates view.query.q immediately before debounce timer", () => {
  const match = /\$\("#q"\)\.addEventListener\("input",\s*\(e\)\s*=>\s*\{([\s\S]*?)\}\);/.exec(homeSrc);
  assert.ok(match, "#q input listener not found");
  const body = match[1];
  const assignIdx = body.indexOf("view.query.q");
  const timeoutIdx = body.indexOf("setTimeout");
  assert.ok(assignIdx !== -1 && timeoutIdx !== -1 && assignIdx < timeoutIdx,
    "view.query.q must be assigned synchronously before setTimeout()");
});

test("export_uses_live_search_before_render", async (t) => {
  const elements = new Map();
  const noop = () => {};
  function el(key) {
    if (!elements.has(key)) elements.set(key, Object.assign(new EventTarget(), {
      classList: { add: noop, remove: noop, toggle: noop }, setAttribute: noop,
      querySelector: el, querySelectorAll: () => [], click: noop, remove: noop,
    }));
    return elements.get(key);
  }
  const data = {
    columns: ["ccn", "name", "state", "city", "facility_type"],
    rows: [["010001", "First", "AL", "Dothan", "Hospital"], ["020006", "Second", "AK", "Homer", "Hospital"]],
    totals: {},
  };
  globalThis.document = Object.assign(el("document"), { body: { append: noop }, createElement: el });
  globalThis.location = { search: "", pathname: "/" };
  globalThis.history = { replaceState: noop };
  t.after(() => {
    delete globalThis.document;
    delete globalThis.location;
    delete globalThis.history;
  });
  t.mock.method(globalThis, "fetch", async url => ({ ok: true, json: () => url === "data.json" ? data : [] }));
  t.mock.method(globalThis, "setTimeout", noop); // Hold the render until after the click.
  let csv;
  t.mock.method(URL, "createObjectURL", blob => { csv = blob; return "blob:test"; });

  await import("../../assets/js/home.js");
  el("#q").value = "020006";
  el("#q").dispatchEvent(new Event("input"));
  el("#export").dispatchEvent(new Event("click"));

  const rows = (await csv.text()).trimEnd().split("\r\n").slice(1);
  assert.deepEqual(rows.map(row => row.split(",")[0]), ["020006"]);
  assert.match(el("#toast").textContent, /^Exported 1 hospitals?$/);
});
