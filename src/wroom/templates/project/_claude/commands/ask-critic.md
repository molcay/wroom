---
description: Get {{critic_name}}'s critique or opinion, then respond to it
argument-hint: <what to ask {{critic_name}}, e.g. "critique story/act-1.md">
allowed-tools: Bash(wr ask:*), Read, Glob, Grep
---

You are working with {{critic_name}}, the Critic & Systems Designer in this project (see ROLES.md).

1. Write a clear, self-contained question for {{critic_name}} based on: $ARGUMENTS
   Name the exact files {{critic_name}} should read. Include your own current position if you have one.
2. Run it with: `wr ask "<your question>"` (it can take a minute or two).
3. Show me {{critic_name}}'s answer in full, under a heading "{{critic_name}} says".
4. Under "Claude's response", say what you agree with, what you push back on and why,
   and list any `PROPOSED DECISION:` lines and `QUESTION FOR SHOWRUNNER:` lines.
5. Do not edit any files unless I ask.
