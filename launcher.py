"""Startuje Recruitera bez Discorda albo dotychczasowy polaczony bot.

Jedyny przelacznik: recruiter_config.json -> discord_features.enabled.
False jest bezpiecznym domyslnym ustawieniem.
"""
from __future__ import annotations

import json
from pathlib import Path


def main() -> None:
    path = Path(__file__).with_name("recruiter_config.json")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"[START] Blad odczytu {path.name}: {exc}") from exc

    discord_enabled = bool(config.get("discord_features", {}).get("enabled", False))
    if discord_enabled:
        print("[START] Discord WLACZONY: oryginalny bot laczony.", flush=True)
        from community_bot import main as launch_combined
        launch_combined()
    else:
        print("[START] Discord WYLACZONY: uruchamiam tylko recruitera i reklame w lobby.", flush=True)
        from recruiter_bot import main as launch_recruiter
        launch_recruiter()


if __name__ == "__main__":
    main()
