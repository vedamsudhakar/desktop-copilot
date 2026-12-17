from pathlib import Path

import pytest

from copilot import config


def test_loads_repo_config() -> None:
    assert config.settings.ports.desktop_rep == 7702
    assert config.settings.supervisor.processes == ["desktop", "agent", "voice"]
    assert config.settings.agent.apps["paint"] == "mspaint.exe"


def test_missing_key_is_clear(tmp_path: Path) -> None:
    text = config.DEFAULT_PATH.read_text(encoding="utf-8").replace("desktop_rep = 7702", "")
    p = tmp_path / "c.toml"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(config.ConfigError, match="ports.desktop_rep"):
        config.load(p)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(config.ConfigError, match="not found"):
        config.load(tmp_path / "nope.toml")


def test_unknown_key_rejected(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text(config.DEFAULT_PATH.read_text(encoding="utf-8") + "\n[extra]\nx = 1\n", encoding="utf-8")
    with pytest.raises(config.ConfigError, match="extra"):
        config.load(p)
