"""All settings in one object. Nothing is read from the environment anywhere else.

    config = Config.from_env()                  # .env in the current folder (or the repo), then real env vars
    config = Config(api_key="...", model="...") # or build it yourself
    config.with_(cache_dir="/tmp/cache")        # a changed copy

Environment names: ANTHROPIC_API_KEY, CLAUDE_MODEL, STORE3D_CACHE_DIR, STORE3D_AI_LOG, STORE3D_FRONTEND_DIR,
STORE3D_MAX_UPLOAD_MB, STORE3D_SELF_CHECK.
"""
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import dotenv_values

# Running from a source checkout (git clone) or from an installed package? In a checkout we keep the cache, logs
# and frontend next to the code; installed, we use a folder in the user's home and have no frontend unless told.
CHECKOUT = Path(__file__).resolve().parents[2]
IS_CHECKOUT = (CHECKOUT / "frontend" / "viewer").is_dir()
HOME_DIR = Path.home() / ".store3d"


def default_cache_dir():
    return CHECKOUT / "backend" / "data" if IS_CHECKOUT else HOME_DIR / "cache"


def default_log_path():
    return CHECKOUT / "logs" / "ai_calls.jsonl" if IS_CHECKOUT else HOME_DIR / "ai_calls.jsonl"


def default_frontend_dir():
    return CHECKOUT / "frontend" if IS_CHECKOUT else None


def as_bool(text):
    return str(text).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    api_key: str | None = None                 # Anthropic API key; without it only cached designs are used
    model: str | None = None                   # Claude model id
    cache_dir: Path = field(default_factory=default_cache_dir)         # fixture_designs.json, brand_themes/
    log_path: Path = field(default_factory=default_log_path)           # one JSON line per Claude call
    frontend_dir: Path | None = field(default_factory=default_frontend_dir)   # the viewer files (for self-check screenshots)
    max_upload_mb: float = 20.0
    self_check: bool = False                   # default for "let Claude review screenshots and fix problems"

    def __post_init__(self):                   # accept plain strings for paths
        object.__setattr__(self, "cache_dir", Path(self.cache_dir))
        object.__setattr__(self, "log_path", Path(self.log_path))
        if self.frontend_dir is not None:
            object.__setattr__(self, "frontend_dir", Path(self.frontend_dir))

    @property
    def ai_configured(self):
        return bool(self.api_key and self.model)

    def with_(self, **changes):
        return replace(self, **changes)

    @classmethod
    def from_env(cls, env_file=None):
        """Read settings: real environment variables win over a .env file (env_file, else ./.env, else the checkout's)."""
        candidates = [Path(env_file)] if env_file else [Path.cwd() / ".env", CHECKOUT / ".env"]
        file_values = next((dotenv_values(p) for p in candidates if p.is_file()), {})
        env = {**file_values, **os.environ}
        defaults = cls()
        return cls(
            api_key=env.get("ANTHROPIC_API_KEY") or None,
            model=env.get("CLAUDE_MODEL") or None,
            cache_dir=env.get("STORE3D_CACHE_DIR") or defaults.cache_dir,
            log_path=env.get("STORE3D_AI_LOG") or defaults.log_path,
            frontend_dir=env.get("STORE3D_FRONTEND_DIR") or defaults.frontend_dir,
            max_upload_mb=float(env.get("STORE3D_MAX_UPLOAD_MB") or 20),
            self_check=as_bool(env.get("STORE3D_SELF_CHECK", "false")),
        )
