"""Pre-demo check: keys, backend reachability, Gemini quota, Neon.

Usage (from services/agent):
    python scripts/preflight.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import get_settings  # noqa: E402

REQUIRED = [
    ("LIVEKIT_URL", "livekit_url"),
    ("LIVEKIT_API_KEY", "livekit_api_key"),
    ("LIVEKIT_API_SECRET", "livekit_api_secret"),
    ("SARVAM_API_KEY", "sarvam_api_key"),
    ("GOOGLE_API_KEY", "google_api_key"),
]


async def main() -> int:
    settings = get_settings()
    problems: list[str] = []

    for env_name, attr in REQUIRED:
        present = bool(getattr(settings, attr))
        print(f"{'ok  ' if present else 'MISS'} {env_name}")
        if not present:
            problems.append(env_name)

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            response = await client.get(f"{settings.api_base_url}/health")
            ok = response.status_code == 200
            print(f"{'ok  ' if ok else 'FAIL'} backend {settings.api_base_url}")
            if not ok:
                problems.append("backend")
        except httpx.HTTPError as exc:
            print(f"FAIL backend {settings.api_base_url}: {exc}")
            problems.append("backend")

        if settings.google_api_key:
            try:
                response = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{settings.llm_model}:generateContent",
                    headers={"x-goog-api-key": settings.google_api_key},
                    json={
                        "contents": [{"parts": [{"text": "Reply with the word ok."}]}],
                        "generationConfig": {"maxOutputTokens": 5},
                    },
                )
                ok = response.status_code == 200
                print(f"{'ok  ' if ok else 'FAIL'} Gemini ({settings.llm_model}) {response.status_code}")
                if not ok:
                    problems.append("gemini")
            except httpx.HTTPError as exc:
                print(f"FAIL Gemini: {exc}")
                problems.append("gemini")

    if settings.database_url:
        try:
            import asyncpg

            connection = await asyncpg.connect(settings.database_url, timeout=8)
            await connection.execute("select 1")
            await connection.close()
            print("ok   Neon")
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL Neon: {exc}")
            problems.append("neon")
    else:
        print("warn Neon not configured; metrics and RAG are disabled")

    if problems:
        print(f"\n{len(problems)} problem(s): {', '.join(problems)}")
        return 1
    print("\nREADY")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
