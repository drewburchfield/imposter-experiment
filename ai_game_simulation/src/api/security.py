"""
Abuse & cost-control hardening for public LLM game endpoints:
- Safe client IP extraction (blocks X-Forwarded-For spoofing by default)
- SQLite-backed persistent per-IP hourly and global daily game/image budgets
- Cloudflare Turnstile server-side verification (auto-enabled when TURNSTILE_SECRET_KEY is set)
- Invisible honeypot trap for automated form-filling bots and browser agents
- Strict character allowlist for prompt-interpolated labels (word, category, seat names)
"""

from contextlib import closing
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Optional

from fastapi import HTTPException, Request
import httpx

from ..game_engine.history import get_database_path

logger = logging.getLogger(__name__)

# Letters, digits, spaces, apostrophes, ampersands, hyphens (no newlines, quotes, braces, or control chars)
SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 '&-]{0,39}$")
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def validate_safe_label(value: str, field_name: str, max_len: int = 40) -> str:
    """Reject newlines, control chars, multi-word sentences, and injection punctuation in user labels."""
    if any(ch in value for ch in ("\n", "\r", "\t")):
        raise ValueError(f"{field_name} must be a single-line value without line breaks")
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise ValueError(f"{field_name} must not be blank")
    if len(cleaned.split()) > 3:
        raise ValueError(f"{field_name} must be 1 to 3 words")
    if len(cleaned) > max_len or not SAFE_LABEL_RE.match(cleaned):
        raise ValueError(
            f"{field_name} may only contain letters, numbers, spaces, hyphens, or apostrophes (max {max_len} chars)"
        )
    return cleaned


def get_client_ip(request: Request) -> str:
    """
    Extract client IP safely without blindly trusting spoofable client headers.
    - When TRUST_PROXY_HEADERS is unset/false (default): always uses the direct socket peer IP.
    - When TRUST_PROXY_HEADERS=true (behind Cloudflare / Caddy / nginx): prefers CF-Connecting-IP,
      otherwise selects the rightmost untrusted hop from X-Forwarded-For (never the spoofable leftmost value).
    """
    trust_proxy = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("1", "true", "yes")
    if trust_proxy:
        cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip

        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            hops = [part.strip() for part in forwarded.split(",") if part.strip()]
            trusted_hops = max(1, int(os.getenv("TRUSTED_PROXY_HOPS", "1")))
            if hops:
                idx = max(0, len(hops) - trusted_hops)
                return hops[idx]

        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip

    return request.client.host if request.client else "unknown"


def check_honeypot(honeypot_value: Optional[str], client_ip: str) -> None:
    """Reject bots or automated agents that blindly populate hidden trap fields."""
    if honeypot_value and honeypot_value.strip():
        logger.warning("Honeypot tripped by client_ip=%s", client_ip)
        raise HTTPException(
            status_code=403,
            detail="Request rejected by automated abuse protection.",
        )


def is_turnstile_enabled() -> bool:
    return bool(os.getenv("TURNSTILE_SECRET_KEY", "").strip())


def get_turnstile_site_key() -> Optional[str]:
    if not is_turnstile_enabled():
        return None
    site_key = os.getenv("TURNSTILE_SITE_KEY", "").strip()
    return site_key or None


async def verify_turnstile_token(token: Optional[str], client_ip: str) -> None:
    """Verify Cloudflare Turnstile token when TURNSTILE_SECRET_KEY is configured."""
    secret = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
    if not secret:
        return

    if not token or not token.strip():
        raise HTTPException(
            status_code=403,
            detail="Human verification required. Please complete the verification check and try again.",
        )

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                TURNSTILE_VERIFY_URL,
                data={
                    "secret": secret,
                    "response": token.strip(),
                    "remoteip": client_ip,
                },
            )
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        logger.error("Turnstile verification request failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Human verification service is temporarily unavailable. Please try again.",
        )

    if not payload.get("success"):
        logger.warning(
            "Turnstile verification failed for ip=%s errors=%s",
            client_ip,
            payload.get("error-codes"),
        )
        raise HTTPException(
            status_code=403,
            detail="Human verification failed or expired. Please refresh and try again.",
        )


class UsageGuard:
    """
    SQLite-backed sliding-window rate limiter and global daily budget cap.
    Survives container restarts and prevents distributed IP-rotation attacks from
    running up unbounded LLM or Nano Banana 3 image bills.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = get_database_path(db_path)
        self._init_table()

    def _init_table(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_kind TEXT NOT NULL,
                        client_ip TEXT NOT NULL,
                        created_ts REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_usage_events_kind_ts
                    ON usage_events (event_kind, created_ts)
                    """
                )

    def _prune_old(self, conn: sqlite3.Connection, now: float) -> None:
        cutoff = now - 86400 * 2
        conn.execute("DELETE FROM usage_events WHERE created_ts < ?", (cutoff,))

    def check_and_record_game(
        self,
        client_ip: str,
        *,
        max_per_ip_per_hour: int,
        max_global_per_day: int,
    ) -> None:
        """Atomically enforce per-IP hourly cap and global daily game cap."""
        now = time.time()
        hour_ago = now - 3600
        day_ago = now - 86400

        with closing(sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._prune_old(conn, now)
                ip_count = conn.execute(
                    "SELECT COUNT(*) FROM usage_events WHERE event_kind = 'game' AND client_ip = ? AND created_ts >= ?",
                    (client_ip, hour_ago),
                ).fetchone()[0]
                if ip_count >= max_per_ip_per_hour:
                    conn.execute("ROLLBACK")
                    raise HTTPException(
                        status_code=429,
                        detail="Hourly game limit reached for your connection. Watch Recent Games replays or try again shortly.",
                    )

                global_count = conn.execute(
                    "SELECT COUNT(*) FROM usage_events WHERE event_kind = 'game' AND created_ts >= ?",
                    (day_ago,),
                ).fetchone()[0]
                if global_count >= max_global_per_day:
                    conn.execute("ROLLBACK")
                    raise HTTPException(
                        status_code=503,
                        detail="Today's live game budget has been reached. You can still replay any game in Recent Games for free.",
                    )

                conn.execute(
                    "INSERT INTO usage_events (event_kind, client_ip, created_ts) VALUES ('game', ?, ?)",
                    (client_ip, now),
                )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def try_consume_image(
        self,
        client_ip: str,
        *,
        max_per_ip_per_hour: int,
        max_global_per_day: int,
        raise_on_limit: bool = False,
    ) -> bool:
        """
        Enforce global daily and per-IP hourly image generation caps.
        Background round sketches pass raise_on_limit=False to skip art gracefully;
        explicit POST /poster passes raise_on_limit=True to return 429/503.
        """
        now = time.time()
        hour_ago = now - 3600
        day_ago = now - 86400

        with closing(sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._prune_old(conn, now)
                ip_count = conn.execute(
                    "SELECT COUNT(*) FROM usage_events WHERE event_kind = 'image' AND client_ip = ? AND created_ts >= ?",
                    (client_ip, hour_ago),
                ).fetchone()[0]
                if ip_count >= max_per_ip_per_hour:
                    conn.execute("ROLLBACK")
                    if raise_on_limit:
                        raise HTTPException(
                            status_code=429,
                            detail="Hourly artwork generation limit reached. Please wait before generating another poster.",
                        )
                    return False

                global_count = conn.execute(
                    "SELECT COUNT(*) FROM usage_events WHERE event_kind = 'image' AND created_ts >= ?",
                    (day_ago,),
                ).fetchone()[0]
                if global_count >= max_global_per_day:
                    conn.execute("ROLLBACK")
                    if raise_on_limit:
                        raise HTTPException(
                            status_code=503,
                            detail="Today's artwork generation budget has been reached.",
                        )
                    return False

                conn.execute(
                    "INSERT INTO usage_events (event_kind, client_ip, created_ts) VALUES ('image', ?, ?)",
                    (client_ip, now),
                )
                conn.execute("COMMIT")
                return True
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def get_remaining_daily_games(self, max_global_per_day: int) -> int:
        day_ago = time.time() - 86400
        with closing(sqlite3.connect(self.db_path)) as conn:
            used = conn.execute(
                "SELECT COUNT(*) FROM usage_events WHERE event_kind = 'game' AND created_ts >= ?",
                (day_ago,),
            ).fetchone()[0]
        return max(0, max_global_per_day - used)
