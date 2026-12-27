# Looks, tokens and themes

Read this when you style anything by hand, change colours, add Dark mode or retheme the app.

## Tokens, not colours

Every colour and shadow in a UI Stacks component is a CSS variable from the tokens block in `globals.css` (the first
install adds it). Use the same variables in your own markup so it matches and follows the theme:

| Job | Variables (Tailwind class) |
| --- | --- |
| Page and panels | `--bg` (`bg-bg`), `--canvas`, `--surface` (`bg-surface`, cards), `--raised` (menus over a card) |
| Sunken areas and fills | `--subtle` (`bg-subtle`), `--muted` (`bg-muted`), `--track` (bar and slider tracks) |
| Text | `--fg` (`text-fg`), `--fg-muted` (secondary), `--fg-subtle` (hints, placeholders) |
| Selected and focus | `--select` (`ring-[var(--select)]`), `--select-soft` (fill), `--select-text` |
| Status | `--success`, `--warning`, `--danger`, each with `-soft` (fill) and `-text` |
| Depth | `--shadow-card`, `--shadow-overlay` (menus, dialogs), `--shadow-control` |
| Buttons | primary `bg-[image:var(--grad-primary)] text-[var(--inverse-fg)] shadow-[var(--shadow-btn-primary)]`, secondary `bg-surface text-fg shadow-[var(--shadow-btn-secondary)]` |

- No hex values, no `bg-gray-100` / `text-slate-500` style classes. If a colour has no token, mix one:
  `color-mix(in srgb, var(--fg) 10%, transparent)`.
- Lines that carry meaning (a chart axis, a tree connector, a divider between rows) use `--track` or a `color-mix` of
  `--fg`. `--border`, `--border-soft`, `--edge` and `--shadow-hairline` turn transparent in the Studio look.
- Never change a component's tokens inside the component file. Change the theme instead (below).

## Light and Dark

Light is the default. A `dark` class on any parent, usually `<html>`, switches everything inside it; Tailwind's
`dark:` variant follows the same class (`@custom-variant dark (&:where(.dark, .dark *))`). Check every new screen in
both. Don't hard-code a colour for one mode: a token already has both values.

## Looks and accents

UI Stacks has three looks and six accents. Both come from one block of CSS (token values plus a few rules for Glass and
Studio), so components need no change:

- **Standard** (default): cards with a fine outline and a soft shadow.
- **Glass**: frosted, translucent cards and menus. It needs something behind it to frost, such as a soft gradient on
  `body`.
- **Studio**: no outlines at all; layers are told apart by their fill (page, sheet, card).
- Accents: Blue (default), Violet, Teal, Orange, Rose, Graphite. The accent colours selected states, focus and the
  first chart series, nothing else.

To retheme: the user picks a look and accent with the Appearance button on https://uistacks.dev/docs/theming, copies
the CSS shown there, and it goes after the tokens block in `globals.css`. If the user names a look and accent but has
no CSS, send them to that page; don't invent token values.

## House style

- Calm and mostly monochrome. Colour means something: selected, status, or a chart series.
- Radius 8 and up: cards about 20, menus 16, controls full pills; nothing above 24.
- Lucide icons at 20 px (16 inside small controls), stroke 1.5, in a solid text colour.
- Text no smaller than 12 px; sentence case, no ALL CAPS labels.
- Tinted or pastel fills (tags, soft badges) get no shadow; shadows go on white surfaces and the dark primary button.
