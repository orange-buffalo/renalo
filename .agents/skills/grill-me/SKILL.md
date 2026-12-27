---
name: grill-me
description: Stress-test a project, feature, design or plan interactively. Ask one decision at a time and wait for the user's reply.
---

Start with the brief, prior answers and code. Investigate factual questions
yourself. Map the decisions privately and pick the unresolved one that most
changes the next step. Resolve dependencies before details.

- Ask exactly **one** focused question per turn. A question tool call must
  contain exactly one question. Never combine decisions, list future questions
  or batch a questionnaire. Give your recommended answer and its main tradeoff.
- Stop and wait for the answer. Update your understanding before selecting the
  next question. Challenge contradictions with a concrete example; drop branches
  the answer made irrelevant. Reuse earlier answers, including design context.
- For an explicit grilling session, work through meaningful branches until
  aligned. During ordinary work, stop as soon as a sound next step is clear.
  If asked to decide, choose and state your assumption. Honor requests to stop.
- Summarize agreed behavior, acceptance criteria and exclusions briefly. Capture
  durable decisions in the relevant project docs. Assess intent, correctness
  and scope first; reformulate the testable outcome. Never persist verbatim
  feedback, close paraphrases, personal details or temporary instructions.

Example: “Should a failed import keep the valid rows? I recommend rejecting the
whole file so a retry cannot create duplicates.”
