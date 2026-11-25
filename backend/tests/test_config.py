"""The Config object: the only place settings are read."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.config import Config  # noqa: E402
from store3d.screenshot import ScreenshotError, take_screenshots  # noqa: E402

NAMES = ["ANTHROPIC_API_KEY", "CLAUDE_MODEL", "STORE3D_CACHE_DIR", "STORE3D_AI_LOG", "STORE3D_FRONTEND_DIR",
         "STORE3D_MAX_UPLOAD_MB", "STORE3D_SELF_CHECK"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_defaults_need_no_environment():
    c = Config()
    assert c.api_key is None and not c.ai_configured and c.max_upload_mb == 20 and c.self_check is False
    assert isinstance(c.cache_dir, Path) and isinstance(c.log_path, Path)


def test_reads_an_env_file(tmp_path):
    env = tmp_path / "my.env"
    env.write_text("ANTHROPIC_API_KEY=abc\nCLAUDE_MODEL=m1\nSTORE3D_CACHE_DIR=%s\nSTORE3D_MAX_UPLOAD_MB=5\nSTORE3D_SELF_CHECK=true\n" % (tmp_path / "c"))
    c = Config.from_env(env)
    assert (c.api_key, c.model, c.cache_dir, c.max_upload_mb, c.self_check) == ("abc", "m1", tmp_path / "c", 5.0, True)
    assert c.ai_configured


def test_real_environment_beats_the_env_file(tmp_path, monkeypatch):
    env = tmp_path / "my.env"
    env.write_text("CLAUDE_MODEL=from-file\n")
    monkeypatch.setenv("CLAUDE_MODEL", "from-env")
    assert Config.from_env(env).model == "from-env"


def test_reading_settings_does_not_change_os_environ(tmp_path):
    import os
    env = tmp_path / "my.env"
    env.write_text("ANTHROPIC_API_KEY=secret\n")
    Config.from_env(env)
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_with_makes_a_changed_copy_and_strings_become_paths():
    c = Config(api_key="k", model="m")
    d = c.with_(cache_dir="/tmp/x", self_check=True)
    assert d.cache_dir == Path("/tmp/x") and d.self_check and not c.self_check and d.api_key == "k"


def test_screenshots_say_so_when_the_viewer_files_are_missing(tmp_path):
    with pytest.raises(ScreenshotError, match="STORE3D_FRONTEND_DIR"):
        take_screenshots({}, tmp_path)
    with pytest.raises(ScreenshotError):
        take_screenshots({}, None)
