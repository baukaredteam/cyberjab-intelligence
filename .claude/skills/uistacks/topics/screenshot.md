# From a screenshot or a sketch

Read this when the user gives you a picture of a screen (a screenshot, a mockup, a photo of a sketch) and wants it built.
You take the structure from the picture and build it from real UI Stacks items, wired to the user's app. You are not
tracing pixels.

## 1. Read the picture

Write down what you see before you search:

- **The job**: who uses this screen and what they do on it, in one sentence.
- **The parts**, top to bottom and left to right: navigation, header, each card, table, chart, form, dialog. Name each
  part by what it does ("table of invoices with a status filter"), not by how it looks ("white box").
- **The layout**: columns and their rough widths, what is fixed and what scrolls, which part is the biggest.
- **The states shown**: a selected row, an open menu, an error, a run in progress.
- **What you can't read or see**: small text, a cut-off edge, what a button opens. List it. Don't invent it.

If the picture shows someone else's product, take the idea of the layout and nothing else: no logo, name, illustration,
photo or sentence from it, and no one-to-one copy of a distinctive design. Use the user's own brand, words and data.

## 2. Match every part

- With the UI Stacks MCP server: call `match_screen` once with the job as `screen` and your list as `parts`. It answers
  with a template that may cover the whole screen and the closest items for each part.
- Without it: look the parts up in https://uistacks.dev/llms.txt.

Then choose, biggest piece first: a template if it covers most of the screen, then blocks, then components. A `loose`
match is only a hint. Open its page or read it with `get_component` before you decide, and build the part yourself with
the tokens when nothing fits.

Show the user the result as a short table before you write code: part, UI Stacks item (free or Pro), and what you will
write yourself. Ask only about things that change the build, such as an unreadable area that matters or a Pro item with
no key.

## 3. Build it

Follow steps 3 to 5 of the core: install, read the real props, wire. Keep these three in mind:

- **The picture decides what is on the screen and in what order. UI Stacks decides how it looks**: tokens, radius,
  spacing, type and motion come from `topics/looks.md` and `topics/screens.md`. If the user wants the picture's own
  colours or font, change the tokens once and leave the components alone.
- Use the user's real data. Where there is none yet, use sample data that makes sense and say that you did.
- Add what a picture can't show: loading, empty and error states, keyboard use, dark mode and the phone layout.

## 4. Compare

Run the page checker (`topics/check.md`). It also saves pictures of your page. Open them next to the original and go
through your list of parts:

- Is every part there, in the same order, with the same weight?
- Do the columns and the biggest part match?
- Is anything on your page that the picture didn't ask for? Take it out, or say why it is there.

Fix and compare again, two rounds at most. Then hand back with what differs on purpose and what you couldn't read.
