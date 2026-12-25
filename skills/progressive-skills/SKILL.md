---
name: progressive-skills
description: "Find the one skill a task needs inside a large downloaded skill set: search or list the set by a keyword from the original task, read only that SKILL.md, then return to the original task. Use when the user names a large skill set or asks to find a skill from it to complete a known task."
---

# Progressive skills

A router, not an executor: find the one skill in a large downloaded skill
set that the original task needs, hand off to it, and stop. Invoke
`progressive_skills.py` by its path in this directory, from the project
directory the set belongs to — sets are stored under the current
directory as `.progressive-skills/`.

## Steps

1. **Anchor** a keyword from the original task: its verb or domain word(s),
   in the form skill names and descriptions are likely to use. Done when
   you hold 1-2 search words taken from the task, not a task sentence.
2. **Locate** the skill. If the set name is known, go straight to
   `progressive_skills.py list <set-name> <keyword>`; otherwise
   `progressive_skills.py search "<set-or-domain words>"` first. Follow the
   exact next command the script prints whenever reality surprises you
   (no match, wrong project, home directory) instead of improvising. Done
   when `list` shows the candidate skill whose name or description matches
   the original task.
3. **Hand off.** Read that one `SKILL.md` at the path `list` printed, then
   execute the original task under it. Done when that file governs your
   next action: no further skill-set management, and no second skill read
   unless the target skill itself directs one.

## Rules

- Download only a git URL the user supplied or confirmed.
- When `add` asks for `--desc`, write one sentence in the domain words the
  user actually uses for this kind of work — that sentence is what future
  searches match against, so name what the set covers and when to reach
  for it.
- Before `add`, `search` first to check whether the set is already
  stored; if a collision message appears, follow its next step.
