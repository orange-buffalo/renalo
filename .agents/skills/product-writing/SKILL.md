---
name: product-writing
description: Write or review interface text, CLI help, diagnostics and documentation. Match the words to what the product actually did.
---

Start with the reader's task. Read the whole screen, command output or page.
What does the reader need to know or decide here? Say that first. If the
heading and button already explain the action, try removing the extra sentence.

## What happened?

Trace the operation separately from any follow-up requests. “Order failed.
Try again” can cause a duplicate if only the refresh failed.

- The service confirmed the order, but the list failed to load:
  “Order 482 placed. We couldn’t refresh your orders.” Offer **Reload list**.
- The connection closed before a reply:
  “We couldn’t confirm your order. Check Order history before ordering again.”
- The service rejected today's date because delivery starts tomorrow:
  “Order not placed. Choose a delivery date after today.”

Name a cause only when known. Offer an action only if it exists, is safe
and helps. For payments, permissions and irreversible actions, check exactly
what changed, for whom and when. Never promise a refund, undo, saved draft
or safe retry without evidence. Don't expose private data in diagnostics.

## What can I do here?

- Use words people recognize and one name for each thing across screens and
  docs. Match the product's voice and locale. Keep “Save” when it's clear.
  Keep “UTC offset” when “time zone” would change the meaning.
- Label controls with the action and, where needed, its object. “Execute
  export operation” → “Download CSV” if it downloads now, or “Start export”
  if it queues a job. Ensure the accessible name includes the visible label.
- Before deletion, name the target, scope and recovery options. “Are you
  sure?” → “Permanently delete all 12 drafts?” Use **Delete 12 drafts** and
  **Cancel**. Translate whole messages with reorderable placeholders. Check
  singular forms, long names and translations in context.
- Distinguish a first visit (“No drafts yet” with **Create draft**) from a
  filtered list (“No drafts match these filters” with **Clear filters**).
  A failed load says nothing about how many drafts exist.
- Describe errors in words, without relying on color or position. Replace
  “Fix the red field” with “End date must be later than start date.”
  Connect the message to the field, keep valid input and check that screen
  readers announce errors and other important changes once.

## Commands and documentation

- Identify the offending input and give a valid example. “Invalid argument”
  → “`--limit` needs a positive integer. Try `--limit 10`.” Preserve flags,
  machine-readable keys such as `error_code`, output formats and exit codes.
- Start with a task, prerequisites and the shortest working example. Show
  what success looks like. Separate requirements from suggestions. Put
  consequences before risky steps and troubleshooting next to likely failures.
  Use the exact control names, paths and commands the reader will see.

Try the steps from the stated starting point in a safe test setting. Read
the result in place, including on a narrow screen and with assistive technology
where applicable. In read-only reviews, use the available evidence. Call out
any outcomes or recovery steps you couldn't verify.
