// HELP-03: every screen in the backend registry must be routed by the frontend, and every routed screenId must exist in the registry.
// Auth screens (login, mfa, forgot-password, first-login) are routed in App.tsx, not in the route table.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const registry = readFileSync(join(root, "backend/app/core/screens.py"), "utf8");
const routes = readFileSync(join(root, "frontend/src/app/routes.tsx"), "utf8");
const app = readFileSync(join(root, "frontend/src/App.tsx"), "utf8");

const backend = new Set([...registry.matchAll(/^\s*\("([a-z0-9-]+)",\s*"/gm)].map((m) => m[1]));
const routed = new Set([...routes.matchAll(/screen: "([a-z0-9-]+)"/g)].map((m) => m[1]));
const authScreens = new Set(["login", "mfa", "forgot-password", "first-login"]);
for (const s of authScreens) if (app.includes(s === "forgot-password" ? "/forgot-password" : s === "first-login" ? "/activate" : `/${s}`) || s === "mfa") routed.add(s);

// Public pages that are routed in App.tsx because they sit outside the signed-in shell.
if (app.includes('path="/onboard"')) routed.add("onboard-apply");

const missing = [...backend].filter((s) => !routed.has(s));
const unknown = [...routed].filter((s) => !backend.has(s));
if (backend.size < 100) { console.error(`Only ${backend.size} screens parsed from the registry; the parser is out of date.`); process.exit(2); }
if (missing.length || unknown.length) {
  if (missing.length) console.error(`Screens in the registry with no frontend route (${missing.length}): ${missing.join(", ")}`);
  if (unknown.length) console.error(`Routed screens that are not in the registry (${unknown.length}): ${unknown.join(", ")}`);
  process.exit(1);
}
console.log(`Screen registry OK: ${backend.size} screens, all routed.`);
