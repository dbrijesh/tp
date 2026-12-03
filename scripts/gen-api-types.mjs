// Generates frontend/src/api/schema.json from the running API's OpenAPI document (a compact list of method, path and body fields).
// Usage: start the backend, then `npm run gen:api` in frontend/.  Set API_URL to point elsewhere.
import { writeFileSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const api = process.env.API_URL || "http://127.0.0.1:8000";
const res = await fetch(`${api}/openapi.json`);
if (!res.ok) { console.error(`Could not read ${api}/openapi.json (${res.status}). Is the backend running?`); process.exit(1); }
const spec = await res.json();
const schemas = spec.components?.schemas ?? {};
const out = [];
for (const [path, ops] of Object.entries(spec.paths)) {
  for (const [method, op] of Object.entries(ops)) {
    const ref = op.requestBody?.content?.["application/json"]?.schema?.$ref?.split("/").pop();
    const body = ref ? Object.keys(schemas[ref]?.properties ?? {}) : [];
    out.push({ method: method.toUpperCase(), path: path.replace("/api/v1", ""), query: (op.parameters ?? []).filter((p) => p.in === "query").map((p) => p.name), body });
  }
}
const dir = join(dirname(fileURLToPath(import.meta.url)), "../frontend/src/api");
mkdirSync(dir, { recursive: true });
writeFileSync(join(dir, "schema.json"), JSON.stringify(out.sort((a, b) => a.path.localeCompare(b.path)), null, 1));
console.log(`Wrote ${out.length} operations to frontend/src/api/schema.json`);
