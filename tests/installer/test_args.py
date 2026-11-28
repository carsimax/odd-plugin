"""Port of args.spec.ts (parser, selection, extras, usage), each subcommand and each failure as its own case."""
import pytest

from odd_claude.installer.args import COMMANDS, FLAG_SPECS, ParsedArgs, extras_from_args, parse_args, selection_from_args, usage


def parse(*argv: str) -> ParsedArgs:
    r = parse_args(list(argv))
    assert r.ok, r.error
    return r.args


def fails(*argv: str) -> str:
    r = parse_args(list(argv))
    assert not r.ok and r.args is None
    return r.error


def test_defaults_no_subcommand_means_the_tui_everything_on():
    a = parse()
    assert a.command is None
    assert [a.dry_run, a.yes, a.json, a.deps, a.status_line, a.keep_builtin, a.purge, a.force] == [False, False, False, True, True, False, False, False]
    assert a.claude_ai == {"connectors": True, "skills": True, "plugins": True}
    assert (a.models, a.disable_builtin) == ([], [])


@pytest.mark.parametrize("command", [*COMMANDS, "reapply"])
def test_accepts_each_subcommand(command):
    assert parse(command).command == command


def test_maps_every_flag():
    a = parse("install", "--source", "/x", "--profile", "economy", "--model", "worker=opus", "--model", "odd-explore=sonnet", "--dry-run", "--yes", "--no-deps", "--no-statusline",
              "--keep-claude-ai-connectors", "--keep-claude-ai-skills", "--keep-claude-ai-plugins", "--keep-builtin-plugins", "--disable-builtin", "a@builtin", "--disable-builtin", "b@builtin",
              "--purge", "--force", "--to", "1.2.3", "--json", "--restore", "2026-01-01")
    assert [a.source, a.profile, a.models, a.dry_run, a.yes, a.deps, a.status_line, a.claude_ai, a.keep_builtin, a.disable_builtin, a.purge, a.force, a.to, a.json, a.restore] == [
        "/x", "economy", ["worker=opus", "odd-explore=sonnet"], True, True, False, False, {"connectors": False, "skills": False, "plugins": False}, True, ["a@builtin", "b@builtin"], True, True, "1.2.3", True, "2026-01-01"]


def test_supports_flag_equals_value():
    a = parse("install", "--profile=max", "--model=worker=haiku")
    assert [a.profile, a.models] == ["max", ["worker=haiku"]]


def test_accepts_the_internal_reapply_subcommand_without_listing_it():
    assert parse("reapply").command == "reapply"
    assert "reapply" not in COMMANDS and "reapply" not in usage()


@pytest.mark.parametrize("argv,attr", [(("--help",), "help"), (("-h",), "help"), (("--version",), "version")])
def test_help_and_version_without_a_subcommand(argv, attr):
    assert getattr(parse(*argv), attr) is True


@pytest.mark.parametrize("argv,message", [
    (("install", "--bogus"), "unknown flag --bogus"),
    (("frobnicate",), "unknown command frobnicate"),
    (("install", "--source"), "--source requires a value"),
    (("install", "--source", "--yes"), "--source requires a value"),
    (("install", "--dry-run=1"), "--dry-run does not take a value"),
    (("install", "update"), "unexpected argument update"),
])
def test_rejects_bad_input_with_the_exact_message(argv, message):
    assert fails(*argv) == message


def test_selection_is_none_without_profile_or_model_so_the_stored_one_is_kept():
    assert selection_from_args(parse("install")) is None


def test_profile_picks_a_preset():
    assert selection_from_args(parse("install", "--profile", "economy"))["profile"] == "economy"


def test_model_accepts_the_short_and_full_role_name_and_turns_the_preset_into_custom():
    s = selection_from_args(parse("install", "--model", "worker=opus", "--model", "odd-explore=sonnet"))
    assert s["profile"] == "custom"
    assert [s["roles"][r] for r in ("odd-worker", "odd-explore", "odd-verify")] == ["opus", "sonnet", "opus"]


def test_model_equal_to_the_preset_keeps_the_preset():
    assert selection_from_args(parse("install", "--model", "worker=sonnet"))["profile"] == "balanced"


@pytest.mark.parametrize("argv,message", [
    (("--model", "worker=gpt"), 'invalid model "gpt"; available models: haiku, sonnet, opus'),
    (("--model", "nobody=opus"), 'invalid role "nobody"; available roles: odd-explore'),
    (("--model", "worker"), '--model expects <role>=<model>, got "worker"'),
    (("--model", "=opus"), '--model expects <role>=<model>, got "=opus"'),
    (("--model", "worker="), '--model expects <role>=<model>, got "worker="'),
    (("--profile", "turbo"), 'invalid profile "turbo"; available profiles: balanced, economy, max, custom'),
])
def test_selection_rejects_bad_input_with_the_available_values(argv, message):
    with pytest.raises(ValueError) as e:
        selection_from_args(parse("install", *argv))
    assert str(e.value).startswith(message)


def test_extras_default_to_every_extra_on_and_every_builtin_disabled():
    e = extras_from_args(parse("install"))
    assert (e.status_line, e.claude_ai, e.builtin) == (True, {"connectors": True, "skills": True, "plugins": True}, {"mode": "all"})


def test_extras_map_the_opt_out_flags():
    e = extras_from_args(parse("install", "--no-statusline", "--keep-claude-ai-skills", "--keep-builtin-plugins"))
    assert (e.status_line, e.claude_ai, e.builtin) == (False, {"connectors": True, "skills": False, "plugins": True}, {"mode": "keep"})


def test_disable_builtin_selects_a_subset():
    assert extras_from_args(parse("install", "--disable-builtin", "x@builtin")).builtin == {"mode": "subset", "ids": ["x@builtin"]}


def test_usage_documents_every_flag_and_every_subcommand():
    text = usage()
    assert text.startswith("Usage: odd-claude")
    for f in FLAG_SPECS:
        assert f"--{f.name}" in text
    for c in COMMANDS:
        assert c in text


def test_usage_covers_the_flags_the_task_lists():
    names = [f.name for f in FLAG_SPECS]
    for n in ["source", "profile", "model", "dry-run", "yes", "no-deps", "no-statusline", "keep-claude-ai-connectors", "keep-claude-ai-skills", "keep-claude-ai-plugins", "keep-builtin-plugins", "disable-builtin", "purge", "force", "to", "json", "help", "version"]:
        assert n in names
