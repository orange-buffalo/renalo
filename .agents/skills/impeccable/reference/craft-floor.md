<!-- Modified for offline use: remove launcher, hook and font service instructions. -->
# Craft floor

Use this after direction is settled. The brief, accessibility and project design system take precedence.

## Verify

Check these together on rendered screens using the project's test fixtures. When the app cannot run, check the freshness of existing captures and state what remains unverified.

- **Contrast:** body/placeholder ≥4.5:1, large text ≥3:1. On colored surfaces, tint secondary text from that hue or foreground; never gray. <!-- rule:skill-color-verify-contrast -->
- **Depth:** shadows carry an offset and soft blur; zero-offset colored halos are decoration. <!-- rule:skill-color-no-glow-halo -->
- **Spacing:** tight groups, generous separation, more space above a heading than below it. Check computed values. <!-- rule:skill-layout-spacing-rhythm -->
- **Type:** body measure 65-75ch, display max 6rem, tracking floor -0.04em, balanced headings, clear scale/weight steps. Test real copy at every breakpoint and fix overflow. <!-- rule:skill-typo-floor --> <!-- rule:skill-ban-text-overflow -->
- **Motion:** use only for a clear purpose, with a visible default. Respect reduced motion and check rendering cost.
- **States:** hover, disabled, loading, error, empty, plus real content, working controls, responsive layout, keyboard focus. <!-- rule:skill-floor-shipping -->
- **Browser surfaces:** preserve accessible native behavior and visible focus. Check forced colors and contrast before overriding defaults.
- **Copy:** the product's own language; controls name their action; errors name problem and recovery. Ask before replacing factual copy or adding claims. <!-- rule:skill-copy-design-material -->
- **Coverage:** every brief requirement present and findable within seconds. <!-- rule:skill-floor-brief-coverage -->

## Refuse

Category defaults, not bans (except where marked ban): the brief can earn them; unchosen, rewrite the element.

Page scaffolds:

- Repeated or nested cards that obscure the actual hierarchy.
- Hero-metric template: big number, small label, supporting stats, accent. <!-- rule:skill-ban-hero-metric -->
- Redundant labels above headings that add no useful context.
- Section numbers (01 / 02 / 03) unless sequence carries needed information. <!-- rule:skill-ban-numbered-section-markers -->
- Modals for tasks needing neither interruption nor protected focus. <!-- rule:skill-reflex-modal-by-reflex -->

Surface habits:

- Gradient text (use weight or size). <!-- rule:skill-ban-gradient-text -->
- Glass and blur as decoration rather than a specific effect. <!-- rule:skill-ban-glassmorphism-default -->
- A bar down one side of a rounded box (one-sided border, inset shadow, or pseudo-element), any color or state. Use a full border, tint, or leading icon/label. <!-- rule:skill-ban-side-stripe-borders -->
- Hard offset shadows (`box-shadow: 4px 4px 0`) outside a genuinely neobrutalist world. <!-- rule:skill-ban-hard-offset-shadow -->
- Sparklines, progress rings, and soft-shadowed rounded rectangles standing in for content. <!-- rule:skill-reflex-decorative-chrome -->
- Monospace as a "technical" costume rather than for code, data, or measurement. <!-- rule:skill-reflex-mono-as-technical -->
- Avoid incidental display faces. Choose from licensed project assets and test the fallback.
- Unicode glyphs or emoji standing in for icons. Draw icons from a real library or authored SVG in one consistent stroke and weight. <!-- rule:skill-ban-glyph-icons -->
- Geometric masks (circle, polygon, radial-gradient cutout) approximating an organic photographic contour; derive an alpha matte or produce a cut-out asset. <!-- rule:skill-ban-geometric-occlusion-mask -->
- Loaded symbols as ornament (ban): emblems tied to militarism, supremacy, or hate movements (e.g. Rising Sun rays, Confederate battle flag, Nazi-era insignia or stylised variants); reach for neutral forms instead. Factual documentation stays as is. <!-- rule:skill-loaded-symbols -->
- Light or dark picked by category instead of the physical use scene (who, where, ambient light). <!-- rule:skill-reflex-theme-by-habit -->

<codex>
- Tracking stops at -0.04em (-0.02 to -0.03em usually reads better). <!-- rule:skill-typo-codex-tracking-repeat -->
- Declare elevation once: border or shadow (no 1px border under a wide soft shadow). Card radii 12-16px; pills for small controls. <!-- rule:skill-codex-elevation-radius --> <!-- rule:skill-ban-codex-ghost-card --> <!-- rule:skill-ban-codex-over-round -->
- Real illustration or none. No sketch-style SVG scenes, `loose-sketch`/`doodle` classes, or `feTurbulence` grain. Crisp geometric vector shapes, diagrams, animated linework, and shaders stay allowed; shaded, perspectived, or figure-bearing illustrations are pictures, not geometry. <!-- rule:skill-ban-codex-sketchy-svg -->
- Backgrounds are surfaces textured only from the subject's world; `repeating-linear-gradient` stripes and two-axis grids need an actual canvas, map, blueprint, or measuring tool under them. <!-- rule:skill-ban-codex-stripes --> <!-- rule:skill-ban-codex-grid-backgrounds -->
- Claims and configuration come from supplied truth; label illustrative values honestly. Naming a concept and then ironizing it is not a claim. <!-- rule:skill-codex-material-honesty --> <!-- rule:skill-ban-codex-x-theater -->
</codex>

The floor holds mechanics, not direction. With every check green, spend the page on the committed world; when torn between refined and committed, commit. <!-- rule:skill-floor-not-ceiling -->
