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
