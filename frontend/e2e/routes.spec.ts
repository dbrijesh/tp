import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { signIn } from "./helpers";

/** Visits every screen in the route registry as a user who can see it and fails on crashes, console errors and unloaded content. */
const src = readFileSync(new URL("../src/app/routes.tsx", import.meta.url), "utf8");
const routes = [...src.matchAll(/\{ screen: "([^"]+)", path: "([^"]+)".*\}/g)].map((m) => ({ screen: m[1], path: m[2], staff: /staff: true/.test(m[0]) }));

async function visit(page: Page, path: string, errors: string[]) {
  await page.goto(path);
  await expect(page.locator("h1").first()).toBeVisible({ timeout: 15_000 });
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => undefined);
  expect(await page.getByText("We could not load this").count(), `${path} shows an error state`).toBe(0);
  expect(await page.getByText("You do not have access to this screen").count(), `${path} is not open to this user`).toBe(0);
  if (errors.length) throw new Error(`${path} console: ${errors.slice(0, 2).join(" | ").slice(0, 400)}`);
}

const groups: { name: string; company: string; login: string; staff: boolean; match: (p: string) => boolean }[] = [
  { name: "client (treasurer)", company: "northwind", login: "treasurer1", staff: false, match: (p) => !p.startsWith("/admin") && p !== "/integration/api" },
  { name: "client (administrator)", company: "northwind", login: "admin1", staff: false, match: (p) => p.startsWith("/admin") || p === "/integration/api" },
  { name: "back office", company: "", login: "platform1", staff: true, match: () => true },
];

for (const g of groups) {
  test(`every ${g.name} screen renders`, async ({ page }) => {
    test.setTimeout(900_000);
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("console", (m) => { if (m.type() === "error" && !/favicon|Failed to load resource/.test(m.text())) errors.push(m.text()); });
    await signIn(page, g.company, g.login, g.staff);
    const failures: string[] = [];
    for (const r of routes.filter((x) => x.staff === g.staff && g.match(x.path) && !x.path.includes(":"))) {
      errors.length = 0;
      try { await visit(page, r.path, errors); } catch (e) { failures.push(`${r.path}: ${String((e as Error).message).split("\n")[0]}`); }
    }
    expect(failures).toEqual([]);
  });
}
