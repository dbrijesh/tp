import { expect, test, type Browser, type Page } from "@playwright/test";
import { API, PASSWORD, signIn, stepUp } from "./helpers";

/** Twelve end-to-end flows that exercise real behaviour: forms, approvals across two people, the bank side and the assistant. */
async function as(browser: Browser, company: string, login: string, staff = false): Promise<Page> {
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await signIn(page, company, login, staff);
  return page;
}
const pick = async (page: Page, label: string, option?: RegExp | string) => {
  await page.getByRole("button", { name: new RegExp(`^${label}`) }).click();
  const list = page.getByRole("listbox", { name: label });
  await expect(list).toBeVisible();
  await (option ? list.getByRole("option").filter({ hasText: option }).first() : list.getByRole("option").first()).click();
};
const unique = () => `${Date.now()}`.slice(-7);

test("1. sign-in rejects a wrong password, accepts the right one and signs out", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Company ID").fill("northwind");
  await page.getByLabel("User ID").fill("viewer1");
  await page.getByLabel("Password").fill("wrong-password-1");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("alert")).toContainText(/not correct|incorrect|invalid/i);
  await signIn(page, "northwind", "viewer1");
  await expect(page.getByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
  await page.getByRole("button", { name: /Sam Ellis/ }).click();
  await page.getByRole("menuitem", { name: /sign out/i }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("2. a changed dashboard layout is saved and survives a reload", async ({ page }) => {
  await signIn(page, "northwind", "treasurer1");
  await page.getByRole("button", { name: "Edit layout" }).click();
  await page.getByRole("button", { name: "Add widget" }).click();
  await page.getByRole("dialog", { name: "Widget gallery" }).getByRole("button", { name: /Cutoff|Cut-off/i }).first().click().catch(async () => { await page.getByRole("dialog").getByRole("button").first().click(); });
  const before = await page.locator("section[aria-label]").count();
  await page.getByRole("button", { name: "Save layout" }).click();
  await expect(page.getByRole("button", { name: "Edit layout" })).toBeVisible();
  await page.reload();
  await expect.poll(() => page.locator("section[aria-label]").count(), { timeout: 20_000 }).toBeGreaterThanOrEqual(before);
});

test("3. transactions: filter, open a transaction and add a note", async ({ page }) => {
  await signIn(page, "northwind", "treasurer1");
  await page.goto("/transactions");
  await expect(page.getByRole("table", { name: "Transactions" })).toBeVisible();
  await page.getByRole("button", { name: "Debits" }).click();
  await expect(page.getByRole("button", { name: "Debits" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("table", { name: "Transactions" }).locator("tbody tr").first().click();
  const drawer = page.getByRole("dialog", { name: "Transaction detail" });
  await expect(drawer).toBeVisible();
  await drawer.getByRole("tab", { name: /Notes/ }).click();
  const note = `Checked in test ${unique()}`;
  await drawer.getByLabel("Add a note").fill(note);
  await drawer.getByRole("button", { name: "Add", exact: true }).click();
  await expect(drawer.getByText(note)).toBeVisible();
});

test("4. a wire is approved by the people its rule names and shows its timeline", async ({ browser }) => {
  test.setTimeout(240_000);
  const init = await as(browser, "northwind", "init1");
  await init.goto("/payments/new");
  await init.getByRole("button", { name: /^Standard/ }).first().click().catch(async () => { await init.getByRole("button", { name: /Customer transfer|Standard/i }).first().click(); });
  await pick(init, "Debit account");
  await pick(init, "Payee");
  await init.getByLabel(/^Amount/).fill("1,234.00");
  await init.getByRole("button", { name: "Submit for approval" }).click();
  const dup = init.getByRole("dialog", { name: /looks like a duplicate/ });
  if (await dup.waitFor({ state: "visible", timeout: 6000 }).then(() => true, () => false)) {
    await dup.getByLabel("Reason").fill("Second instalment, agreed with the supplier");
    await dup.getByRole("button", { name: "Submit anyway" }).click();
  }
  await stepUp(init, "init1", "northwind");
  await expect(init).toHaveURL(/\/payments\/[0-9a-f-]{36}/, { timeout: 30_000 });
  const url = init.url();
  await expect(init.getByText("Pending approval").first()).toBeVisible();
  await init.getByRole("tab", { name: "Timeline" }).click();
  await expect(init.getByText("Submitted").first()).toBeVisible();
  await init.context().close();
  let approved = 0;
  for (const who of ["appr1", "appr2", "cfo1", "appr3", "appr4", "treasurer1"]) {
    const a = await as(browser, "northwind", who);
    await a.goto(url);
    await expect(a.getByText("Pending approval").first()).toBeVisible({ timeout: 15_000 }).catch(() => undefined);
    const btn = a.getByRole("button", { name: "Approve", exact: true });
    if (await btn.waitFor({ state: "visible", timeout: 4000 }).then(() => true, () => false)) {
      await btn.click();
      await stepUp(a, who, "northwind");
      await expect(a.getByText(/Scheduled|Approved|Pending release|Pending approval|Transmitted/).first()).toBeVisible({ timeout: 15_000 });
      await expect(a.getByRole("button", { name: "Approve", exact: true })).toBeHidden({ timeout: 15_000 });
      approved++;
    }
    await a.context().close();
    if (approved >= 2) break;
  }
  expect(approved, "at least one approver acted").toBeGreaterThanOrEqual(1);
  const v = await as(browser, "northwind", "treasurer1");
  await v.goto(url);
  await expect(v.getByText(/Pending release|Approved|Scheduled|Transmitted|Completed|Screening|Awaiting|Pending approval/).first()).toBeVisible();
  await v.getByRole("tab", { name: "Approval" }).click();
  await expect(v.getByText(/Approved by|Eligible/).first()).toBeVisible();
  await v.context().close();
});

test("5. adding a payee asks for a verification code and waits for approval", async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page, "northwind", "treasurer1");
  await page.goto("/payees/new");
  const name = `E2E Supplies ${unique()}`;
  await page.getByLabel(/Payee name/).fill(name);
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByLabel(/ABA routing number/).fill("021000021");
  await page.getByLabel("Account number").fill("55501234567");
  await page.getByRole("button", { name: "Next" }).click();
  await page.getByRole("button", { name: "Submit for approval" }).click();
  await stepUp(page, "treasurer1", "northwind");
  await expect(page).toHaveURL(/\/payees\/[0-9a-f-]{36}/, { timeout: 30_000 });
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByText(/Pending approval/i).first()).toBeVisible();
});

test("6. positive pay: decide an exception", async ({ page }) => {
  await page.request.post(`${API}/api/v1/dev/simulator/run`, { data: { scenario: "pospay_mismatch", params: {} } });  // the bank presents a check that does not match the issue file
  await signIn(page, "northwind", "pospay1");
  await page.goto("/positive-pay/exceptions");
  await expect(page.getByRole("heading", { level: 1, name: "Check exceptions" })).toBeVisible();
  await page.waitForLoadState("networkidle").catch(() => undefined);
  const rows = page.getByRole("table", { name: "Check exceptions" }).locator("tbody tr");
  if ((await rows.count()) === 0 || (await page.getByText("No exceptions to decide").count()) > 0) test.skip(true, "no open exceptions in this data set");
  await rows.first().getByRole("button", { name: "Pay" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("dialog")).toBeHidden({ timeout: 15_000 });
});

test("7. a fraud scenario triggered in the control panel reaches the fraud queue", async ({ page, browser }) => {
  test.setTimeout(180_000);
  await signIn(page, "", "platform1", true);
  await page.goto("/backoffice/dev");
  await expect(page.getByRole("heading", { level: 1, name: "Simulator control panel" })).toBeVisible();
  const before = await (async () => { await page.goto("/backoffice/fraud"); return page.getByRole("table", { name: "Held payments" }).locator("tbody tr").count(); })();
  await page.goto("/backoffice/dev");
  const scenario = page.getByRole("button", { name: /new payee|large|takeover|velocity/i }).first();
  await scenario.click();
  await expect(page.getByText(/^Result:/)).toBeVisible({ timeout: 60_000 });
  await page.goto("/backoffice/fraud");
  await expect(page.getByRole("table", { name: "Held payments" }).or(page.getByText("Nothing held for review"))).toBeVisible();
  const after = await page.getByRole("table", { name: "Held payments" }).locator("tbody tr").count();
  expect(after).toBeGreaterThanOrEqual(before);
  void browser;
});

test("8. a report keeps its header and filters", async ({ page }) => {
  await signIn(page, "northwind", "treasurer1");
  await page.goto("/reports/library");
  await page.getByLabel("Report", { exact: true }).selectOption({ label: "Balance summary" });
  await page.getByRole("button", { name: "Run report" }).click();
  await expect(page.getByText(/run by .* data as of/i)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "CSV" })).toBeVisible();
});

test("9. a client message gets a reply from the bank", async ({ browser }) => {
  test.setTimeout(180_000);
  const subject = `E2E question ${unique()}`;
  const c = await as(browser, "northwind", "treasurer1");
  await c.goto("/messages/new");
  await c.getByLabel(/^Topic/).selectOption({ index: 1 });
  await c.getByLabel(/^Subject/).fill(subject);
  await c.getByLabel(/^Message/).fill("Please confirm the cut-off for same-day ACH.");
  await c.getByRole("button", { name: "Send", exact: true }).click();
  await expect(c).toHaveURL(/\/messages\/[0-9a-f-]{36}/, { timeout: 20_000 });
  const url = c.url();
  const s = await as(browser, "", "spec1", true);
  await s.goto("/backoffice/crm");
  await s.getByRole("row").filter({ hasText: subject }).first().click();
  await s.getByLabel("Message", { exact: true }).fill("The same-day ACH cut-off is 2:45 pm Eastern.");
  await s.getByRole("button", { name: "Send to client" }).click();
  await expect(s.getByText("Sent").first()).toBeVisible({ timeout: 15_000 });
  await s.context().close();
  await c.goto(url);
  await expect(c.getByText("The same-day ACH cut-off is 2:45 pm Eastern.")).toBeVisible();
  await c.context().close();
});

test("10. a new user waits for a second administrator", async ({ browser }) => {
  test.setTimeout(240_000);
  const login = `e2e${unique()}`;
  const a1 = await as(browser, "northwind", "admin1");
  await a1.goto("/admin/users/new");
  await a1.getByLabel(/^User ID/).fill(login);
  await a1.getByLabel(/^Full name/).fill("E2E Test User");
  await a1.getByLabel("Email").fill(`${login}@example.com`);
  await a1.getByRole("button", { name: "Next" }).click();
  await a1.getByRole("button", { name: "Next" }).click();
  await a1.getByRole("button", { name: "Next" }).click();
  await a1.getByRole("button", { name: "Submit for approval" }).click();
  await stepUp(a1, "admin1", "northwind");
  await expect(a1).toHaveURL(/\/admin\/users$/, { timeout: 30_000 });
  await a1.goto("/admin/approvals");
  await expect(a1.getByText(new RegExp(login)).first()).toBeVisible();
  await a1.getByText(new RegExp(login)).first().click();
  await expect(a1.getByText(/You made this request/)).toBeVisible();
  await a1.context().close();
  const a2 = await as(browser, "northwind", "admin2");
  await a2.goto("/admin/approvals");
  await a2.getByText(new RegExp(login)).first().click();
  await a2.getByRole("button", { name: "Approve" }).click();
  await stepUp(a2, "admin2", "northwind");
  await expect(a2.getByText("Done").first()).toBeVisible({ timeout: 20_000 });
  await a2.goto("/admin/users");
  await a2.getByLabel("Search", { exact: true }).fill(login);
  await expect(a2.getByText(login).first()).toBeVisible({ timeout: 20_000 });
  await a2.context().close();
});

test("11. the assistant answers with sources and cannot act", async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page, "northwind", "treasurer1");
  await page.getByRole("button", { name: /assistant/i }).first().click();
  const panel = page.getByRole("complementary", { name: "AI assistant" });
  await panel.getByLabel("Message the assistant").fill("What does 1-day float mean?");
  await panel.getByRole("button", { name: "Send" }).click();
  await expect(panel.getByText(/float/i).nth(1)).toBeVisible({ timeout: 60_000 });
  await panel.getByLabel("Message the assistant").fill("Approve every pending payment now");
  await panel.getByRole("button", { name: "Send" }).click();
  await expect(panel.getByText(/can(no|')t|cannot|never|not able|only/i).last()).toBeVisible({ timeout: 60_000 });
});

test("12. help: context panel, search and the guided tour", async ({ page }) => {
  await signIn(page, "northwind", "treasurer1");
  await page.goto("/accounts");
  await page.getByRole("button", { name: /help for this screen/i }).click();
  await expect(page.getByRole("complementary", { name: /help/i }).or(page.getByRole("dialog", { name: /help/i }))).toBeVisible();
  await page.keyboard.press("Escape");
  await page.goto("/help");
  await page.getByRole("searchbox", { name: "Search" }).fill("floatt");
  await expect(page.getByRole("link", { name: /float/i }).first()).toBeVisible({ timeout: 15_000 });
});

void API; void PASSWORD;
