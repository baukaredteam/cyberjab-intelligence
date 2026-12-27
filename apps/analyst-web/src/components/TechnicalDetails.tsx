import type { ReactNode } from "react";

export type TechnicalDetailsProps = {
  readonly summary: string;
  readonly children: ReactNode;
  readonly testId?: string | undefined;
  readonly className?: string | undefined;
  readonly defaultOpen?: boolean | undefined;
};

/** Native, keyboard-accessible disclosure that stays closed by default. */
export function TechnicalDetails({
  summary,
  children,
  testId,
  className,
  defaultOpen = false,
}: TechnicalDetailsProps) {
  return (
    <details
      className={className ? `tech-details ${className}` : "tech-details"}
      data-testid={testId}
      open={defaultOpen ? true : undefined}
    >
      <summary>{summary}</summary>
      <div className="tech-details__body">{children}</div>
    </details>
  );
}
