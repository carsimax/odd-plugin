"""Port of v9 installer/statusline.spec.ts."""
from odd_claude.installer.payload import PAYLOAD_ITEMS
from odd_claude.installer.statusline import STATUSLINE_PATH, statusline_changes


def test_statusline_changes_points_settings_at_the_installed_script():
    assert statusline_changes("/h/.odd-claude/current") == [{"path": ["statusLine"], "value": {"type": "command", "command": 'bash "/h/.odd-claude/current/statusline/statusline.sh"'}}]
    assert statusline_changes("/h/.odd-claude/current//")[0]["value"]["command"] == 'bash "/h/.odd-claude/current/statusline/statusline.sh"'
    assert STATUSLINE_PATH == ["statusLine"]


def test_the_statusline_directory_ships_in_the_payload():
    assert "statusline" in PAYLOAD_ITEMS
