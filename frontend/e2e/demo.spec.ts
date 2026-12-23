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
  for (const name of ["Venue editor", "Safety audit", "Entry planner", "Live operations", "What-if sandbox", "Video count", "Compare", "Replay and report", "Settings"]) {
    await page.getByRole("link", { name }).click();
    await expect(page.getByRole("link", { name })).toHaveAttribute("aria-current", "page");
    await page.waitForTimeout(400);
  }
  expect(errors).toEqual([]);
});

test("mark an area in a video and count it", async ({ page }) => {
  await signIn(page, "Supervisor");
  await page.getByRole("link", { name: "Video count" }).click();
  // Record a short moving drawing in the browser, so no real footage is needed.
  const bytes = await page.evaluate(async () => {
    const c = document.createElement("canvas");
    [c.width, c.height] = [320, 240];
    const g = c.getContext("2d")!, r = new MediaRecorder(c.captureStream(10), { mimeType: "video/webm;codecs=vp8" }), parts: Blob[] = [];
    let n = 0;
    const draw = setInterval(() => { g.fillStyle = "#345"; g.fillRect(0, 0, 320, 240); g.fillStyle = "#fc8"; g.fillRect(n++ * 5, 60, 80, 80); }, 100);
    r.ondataavailable = (e) => parts.push(e.data);
    r.start();
    await new Promise((ok) => setTimeout(ok, 3500));
    await new Promise((ok) => { r.onstop = ok; r.stop(); });
    clearInterval(draw);
    return [...new Uint8Array(await new Blob(parts).arrayBuffer())];
  });
  await page.getByLabel(/^Video \(/).setInputFiles({ name: "gate.webm", mimeType: "video/webm", buffer: Buffer.from(bytes) });
  await page.getByRole("button", { name: "Mark an area" }).click();
  const box = (await page.getByRole("application").boundingBox())!;
  for (const [x, y] of [[0.2, 0.2], [0.8, 0.2], [0.8, 0.7]]) await page.mouse.click(box.x + box.width * x, box.y + box.height * y);
  await page.getByRole("application").focus();
  await page.keyboard.press("Shift+ArrowLeft");
  await page.keyboard.press("Enter"); // the last corner, by keyboard
  await page.getByLabel("Side A (m)").fill("6");
  await page.getByLabel("Side B (m)").fill("5");
  await page.getByRole("button", { name: "Count people" }).click();
  await expect(page.getByRole("button", { name: "Delete this count" })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("Every zone stayed normal.")).toBeVisible();
  await page.getByLabel("My count").fill("2");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("2.0 people")).toBeVisible();
  await page.getByRole("button", { name: "Delete this count" }).click();
  await expect(page.getByText("Video count deleted.")).toBeVisible();
});

test("plan entry, fix the gates and check it in the simulator", async ({ page }) => {
  await signIn(page, "Operator");
  await page.getByRole("link", { name: "Entry planner" }).click();
  const lanes = page.getByRole("spinbutton", { name: /, lanes$/ });
  await expect(lanes).toHaveCount(2);
  await page.getByLabel("Longest wait you accept").fill("0");
  await page.getByRole("button", { name: "Plan entry" }).click();
  await expect(page.getByText("Long wait at Gate South")).toBeVisible();
  await expect(page.getByText("you have 6")).toBeVisible();
  // 3,000 people, 75% in the last half hour: 75 a minute, so 4 lanes of 10 at each of the two gates.
  for (const i of [0, 1]) await lanes.nth(i).fill("4");
  await page.getByRole("button", { name: "Plan entry" }).click();
  await expect(page.getByText("The queues stay inside your limits")).toBeVisible();
  await page.getByRole("button", { name: "Check crowding in the simulator" }).click();
  await expect(page.getByText("The worst of three runs with 3,000 people.")).toBeVisible({ timeout: 180_000 });
});

test("look ahead on the map and inspect a zone", async ({ page }) => {
  await signIn(page, "Operator");
  await page.getByRole("article").filter({ has: page.getByRole("heading", { name: "Peak egress" }) }).getByRole("button", { name: "Open this run" }).click();
  await page.getByRole("button", { name: "Start", exact: true }).click({ timeout: 60_000 });
  await expect(page.getByTestId("clock")).toHaveText("0:08", { timeout: 30_000 });
  await page.getByRole("button", { name: "Pause" }).click();
  await page.getByRole("button", { name: "+60 s" }).click();
  await expect(page.getByText("60 s ahead of")).toBeVisible();
  await page.getByRole("button", { name: "Now", exact: true }).click();
  await expect(page.getByText("60 s ahead of")).toBeHidden();
  await page.getByRole("button", { name: "Zoom in" }).click();
  await page.getByRole("tab", { name: "Forecast" }).click();
  await page.getByRole("button", { name: "Zone A (Front pit)" }).click();
  const panel = page.getByRole("region", { name: "Zone A (Front pit)" });
  await expect(panel.getByText("95% of people feel under")).toBeVisible();
  await expect(panel.getByRole("cell", { name: "120 s" })).toBeVisible();
});

test("count by hand, get an alert, and play a CSV file", async ({ page }) => {
  await signIn(page, "Operator");
  await page.getByRole("button", { name: "Enter counts by hand" }).click();
  await expect(page.getByText("COUNTED BY HAND")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Zone A (Front pit), people").fill("3000");
  await page.getByLabel("Zone A (Front pit), densest").fill("4.6");
  await page.getByRole("button", { name: "Save counts" }).click();
  await expect(page.getByRole("button", { name: "Zone A (Front pit): High risk (4.6/m²)", exact: true })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: /^Acknowledge: Zone A/ }).click();
  await expect(page.getByText("Acknowledged by demo-operator")).toBeVisible();
  await page.getByRole("button", { name: "End counting" }).click();
  await expect(page.getByRole("button", { name: "Save counts" })).toBeDisabled();
  await page.getByRole("button", { name: "Leave this run" }).click();

  const file = page.getByLabel("Counts from a CSV file");
  await file.setInputFiles({ name: "bad.csv", mimeType: "text/csv", buffer: Buffer.from("time,zone,count\n0,Roof,5") });
  await expect(page.getByText("Line 2: zone 'Roof' is not in this venue.")).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download an example CSV" }).click();
  await file.setInputFiles((await (await download).path())!);
  await expect(page.getByText("COUNTS FROM A FILE")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await expect(page.getByTestId("clock")).toHaveText("0:02");
});
