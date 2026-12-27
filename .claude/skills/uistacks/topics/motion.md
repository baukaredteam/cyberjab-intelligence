# Motion

Read this when you add or change animation.

UI Stacks components already animate. Most of the time you only need to keep that working; add motion of your own only
where something changes on screen.

## What moves

- Things that appear or leave: menus and dialogs scale from 0.96 and fade; list rows slide in; removed items collapse.
- A value that changes: bars and progress ease to the new size, numbers roll.
- A press: buttons go to `scale(0.97)` while held.
- A selection: an indicator slides to the new tab or option (`layoutId`).
- Nothing loops forever, except a loading or "working" state.

## How it moves

- Use `motion/react`. Springs for movement: `{ type: "spring", stiffness: 420, damping: 34 }` (snappier:
  `520 / 34`). Small, quick fades for colour and opacity (150 to 250 ms).
- Keep it short: most transitions finish within 300 ms. Nothing should make the user wait.
- Prefer `transform` and `opacity`. Width or height may animate on small parts such as a progress bar or an
  accordion; for anything larger, or for `top` and `left`, use Motion's `layout` instead.

## Reduced motion

Read `useReducedMotion()` from `motion/react`. When it is true, drop movement and scale: show the end state at once, or
fade only. Stop loops. Never hide information behind an animation that might not run.

## Loops and hidden tabs

A loop (a demo, a ticker, a pulse) starts only when its element is on screen and the tab is visible; pause it when it
isn't. A loop that runs in a background tab wastes battery and is already finished when the user looks.
