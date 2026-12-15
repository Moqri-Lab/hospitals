import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const homeSrc = fs.readFileSync(path.join(root, "assets", "js", "home.js"), "utf8");

test("start() treats us-states.json failure as non-fatal and guards map rendering", () => {
  assert.match(homeSrc, /load\("assets\/us-states\.json"\)\.catch\(\(\)\s*=>\s*null\)/);
  assert.match(homeSrc, /if\s*\(\s*shapes\s*\)\s*\{[\s\S]*createMap\(/);
  assert.match(homeSrc, /mapCard\.hidden\s*=\s*true/);
  assert.match(homeSrc, /#active-row[\s\S]*err\s+instanceof\s+Error/);
});
