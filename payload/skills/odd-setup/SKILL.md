---
name: odd-setup
description: Opt-in writer for the user's ~/.claude/settings.json (permissions.defaultMode; also cleans up a retired deny profile). Always shows a diff, asks for confirmation, backs up first, and can restore.
disable-model-invocation: true
user-invocable: true
argument-hint: "[default|acceptEdits|auto|plan|bypassPermissions|deny-profile remove|restore]"
allowed-tools: AskUserQuestion
---

You manage the user's real `~/.claude/settings.json`, and only two things in it: `permissions.defaultMode`, and, when the user explicitly asks with `deny-profile remove`, the removal of the rules a previous odd-claude deny profile wrote (rules in `permissions` only). Nothing else is ever written. The deny profile is retired: the PreToolUse guard now blocks destructive commands and sensitive paths, `odd-claude setup --deny-profile install` refuses and exits 1, and `remove` still cleans up. Follow this flow exactly.

Current state (read-only; the user's argument text is deliberately NOT part of this command):

!`odd-claude setup --data-dir "${CLAUDE_PLUGIN_DATA}" || true`

The user's argument is: $ARGUMENTS

Steps:

1. Show the user the state above exactly as printed.
2. Validate the argument strictly. It must be EXACTLY one of: `default`, `acceptEdits`, `auto`, `plan`, `bypassPermissions`, `deny-profile remove`, `restore`, or `restore <name>` where `<name>` is one of the backup names listed above (they look like `settings.20261118T170805783Z.json`, i.e. match `^settings\.[A-Za-z0-9-]+\.json$`). If the argument is empty, stop after step 1 and tell the user to run `/odd-setup <mode>` (default, acceptEdits, auto, plan or bypassPermissions), `/odd-setup deny-profile remove` or `/odd-setup restore`. If it is anything else (spaces, quotes, `;`, `$`, backticks, paths, other words), do NOT run any command: say it is not a valid argument, list the valid ones, and ask the user what they want.
3. Dry run with the Bash tool, putting only the validated literal in the command (never anything else the user typed):
   - mode: `odd-claude setup --mode <mode> --data-dir "${CLAUDE_PLUGIN_DATA}"`
   - deny profile: `odd-claude setup --deny-profile remove --data-dir "${CLAUDE_PLUGIN_DATA}"`. Before asking for confirmation, say that remove deletes only the rules a previous install recorded, so a rule the user already had stays; `/odd-setup restore` also undoes it.
   - restore: `odd-claude setup --restore --data-dir "${CLAUDE_PLUGIN_DATA}"` (append the validated backup name after `--restore` when one was given)
   Show its output in full, including any `WARNING:` line (bypassPermissions skips every permission prompt; repeat the warning in your own words before asking for confirmation). If it printed an `error:` line, `no changes` or `nothing to do`, stop and write nothing.
4. Otherwise a diff was shown. Ask the user for explicit confirmation with the AskUserQuestion tool (options: "Yes, apply" and "No, cancel"). Say that a backup of the current file is made first, that `/odd-setup restore` undoes it (restoring first backs up the current file, so a bare `restore` toggles between the last two states; name a backup to pick another), and that the file is rewritten from parsed JSON, so it may be reformatted (the diff shows it), large integers lose precision, duplicate keys collapse, and very large files are slow.
5. Only after an explicit "Yes, apply" answer, run the same command as in step 3 with ` --apply` added, via the Bash tool, and show its output.
6. If the user declines, does not answer, or AskUserQuestion is unavailable, do NOT run the `--apply` command. Reply that nothing was written. Never edit settings.json by any other means.
