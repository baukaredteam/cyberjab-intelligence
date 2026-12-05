export type GateStep = {
  status: "passed" | "failed" | "skipped";
  name: string;
};

export type GateVerdict = {
  verdict: "PASS" | "FAIL";
  failures: string[];
};

/**
 * A summary may claim PASS only when every runtime step passed, the SQL
 * snapshot and psql authentication succeeded, and no unexpected console or
 * network message was recorded.
 */
export function computeGateVerdict(input: {
  steps: GateStep[];
  sqlOk: boolean;
  authFailures: string[];
  unexpected: string[];
}): GateVerdict {
  const failures: string[] = [];
  if (input.steps.length === 0) {
    failures.push("no runtime steps recorded");
  }
  for (const step of input.steps) {
    if (step.status !== "passed") {
      failures.push(`step ${step.status}: ${step.name}`);
    }
  }
  for (const failure of input.authFailures) {
    failures.push(`psql auth: ${failure}`);
  }
  if (!input.sqlOk) {
    failures.push("sql snapshot failed or wrote no files");
  }
  if (input.unexpected.length > 0) {
    failures.push(`unexpected console/network: ${input.unexpected.length} message(s)`);
  }
  return {
    verdict: failures.length === 0 ? "PASS" : "FAIL",
    failures,
  };
}
