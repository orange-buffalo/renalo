# Renalo interface

Use the shared Untitled UI components in `ui/src/components/untitled/` and
the theme in `ui/src/styles.css`. Follow `AGENTS.md` for component APIs,
page patterns and verification.

- Align the topbar and standard pages to `--standard-page-content-width`
  (1020px). Give the page one title and put its primary action in the header.
- Use Inter with the system fallbacks, 1.5 body line height and dark text on
  white. Use the theme's brand, focus and error colors. Pair color with text
  or an icon that explains the state.
- Use the shared form grid with 28px/32px gaps. On phones, stack fields and
  keep the last field reachable above the fixed single-form actions.
- Keep focus visible and support keyboard selection without moving focus out
  of the search field. On phones, let people open the keyboard deliberately.
- Reuse component transitions and respect reduced motion. Keep table and form
  geometry stable during loading. Distinguish loading, empty and error states.
