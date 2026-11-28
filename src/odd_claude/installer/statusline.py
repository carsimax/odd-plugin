"""Status line: settings.json points at the script shipped in the payload (<oddRoot>/statusline/statusline.sh). Port of v9 installer/statusline.ts."""
import re

from .managed_settings import SettingsChange

STATUSLINE_PATH: list[str] = ["statusLine"]


def statusline_changes(odd_root: str) -> list[SettingsChange]:
    """`odd_root` is the `current` link (or any dir holding `statusline/statusline.sh`)."""
    root = re.sub(r"/+$", "", odd_root)
    return [{"path": list(STATUSLINE_PATH), "value": {"type": "command", "command": f'bash "{root}/statusline/statusline.sh"'}}]
