import { describe, expect, it } from "vitest";

import { computeGateVerdict } from "./verdict";

const passed = { status: "passed" as const, name: "step" };

describe("computeGateVerdict", () => {
  it("returns PASS only for a fully clean gate", () => {
    const result = computeGateVerdict({
      steps: [passed],
      sqlOk: true,
      authFailures: [],
      unexpected: [],
    });
    expect(result).toEqual({ verdict: "PASS", failures: [] });
  });

  it("returns FAIL when no runtime step was recorded", () => {
    const result = computeGateVerdict({
      steps: [],
      sqlOk: true,
      authFailures: [],
      unexpected: [],
    });
    expect(result.verdict).toBe("FAIL");
    expect(result.failures).toContain("no runtime steps recorded");
  });

  it("returns FAIL for a failed runtime step", () => {
    const result = computeGateVerdict({
      steps: [passed, { status: "failed", name: "step 5" }],
      sqlOk: true,
      authFailures: [],
      unexpected: [],
    });
    expect(result.verdict).toBe("FAIL");
    expect(result.failures).toContain("step failed: step 5");
  });

  it("returns FAIL when the SQL snapshot did not run", () => {
    const result = computeGateVerdict({
      steps: [passed],
      sqlOk: false,
      authFailures: [],
      unexpected: [],
    });
    expect(result.verdict).toBe("FAIL");
  });

  it("returns FAIL when psql authentication failed", () => {
    const result = computeGateVerdict({
      steps: [passed],
      sqlOk: true,
      authFailures: ["URL password path failed"],
      unexpected: [],
    });
    expect(result.verdict).toBe("FAIL");
  });

  it("returns FAIL for unexpected console or network output", () => {
    const result = computeGateVerdict({
      steps: [passed],
      sqlOk: true,
      authFailures: [],
      unexpected: ["console.error"],
    });
    expect(result.verdict).toBe("FAIL");
  });
});
