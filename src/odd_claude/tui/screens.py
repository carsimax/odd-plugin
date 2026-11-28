"""Presentational screens (port of tui/src/screens.tsx). Colors stay restrained: one accent (cyan) for the cursor and the title, green/yellow/red only for status, everything else
default or dim. Each view is a pure function of the app state returning a rich `Text` (never markup, so `[x]` and `[haiku]` print as is); the screen classes only host it."""
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from ..installer.deps import plan_deps
from ..lib.profiles import PROFILE_MODELS, PROFILE_ROLES
from .logic import PROFILES, pick_profile, profile_summary, role_label
from .router import path

if TYPE_CHECKING:
    from .app import OddApp

TITLES = {
    "welcome": "Welcome", "detection": "Detection", "profile": "Profile", "models": "Models", "extras": "Extras", "deps": "Dependencies", "review": "Review",
    "confirm": "Uninstall", "backups": "Backups", "installing": "Working", "complete": "Complete",
}

HINTS = {
    "welcome": "up/down move  enter select  q quit",
    "detection": "enter continue  esc back  q quit",
    "profile": "up/down move  enter choose  esc back  q quit",
    "models": "up/down role  left/right model  enter continue  esc back  q quit",
    "extras": "up/down move  space toggle  enter continue  esc back  q quit",
    "deps": "space toggle  enter continue  esc back  q quit",
    "review": "enter run  esc back  q quit",
    "confirm": "space toggle purge  enter uninstall  esc back  q quit",
    "backups": "up/down move  enter restore  esc back  q quit",
    "installing": "working, please wait",
    "complete": "enter back to the menu  q quit",
}

_STATUS = {"ok": ("ok  ", "green"), "skipped": ("skip", "dim"), "warning": ("warn", "yellow"), "failed": ("FAIL", "red")}


def _pointer(on: bool) -> Text:
    return Text("> " if on else "  ", style="cyan")


def _lines(*lines: Text | str) -> Text:
    return Text("\n").join(Text(x) if isinstance(x, str) else x for x in lines)


def _mark(ok: bool, warn: bool = False) -> Text:
    return Text(("ok  " if ok else "warn" if warn else "miss") + " ", style="green" if ok else "yellow" if warn else "red")


def _row(*parts: Text | str) -> Text:
    return Text.assemble(*parts)


def menu_view(items: list[str], cursor: int) -> Text:
    return _lines(*(_row(_pointer(i == cursor), Text(item, style="bold" if i == cursor else "")) for i, item in enumerate(items)))


def welcome_view(det: Any, cursor: int, items: list[str]) -> Text:
    if det is None:
        status = Text("checking the installation...", style="dim")
    elif det.installed_version:
        status = Text(f"installed v{det.installed_version}")
        if det.update_available:
            status.append(f"  update available: v{det.update_available}", style="yellow")
    else:
        status = Text("not installed", style="dim")
    return _lines(status, "", menu_view(items, cursor))


def detection_view(det: Any) -> Text:
    if det is None:
        return Text("detecting...", style="dim")

    def row(label: str, mark: Text, detail: str) -> Text:
        return _row(mark, label.ljust(22), Text(detail, style="dim"))

    claude, gh, deps = det.claude, det.gh, det.deps
    plugins = det.plugin_ids
    return _lines(
        row("uv", _mark(det.uv["present"]), det.uv.get("version") or "found" if det.uv["present"] else "not found: needed to install and update"),
        row("Claude Code", _mark(claude["present"], True), (claude.get("version") or "found") if claude["present"] else "not found: MCP registration and plugin migration are skipped"),
        row("GitHub CLI (gh)", _mark(gh["present"] and gh["authenticated"], True), ("authenticated" if gh["authenticated"] else "not authenticated: run gh auth login") if gh["present"] else "not found: needed to download releases"),
        row("Engram", _mark(deps["engram"], True), "found" if deps["engram"] else "missing"),
        row("codegraph", _mark(deps["codegraph"], True), "found" if deps["codegraph"] else "missing"),
        row("odd-claude", _mark(det.installed_version is not None, True), f"v{det.installed_version}" if det.installed_version else "not installed"),
        row("Claude Code plugin", _mark(False, True), f"{', '.join(plugins)} found: it is uninstalled first and its state is migrated") if plugins else row("Claude Code plugin", _mark(True), "none found"),
    )


def profile_view(cursor: int, current: dict) -> Text:
    return _lines(*(
        _row(_pointer(i == cursor), Text(p.ljust(11), style="bold" if i == cursor else ""), Text(("keep the current models and edit each one" if p == "custom" else profile_summary(pick_profile(p, current))) + ("  (default)" if p == "balanced" else ""), style="dim"))
        for i, p in enumerate(PROFILES)
    ))


def models_view(selection: dict, cursor: int) -> Text:
    out: list[Text | str] = [_row(Text("profile ", style="dim"), Text(selection["profile"], style="bold")), ""]
    for i, role in enumerate(PROFILE_ROLES):
        cells = [Text(f"[{m}]".ljust(9), style="bold cyan") if selection["roles"].get(role) == m else Text(f" {m} ".ljust(9), style="dim") for m in PROFILE_MODELS]
        out.append(_row(_pointer(i == cursor), Text(role_label(role).ljust(22), style="bold" if i == cursor else ""), *cells))
    return _lines(*out)


def extras_view(rows: list[dict], cursor: int, builtin_error: str | None, builtins_loaded: bool) -> Text:
    out: list[Text | str] = []
    for i, r in enumerate(rows):
        dis = bool(r.get("disabled"))
        out.append(_row(_pointer(i == cursor), Text("[x] " if r["checked"] else "[ ] ", style="dim" if dis else "green" if r["checked"] else ""), Text(r["label"], style=("dim" if dis else "bold" if i == cursor else "")), Text(f"  ({r['disabled']})", style="dim") if dis else ""))
    if builtin_error:
        out.append(Text(f"builtin plugins unavailable: {builtin_error}", style="yellow"))
    elif not builtins_loaded:
        out.append(Text("discovering builtin plugins...", style="dim"))
    out += ["", Text("checked = disabled by odd-claude; the previous values are restored on uninstall", style="dim")]
    return _lines(*out)


def deps_view(actions: list[dict], on: bool) -> Text:
    out: list[Text | str] = []
    for a in actions:
        present = a["status"] == "present"
        names = {"engram": "Engram"}
        detail = "found" if present else "missing: " + "; ".join(" ".join([s["cmd"], *s["args"]]) for s in a["steps"]) if a["status"] == "install" else "missing"
        out.append(_row(_mark(present, not present), names.get(a["name"], a["name"]).ljust(12), Text(detail, style="dim")))
        if a["status"] == "manual":
            out.append(Text("   " + a["instructions"], style="yellow"))
    if any(a["status"] == "install" for a in actions):
        out += ["", _row(_pointer(True), Text("[x] " if on else "[ ] ", style="green" if on else ""), Text("Install the missing dependencies", style="bold"))]
    else:
        out += ["", Text("nothing to install", style="dim")]
    return _lines(*out)


def step_list(steps: list, pending: bool = False) -> Text:
    out: list[Text | str] = []
    for s in steps:
        mark, style = _STATUS[s.status]
        out.append(_row(Text(mark + " ", style=style), s.label[:43].ljust(44), Text(s.detail, style="dim")))
    if pending:
        out.append(Text("...", style="dim"))
    return _lines(*out)


def review_view(flow: str, plan: Any, selection: dict) -> Text:
    out: list[Text | str] = []
    if flow == "models":
        out += [_row("apply profile ", Text(selection["profile"], style="bold"), " to the installed version:"), *(Text(f"  {role_label(r).ljust(20)} {selection['roles'].get(r)}", style="dim") for r in PROFILE_ROLES)]
    elif plan is None:
        out.append(Text("planning (nothing is written)...", style="dim"))
    else:
        out.append(step_list(plan.steps))
        if plan.summary:
            out += ["", *(Text(line, style="dim") for line in plan.summary.split("\n"))]
        if not plan.ok:
            out.append(Text("the plan failed; fix the failed step and go back", style="red"))
    if flow == "install":
        out += ["", _row(Text("profile ", style="dim"), Text(selection["profile"], style="bold"))]
    return _lines(*out)


def confirm_view(purge: bool) -> Text:
    return _lines(
        "This removes the files odd-claude installed (only those still unchanged), its hooks, MCP servers and extras, and restores your previous settings.json values.",
        Text("Engram and codegraph are left as they are.", style="dim"),
        "",
        _row(_pointer(True), Text("[x] " if purge else "[ ] ", style="red" if purge else ""), Text("Also delete the data dir and the backups (purge)", style="bold")),
    )


def backups_view(backups: list, cursor: int) -> Text:
    if not backups:
        return Text("No backups yet. They are made before odd-claude changes a file.", style="dim")
    return _lines(*(_row(_pointer(i == cursor), Text(b.id, style="bold" if i == cursor else ""), Text(f"  {len(b.files)} files", style="dim")) for i, b in enumerate(reversed(backups))))


def complete_view(flow: str, result: Any) -> Text:
    if result is None:
        return Text("...", style="dim")
    failed = sum(s.status == "failed" for s in result.steps)
    warned = sum(s.status == "warning" for s in result.steps)
    headline = Text("Finished with errors", style="bold red") if not result.ok or failed else Text("Done, with warnings", style="bold yellow") if warned else Text("Done", style="bold green")
    if not result.ok:
        tail: list[Text | str] = ["Nothing else was changed after the failed step. Fix it and run again; your files are in the backups."]
    elif flow == "uninstall":
        tail = ["Restart Claude Code to drop the hooks and the odd output style."]
    elif flow == "backups":
        tail = ["Restart Claude Code to pick up the restored files."]
    else:
        tail = ["Restart Claude Code so the hooks, agents and MCP servers load.", Text("The odd output style is already set in settings.json; there is no need to run /output-style.", style="dim")]
    return _lines(headline, "", step_list(result.steps), "", *tail)


class Base(Screen):
    """Frame: title line, the body, the key hints. The body is re-rendered from the app state on every `refresh_view`."""

    NAME = ""
    DEFAULT_CSS = "Base { padding: 0 1; } #hint { margin-top: 1; } #body { margin-top: 1; height: auto; }"

    def body(self, app: "OddApp") -> Text:
        raise NotImplementedError

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(id="title")
            yield Static(self.body(self.app), id="body")  # type: ignore[arg-type]
            yield Static(Text(HINTS[self.NAME], style="dim"), id="hint")

    def on_mount(self) -> None:
        self.refresh_view()

    def refresh_view(self) -> None:
        app: OddApp = self.app  # type: ignore[assignment]
        flow_path = path(app.flow)
        no, total = (flow_path.index(self.NAME) if self.NAME in flow_path else -1), len(flow_path) - 3
        title = Text.assemble(Text("odd-claude", style="bold cyan"), Text(" | ", style="dim"), Text(TITLES[self.NAME], style="bold"))
        if app.flow == "install" and 0 < no <= total:
            title.append(f"  {no}/{total}", style="dim")
        self.query_one("#title", Static).update(title)
        self.query_one("#body", Static).update(self.body(app))


class Welcome(Base):
    NAME = "welcome"

    def body(self, app):
        return welcome_view(app.det, app.cursor, [m[0] for m in app.MENU])


class Detection(Base):
    NAME = "detection"

    def body(self, app):
        return detection_view(app.det)


class Profile(Base):
    NAME = "profile"

    def body(self, app):
        return profile_view(app.cursor, app.sel)


class Models(Base):
    NAME = "models"

    def body(self, app):
        return models_view(app.sel, app.cursor)


class Extras(Base):
    NAME = "extras"

    def body(self, app):
        return extras_view(app.extra_rows(), app.cursor, app.builtin_error, app.builtins is not None)


class Deps(Base):
    NAME = "deps"

    def body(self, app):
        return deps_view(plan_deps(app.det.deps) if app.det else [], app.deps_on)


class Review(Base):
    NAME = "review"

    def body(self, app):
        return review_view(app.flow, app.plan, app.sel)


class Confirm(Base):
    NAME = "confirm"

    def body(self, app):
        return confirm_view(app.purge)


class Backups(Base):
    NAME = "backups"

    def body(self, app):
        return backups_view(app.backups, app.cursor)


class Installing(Base):
    NAME = "installing"

    def body(self, app):
        return step_list(app.steps, True)


class Complete(Base):
    NAME = "complete"

    def body(self, app):
        return complete_view(app.flow, app.result)


SCREENS = {c.NAME: c for c in (Welcome, Detection, Profile, Models, Extras, Deps, Review, Confirm, Backups, Installing, Complete)}
