"""
Nano Banana 3 (gemini-nano-banana-3) visual engine for The Imposter Experiment.

Creates two game-integrated visual artifacts:
1. "The Imposter's Mind's Eye" (after each clue round): receives ONLY the
   category and public clues (never the secret word) and paints the scene those
   clues suggest. Spectators visually witness whether civilians stayed subtle
   or leaked the secret word.
2. "Noir Case File Poster" (at game reveal): illustrates the finished mystery
   with the revealed secret word, caught/escaped imposters, and decisive clues.

Supports Google's `gemini-nano-banana-3` via `google-genai` when GEMINI_API_KEY
is configured, and falls back to Vibe Proxy (`gemini-3.1-flash-image`) when
VIBE_PROXY_URL is configured for local / Bigbot testing without API keys.
"""

import base64
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

DEFAULT_NANO_BANANA_MODEL = "gemini-nano-banana-3"
DEFAULT_VIBE_PROXY_IMAGE_MODEL = "gemini-3.1-flash-image"
SAFE_GAME_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
SAFE_ART_FILENAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}_(round\d+|poster)\.(png|jpg|webp|svg)$")


def _is_valid_image_bytes(data: bytes, ext: str) -> bool:
    """Reject empty or corrupt payloads before persisting artwork to disk."""
    if not data or len(data) < 16:
        return False
    if ext == "png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "jpg":
        return data.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext == "svg":
        head = data[:256].lstrip()
        return head.startswith(b"<svg") or head.startswith(b"<?xml")
    return True


def get_art_dir(art_dir: Optional[str] = None) -> Path:
    """Resolve and create the directory for generated game artwork."""
    resolved = Path(art_dir or os.getenv("ART_DIR", "./data/art"))
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


@dataclass
class GeneratedArtwork:
    """Metadata for a generated Nano Banana visual artifact."""
    kind: str  # "minds_eye" | "case_poster"
    round_num: Optional[int]
    model: str
    backend: str  # "google-genai" | "vibeproxy"
    filename: str
    image_url: str
    caption: str
    clues_used: List[str]
    latency_ms: int

    def to_event_dict(self) -> Dict[str, Any]:
        return {
            "type": "visual_artifact",
            "kind": self.kind,
            "round": self.round_num,
            "model": self.model,
            "backend": self.backend,
            "filename": self.filename,
            "image_url": self.image_url,
            "caption": self.caption,
            "clues_used": self.clues_used,
            "latency_ms": self.latency_ms,
        }


class NanoBananaArtist:
    """
    Async image generator targeting Google's Nano Banana 3 (`gemini-nano-banana-3`)
    with automatic fallback to Vibe Proxy's `gemini-3.1-flash-image`.
    """

    def __init__(
        self,
        gemini_api_key: Optional[str] = None,
        vibe_proxy_url: Optional[str] = None,
        model: Optional[str] = None,
        art_dir: Optional[str] = None,
        timeout: float = 60.0,
    ):
        self.gemini_api_key = gemini_api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self.vibe_proxy_url = (vibe_proxy_url or os.getenv("VIBE_PROXY_URL", "")).rstrip("/")
        self.prefer_vibe_proxy = (
            os.getenv("NANO_BANANA_BACKEND", "").lower().strip() == "vibeproxy"
            or (bool(vibe_proxy_url) and not gemini_api_key)
        )
        self.model = model or os.getenv("NANO_BANANA_MODEL", DEFAULT_NANO_BANANA_MODEL)
        self.vibe_proxy_image_model = os.getenv("VIBE_PROXY_IMAGE_MODEL", DEFAULT_VIBE_PROXY_IMAGE_MODEL)
        self.art_dir = get_art_dir(art_dir)
        self.timeout = timeout
        self._genai_client = None
        self._http_client: Optional[httpx.AsyncClient] = None

        if self.gemini_api_key and not self.prefer_vibe_proxy:
            try:
                from google import genai
                self._genai_client = genai.Client(
                    api_key=self.gemini_api_key,
                    http_options={"api_version": "v1beta"},
                )
                logger.info("Nano Banana 3 artist initialized via google-genai (%s)", self.model)
            except Exception as exc:
                logger.warning("Failed to initialize google-genai for Nano Banana 3: %s", exc)
                self._genai_client = None

        if self.vibe_proxy_url:
            self._http_client = httpx.AsyncClient(timeout=timeout)
            if self._genai_client is None:
                logger.info(
                    "Nano Banana visual engine using Vibe Proxy (%s at %s)",
                    self.vibe_proxy_image_model,
                    self.vibe_proxy_url,
                )

    @property
    def enabled(self) -> bool:
        return self._genai_client is not None or self._http_client is not None

    @property
    def active_model(self) -> Optional[str]:
        if self._genai_client is not None:
            return self.model
        if self._http_client is not None:
            return self.vibe_proxy_image_model
        return None

    @property
    def active_backend(self) -> Optional[str]:
        if self._genai_client is not None:
            return "google-genai"
        if self._http_client is not None:
            return "vibeproxy"
        return None

    async def aclose(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
        if self._genai_client is not None:
            aio_client = getattr(self._genai_client, "aio", None)
            if aio_client is not None and hasattr(aio_client, "aclose"):
                try:
                    await aio_client.aclose()
                except Exception:
                    pass

    async def generate_minds_eye(
        self,
        *,
        game_id: str,
        round_num: int,
        category: str,
        clues: List[str],
    ) -> Optional[GeneratedArtwork]:
        """
        Generate "The Imposter's Mind's Eye": visualize ONLY the public clues
        and category (never the secret word) to show what picture the board paints.
        """
        if not self.enabled or not clues or not SAFE_GAME_ID_RE.match(game_id):
            return None

        clues_csv = ", ".join(f'"{c}"' for c in clues)
        prompt = (
            f"Create a moody, atmospheric tech-noir detective illustration depicting what "
            f"a hidden imposter imagines the secret concept might be, using ONLY the category "
            f'"{category}" and these clue words: {clues_csv}. '
            f"Blend the clues visually into one cohesive cinematic scene with dark slate blues, "
            f"subtle cyan and magenta rim lighting, and crisp editorial illustration style. "
            f"Do not include any text, letters, or watermarks in the image."
        )

        return await self._generate_and_save(
            prompt=prompt,
            game_id=game_id,
            suffix=f"round{round_num}",
            kind="minds_eye",
            round_num=round_num,
            clues_used=list(clues),
            caption=f"Round {round_num} Mind's Eye: painted from {len(clues)} clues without seeing the secret word",
        )

    async def generate_case_file_poster(
        self,
        *,
        game_id: str,
        word: str,
        category: str,
        actual_imposters: List[str],
        eliminated_players: List[str],
        clues: List[str],
        winner: Optional[str],
    ) -> Optional[GeneratedArtwork]:
        """
        Generate a dramatic Tech-Noir Case File Reveal Poster summarizing the finished game.
        """
        if not self.enabled or not SAFE_GAME_ID_RE.match(game_id):
            return None

        caught = [p for p in actual_imposters if p in eliminated_players]
        escaped = [p for p in actual_imposters if p not in eliminated_players]
        outcome_mood = (
            "triumphant neon cyan spotlight unmasking the hidden imposter"
            if winner == "civilians" or (caught and not escaped)
            else "mysterious neon magenta shadow as the masked imposter slips away into the night"
        )
        clues_sample = ", ".join(clues[:8]) if clues else category

        prompt = (
            f"Create a stylized tech-noir detective case file poster illustrating a finished "
            f'social deduction mystery about "{word}" (category: "{category}"). '
            f"Show a central iconic visual of {word} surrounded by subtle visual motifs of "
            f"these clues ({clues_sample}), framed with a {outcome_mood}. "
            f"Cinematic dark-mode graphic novel aesthetic, dramatic lighting, high contrast, "
            f"no text or letters."
        )

        return await self._generate_and_save(
            prompt=prompt,
            game_id=game_id,
            suffix="poster",
            kind="case_poster",
            round_num=None,
            clues_used=list(clues[:8]),
            caption=f'Case File Poster: "{word}" ({len(caught)}/{len(actual_imposters)} imposters caught)',
        )

    async def _generate_and_save(
        self,
        *,
        prompt: str,
        game_id: str,
        suffix: str,
        kind: str,
        round_num: Optional[int],
        clues_used: List[str],
        caption: str,
    ) -> Optional[GeneratedArtwork]:
        start = time.perf_counter()
        result: Optional[Tuple[bytes, str, str, str]] = None

        try:
            if self._genai_client is not None:
                try:
                    result = await self._call_google_genai(prompt)
                    if result is None and self._http_client is not None:
                        logger.warning(
                            "google-genai returned no image data (%s), falling back to Vibe Proxy",
                            kind,
                        )
                        result = await self._call_vibe_proxy(prompt)
                except Exception as exc:
                    if self._http_client is not None:
                        logger.warning(
                            "google-genai Nano Banana failed (%s), falling back to Vibe Proxy: %s",
                            kind,
                            exc,
                        )
                        result = await self._call_vibe_proxy(prompt)
                    else:
                        raise
            elif self._http_client is not None:
                result = await self._call_vibe_proxy(prompt)
        except Exception as exc:
            logger.warning("Nano Banana image generation failed (%s): %s", kind, exc)
            return None

        if result is None:
            return None

        image_bytes, ext, model_used, backend_used = result
        if not _is_valid_image_bytes(image_bytes, ext):
            logger.warning(
                "Nano Banana returned invalid/empty image payload (%s via %s, %d bytes)",
                kind,
                backend_used,
                len(image_bytes),
            )
            return None

        latency_ms = int((time.perf_counter() - start) * 1000)

        filename = f"{game_id}_{suffix}.{ext}"
        if not SAFE_ART_FILENAME_RE.match(filename):
            logger.warning("Refusing to write unsafe art filename: %s", filename)
            return None

        target_path = (self.art_dir / filename).resolve()
        if not target_path.is_relative_to(self.art_dir.resolve()):
            logger.warning("Refusing to write art outside art_dir: %s", target_path)
            return None

        tmp_path = target_path.with_suffix(f".{ext}.{os.getpid()}.tmp")
        try:
            tmp_path.write_bytes(image_bytes)
            os.replace(tmp_path, target_path)
        except OSError as exc:
            logger.warning("Failed to persist artwork %s: %s", filename, exc)
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        logger.info(
            "🎨 Generated %s (%s via %s) in %dms -> %s (%d bytes)",
            kind,
            model_used,
            backend_used,
            latency_ms,
            filename,
            len(image_bytes),
        )

        return GeneratedArtwork(
            kind=kind,
            round_num=round_num,
            model=model_used,
            backend=backend_used,
            filename=filename,
            image_url=f"/api/art/{filename}",
            caption=caption,
            clues_used=clues_used,
            latency_ms=latency_ms,
        )

    async def _call_google_genai(self, prompt: str) -> Optional[Tuple[bytes, str, str, str]]:
        """Invoke gemini-nano-banana-3 via google-genai SDK."""
        from google.genai import types

        response = await self._genai_client.aio.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
        )
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                if inline and getattr(inline, "data", None):
                    raw = inline.data
                    image_bytes = raw if isinstance(raw, bytes) else base64.b64decode(raw)
                    mime = (getattr(inline, "mime_type", None) or "image/png").lower()
                    ext = _mime_to_ext(mime)
                    return image_bytes, ext, self.model, "google-genai"
        return None

    async def _call_vibe_proxy(self, prompt: str) -> Optional[Tuple[bytes, str, str, str]]:
        """Invoke Vibe Proxy's gemini-3.1-flash-image via chat completions."""
        assert self._http_client is not None
        resp = await self._http_client.post(
            f"{self.vibe_proxy_url}/chat/completions",
            json={
                "model": self.vibe_proxy_image_model,
                "messages": [{"role": "user", "content": f"Generate an image: {prompt}"}],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        images = choices[0].get("message", {}).get("images") or []
        if not images:
            return None

        url = images[0].get("image_url", {}).get("url", "")
        if not url.startswith("data:") or "," not in url:
            return None

        header, b64_payload = url.split(",", 1)
        mime = header[5:].split(";")[0].lower()
        return base64.b64decode(b64_payload), _mime_to_ext(mime), self.vibe_proxy_image_model, "vibeproxy"


def _mime_to_ext(mime: str) -> str:
    if "jpeg" in mime or "jpg" in mime:
        return "jpg"
    if "webp" in mime:
        return "webp"
    if "svg" in mime:
        return "svg"
    return "png"
