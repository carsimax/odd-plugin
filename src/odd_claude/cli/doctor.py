"""`python -m odd_claude.cli.doctor [--json] [--data-dir <dir>]` (port of v9 cli/doctor.ts). Exit 1 when a required item is missing."""
import dataclasses
import os
import platform
import sys

from ..lib.doctor import DoctorDeps, collect_doctor, render_doctor
from ..lib.js import js_stringify
from ..lib.system import CliResult, env_with_data_dir, real_exec, real_hooks_installed, real_installed_plugins, real_installed_version, real_is_writable, run_main
from ..lib.version import plugin_version


def doctor_cli(argv: list[str], deps: DoctorDeps) -> CliResult:
    report = collect_doctor(dataclasses.replace(deps, env=env_with_data_dir(argv, deps.env)))
    return CliResult(0 if report.ok else 1, js_stringify(report.to_json_dict(), 2) if "--json" in argv else render_doctor(report))


def main() -> CliResult:
    return doctor_cli(sys.argv[1:], DoctorDeps(exec=real_exec, env=os.environ, python_version=platform.python_version(), version=plugin_version(),
                                               installed_plugins=real_installed_plugins, installed_version=real_installed_version,
                                               hooks_installed=real_hooks_installed, is_writable=real_is_writable))


if __name__ == "__main__":
    sys.exit(run_main(__name__, main))
