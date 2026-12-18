"""Loads config.toml into typed settings. The only place settings are read from disk."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config.toml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Ports(_Strict):
    heartbeat_pull: int
    desktop_pub: int
    desktop_rep: int
    agent_pull: int
    agent_pub: int
    control_pub: int


class Supervisor(_Strict):
    heartbeat_interval_s: float
    missed_heartbeats: int
    backoff_start_s: float
    backoff_max_s: float
    processes: list[str]


class Monitor(_Strict):
    max_elements: int
    max_value_chars: int
    recent_events_s: float
    recent_events_max: int
    uia_max_depth: int
    uia_max_nodes: int
    uia_timeout_s: float
    debounce_ms: int
    pixel_fps: float
    pixel_scale: float
    pixel_threshold: int
    pixel_min_area_pct: float
    pixel_repeat_suppress_s: float
    look_max_side_px: int
    request_timeout_s: float


class Agent(_Strict):
    brain: str
    model: str
    fast_model: str
    api_model: str
    api_fast_model: str
    tool_timeout_s: float
    max_tool_steps: int
    apps: dict[str, str] = Field(default_factory=dict)


class Voice(_Strict):
    talk_hotkey: str
    sample_rate: int
    frame_ms: int
    preroll_s: float
    end_silence_ms: int
    max_utterance_s: float
    stt_model: str
    stt_device: str
    stt_compute_type: str
    tts_voice: str
    barge_in_ms: int


class Wake(_Strict):
    engine: str
    model_path: str
    fallback_model: str
    threshold: float
    threshold_while_speaking: float
    vad_threshold: float
    refractory_s: float
    command_wait_s: float
    porcupine_keyword_path: str


class Turn(_Strict):
    engine: str
    model_file: str
    min_silence_ms: int
    complete_threshold: float
    max_pause_ms: int


class Conversation(_Strict):
    enabled: bool
    idle_timeout_s: float
    answer_wait_s: float
    min_words: int
    no_speech_max: float
    sleep_phrases: list[str]


class Bubble(_Strict):
    enabled: bool
    size_px: int
    captions: bool
    corner: str


class Popup(_Strict):
    enabled: bool
    hotkey: str
    live_model: str
    live_interval_s: float
    live_captions_in_bubble: bool


class Safety(_Strict):
    kill_hotkey: str
    deny_processes: list[str]
    confirm_actions: list[str]
    confirm_timeout_s: float


class Settings(_Strict):
    ports: Ports
    supervisor: Supervisor
    monitor: Monitor
    agent: Agent
    voice: Voice
    wake: Wake
    turn: Turn
    conversation: Conversation
    bubble: Bubble
    popup: Popup
    safety: Safety


class ConfigError(RuntimeError):
    """Raised when config.toml is missing, unreadable or incomplete."""


def load(path: Path | str | None = None) -> Settings:
    """Read and validate a config file. Path order: argument, $COPILOT_CONFIG, repo config.toml."""
    p = Path(path or os.environ.get("COPILOT_CONFIG") or DEFAULT_PATH)
    try:
        raw = tomllib.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"Config file not found: {p}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"Config file {p} is not valid TOML: {e}") from e
    try:
        return Settings.model_validate(raw)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
        raise ConfigError(f"Config file {p} is incomplete or wrong: {problems}") from e


settings: Settings = load()
