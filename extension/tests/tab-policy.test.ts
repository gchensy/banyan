import { describe, expect, it } from "vitest";

import type { ExtensionTaskOut } from "../src/api.js";
import { decideTabOpenAction, isScheduledTask } from "../src/tab-policy.js";

function makeTask(overrides: Partial<ExtensionTaskOut> = {}): ExtensionTaskOut {
  return {
    id: "0198a1d0-0000-7000-8000-000000000001",
    target_id: "0198a1d1-0000-7000-8000-000000000001",
    platform_code: "x",
    state: "claimed",
    created_at: "2026-12-03T12:00:00Z",
    payload: {
      platform: "x",
      content_type: "dynamic",
      title: null,
      body: "Hello",
      tags: [],
      media: [],
      publish_url: "https://x.com/compose/post",
      fields: ["body", "media"],
    },
    ...overrides,
  };
}

describe("tab-policy (Decision #2)", () => {
  it("opens tab immediately for non-scheduled tasks in default smart mode", () => {
    expect(decideTabOpenAction(makeTask())).toEqual({ action: "open_tab", reason: "immediate" });
    expect(decideTabOpenAction(makeTask({ scheduled: false }), "smart")).toEqual({
      action: "open_tab",
      reason: "immediate",
    });
    expect(isScheduledTask(makeTask())).toBe(false);
  });

  it("notifies first when top-level task.scheduled is true", () => {
    const task = makeTask({ scheduled: true });
    expect(isScheduledTask(task)).toBe(true);
    expect(decideTabOpenAction(task, "smart")).toEqual({ action: "notify", reason: "scheduled" });
  });

  it("also detects scheduled metadata nested inside payload or payload.extra", () => {
    const nestedBool = makeTask({
      payload: { ...makeTask().payload, scheduled: true },
    });
    expect(decideTabOpenAction(nestedBool, "smart")).toEqual({
      action: "notify",
      reason: "scheduled",
    });

    const nestedTimestamp = makeTask({
      payload: { ...makeTask().payload, extra: { scheduled_at: "2026-12-04T09:00:00Z" } },
    });
    expect(decideTabOpenAction(nestedTimestamp, "smart")).toEqual({
      action: "notify",
      reason: "scheduled",
    });
  });

  it("honors explicit policy overrides", () => {
    const scheduled = makeTask({ scheduled: true });
    const immediate = makeTask({ scheduled: false });

    expect(decideTabOpenAction(scheduled, "always_immediate")).toEqual({
      action: "open_tab",
      reason: "policy_override",
    });
    expect(decideTabOpenAction(immediate, "always_notify")).toEqual({
      action: "notify",
      reason: "policy_override",
    });
  });
});
