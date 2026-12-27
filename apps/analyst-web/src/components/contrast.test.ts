import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const css = readFileSync(fileURLToPath(new URL("../styles.css", import.meta.url)), "utf8");

function tokenBlock(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  const end = css.indexOf("}", start);
  if (start === -1 || end === -1) {
    throw new Error(`token block not found: ${selector}`);
  }
  const block = css.slice(start, end);
  const tokens: Record<string, string> = {};
  for (const match of block.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/gi)) {
    tokens[match[1]!] = match[2]!.trim();
  }
  return tokens;
}

function luminance(hex: string): number {
  const value = hex.replace("#", "");
  const channels = [0, 2, 4].map((index) => parseInt(value.slice(index, index + 2), 16) / 255);
  const linear = channels.map((channel) =>
    channel <= 0.03928 ? channel / 12.92 : Math.pow((channel + 0.055) / 1.055, 2.4),
  );
  return 0.2126 * linear[0]! + 0.7152 * linear[1]! + 0.0722 * linear[2]!;
}

function ratio(foreground: string, background: string): number {
  const a = luminance(foreground);
  const b = luminance(background);
  const high = Math.max(a, b);
  const low = Math.min(a, b);
  return (high + 0.05) / (low + 0.05);
}

const LIGHT = tokenBlock(":root");
const DARK = tokenBlock(':root[data-theme="dark"]');
const SURFACES = ["--bg", "--side", "--panel", "--card", "--hover-bg", "--accent-soft"] as const;
const TEXT_TOKENS = [
  "--text",
  "--text-secondary",
  "--muted",
  "--accent",
  "--status-wait-fg",
  "--status-success-fg",
  "--status-danger-fg",
  "--status-info-fg",
  "--status-neutral-fg",
] as const;
const DOT_TOKENS = [
  "--status-neutral-dot",
  "--status-info-dot",
  "--status-wait-dot",
  "--status-success-dot",
  "--status-danger-dot",
] as const;

const THEMES = [
  { name: "light", tokens: LIGHT },
  { name: "dark", tokens: DARK },
] as const;

describe("WCAG AA contrast contract (tokens pinned)", () => {
  it.each(THEMES)("$name: text and status labels are >= 4.5:1 on every surface", ({ name, tokens }) => {
    const failures: string[] = [];
    for (const foreground of TEXT_TOKENS) {
      for (const background of SURFACES) {
        const value = ratio(tokens[foreground]!, tokens[background]!);
        if (value < 4.5) {
          failures.push(`${name} ${foreground} ${tokens[foreground]} on ${background} ${tokens[background]} = ${value.toFixed(2)}`);
        }
      }
    }
    expect(failures).toEqual([]);
  });

  it.each(THEMES)("$name: primary CTA text passes AA and interactive control borders >= 3:1", ({ name, tokens }) => {
    const primary = ratio(tokens["--on-accent"]!, tokens["--primary-bg"]!);
    expect(primary, `${name} on-accent on primary-bg`).toBeGreaterThanOrEqual(4.5);
    const failures: string[] = [];
    for (const background of SURFACES) {
      const value = ratio(tokens["--control-border"]!, tokens[background]!);
      if (value < 3) {
        failures.push(`${name} control-border ${tokens["--control-border"]} on ${background} ${tokens[background]} = ${value.toFixed(2)}`);
      }
    }
    expect(failures).toEqual([]);
  });

  it.each(THEMES)("$name: status dots are >= 3:1 on every surface", ({ name, tokens }) => {
    const failures: string[] = [];
    for (const dot of DOT_TOKENS) {
      for (const background of SURFACES) {
        const value = ratio(tokens[dot]!, tokens[background]!);
        if (value < 3) {
          failures.push(`${name} ${dot} ${tokens[dot]} on ${background} ${tokens[background]} = ${value.toFixed(2)}`);
        }
      }
    }
    expect(failures).toEqual([]);
  });

  it("pins the measured worst-case ratios and uses the dedicated control-border token on controls", () => {
    // muted on the tinted selected-row surface and on hover rows (reviewer P2-3 failures before rework: 4.32/4.40)
    expect(ratio(LIGHT["--muted"]!, LIGHT["--accent-soft"]!)).toBeGreaterThanOrEqual(4.5);
    expect(ratio(LIGHT["--muted"]!, LIGHT["--hover-bg"]!)).toBeGreaterThanOrEqual(4.5);
    expect(ratio(LIGHT["--muted"]!, LIGHT["--accent-soft"]!)).toBeCloseTo(5.01, 1);
    expect(ratio(LIGHT["--muted"]!, LIGHT["--hover-bg"]!)).toBeCloseTo(5.1, 1);
    // control border contrast (before rework: --line #E7E7EC on white = 1.23)
    expect(ratio(LIGHT["--control-border"]!, LIGHT["--panel"]!)).toBeCloseTo(3.7, 1);
    expect(ratio(LIGHT["--control-border"]!, LIGHT["--bg"]!)).toBeCloseTo(3.45, 1);
    expect(ratio(DARK["--control-border"]!, DARK["--panel"]!)).toBeCloseTo(3.81, 1);
    expect(ratio(DARK["--control-border"]!, DARK["--hover-bg"]!)).toBeCloseTo(3.45, 1);
    // neutral dot (before rework: #A1A1AA on white = 2.56)
    expect(ratio(LIGHT["--status-neutral-dot"]!, LIGHT["--panel"]!)).toBeCloseTo(4.24, 1);
    expect(ratio(DARK["--status-neutral-dot"]!, DARK["--hover-bg"]!)).toBeCloseTo(3.71, 1);
    // primary CTA pairs
    expect(ratio(LIGHT["--on-accent"]!, LIGHT["--primary-bg"]!)).toBeCloseTo(7.1, 1);
    expect(ratio(DARK["--on-accent"]!, DARK["--primary-bg"]!)).toBeCloseTo(5.7, 1);
    // dedicated control border is actually wired into controls/buttons, not just defined
    expect((css.match(/var\(--control-border\)/g) ?? []).length).toBeGreaterThanOrEqual(6);
  });
});
