"""Mint a LiveKit join token, optionally dispatching the dental agent.

Usage (from services/agent):
    python scripts/mint_token.py --room demo --identity caller
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
from livekit import api

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
load_dotenv(Path(__file__).resolve().parents[3] / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from agent.config import get_settings  # noqa: E402


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser()
    parser.add_argument("--room", default="demo")
    parser.add_argument("--identity", default="caller")
    parser.add_argument("--name", default="Caller")
    parser.add_argument("--no-agent", action="store_true")
    args = parser.parse_args()

    token = (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(args.identity)
        .with_name(args.name)
        .with_grants(api.VideoGrants(room_join=True, room=args.room))
    )
    if not args.no_agent:
        token = token.with_room_config(
            api.RoomConfiguration(
                agents=[api.RoomAgentDispatch(agent_name=settings.livekit_agent_name)]
            )
        )
    print(token.to_jwt())


if __name__ == "__main__":
    main()
