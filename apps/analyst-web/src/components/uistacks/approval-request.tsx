"use client";

import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode, type Ref } from "react";
import { AnimatePresence, motion, useIsPresent, useReducedMotion, useReducedMotionConfig } from "motion/react";
import { CircleAlert, Landmark, ShieldCheck, Timer, TriangleAlert } from "lucide-react";

export type ApprovalStatus = "pending" | "approved" | "always" | "denied" | "rework";

export interface ApprovalRequestProps {
  /** The agent and the app, above the title. */
  overline?: string;
  title: string;
  description?: string;
  /** A short red line about what can't be undone (high risk). */
  warning?: string;
  risk?: "low" | "high";
  /** Shown with a timer under the details while the request is pending, e.g. "Expires in 9 min". */
  expiry?: string;
  /** `mono` sets the value in the mono face, for a tool name such as `payments.create`. */
  details?: { label: string; value: string; mono?: boolean }[];
  icon?: ReactNode;
  /** Show the "Always allow" button. */
  allowAlways?: boolean;
  status?: ApprovalStatus;
  defaultStatus?: ApprovalStatus;
  onApprove?: (scope: "once" | "always") => void;
  onDeny?: () => void;
  className?: string;
  /* ---- Local CLI-free extension (MIT): labels, note slot and the Rework action ---- */
  approveLabel?: string;
  denyLabel?: string;
  showApprove?: boolean;
  showDeny?: boolean;
  reworkLabel?: string;
  reworkDisabled?: boolean;
  onRework?: () => void;
  busy?: boolean;
  /** Local extension (MIT): locked for this viewer (e.g. not a REVIEWER) without showing pending "…". */
  disabled?: boolean;
  resultLabels?: Partial<Record<Exclude<ApprovalStatus, "pending">, string>>;
  resultOverride?: Partial<Record<Exclude<ApprovalStatus, "pending">, ReactNode>>;
  riskLabelLow?: string;
  riskLabelHigh?: string;
  /** Extra body between the details and the footer (reviewer note, provenance, …). */
  children?: ReactNode;
  testIds?: { approve?: string; deny?: string; rework?: string; result?: string };
}

const spring = { type: "spring", stiffness: 420, damping: 34 } as const;

/** A key that stays unique when two entries share a name. */
const keyAt = (ids: string[], i: number) => `${ids[i]}\u0000${ids.slice(0, i).filter((x) => x === ids[i]).length}`;

/** Reduced motion, read only after hydration so the server and the first client render match. */
const noSubscribe = () => () => {};
/** The card comes in when it turns up later, in a chat for example. In a page that opens with it, it is simply there. */
const useArrived = () => useSyncExternalStore(noSubscribe, () => true, () => false);
function useReduce() {
  const reducedByConfig = useReducedMotionConfig();
  const prefers = Boolean(useReducedMotion() || reducedByConfig);
  const hydrated = useSyncExternalStore(noSubscribe, () => true, () => false);
  return hydrated && prefers;
}

/** The decision mark: a check (allowed) or a cross (denied) that draws itself in. */
function DrawnMark({ kind, reduce }: { kind: "check" | "cross"; reduce: boolean }) {
  const draw = { initial: { pathLength: reduce ? 1 : 0 }, animate: { pathLength: 1 }, transition: { duration: reduce ? 0 : 0.24, ease: "easeOut" as const, delay: reduce ? 0 : 0.09 } };
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.4} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {kind === "check" ? (
        <motion.path d="M5 12.5l4.5 4.5L19 7.5" {...draw} />
      ) : (
        <>
          <motion.path d="M6.5 6.5l11 11" {...draw} />
          <motion.path d="M17.5 6.5l-11 11" {...draw} />
        </>
      )}
    </svg>
  );
}
// Release the action targets immediately, even while their last frame fades.
function Actions({ reduce, children, ref }: { reduce: boolean; children: ReactNode; ref?: Ref<HTMLDivElement> }) {
  const present = useIsPresent();
  return (
    <motion.div
      ref={ref}
      inert={!present}
      className="flex w-full flex-wrap items-center gap-1.5"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: reduce ? 0 : 0.09 }}
    >
      {children}
    </motion.div>
  );
}

// Press tints a ::before layer under the label (the kit button language); focus gets the select-blue ring.
const btn =
  "relative isolate h-9 shrink-0 whitespace-nowrap rounded-full border-0 px-3 text-[14px] @[400px]:px-3.5 font-medium outline-none transition active:scale-[0.97] before:pointer-events-none before:absolute before:inset-0 before:-z-10 before:rounded-full before:opacity-0 before:transition-opacity focus-visible:ring-2 focus-visible:ring-[var(--select)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--surface)]";
const secondary = `${btn} bg-surface text-fg shadow-[var(--shadow-btn-secondary)] dark:bg-raised after:pointer-events-none after:absolute after:inset-0 after:rounded-[inherit] after:opacity-0 after:shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--fg)_18%,transparent)] dark:after:opacity-100 before:bg-fg active:before:opacity-[0.08]`;
const primary = `${btn} text-[var(--inverse-fg)] shadow-[var(--shadow-btn-primary)] before:bg-[var(--inverse-fg)] active:before:opacity-[0.14]`;

export function ApprovalRequest({
  overline,
  title,
  description,
  warning,
  risk = "low",
  expiry,
  details,
  icon,
  allowAlways = true,
  status: statusProp,
  defaultStatus = "pending",
  onApprove,
  onDeny,
  className = "",
  approveLabel = "Allow once",
  denyLabel = "Deny",
  showApprove = true,
  showDeny = true,
  reworkLabel = "Rework",
  reworkDisabled = false,
  onRework,
  busy = false,
  disabled = false,
  resultLabels,
  resultOverride,
  riskLabelLow = "Low risk",
  riskLabelHigh = "High risk",
  children,
  testIds,
}: ApprovalRequestProps) {
  const [inner, setInner] = useState<ApprovalStatus>(defaultStatus);
  const status = statusProp ?? inner;
  const high = risk === "high";
  const reduce = useReduce();
  const arrived = useArrived();
  const move = reduce ? { duration: 0 } : spring;
  const result =
    status === "pending"
      ? ""
      : status === "approved"
        ? (resultLabels?.approved ?? "Allowed once")
        : status === "always"
          ? (resultLabels?.always ?? "Always allowed for this tool")
          : status === "denied"
            ? (resultLabels?.denied ?? "Denied")
            : (resultLabels?.rework ?? "Rework requested");
  // The pressed button unmounts with the pending row: focus moves to the result line (only after a click here).
  const decided = useRef(false);
  const resultRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!decided.current || status === "pending") return;
    decided.current = false;
    resultRef.current?.focus({ preventScroll: true });
  }, [status]);

  const approve = (scope: "once" | "always") => {
    decided.current = true;
    setInner(scope === "once" ? "approved" : "always");
    onApprove?.(scope);
  };

  const riskPill = (place: string) => (
    <span
      className={`h-7 shrink-0 items-center gap-1.5 rounded-full px-2.5 text-sm ${high ? "bg-danger-soft text-danger-text" : "bg-muted text-fg-muted"} ${place}`}
    >
      {high ? <TriangleAlert size={16} strokeWidth={1.5} /> : <ShieldCheck size={16} strokeWidth={1.5} />}
      {high ? riskLabelHigh : riskLabelLow}
    </span>
  );

  return (
    <motion.div
      initial={arrived && !reduce && { opacity: 0, y: 5 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={move}
      // transform-none: a server-rendered card carries the slide-in offset before the preference can be read.
      className={`@container motion-reduce:transform-none! w-full max-w-[480px] rounded-[20px] bg-surface p-4 shadow-[var(--shadow-card)] ${className}`}
    >
      <div className="flex items-start gap-3">
        {/* The app tile stays neutral grey at every risk; the pill and the red line carry the warning . */}
        <div className="grid size-10 shrink-0 place-items-center rounded-[14px] bg-subtle text-fg">
          {icon ?? <Landmark size={20} strokeWidth={1.5} />}
        </div>
        <div className="min-w-0 flex-1 pt-0.5">
          {overline && <p className="text-[13px] font-medium text-fg-muted">{overline}</p>}
          <p className="mt-0.5 text-[17px] font-medium leading-6 text-fg">{title}</p>
          {/* A narrow card moves the risk pill under the title, so the overline and the title keep their words. */}
          {riskPill("mt-2 inline-flex @[400px]:hidden")}
        </div>
        {riskPill("mt-2 hidden @[400px]:inline-flex")}
      </div>

      {description && <p className="mt-2 text-[15px] leading-[22px] text-fg-muted">{description}</p>}

      {warning && (
        <div className="mt-3 flex items-center gap-2.5 rounded-[14px] bg-danger-soft px-4 py-3 text-[15px] text-danger-text">
          <CircleAlert size={16} strokeWidth={1.5} className="shrink-0" />
          {warning}
        </div>
      )}

      {details && details.length > 0 && (
        // A narrow card tightens the label column; values wrap rather than cut a payee or an amount.
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-[18px] bg-subtle px-3 py-2.5 text-[15px] @[400px]:grid-cols-[minmax(96px,auto)_1fr] @[400px]:gap-x-6">
          {/* Rows settle in one after another as the request arrives; a changed value swaps in place. */}
          {details.map((d, i) => {
            const enter = { initial: arrived && (reduce ? { opacity: 0 } : { opacity: 0, y: 6 }), animate: { opacity: 1, y: 0 }, transition: reduce ? { duration: 0 } : { ...spring, delay: 0.04 + i * 0.035 } };
            return (
              <div key={keyAt(details.map((x) => x.label), i)} className="contents">
                <motion.dt {...enter} className="text-fg-muted">
                  {d.label}
                </motion.dt>
                <motion.dd {...enter} className={`relative min-w-0 break-words text-fg ${d.mono ? "font-mono text-[14px]" : ""}`}>
                  <span className="block">{d.value}</span>
                </motion.dd>
              </div>
            );
          })}
        </dl>
      )}

      {children ? <div className="mt-2">{children}</div> : null}

      {/* The expiry is a meta line of its own, so the three buttons always share one row. */}
      {/* A ticking expiry ("Expires in 8:41") changes in place each time it ticks. On a decision the line eases shut
          (its gap goes with it), so the card's real height eases: nothing around it snaps and nothing inside stretches. */}
      <AnimatePresence initial={false}>
        {expiry && status === "pending" && (
          <motion.div
            key="expiry"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={reduce ? { duration: 0 } : { height: { delay: status === "pending" ? 0 : 0.38, duration: 0.25, ease: [0.32, 0.72, 0, 1] }, opacity: { duration: 0.1 } }}
            className="overflow-hidden"
          >
            <p className="flex items-center gap-1 pt-3 text-[13px] text-fg-muted">
              <Timer size={16} strokeWidth={1.5} className="shrink-0" />
              <span className="h-5 leading-5 tabular-nums">{expiry}</span>
            </p>
          </motion.div>
        )}
      </AnimatePresence>

      {/* relative: the leaving row (popLayout) is placed from this box, not from a moving card or the page. */}
      <div className="relative mt-3 flex min-h-9 items-center gap-3">
        <AnimatePresence mode="popLayout" initial={false}>
          {status === "pending" ? (
            // Deny on the left, the approvals on the right.
            <Actions key="pending" reduce={reduce}>
              {showDeny ? (
                <button
                  type="button"
                  className={`${secondary} mr-auto`}
                  data-variant="secondary"
                  data-testid={testIds?.deny}
                  disabled={busy || disabled}
                  onClick={() => {
                    decided.current = true;
                    setInner("denied");
                    onDeny?.();
                  }}
                >
                  {denyLabel}
                </button>
              ) : null}
              {allowAlways && !high && (
                <button type="button" className={secondary} onClick={() => approve("always")}>
                  Always allow
                </button>
              )}
              {onRework ? (
                <button
                  type="button"
                  className={secondary}
                  data-variant="secondary"
                  data-testid={testIds?.rework}
                  disabled={busy || disabled || reworkDisabled}
                  onClick={() => {
                    decided.current = true;
                    setInner("rework");
                    onRework();
                  }}
                >
                  {reworkLabel}
                </button>
              ) : null}
              {showApprove ? (
                <button
                  type="button"
                  data-variant="primary"
                  data-testid={testIds?.approve}
                  disabled={busy || disabled}
                  onClick={() => approve("once")}
                  className={`${primary} ml-auto`}
                  style={{ backgroundImage: "var(--grad-primary)" }}
                >
                  {busy ? "…" : approveLabel}
                </button>
              ) : null}
            </Actions>
          ) : (
            <motion.div
              key={status}
              ref={resultRef}
              data-testid={testIds?.result}
              tabIndex={-1}
              className={`flex min-h-9 max-w-full flex-wrap items-center gap-2 rounded-[18px] pl-2.5 pr-3.5 text-[14px] font-medium outline-none ${
                status === "denied" ? "bg-muted text-fg-muted" : status === "rework" ? "bg-warning-soft text-warning-text" : "bg-success-soft text-success-text"
              } ${status === "approved" ? "ml-auto" : status === "rework" ? "mr-auto" : status === "always" ? "mx-auto" : ""}`}
              initial={reduce ? false : { opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, transition: { duration: reduce ? 0 : 0.08 } }}
              style={{ transformOrigin: status === "approved" ? "right" : status === "denied" || status === "rework" ? "left" : "center" }}
              transition={reduce ? { duration: 0 } : { ...spring, delay: 0.075, opacity: { duration: 0.1, delay: 0.075 } }}
            >
              <span className="grid size-5 shrink-0 place-items-center">
                <DrawnMark kind={status === "denied" || status === "rework" ? "cross" : "check"} reduce={reduce} />
              </span>
              <motion.span
                className="min-w-0"
                initial={reduce ? false : { opacity: 0, x: status === "denied" || status === "rework" ? -4 : 4 }}
                animate={{ opacity: 1, x: 0 }}
                transition={reduce ? { duration: 0 } : { duration: 0.18, delay: 0.11, ease: "easeOut" }}
              >
                {resultOverride?.[status] ?? result}
              </motion.span>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
      <span className="sr-only" role="status" aria-live="polite">
        {result}
      </span>
    </motion.div>
  );
}
