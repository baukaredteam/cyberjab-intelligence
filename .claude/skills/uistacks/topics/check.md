# Checks before you hand back

Run the page checker, go through the lists on the files you changed, fix what fails, then report. If the project has a
typecheck or lint script, run it too.

## The page checker

With the app running, from the project's root (the path depends on where the skill is installed):

```bash
node .claude/skills/uistacks/scripts/check-page.mjs http://localhost:3000/billing
```

It opens the page at 1440 and 390 px in Light and Dark and reports errors, sideways scroll, cut or tiny text, low
contrast, controls without a name, small tap targets, broken images and focus you can't see. It saves a picture of each
view in `ui-check/`: open them and look, because a script can't tell whether a page looks right. Keep that folder out of
git.

It needs Playwright in the project. If it isn't there, ask before you add it (`npm i -D playwright`), or do the same
checks by hand in a browser. It sees only what is on the page when it opens; menus, dialogs and later steps are yours to
check. Fix what it finds in your own code; if it points inside a UI Stacks component, tell the user instead of editing it.
Only the MCP server and no installed skill? Download it from
https://uistacks.dev/.well-known/skills/uistacks/scripts/check-page.mjs.

## Code

- [ ] Every UI Stacks prop you used exists on that component (checked against `get_component` or its `/md` page).
- [ ] Every callback does something real: no `console.log`, no empty `() => {}`, no toast standing in for the action.
- [ ] Sample data is gone, or clearly marked as sample data the user asked for.
- [ ] Installed files are where the CLI put them (`components/ui/`, `components/`); imports use `@/components/ui/...`.
- [ ] Every UI Stacks item came from an install, not rebuilt by hand (Pro included). No license key in any file, log or
      message.

## Look

- [ ] Only tokens: no hex colours, no Tailwind palette classes (`gray-*`, `slate-*`, `blue-*`...).
- [ ] Right in Light and in Dark (`.dark` on `<html>`).
- [ ] Meaningful lines still show in the Studio look (they use `--track` or a `color-mix` of `--fg`, not `--border`).
- [ ] Nothing clipped: shadows, focus outlines and menus are not cut by `overflow-hidden`.
- [ ] Fits at 375 px wide without sideways scroll; important text is not cut off.
- [ ] Spacing follows `topics/screens.md`; no empty stretched panels.

## States and access

- [ ] Loading, empty and error states exist where data can be slow, missing or fail.
- [ ] Every control works with the keyboard and shows a visible focus state when reached with Tab (`focus-visible`).
- [ ] Icon-only buttons and inputs have a label (`aria-label` or a visible label).
- [ ] With reduced motion on, nothing moves that doesn't need to and nothing is hidden.

## Report

Hand back in a few lines: what you built, which UI Stacks items it uses, how to see it, and anything left open (a
missing API, a Pro item that needs the key, a state you couldn't test).
