// AK#1303: the backend tab list, rendered OPEN in a real browser.
//
// #1302 greys a solver tab that refuses the active design and puts that
// solver's own sentence on it. Its jsdom tests render BackendConfigModal with
// props the test supplies, so they pass whether or not the app ever threads
// `backend_coverage` through DesignSession. This drives the real app against
// a real server and checks the tab a user actually sees.
//
// Two halves, and both are needed. The refused tab is disabled with the
// served sentence; a tab with no refusal is enabled with NO tooltip. Without
// the second half this passes against a build that greys every tab.
import { expect, test, type Response } from "@playwright/test";

const DESIGN = "dipoles.invvee_apex";
// Backend NAMES (the roster's `name`), not labels: the labels are read from
// the served roster below, so a relabel moves the test with it. `bs2` is
// the B-spline tab (momwire#2091's short name; its label is still
// "B-spline").
const REFUSING = "sinusoidal";
const COVERED = "bs2";

type Example = {
  name: string;
  label: string;
  backend_coverage?: {
    refusals?: Record<string, { capability: string; reason: string | null }>;
  } | null;
};
type RosterEntry = { name: string; label: string };

async function json<T>(resp: Response): Promise<T> {
  expect(resp.ok(), `${resp.url()} answered ${resp.status()}`).toBe(true);
  return (await resp.json()) as T;
}

test("a refused solver tab is disabled with the served sentence; a covered one is not", async ({
  page,
}) => {
  // The page's OWN /examples and /capabilities responses: the sentence is
  // whatever the server served in this run, never a copy pasted here (the
  // drifting-copy failure of #1153 and #1264, one layer further out).
  const examplesResp = page.waitForResponse(
    (r) => new URL(r.url()).pathname === "/examples" && r.request().method() === "GET",
  );
  const capsResp = page.waitForResponse(
    (r) => new URL(r.url()).pathname === "/capabilities" && r.request().method() === "GET",
  );
  await page.goto("/");
  const { examples } = await json<{ examples: Example[] }>(await examplesResp);
  const caps = await json<{ backends: RosterEntry[] }>(await capsResp);

  const design = examples.find((e) => e.name === DESIGN);
  expect(design, `${DESIGN} is not in /examples`).toBeDefined();
  const refusal = design!.backend_coverage?.refusals?.[REFUSING];
  expect(refusal?.reason, `/examples serves no ${REFUSING} refusal for ${DESIGN}`).toBeTruthy();
  expect(
    design!.backend_coverage?.refusals?.[COVERED],
    `/examples now serves a ${COVERED} refusal for ${DESIGN}; pick another covered tab`,
  ).toBeUndefined();
  const label = (name: string) => {
    const b = caps.backends.find((e) => e.name === name);
    expect(b, `${name} is not in the served roster`).toBeDefined();
    return b!.label;
  };

  // 1. Select the design through the catalog combobox, as a user does.
  const picker = page.getByRole("combobox", { name: "antenna" });
  await picker.click();
  await picker.fill(design!.label);
  await page.getByRole("option", { name: design!.label, exact: true }).click();
  await expect(picker).toHaveValue(design!.label);

  // 2. Open the backend picker: slot A's gear.
  await page.getByRole("button", { name: "Slot A options" }).click();
  const dialog = page.getByRole("dialog", { name: "Slot A options" });
  await expect(dialog).toBeVisible();
  const tab = (name: string) =>
    dialog.getByRole("tablist").getByRole("tab", { name: label(name), exact: true });

  // 3. The refused tab: disabled, its tooltip the served sentence verbatim.
  const refused = tab(REFUSING);
  await expect(refused).toBeVisible();
  await expect(refused).toBeDisabled();
  await expect(refused).toHaveAttribute("title", refusal!.reason!);

  // 4. The covered tab: enabled, and no tooltip at all.
  const covered = tab(COVERED);
  await expect(covered).toBeVisible();
  await expect(covered).toBeEnabled();
  await expect(covered).not.toHaveAttribute("title");
});
