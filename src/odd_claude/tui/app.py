"""Controller (port of tui/src/app.tsx): owns the state, the key handling and the transitions (via the route table). The screens are views. Service calls run in worker threads;
their results come back through `call_from_thread`, so the UI never blocks on an install."""
from collections.abc import Callable
from typing import Any

from textual import events
from textual.app import App

from ..installer.deps import plan_deps
from ..installer.extras import DEFAULT_EXTRAS, ExtrasOptions
from ..installer.orchestrate import FullResult, StepResult
from ..lib.profiles import PROFILE_ROLES
from .logic import PROFILES, builtin_selection, cycle_role, pick_profile
from .router import backward, forward
from .screens import SCREENS
from .services import RunRequest, Services


def _failed(label_id: str, label: str, err: BaseException, dry_run: bool) -> FullResult:
    return FullResult(ok=False, dry_run=dry_run, steps=[StepResult(label_id, label, "failed", str(err))])


class OddApp(App):
    TITLE = "odd-claude"
    MENU: list[tuple[str, str | None]] = [("Install", "install"), ("Update", "update"), ("Configure models", "models"), ("Manage backups", "backups"), ("Uninstall", "uninstall"), ("Quit", None)]

    def __init__(self, services: Services, initial: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.services, self.initial = services, initial or {}
        base: ExtrasOptions = self.initial.get("extras") or DEFAULT_EXTRAS
        self.base_extras = base
        self.screen_name, self.flow, self.cursor = "welcome", "install", 0
        self.det: Any = None
        self.selection: dict | None = self.initial.get("selection")
        self.status_line, self.ai = base.status_line, dict(base.claude_ai)
        self.builtins: list[dict] | None = None
        self.builtin_error: str | None = None
        self._builtins_started = False
        self.disabled: set[str] = set()
        self.deps_on, self.purge = True, False
        self.plan: FullResult | None = None
        self.steps: list[StepResult] = []
        self.result: FullResult | None = None
        self.backups: list = []
        self.chosen_backup: str | None = None
        self._ids = {"detect": 0, "plan": 0, "run": 0}

    # ---------------------------------------------------------------- state

    @property
    def sel(self) -> dict:
        return self.selection or (self.det.selection if self.det else None) or {"profile": "balanced", "roles": {}}

    def extra_rows(self) -> list[dict]:
        rows = [
            {"id": "statusline", "label": "Status line (with the odd version)", "checked": self.status_line},
            {"id": "ai-connectors", "label": "Disable claude.ai connectors", "checked": self.ai["connectors"]},
            {"id": "ai-skills", "label": "Disable claude.ai skills sync", "checked": self.ai["skills"]},
            {"id": "ai-plugins", "label": "Disable claude.ai plugins sync", "checked": self.ai["plugins"]},
        ]
        return rows + [{"id": b["id"], "label": f"Disable {b['id']}", "checked": not b["protected"] and b["id"] in self.disabled, "disabled": "protected" if b["protected"] else None} for b in self.builtins or []]

    def request(self) -> RunRequest:
        builtin = self.base_extras.builtin if self.builtins is None else builtin_selection(self.builtins, self.disabled)
        wants_deps = self.deps_on and self.det is not None and any(a["status"] == "install" for a in plan_deps(self.det.deps))
        extras = ExtrasOptions(self.status_line, dict(self.ai), builtin)
        return RunRequest(self.flow, self.sel, extras, wants_deps, self.purge, self.chosen_backup if self.flow == "backups" else None)

    def refresh_view(self) -> None:
        if self.screen_name == getattr(self.screen, "NAME", None):
            self.screen.refresh_view()  # type: ignore[attr-defined]

    def rows(self) -> int:
        return {"welcome": len(self.MENU), "profile": len(PROFILES), "models": len(PROFILE_ROLES), "extras": len(self.extra_rows()), "backups": len(self.backups)}.get(self.screen_name, 1)

    # ---------------------------------------------------------------- transitions

    def on_mount(self) -> None:
        self.push_screen(SCREENS["welcome"]())
        self.entered("welcome")

    def go(self, name: str) -> None:
        self.screen_name, self.cursor = name, 0
        self.switch_screen(SCREENS[name]())
        self.entered(name)

    def quit(self, code: int = 0) -> None:
        self.exit(return_code=code)

    def work(self, fn: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """Runs `fn` in a thread; `done` gets its result (or the exception) on the app thread. A result arriving after the app closed is dropped."""
        def target() -> None:
            try:
                r: Any = fn()
            except Exception as err:  # noqa: BLE001
                r = err
            try:
                self.call_from_thread(done, r)
            except Exception:  # noqa: BLE001
                pass

        self.run_worker(target, thread=True, exit_on_error=False)

    def entered(self, name: str) -> None:
        """What v9 ran as effects when a screen shows: detection, builtin discovery, the plan, the run, the backups list."""
        if name in ("welcome", "detection"):
            self._ids["detect"] += 1
            did = self._ids["detect"]
            self.work(self.services.detect, lambda r: self._set(did == self._ids["detect"], "det", None if isinstance(r, Exception) else r))
        elif name == "extras" and self.builtins is None and self.builtin_error is None and not self._builtins_started:
            self._builtins_started = True
            self.work(self.services.builtins, self._builtins_done)
        elif name == "review":
            self.plan = None
            if self.flow == "models":
                return
            self._ids["plan"] += 1
            pid, req = self._ids["plan"], self.request()
            self.work(lambda: self.services.plan(req), lambda r: self._set(pid == self._ids["plan"], "plan", _failed("plan", "Plan", r, True) if isinstance(r, Exception) else r))
        elif name == "installing":
            self._ids["run"] += 1
            rid, req = self._ids["run"], self.request()
            self.steps, self.result = [], None

            def on_step(s: StepResult) -> None:
                try:
                    self.call_from_thread(lambda: self._step(rid, s))
                except Exception:  # noqa: BLE001
                    pass

            self.work(lambda: self.services.run(req, on_step), lambda r: self._ran(rid, _failed("run", "Run", r, False) if isinstance(r, Exception) else r))
        elif name == "backups":
            self.backups = self.services.backups()

    def _set(self, live: bool, attr: str, value: Any) -> None:
        if live:
            setattr(self, attr, value)
            self.refresh_view()

    def _builtins_done(self, r: Any) -> None:
        if isinstance(r, Exception):
            self.builtin_error = str(r)
        elif r["ok"]:
            self.builtins = r["plugins"]
            self.disabled = {p["id"] for p in r["plugins"] if not p["protected"]}
        else:
            self.builtin_error = r["error"]
        self.refresh_view()

    def _step(self, rid: int, s: StepResult) -> None:
        if rid == self._ids["run"]:
            self.steps = [*self.steps, s]
            self.refresh_view()

    def _ran(self, rid: int, r: FullResult) -> None:
        if rid == self._ids["run"]:
            self.result = r
            self.go(forward(self.flow, "installing") or "complete")

    # ---------------------------------------------------------------- keys

    def enter(self) -> None:
        name, flow = self.screen_name, self.flow
        if name == "welcome":
            label, chosen = self.MENU[self.cursor]
            if chosen is None:
                return self.quit(0)
            self.flow, self.purge = chosen, False
            self.selection = self.initial.get("selection") or (self.det.selection if self.det else None)
            return self.go(forward(chosen, "welcome"))  # type: ignore[arg-type]
        if name == "profile":
            self.selection = pick_profile(PROFILES[self.cursor], self.sel)
            return self.go(forward(flow, "profile"))  # type: ignore[arg-type]
        if name == "review":
            if flow != "models" and (self.plan is None or not self.plan.ok):
                return
            return self.go("installing")
        if name == "backups":
            shown = list(reversed(self.backups))
            if self.cursor >= len(shown):
                return
            self.chosen_backup = shown[self.cursor].id
            return self.go("installing")
        if name == "installing":
            return
        if name == "complete":
            back = backward(flow, "complete") or "welcome"
            if back == "welcome":
                self.flow = "install"
            return self.go(back)
        nxt = forward(flow, name)
        if nxt:
            self.go(nxt)

    def toggle(self) -> None:
        name = self.screen_name
        if name == "extras":
            row = self.extra_rows()[self.cursor] if self.cursor < len(self.extra_rows()) else None
            if row is None or row.get("disabled"):
                return
            if row["id"] == "statusline":
                self.status_line = not self.status_line
            elif row["id"].startswith("ai-"):
                key = row["id"][3:]
                self.ai[key] = not self.ai[key]
            else:
                self.disabled ^= {row["id"]}
        elif name == "deps":
            self.deps_on = not self.deps_on
        elif name == "confirm":
            self.purge = not self.purge

    def on_key(self, event: events.Key) -> None:
        if self.screen_name == "installing":
            return
        k, name = event.key, self.screen_name
        if k == "q":
            return self.quit(0)
        if k == "escape":
            back = backward(self.flow, name)
            if back:
                self.go(back)
            return
        if k == "enter":
            return self.enter()
        if k in ("up", "k"):
            self.cursor = max(0, self.cursor - 1)
        elif k in ("down", "j"):
            self.cursor = min(self.rows() - 1, self.cursor + 1)
        elif k == "space":
            self.toggle()
        elif name == "models" and k in ("left", "right"):
            self.selection = cycle_role(self.sel, PROFILE_ROLES[self.cursor], 1 if k == "right" else -1)
        else:
            return
        self.refresh_view()
