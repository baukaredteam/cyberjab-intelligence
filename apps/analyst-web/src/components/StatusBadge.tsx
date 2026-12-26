import type { StatusSpec } from "./status";

export type StatusBadgeProps = {
  readonly spec: StatusSpec;
  readonly testId?: string | undefined;
  readonly className?: string | undefined;
  readonly showCode?: boolean | undefined;
};

/** One primary status badge: human label in a semantic pill, machine code beside it. */
export function StatusBadge({ spec, testId, className, showCode = true }: StatusBadgeProps) {
  const code = showCode && spec.code && spec.code !== spec.label ? spec.code : null;
  return (
    <span
      className={className ? `status ${className}` : "status"}
      data-testid={testId}
      data-tone={spec.tone}
    >
      <span className={`status-badge status-badge--${spec.tone}`}>{spec.label}</span>
      {code ? <span className="status-code">{code}</span> : null}
    </span>
  );
}
