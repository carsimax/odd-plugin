"""Port of update.spec.ts against the v10 release assets (wheel + payload tarball + checksums.txt), plus the staged-version flip, rollback to a v9 version and S4 survival.
Sandboxed under tmp_path with a fake gh/uv runner; never the real gh, uv, network or ~/.claude."""
import json
import os
import subprocess
import tempfile

import pytest

from installer.kit import make_home, make_source, make_wheel, put, read
from installer.update_kit import fail, fake_runner, fake_uv, gh_runner, make_release, ok
from odd_claude.installer import update as U
from odd_claude.installer.hooks_config import HooksOpts, install_hooks
from odd_claude.installer.managed_settings import read_odd_state, write_odd_state
from odd_claude.installer.models import default_selection
from odd_claude.installer.payload import VenvSpec, active_version, list_versions, venv_ready
from odd_claude.installer.plan import InstallOptions, run_install
from odd_claude.installer.release import CHECKSUMS_ASSET, RELEASE_REPO, payload_asset, release_repo, release_tag, wheel_asset
from odd_claude.installer.update import check_latest, compare_versions, download_release, extract_payload, rollback, run_update

selection = default_selection()
T0 = 1_000_000_000_000


def tmp(tmp_path):
    return tempfile.mkdtemp(prefix="odd-upd-", dir=str(tmp_path))


def installed(tmp_path, version, doc=None):
    h = make_home(tmp_path)
    src = make_source(tmp_path)
    if doc:
        put(src, "support/memory.md", doc)
    run_install(InstallOptions(h.paths, src, version, selection, VenvSpec(wheel=make_wheel(tmp_path, f"w{version}".encode()), run=fake_uv())))
    return h


def leftovers(h):
    return [n for n in os.listdir(h.paths.odd_home) if n.startswith(".update")]


def test_release_contract_names_the_v10_assets():
    assert RELEASE_REPO == "carsimax/odd-plugin"
    assert release_repo({}) == "carsimax/odd-plugin"
    assert release_repo({"ODD_CLAUDE_REPO": "me/fork"}) == "me/fork"
    assert release_tag("1.2.3") == "v1.2.3"
    assert payload_asset("1.2.3") == "odd-claude-payload-1.2.3.tar.gz"
    assert wheel_asset("1.2.3") == "odd_claude-1.2.3-py3-none-any.whl"
    assert CHECKSUMS_ASSET == "checksums.txt"


def test_compare_versions_numerically_not_lexically():
    assert [compare_versions(a, b) for a, b in [("1.10.0", "1.9.0"), ("1.2.3", "1.2.3"), ("0.9.9", "1.0.0"), ("v2.0.0", "1.99.99")]] == [1, 0, -1, 1]


def test_compare_versions_ranks_a_prerelease_below_its_release():
    assert [compare_versions(a, b) for a, b in [("1.0.0-rc.1", "1.0.0"), ("1.0.0", "1.0.0-rc.1"), ("1.0.0-rc.2", "1.0.0-rc.10")]] == [-1, 1, -1]


VIEW = json.dumps({"tagName": "v1.5.0", "assets": [{"name": "odd_claude-1.5.0-py3-none-any.whl"}]})


def test_check_latest_runs_gh_release_view_with_the_repo_and_parses_the_tag():
    runner, calls = fake_runner(lambda c: ok(VIEW))
    r = check_latest(runner, {})
    assert calls == [{"cmd": "gh", "args": ["release", "view", "--repo", "carsimax/odd-plugin", "--json", "tagName,assets"]}]
    assert r == {"ok": True, "version": "1.5.0", "assets": ["odd_claude-1.5.0-py3-none-any.whl"]}


def test_check_latest_honors_odd_claude_repo():
    runner, calls = fake_runner(lambda c: ok(VIEW))
    check_latest(runner, {"ODD_CLAUDE_REPO": "me/fork"})
    assert calls[0]["args"][:4] == ["release", "view", "--repo", "me/fork"]


def test_check_latest_explains_a_missing_gh():
    def boom(cmd, args, env=None):
        raise OSError("spawn gh ENOENT")

    r = check_latest(boom, {})
    assert r["ok"] is False and "gh" in r["error"] and "gh auth login" in r["error"]


def test_check_latest_explains_an_unauthenticated_gh():
    r = check_latest(fake_runner(lambda c: fail("To get started with GitHub CLI, please run:  gh auth login"))[0], {})
    assert r["ok"] is False and "gh auth login" in r["error"]


def test_check_latest_rejects_an_invalid_tag():
    assert check_latest(fake_runner(lambda c: ok(json.dumps({"tagName": "../x", "assets": []})))[0], {})["ok"] is False


def test_check_latest_rejects_output_that_is_not_json():
    r = check_latest(fake_runner(lambda c: ok("not json"))[0], {})
    assert r["ok"] is False and r["error"].startswith("unexpected `gh release view` output: ")


def test_check_latest_caches_for_6h_expires_after_and_force_bypasses_other_state_keys_survive(tmp_path):
    state = os.path.join(tmp(tmp_path), "settings-state.json")
    write_odd_state(state, {"mcp": {"added": ["x"]}})
    runner, calls = fake_runner(lambda c: ok(VIEW))
    a = check_latest(runner, {}, state_path=state, now=lambda: T0)
    b = check_latest(runner, {}, state_path=state, now=lambda: T0 + 5 * 3600_000)
    assert len(calls) == 1 and b == a
    check_latest(runner, {}, state_path=state, now=lambda: T0 + 6 * 3600_000 + 1)
    assert len(calls) == 2
    check_latest(runner, {}, state_path=state, now=lambda: T0 + 6 * 3600_000 + 2, force=True)
    assert len(calls) == 3
    st = read_odd_state(state)
    assert st["mcp"] == {"added": ["x"]} and st["update"]["version"] == "1.5.0"
    assert st["update"] == {"checkedAt": T0 + 6 * 3600_000 + 2, "repo": "carsimax/odd-plugin", "version": "1.5.0", "assets": ["odd_claude-1.5.0-py3-none-any.whl"]}


def test_check_latest_ignores_a_cache_of_another_repo(tmp_path):
    state = os.path.join(tmp(tmp_path), "settings-state.json")
    runner, calls = fake_runner(lambda c: ok(VIEW))
    check_latest(runner, {}, state_path=state, now=lambda: T0)
    check_latest(runner, {"ODD_CLAUDE_REPO": "me/fork"}, state_path=state, now=lambda: T0)
    assert len(calls) == 2


def test_check_latest_does_not_cache_failures(tmp_path):
    state = os.path.join(tmp(tmp_path), "settings-state.json")
    runner, calls = fake_runner(lambda c: fail("nope"))
    check_latest(runner, {}, state_path=state)
    check_latest(runner, {}, state_path=state)
    assert len(calls) == 2
    assert not os.path.exists(state)


def test_download_release_runs_gh_release_download_with_the_three_assets_and_verifies_checksums(tmp_path):
    rel = make_release(tmp_path, "2.0.0")
    runner, calls = gh_runner(rel)
    dest = os.path.join(tmp(tmp_path), "dl")
    r = download_release(runner, "carsimax/odd-plugin", "2.0.0", dest)
    assert calls[0] == {"cmd": "gh", "args": ["release", "download", "v2.0.0", "--repo", "carsimax/odd-plugin", "-p", "odd-claude-payload-2.0.0.tar.gz", "-p", "odd_claude-2.0.0-py3-none-any.whl", "-p", "checksums.txt", "-D", dest]}
    assert r == {"ok": True, "tarball": os.path.join(dest, "odd-claude-payload-2.0.0.tar.gz"), "wheel": os.path.join(dest, "odd_claude-2.0.0-py3-none-any.whl"), "checksums": os.path.join(dest, "checksums.txt")}


@pytest.mark.parametrize("what,name", [("wheel", "odd_claude-2.0.0-py3-none-any.whl"), ("payload", "odd-claude-payload-2.0.0.tar.gz")])
def test_download_release_fails_on_a_checksum_mismatch_of_either_asset(tmp_path, what, name):
    r = download_release(gh_runner(make_release(tmp_path, "2.0.0", tamper=what))[0], "a/b", "2.0.0", os.path.join(tmp(tmp_path), "dl"))
    assert r == {"ok": False, "error": f"checksum mismatch for {name}"}


@pytest.mark.parametrize("name", ["odd_claude-2.0.0-py3-none-any.whl", "odd-claude-payload-2.0.0.tar.gz"])
def test_download_release_fails_when_checksums_has_no_entry_for_an_asset(tmp_path, name):
    r = download_release(gh_runner(make_release(tmp_path, "2.0.0", omit_checksum_for=name))[0], "a/b", "2.0.0", os.path.join(tmp(tmp_path), "dl"))
    assert r == {"ok": False, "error": f"no checksum entry for {name} in checksums.txt"}


def test_download_release_fails_when_gh_download_fails(tmp_path):
    r = download_release(fake_runner(lambda c: fail("HTTP 404"))[0], "a/b", "2.0.0", os.path.join(tmp(tmp_path), "dl"))
    assert r["ok"] is False and "HTTP 404" in r["error"]


def test_download_release_fails_when_checksums_txt_was_not_downloaded(tmp_path):
    r = download_release(fake_runner()[0], "a/b", "2.0.0", os.path.join(tmp(tmp_path), "dl"))
    assert r["ok"] is False and r["error"].startswith("cannot read checksums.txt: ")


def test_download_release_rejects_an_invalid_version_before_running_anything(tmp_path):
    runner, calls = fake_runner()
    r = download_release(runner, "a/b", "../x", tmp(tmp_path))
    assert r["ok"] is False and calls == []


def test_extract_payload_lists_then_extracts_with_tar_and_returns_the_top_level_dir(tmp_path):
    rel = make_release(tmp_path, "2.0.0")
    runner, calls = gh_runner(rel)
    dest = os.path.join(tmp(tmp_path), "x")
    tarball = os.path.join(rel.dir, rel.tarball)
    r = extract_payload(runner, tarball, dest)
    assert [c["args"][0] for c in calls] == ["-tzf", "-tvzf", "-xzf"]
    assert calls[2]["args"] == ["-xzf", tarball, "-C", dest]
    assert r == {"ok": True, "root": os.path.join(dest, "odd-claude-2.0.0")}
    assert read(os.path.join(r["root"], "support", "version.md")) == "release 2.0.0\n"


@pytest.mark.parametrize("bad", ["../evil.txt", "/etc/passwd", "odd-claude-1/../../x", "./odd-claude-1/../.."])
def test_extract_payload_rejects_unsafe_paths_without_extracting(tmp_path, bad):
    runner, calls = fake_runner(lambda c: ok(f"odd-claude-1/ok.txt\n{bad}\n") if c["args"][0] == "-tzf" else None)
    r = extract_payload(runner, "/t.tar.gz", os.path.join(tmp(tmp_path), "x"))
    assert r["ok"] is False and r["error"].startswith("unsafe path in payload archive: ")
    assert not any(c["args"][0] == "-xzf" for c in calls)


def symlink_tarball(tmp_path):
    stage = tmp(tmp_path)
    os.makedirs(os.path.join(stage, "odd-claude-1"))
    put(stage, "odd-claude-1/ok.txt", "ok\n")
    os.symlink("/etc/passwd", os.path.join(stage, "odd-claude-1", "evil"))
    tarball = os.path.join(tmp(tmp_path), "link.tar.gz")
    subprocess.run(["tar", "-czf", tarball, "-C", stage, "odd-claude-1"], check=True)
    return tarball


def test_extract_payload_rejects_a_real_archive_containing_a_symlink_before_extracting(tmp_path):
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    dest = os.path.join(tmp(tmp_path), "x")
    r = extract_payload(runner, symlink_tarball(tmp_path), dest)
    assert r["ok"] is False and "link" in r["error"]
    assert not any(c["args"][0] == "-xzf" for c in calls)
    assert not os.path.exists(dest)


VERBOSE = [
    ("BSD symlink", "lrwxr-xr-x  0 u  staff       0 Jan  1 00:00 odd-claude-1/evil -> /etc/passwd"),
    ("GNU symlink", "lrwxrwxrwx u/staff 0 2026-01-01 00:00 odd-claude-1/evil -> /etc/passwd"),
    ("BSD hardlink", "hrwxr-xr-x  0 u  staff       0 Jan  1 00:00 odd-claude-1/h link to odd-claude-1/ok.txt"),
    ("GNU hardlink", "hrw-r--r-- u/staff 0 2026-01-01 00:00 odd-claude-1/h link to odd-claude-1/ok.txt"),
    ("arrow only", "-rw-r--r--  0 u staff 0 Jan  1 00:00 odd-claude-1/a -> b"),
]


@pytest.mark.parametrize("label,line", VERBOSE)
def test_extract_payload_rejects_a_link_in_the_verbose_listing(tmp_path, label, line):
    def respond(c):
        if c["args"][0] == "-tzf":
            return ok("odd-claude-1/ok.txt\n")
        if c["args"][0] == "-tvzf":
            return ok(f"-rw-r--r--  0 u staff 3 Jan  1 00:00 odd-claude-1/ok.txt\n{line}\n")

    runner, calls = fake_runner(respond)
    r = extract_payload(runner, "/t.tar.gz", os.path.join(tmp(tmp_path), "x"))
    assert r["ok"] is False and "link" in r["error"]
    assert not any(c["args"][0] == "-xzf" for c in calls)


def test_extract_payload_fails_after_extraction_if_a_symlink_is_on_disk_even_when_the_listing_looked_clean(tmp_path):
    runner, _ = gh_runner(make_release(tmp_path, "2.0.0"), lambda c: ok("") if c["args"][0] == "-tvzf" else None)
    r = extract_payload(runner, symlink_tarball(tmp_path), os.path.join(tmp(tmp_path), "x"))
    assert r["ok"] is False and "symlink" in r["error"]


def test_extract_payload_rejects_an_archive_with_more_than_one_top_level_dir(tmp_path):
    runner, _ = fake_runner(lambda c: ok("a/x\nb/y\n") if c["args"][0] == "-tzf" else None)
    assert extract_payload(runner, "/t.tar.gz", os.path.join(tmp(tmp_path), "x")) == {"ok": False, "error": "payload archive must have exactly one top-level directory"}


def test_extract_payload_rejects_an_empty_archive(tmp_path):
    runner, _ = fake_runner(lambda c: ok("\n") if c["args"][0] == "-tzf" else None)
    assert extract_payload(runner, "/t.tar.gz", os.path.join(tmp(tmp_path), "x")) == {"ok": False, "error": "payload archive is empty"}


def test_extract_payload_reports_a_tar_failure(tmp_path):
    r = extract_payload(fake_runner(lambda c: fail("not gzip"))[0], "/t.tar.gz", os.path.join(tmp(tmp_path), "x"))
    assert r["ok"] is False and "not gzip" in r["error"]


def test_list_versions_sorts_a_prerelease_before_its_release_numerically(tmp_path):
    h = make_home(tmp_path)
    for v in ["1.0.0", "1.0.0-rc.1", "1.10.0", "1.9.0"]:
        os.makedirs(os.path.join(h.paths.versions_dir, v))
    assert list_versions(h.paths) == ["1.0.0-rc.1", "1.0.0", "1.9.0", "1.10.0"]


def test_list_versions_orders_prerelease_identifiers_per_semver(tmp_path):
    h = make_home(tmp_path)
    for v in ["1.0.0-rc.10", "1.0.0-rc.2", "1.0.0-beta", "1.0.0"]:
        os.makedirs(os.path.join(h.paths.versions_dir, v))
    assert list_versions(h.paths) == ["1.0.0-beta", "1.0.0-rc.2", "1.0.0-rc.10", "1.0.0"]


def test_run_update_downloads_verifies_extracts_and_stages_the_newer_version_with_its_venv(tmp_path):
    h = installed(tmp_path, "1.0.0")
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    r = run_update(runner, {}, h.paths, selection)
    assert (r.status, r.from_, r.to) == ("updated", "1.0.0", "2.0.0")
    assert active_version(h.paths) == "2.0.0" and list_versions(h.paths) == ["1.0.0", "2.0.0"]
    assert read(os.path.join(h.paths.current_link, "support", "version.md")) == "release 2.0.0\n"
    assert venv_ready(os.path.join(h.paths.versions_dir, "2.0.0")) and venv_ready(os.path.join(h.paths.versions_dir, "1.0.0"))
    assert os.path.exists(os.path.join(h.paths.claude_dir, "output-styles", "odd.md"))
    assert [f"{c['cmd']} {c['args'][0]}" for c in calls] == ["gh release", "gh release", "tar -tzf", "tar -tvzf", "tar -xzf", "uv venv", "uv pip"]
    assert calls[-1]["args"][-1].endswith("odd_claude-2.0.0-py3-none-any.whl")
    assert leftovers(h) == []


def test_run_update_keeps_the_previous_version_directory_untouched(tmp_path):
    h = installed(tmp_path, "1.0.0")
    before = sorted(os.path.join(d, f) for d, _, fs in os.walk(os.path.join(h.paths.versions_dir, "1.0.0")) for f in fs)
    run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection)
    after = sorted(os.path.join(d, f) for d, _, fs in os.walk(os.path.join(h.paths.versions_dir, "1.0.0")) for f in fs)
    assert before == after and venv_ready(os.path.join(h.paths.versions_dir, "1.0.0"))


def test_run_update_ignores_a_fresh_release_cache_an_explicit_update_always_asks_gh(tmp_path):
    h = installed(tmp_path, "1.0.0")
    write_odd_state(os.path.join(h.paths.odd_home, "settings-state.json"), {"update": {"checkedAt": U._now_ms(), "repo": RELEASE_REPO, "version": "1.0.0", "assets": []}})
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection)
    assert (r.status, r.to) == ("updated", "2.0.0")


def test_run_update_dry_run_also_ignores_a_fresh_release_cache(tmp_path):
    h = installed(tmp_path, "1.0.0")
    write_odd_state(os.path.join(h.paths.odd_home, "settings-state.json"), {"update": {"checkedAt": U._now_ms(), "repo": RELEASE_REPO, "version": "1.0.0", "assets": []}})
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    assert run_update(runner, {}, h.paths, selection, dry_run=True).to == "2.0.0"
    assert any(c["cmd"] == "gh" and c["args"][:2] == ["release", "view"] for c in calls)


def test_run_update_caches_the_check_in_settings_state(tmp_path):
    h = installed(tmp_path, "1.0.0")
    run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection, now=lambda: T0)
    assert read_odd_state(os.path.join(h.paths.odd_home, "settings-state.json"))["update"]["checkedAt"] == T0


def test_run_update_reports_up_to_date_and_downloads_nothing(tmp_path):
    h = installed(tmp_path, "2.0.0")
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    r = run_update(runner, {}, h.paths, selection)
    assert (r.status, r.from_, r.to) == ("up-to-date", "2.0.0", "2.0.0") and len(calls) == 1


def test_run_update_does_not_downgrade_when_the_release_is_older(tmp_path):
    h = installed(tmp_path, "3.0.0")
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection)
    assert r.status == "up-to-date" and active_version(h.paths) == "3.0.0"


def test_run_update_force_reinstalls_the_same_version(tmp_path):
    h = installed(tmp_path, "2.0.0")
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    r = run_update(runner, {}, h.paths, selection, force=True)
    assert r.status == "updated" and any(c["args"][1:2] == ["download"] for c in calls)
    assert read(os.path.join(h.paths.current_link, "support", "version.md")) == "release 2.0.0\n"


def test_run_update_dry_run_reports_the_plan_and_changes_nothing(tmp_path):
    h = installed(tmp_path, "1.0.0")
    runner, calls = gh_runner(make_release(tmp_path, "2.0.0"))
    r = run_update(runner, {}, h.paths, selection, dry_run=True)
    assert (r.status, r.to) == ("dry-run", "2.0.0")
    assert r.steps == [
        "gh release download v2.0.0 --repo carsimax/odd-plugin",
        "verify sha256 of odd-claude-payload-2.0.0.tar.gz and odd_claude-2.0.0-py3-none-any.whl against checksums.txt",
        "extract odd-claude-payload-2.0.0.tar.gz",
        "stage versions/2.0.0 with its venv from odd_claude-2.0.0-py3-none-any.whl and point current at it",
        "install files into the Claude config dir",
    ]
    assert [c["args"][1] for c in calls] == ["view"]
    assert active_version(h.paths) == "1.0.0" and list_versions(h.paths) == ["1.0.0"] and leftovers(h) == []


def test_run_update_reports_a_failed_check_without_touching_the_install(tmp_path):
    h = installed(tmp_path, "1.0.0")
    r = run_update(fake_runner(lambda c: fail("gh auth login"))[0], {}, h.paths, selection)
    assert r.status == "check-failed" and "gh auth login" in r.error and active_version(h.paths) == "1.0.0"


@pytest.mark.parametrize("what", ["wheel", "payload"])
def test_run_update_aborts_on_a_checksum_mismatch_before_staging_anything(tmp_path, what):
    h = installed(tmp_path, "1.0.0")
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0", tamper=what))[0], {}, h.paths, selection)
    assert r.status == "failed" and "checksum mismatch" in r.error
    assert active_version(h.paths) == "1.0.0" and list_versions(h.paths) == ["1.0.0"] and leftovers(h) == []


def test_run_update_aborts_when_a_checksum_entry_is_missing_and_activates_nothing(tmp_path):
    h = installed(tmp_path, "1.0.0")
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0", omit_checksum_for="odd_claude-2.0.0-py3-none-any.whl"))[0], {}, h.paths, selection)
    assert r.status == "failed" and "no checksum entry for odd_claude-2.0.0-py3-none-any.whl" in r.error
    assert active_version(h.paths) == "1.0.0" and list_versions(h.paths) == ["1.0.0"]


def test_run_update_rolls_back_to_the_previous_version_when_a_step_after_staging_fails(tmp_path, monkeypatch):
    h = installed(tmp_path, "1.0.0", doc="memory doc\n")
    before = read(os.path.join(h.paths.claude_dir, "output-styles", "odd.md"))
    real = U.run_install
    n = []

    def boom_after_stage(opts):
        r = real(opts)
        if not n:
            n.append(1)
            raise RuntimeError("files failed")
        return r

    monkeypatch.setattr(U, "run_install", boom_after_stage)
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection)
    assert (r.status, r.error, r.rolled_back, r.warnings) == ("failed", "files failed", True, None)
    assert active_version(h.paths) == "1.0.0" and list_versions(h.paths) == ["1.0.0"]
    assert read(os.path.join(h.paths.current_link, "support", "memory.md")) == "memory doc\n"
    assert read(os.path.join(h.paths.claude_dir, "output-styles", "odd.md")) == before
    assert venv_ready(os.path.join(h.paths.versions_dir, "1.0.0")) and leftovers(h) == []


def test_run_update_keeps_current_and_the_previous_venv_when_the_uv_venv_build_fails(tmp_path):
    h = installed(tmp_path, "1.0.0")
    runner, _ = gh_runner(make_release(tmp_path, "2.0.0"), lambda c: fail("uv exploded") if c["cmd"] == "uv" and c["args"][0] == "pip" else None)
    r = run_update(runner, {}, h.paths, selection)
    assert r.status == "failed" and "uv pip failed: uv exploded" in r.error and r.rolled_back is True
    assert active_version(h.paths) == "1.0.0" and list_versions(h.paths) == ["1.0.0"]
    assert venv_ready(os.path.join(h.paths.versions_dir, "1.0.0")) and leftovers(h) == []


def test_run_update_without_a_previous_version_reports_the_failed_restore(tmp_path, monkeypatch):
    h = make_home(tmp_path)
    monkeypatch.setattr(U, "run_install", lambda opts: (_ for _ in ()).throw(RuntimeError("files failed")))
    r = run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection)
    assert (r.status, r.from_, r.rolled_back, r.warnings) == ("failed", None, False, ["rollback failed: there was no previous version"])


def test_run_update_over_a_v9_version_leaves_its_directory_intact_and_a_failure_restores_it(tmp_path, monkeypatch):
    h = make_home(tmp_path)
    v9 = os.path.join(h.paths.versions_dir, "9.1.0")
    put(v9, "dist/hooks/run.js", "// v9\n")
    put(v9, "support/memory.md", "v9 doc\n")
    os.symlink(os.path.join("versions", "9.1.0"), h.paths.current_link)
    monkeypatch.setattr(U, "run_install", lambda opts: (_ for _ in ()).throw(RuntimeError("files failed")))
    r = run_update(gh_runner(make_release(tmp_path, "10.0.0"))[0], {}, h.paths, selection)
    assert r.status == "failed" and r.rolled_back is True and active_version(h.paths) == "9.1.0"
    assert read(os.path.join(v9, "dist", "hooks", "run.js")) == "// v9\n" and not os.path.exists(os.path.join(v9, "venv"))


def test_rollback_switches_back_to_the_previous_version_and_reinstalls_its_files(tmp_path):
    h = installed(tmp_path, "1.0.0")
    src = make_source(tmp_path)
    put(src, "support/memory.md", "newer doc\n")
    run_install(InstallOptions(h.paths, src, "2.0.0", selection, VenvSpec(wheel=make_wheel(tmp_path, b"w2"), run=fake_uv())))
    assert active_version(h.paths) == "2.0.0"
    r = rollback(h.paths, selection)
    assert (r.ok, r.from_, r.to) == (True, "2.0.0", "1.0.0")
    assert active_version(h.paths) == "1.0.0"
    assert read(os.path.join(h.paths.current_link, "support", "memory.md")) == "memory doc\n"
    assert venv_ready(os.path.join(h.paths.current_link)) and list_versions(h.paths) == ["1.0.0", "2.0.0"]


def test_rollback_targets_an_explicit_version(tmp_path):
    h = installed(tmp_path, "1.0.0")
    for v in ("2.0.0", "3.0.0"):
        run_install(InstallOptions(h.paths, make_source(tmp_path), v, selection, VenvSpec(wheel=make_wheel(tmp_path, v.encode()), run=fake_uv())))
    r = rollback(h.paths, selection, to="1.0.0")
    assert r.ok is True and active_version(h.paths) == "1.0.0"


def test_rollback_fails_when_there_is_no_previous_version_or_the_target_is_unknown(tmp_path):
    h = installed(tmp_path, "1.0.0")
    a = rollback(h.paths, selection)
    assert (a.ok, a.error) == (False, "no previous version is installed")
    b = rollback(h.paths, selection, to="9.9.9")
    assert (b.ok, b.error) == (False, "version 9.9.9 is not installed (installed: 1.0.0)")
    c = rollback(h.paths, selection, to="../x")
    assert c.ok is False and c.error.startswith("invalid version")
    d = rollback(h.paths, selection, to="1.0.0")
    assert (d.ok, d.error) == (False, "version 1.0.0 is already current")
    assert active_version(h.paths) == "1.0.0"


def test_rollback_to_a_v9_version_is_accepted_and_leaves_its_directory_intact(tmp_path):
    h = installed(tmp_path, "10.0.0")
    v9 = os.path.join(h.paths.versions_dir, "9.1.0")
    put(v9, "dist/hooks/run.js", "// v9\n")
    put(v9, "support/memory.md", "v9 doc\n")
    put(v9, "agents/odd-explore.md", "---\nname: odd-explore\n---\nv9 agent\n")
    r = rollback(h.paths, selection)
    assert (r.ok, r.from_, r.to) == (True, "10.0.0", "9.1.0")
    assert active_version(h.paths) == "9.1.0"
    assert read(os.path.join(h.paths.current_link, "dist", "hooks", "run.js")) == "// v9\n"
    assert not os.path.exists(os.path.join(v9, "venv"))
    assert venv_ready(os.path.join(h.paths.versions_dir, "10.0.0"))


def test_rollback_flips_back_when_the_file_install_fails(tmp_path, monkeypatch):
    h = installed(tmp_path, "1.0.0")
    run_install(InstallOptions(h.paths, make_source(tmp_path), "2.0.0", selection, VenvSpec(wheel=make_wheel(tmp_path, b"w2"), run=fake_uv())))
    monkeypatch.setattr(U, "apply_install_files", lambda p, plan: (_ for _ in ()).throw(RuntimeError("apply failed")))
    r = rollback(h.paths, selection)
    assert (r.ok, r.to, r.error) == (False, "1.0.0", "apply failed")
    assert active_version(h.paths) == "2.0.0"


USER_SETTINGS = {
    "model": "opus",
    "permissions": {"allow": ["Bash(git status)"], "deny": ["Bash(rm -rf:*)"], "defaultMode": "acceptEdits"},
    "env": {"B": "2", "A": "1"},
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify.sh"}]}], "SessionStart": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/local/bin/audit.sh"}]}]},
    "mcpServers": {"mine": {"command": "my-mcp", "args": ["--x"]}},
    "zzz": [3, 1, 2],
    "aaa": None,
}


def test_update_and_rollback_keep_unrelated_settings_json_entries_byte_equal_s4(tmp_path):
    h = installed(tmp_path, "1.0.0")
    settings = os.path.join(h.paths.claude_dir, "settings.json")
    odd_root = h.paths.current_link
    put(odd_root, "hooks/hooks.json", json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}]}}))
    with open(settings, "w") as f:
        f.write(json.dumps(USER_SETTINGS, indent=2) + "\n")
    assert install_hooks(HooksOpts(settings, h.paths.backups_dir, odd_root, h.paths.odd_home, h.paths.odd_home)).status == "applied"
    with_odd = read(settings)
    assert json.loads(with_odd)["mcpServers"] == USER_SETTINGS["mcpServers"] and json.loads(with_odd)["zzz"] == [3, 1, 2]

    assert run_update(gh_runner(make_release(tmp_path, "2.0.0"))[0], {}, h.paths, selection).status == "updated"
    assert read(settings) == with_odd
    assert rollback(h.paths, selection).ok is True
    assert read(settings) == with_odd
    assert {k: json.loads(read(settings))[k] for k in ("model", "permissions", "env", "mcpServers", "zzz", "aaa")} == {k: USER_SETTINGS[k] for k in ("model", "permissions", "env", "mcpServers", "zzz", "aaa")}


def test_check_latest_writes_checked_at_as_an_integer_like_v9(tmp_path):
    state = os.path.join(tmp(tmp_path), "settings-state.json")
    check_latest(fake_runner(lambda c: ok(VIEW))[0], {}, state_path=state)
    assert type(read_odd_state(state)["update"]["checkedAt"]) is int


def test_rollback_with_a_symlinked_active_version_dir_reports_no_previous_version(tmp_path):
    h = installed(tmp_path, "1.0.0")
    real = os.path.join(h.paths.versions_dir, "1.0.0")
    os.rename(real, os.path.join(h.paths.odd_home, "elsewhere"))
    os.symlink(os.path.join(h.paths.odd_home, "elsewhere"), real)
    r = rollback(h.paths, selection)
    assert (r.ok, r.error) == (False, "no previous version is installed")
