"""Application settings. Secrets are generated on first start and written to .env (SPEC 4.3)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent
ENV_FILE = ROOT_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE), extra="ignore")

    database_url: str = f"sqlite+aiosqlite:///{(BACKEND_DIR / 'data' / 'etreasury.db').as_posix()}"
    secret_key: str = ""
    fernet_key: str = ""
    env: str = "dev"
    bank_tz: str = "America/New_York"
    simulator_tick_seconds: int = 120
    seed_scale: str = "small"
    anthropic_api_key: str = ""
    release_version: str = "6.17.0"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    disable_scheduler: bool = False
    seed_tiny: bool = False
    totp_replay_protection: bool = True
    # AI agents (SPEC_AGENTS GW-01): the key lives in .env only; with no key the agents run on the offline provider
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_app_url: str = "http://localhost:5173"
    openrouter_app_title: str = "eTreasury Prototype"
    ai_mode: str = ""  # live | record | replay | offline; empty = live when a key is set, else offline
    ai_privacy: str = "strict"  # strict | standard
    ai_daily_budget_usd: float = 10.0
    ai_user_daily_budget_usd: float = 2.0
    ai_run_budget_usd: float = 0.50
    mfa_required: bool = True  # MFA_REQUIRED=false: sign in with user ID and password only (demo deployments); also turns off the token viewer
    api_rate_limit_per_min: int = 900  # general API protection per client IP
    app_version: str = "6.17"  # release shown in the footer and used to pick help articles
    build_id: str = "dev"
    login_ip_limit: int = 40  # sign-in attempts per IP per 15 minutes
    bo_dual_control: bool = True  # fraud rule changes need a second analyst (BO-12); tests turn it off for the direct-edit endpoint
    fraud_velocity_multiplier: float = 1.0  # scales the payment-velocity rule limits (tests that create many payments raise it)

    @property
    def data_dir(self) -> Path:
        d = BACKEND_DIR / "data"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def db_path(self) -> Path:
        return Path(self.database_url.split("///", 1)[1])


def _ensure_secrets() -> None:
    """Generate SECRET_KEY / FERNET_KEY on first start and persist to .env."""
    import secrets

    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    lines = {l.split("=", 1)[0]: l for l in text.splitlines() if "=" in l and not l.startswith("#")}
    changed = False

    def val(key: str) -> str:
        return lines.get(key, f"{key}=").split("=", 1)[1].strip()

    if not val("SECRET_KEY"):
        lines["SECRET_KEY"] = f"SECRET_KEY={secrets.token_urlsafe(48)}"
        changed = True
    if not val("FERNET_KEY"):
        lines["FERNET_KEY"] = f"FERNET_KEY={Fernet.generate_key().decode()}"
        changed = True
    if changed:
        keep = [l for l in text.splitlines() if "=" not in l or l.split("=", 1)[0] not in lines]
        ENV_FILE.write_text("\n".join(keep + list(lines.values())) + "\n", encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    _ensure_secrets()
    return Settings()


settings = get_settings()


