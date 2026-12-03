import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { signIn } from "./helpers";

/** WCAG 2.1 A and AA checks on the main flows. Serious and critical findings fail the build. */
async function scan(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("h1").first()).toBeVisible({ timeout: 15_000 });
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => undefined);
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const bad = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(bad.map((v) => `${v.id}: ${v.help} (${v.nodes.length}) ${v.nodes[0]?.target?.join(" ")}`), `${path} accessibility`).toEqual([]);
}

test("sign-in screens are accessible", async ({ page }) => {
  for (const p of ["/login", "/backoffice/login", "/forgot-password"]) await scan(page, p);
});

test("client screens are accessible", async ({ page }) => {
  test.setTimeout(300_000);
  await signIn(page, "northwind", "treasurer1");
  for (const p of ["/", "/accounts", "/transactions", "/payments", "/payments/new", "/payees", "/fraud", "/liquidity/position", "/reports/library", "/messages", "/help", "/academy"]) await scan(page, p);
});

test("back office screens are accessible", async ({ page }) => {
  test.setTimeout(300_000);
  await signIn(page, "", "platform1", true);
  for (const p of ["/backoffice", "/backoffice/clients", "/backoffice/ops", "/backoffice/fraud", "/backoffice/dev"]) await scan(page, p);
});

test("keyboard users can reach the main content and open help", async ({ page }) => {
  await signIn(page, "northwind", "treasurer1");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: /skip to (main )?content/i })).toBeFocused();
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: /help for this screen/i }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("complementary", { name: /help/i }).or(page.getByRole("dialog", { name: /help/i }))).toBeVisible();
  await page.keyboard.press("Escape");
});
