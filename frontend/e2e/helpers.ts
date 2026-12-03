import { expect, type Page } from "@playwright/test";

export const API = process.env.E2E_API || "http://127.0.0.1:8010";
export const PASSWORD = "Demo!2026pass";

/** A one-time code can be used once per 30-second step, so remember what each user last used and wait for the next step if needed. */
const lastUsed = new Map<string, string>();

/** Current one-time code for a demo user, read from the simulated token viewer (user IDs repeat across companies, so the company is part of the key). */
export async function currentCode(page: Page, login: string, company: string): Promise<string> {
  const key = `${company}/${login}`;
  for (let i = 0; i < 40; i++) {
    const r = await page.request.get(`${API}/api/v1/dev/token-viewer`, { params: { q: login } });
    const items = (await r.json()).items as { login_id: string; company_id: string | null; code: string; seconds_left: number }[];
    const it = items.find((x) => x.login_id === login && (x.company_id ?? "") === company);
    if (it && it.seconds_left > 3 && it.code !== lastUsed.get(key)) { lastUsed.set(key, it.code); return it.code; }
    await page.waitForTimeout(1500);
  }
  throw new Error(`no fresh code for ${key}`);
}

export async function signIn(page: Page, company: string, login: string, staff = false) {
  await page.goto(staff ? "/backoffice/login" : "/login");
  if (!staff) await page.getByLabel("Company ID").fill(company);
  await page.getByLabel("User ID").fill(login);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Verification code").fill(await currentCode(page, login, staff ? "" : company));
  await page.getByRole("button", { name: /Verify and sign in/ }).click();
  await expect(page.getByRole("navigation").first()).toBeVisible({ timeout: 20_000 });
  // an important bulletin opens as a dialog at sign-in (by design); read it so the test starts on the page
  const gotIt = page.getByRole("button", { name: "Got it" });
  if (await gotIt.isVisible().catch(() => false)) await gotIt.click();
}

/** Completes the "Confirm it is you" step-up dialog if the app raises one. */
export async function stepUp(page: Page, login: string, company: string) {
  const dlg = page.getByRole("dialog", { name: /Confirm it is you/ });
  const shown = await dlg.waitFor({ state: "visible", timeout: 8000 }).then(() => true, () => false);
  if (shown) {
    await dlg.getByLabel("Verification code").fill(await currentCode(page, login, company));
    await dlg.getByRole("button", { name: "Confirm" }).click();
  }
}
