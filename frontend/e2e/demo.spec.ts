import { expect, test, type Page } from "@playwright/test";

const signIn = async (page: Page, role: string) => {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(`^${role}`) }).click();
  await expect(page.getByRole("navigation", { name: "Screens" })).toBeVisible();
};

test("create a venue, set its scale and autosave it", async ({ page }) => {
  await signIn(page, "Operator");
  await page.getByRole("link", { name: "Venue editor" }).click();
  await page.getByRole("button", { name: "New venue" }).click();
  await expect(page.getByText("Scale not set. Simulation is blocked.")).toBeVisible();
  const canvas = page.getByRole("application");
  // Click at a position in metres on the drawing.
  const at = async (x: number, y: number) => {
    const p = await canvas.evaluate((el, [a, b]) => { const q = new DOMPoint(a, b).matrixTransform((el as SVGSVGElement).getScreenCTM()!); return [q.x, q.y]; }, [x, y]);
    await page.mouse.click(p[0], p[1]);
  };
  await page.getByRole("button", { name: "Set scale" }).click();
  await at(0, 0);
  await at(60, 0);
  await page.getByLabel("Real distance between the two points").fill("60");
  await page.getByRole("button", { name: "Set scale" }).last().click();
  await expect(page.getByText("60 × 40 m")).toBeVisible();
  await page.getByRole("button", { name: "Zone", exact: true }).click();
  for (const [x, y] of [[0, 0], [60, 0], [60, 40], [0, 40], [0, 0]]) await at(x, y);
  await page.getByRole("button", { name: "Exit", exact: true }).click();
  await at(0, 15);
  await at(0, 20);
  await expect(page.getByText("Saved", { exact: true })).toBeVisible();
  await expect(page.getByText("Ready to simulate")).toBeVisible();
  await page.keyboard.press("Control+z");
  await expect(page.getByText("Needs fixing")).toBeVisible();
  await page.keyboard.press("Control+y");
  await expect(page.getByText("Ready to simulate")).toBeVisible();
  await page.reload();
  await expect(page.getByText("60 × 40 m")).toBeVisible();
  await expect(canvas.getByText("Exit 1")).toBeVisible();
});

test("run the demo: block an exit in three clicks, approve the plan, replay and export", async ({ page }) => {
  await signIn(page, "Operator");
  const card = page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Peak egress" }) });
  await card.getByRole("button", { name: "Open this run" }).click();
  await page.getByRole("button", { name: "Start", exact: true }).click({ timeout: 60_000 });
  await expect(page.getByTestId("clock")).toHaveText("0:05");
  await page.getByRole("button", { name: "Report incident" }).click();
  await page.getByRole("button", { name: "Exit blocked" }).click();
  await page.getByRole("button", { name: "Exit A (West)" }).click();
  const decision = page.getByTestId("decision");
  await expect(decision.getByText(/Exit A \(West\) is closed or unsafe/).first()).toBeAttached({ timeout: 3000 });
  await page.getByRole("button", { name: "Pause" }).click();
  await decision.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Plan approved and active.")).toBeVisible();
  await expect(page.getByText("Approved by demo-operator")).toBeVisible();
  await page.getByRole("tab", { name: "Messages" }).click();
  await expect(page.getByText("Logged, not sent.")).toBeVisible();
  await page.getByRole("link", { name: "Replay and report" }).click();
  await page.getByRole("button", { name: "Open replay" }).first().click();
  await expect(page.getByText("plan approved")).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download PDF" }).click();
  expect((await download).suggestedFilename()).toMatch(/^crowdsafe-.*\.pdf$/);
});

test("a viewer can watch but not act, and a tablet is read-only", async ({ page }) => {
  await signIn(page, "Viewer");
  await expect(page.getByRole("button", { name: "Open this run" }).first()).toBeDisabled();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.setViewportSize({ width: 1024, height: 768 });
  await signIn(page, "Supervisor");
  await expect(page.getByRole("button", { name: "Open this run" }).first()).toBeDisabled();
});

test("every screen loads without a console error", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("401")) errors.push(m.text()); });
  await signIn(page, "Supervisor");
  for (const name of ["Venue editor", "Safety audit", "Live operations", "What-if sandbox", "Compare", "Replay and report", "Settings"]) {
    await page.getByRole("link", { name }).click();
    await expect(page.getByRole("link", { name })).toHaveAttribute("aria-current", "page");
    await page.waitForTimeout(400);
  }
  expect(errors).toEqual([]);
});
