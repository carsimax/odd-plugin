"""`python -m odd_claude.cli.setup [--mode <m> | --deny-profile install|remove] [--apply] [--restore [backup]] [--settings <path>] [--data-dir <dir>] [--json]`
(port of v9 cli/setup.ts). Without --apply it is a dry run: prints the diff and writes nothing.
Exit codes: 0 ok (dry run, applied, unchanged, info); 1 refused/failed (invalid mode, invalid JSON settings, unknown backup, write error); 2 usage error.

The usage text names `odd-claude setup ...` (v9 printed `setup.js ...`)."""
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from ..lib.deny_profile import DENY_ACTIONS, DENY_PROFILE_RULES, is_deny_action
from ..lib.js import js_json_loads, js_stringify
from ..lib.setup import MODES, current_mode, mode_warning, plan_mode_change
from ..lib.setup_fs import ApplyResult, SetupOptions, apply_deny_profile, apply_mode, apply_restore, error_message, list_backups, plan_deny, plan_restore, read_file
from ..lib.state import data_dir_from_env
from ..lib.system import CliResult, _home, run_main
from ..review._paths import js_join

_VALUE_FLAGS = ("--mode", "--deny-profile", "--settings", "--data-dir")


@dataclass
class Args:
    mode: str | None = None
    deny_profile: str | None = None
    apply: bool = False
    json: bool = False
    restore: bool = False
    backup: str | None = None
    settings: str | None = None
    data_dir: str | None = None


def _parse_args(argv: list[str]) -> Args | str:
    a = Args()
    i = 0
    while i < len(argv):
        f = argv[i]
        if f in ("--apply", "--json"):
            if f == "--apply":
                a.apply = True
            else:
                a.json = True
        elif f in _VALUE_FLAGS:
            i += 1
            v = argv[i] if i < len(argv) else None
            if v is None or v == "" or v.startswith("--"):
                return f"{f} needs a value"
            if f == "--mode":
                a.mode = v
            elif f == "--deny-profile":
                if a.deny_profile is not None:
                    return "--deny-profile given more than once"
                a.deny_profile = v
            elif f == "--settings":
                a.settings = v
            else:
                a.data_dir = v
        elif f == "--restore":
            a.restore = True
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                i += 1
                a.backup = argv[i]
        else:
            return f"unknown argument {f}"
        i += 1
    if a.restore and a.mode is not None:
        return "--restore and --mode are mutually exclusive"
    if a.deny_profile is not None:
        if not is_deny_action(a.deny_profile):
            return f"--deny-profile must be one of {', '.join(DENY_ACTIONS)}"
        if a.restore or a.mode is not None:
            return "--deny-profile cannot be combined with --mode or --restore"
    if a.apply and not a.restore and a.mode is None and a.deny_profile is None:
        return "--apply needs --mode <mode>, --deny-profile <install|remove> or --restore"
    return a


def setup_cli(argv: list[str], env: Mapping[str, str | None] | None = None) -> CliResult:
    env = os.environ if env is None else env
    try:
        return _run(argv, env)
    except Exception as e:  # noqa: BLE001
        return _fail(argv, error_message(e), 1)


def _fail(argv: list[str], message: str, exit_code: int, with_usage: bool = False) -> CliResult:
    """Errors: `error: <message>` on stderr (JSON object on stdout with --json)."""
    if "--json" in argv:
        return CliResult(exit_code, js_stringify({"status": "error", "error": message}, 2), "")
    return CliResult(exit_code, "", f"error: {message}" + (f"\n{USAGE}" if with_usage else ""))


def _read_settings(path: str) -> str | None:
    return read_file(path).decode("utf-8", "replace") if os.path.exists(path) else None


def _run(argv: list[str], env: Mapping[str, str | None]) -> CliResult:
    if "--help" in argv or "-h" in argv:
        return CliResult(0, HELP, "")
    args = _parse_args(argv)

    def out(o: dict, text: str, exit_code: int) -> CliResult:
        return CliResult(exit_code, js_stringify(o, 2) if "--json" in argv else text, "")

    if isinstance(args, str):
        return _fail(argv, f"usage: {args}", 2, True)
    settings_path = args.settings if args.settings is not None else js_join(env.get("CLAUDE_CONFIG_DIR") or js_join(_home(), ".claude"), "settings.json")
    data_dir = args.data_dir if args.data_dir is not None else data_dir_from_env(env)

    if args.deny_profile == "install":
        return _fail(argv, DENY_PROFILE_RETIRED, 1)
    if not args.restore and args.mode is None and args.deny_profile is None:
        text = _read_settings(settings_path)
        cur = current_mode(text)
        backups = list_backups(data_dir)
        lines = [
            f"settings: {settings_path}{' (missing)' if text is None else ''}",
            f"permissions.defaultMode: {cur or '(not set)'}",
            f"available modes: {', '.join(MODES)}",
            f"backups: {len(backups)}",
            *[f"  {b}" for b in backups],
        ]
        return out({"status": "info", "settingsPath": settings_path, "currentMode": cur, "modes": list(MODES), "backups": backups}, "\n".join(lines), 0)
    opts = SetupOptions(settings_path, data_dir)

    if args.deny_profile is not None:
        action = args.deny_profile
        if not args.apply:
            p = plan_deny(opts, action)
            if not p.ok:
                return _fail(argv, p.error, 1)
            return out(
                {"status": "dry-run", "changed": p.changed, "diff": p.diff, "rules": list(DENY_PROFILE_RULES)},
                f"{p.diff}\n\ndry run: nothing written. Re-run with --apply to write it" if p.changed else f"{p.diff}\n\ndry run: nothing to do",
                0,
            )
        return _render(argv, apply_deny_profile(opts, action), "applied", out)

    if args.restore:
        if not args.apply:
            p = plan_restore(opts, args.backup)
            if not p.ok:
                return _fail(argv, p.error, 1)
            return out({"status": "dry-run", "changed": p.changed, "diff": p.diff, "backup": p.backup_path}, f"{p.diff}\n\ndry run: nothing written. Re-run with --apply to restore {p.backup_path}", 0)
        return _render(argv, apply_restore(opts, args.backup), "restored", out)

    mode = args.mode or ""  # not None here; `--mode` rejects an empty value
    if not args.apply:
        p = plan_mode_change(_read_settings(settings_path), mode, settings_path)
        if not p.ok:
            return _fail(argv, p.error, 1)
        w = mode_warning(mode)
        tail = "" if w is None else f"\n\n{w}"
        return out(
            {"status": "dry-run", "changed": p.changed, "diff": p.diff, **({} if w is None else {"warning": w})},
            (f"{p.diff}\n\ndry run: nothing written. Re-run with --apply to write it" if p.changed else f"{p.diff}\n\ndry run: nothing to do") + tail,
            0,
        )
    applied = _render(argv, apply_mode(opts, mode), "applied", out)
    w = mode_warning(mode)
    if w is None or applied.exit_code != 0:
        return applied
    if "--json" in argv:
        return CliResult(applied.exit_code, js_stringify({**js_json_loads(applied.stdout), "warning": w}, 2), applied.stderr)
    return CliResult(applied.exit_code, f"{applied.stdout}\n\n{w}", applied.stderr)


def _render(argv: list[str], r: ApplyResult, verb: str, out) -> CliResult:
    if r.status == "error":
        return _fail(argv, r.error or "unknown error", 1)
    if r.status == "unchanged":
        return out({"status": "unchanged", "changed": False, "diff": r.diff}, "no changes: nothing written", 0)
    text = f"{r.diff}\n\n{verb}." + (f"\nbackup: {r.backup_path}" if r.backup_path else "\nbackup: none (no previous file)")
    return out({"status": "applied" if verb == "applied" else "restored", "changed": True, "diff": r.diff, "backup": r.backup_path}, text, 0)


DENY_PROFILE_RETIRED = (
    "the deny profile is retired: odd-claude now blocks destructive commands and sensitive paths in its PreToolUse hook, so `--deny-profile install` "
    "no longer writes rules. Run `--deny-profile remove` to delete the rules a previous install wrote"
)

USAGE = "usage: odd-claude setup [--mode default|acceptEdits|auto|plan|bypassPermissions | --deny-profile install|remove] [--apply] [--restore [backup]] [--settings <path>] [--data-dir <dir>] [--json] [--help]"

HELP = f"""{USAGE}

Writes ONLY permissions.defaultMode of the settings file (default ~/.claude/settings.json), or, with
--deny-profile remove, deletes the permission rules a previous odd-claude deny profile install wrote
(Read/Edit of .env files, ~/.ssh, ~/.aws/credentials, *.pem and *.key, plus Bash(git push *) and
Bash(gh pr merge *)); rules you already had survive, because only the recorded ones are removed.
--deny-profile install is retired: it refuses and exits 1, because the PreToolUse hook now blocks
destructive commands and sensitive paths itself. The installer also removes the recorded rules on update.
Without --apply it is a dry run: prints the diff and writes nothing.
--apply backs up the original to <data-dir>/backups (mode 0600) first, then writes atomically,
keeping the file mode and following a symlinked settings file. A read-only file is refused.

exit codes: 0 ok (dry run, applied, unchanged, info); 1 refused or failed (invalid mode, invalid JSON
settings, unknown backup, unwritable/unreadable file, write error); 2 usage error.
Errors go to stderr as "error: <message>" (a JSON object on stdout with --json).

Known limitations:
- The file is reserialized from parsed JSON: integers beyond 2^53 lose precision, -0 becomes 0,
  duplicate keys collapse, number forms are normalized and the whole file may be reformatted
  (the diff shows it). Content is otherwise preserved.
- Very large files (more than ~15k lines) make the diff slow and memory hungry.
- --restore without a name toggles between the last two states, because restoring first backs up
  the current file; pass an explicit backup name to pick another one.
"""


def main() -> CliResult:
    return setup_cli(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
