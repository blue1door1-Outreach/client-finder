from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import ConfigError, MODES, load_config
from .llm import LLMClient
from .notify import ConsoleNotifier, TelegramNotifier
from .pipeline import run_pipeline
from .profile import load_profile
from .sources import FETCHERS
from .state import StateStore
from .telegram import TelegramClient
from .util import redact, utcnow


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m finder",
                                     description="Personal Client Finder")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--profile", default="profile.yaml")
    parser.add_argument("--mode", choices=MODES, default=None)
    return parser


def _runtime(config):
    if config.mode == "LIVE":
        if not config.telegram.enabled:
            raise ConfigError("LIVE requires telegram.enabled")
        client = TelegramClient(config.secrets.telegram_bot_token,
                                config.secrets.telegram_chat_id, config.telegram)
        return TelegramNotifier(client, config.telegram.max_message_chars), client
    return ConsoleNotifier(), None


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(Path(args.config), mode_override=args.mode)
        profile = load_profile(Path(args.profile))
        if config.mode == "LIVE" and not profile.facts:
            raise ConfigError("LIVE requires verified facts in profile.yaml")
        store = StateStore(config.state_path)
        now = utcnow()
        notifier, telegram = _runtime(config)
        llm = LLMClient(config.llm, config.secrets.groq_api_key,
                        daily_used=int(store.daily(now).get("tokens", 0)))
        summary = run_pipeline(config, profile, store, notifier, llm, FETCHERS,
                               telegram=telegram, now=now, state_error=store.load_error)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        secrets: tuple[str, ...] = ()
        try:
            secrets = config.secrets.all_values()  # type: ignore[possibly-undefined]
        except Exception:
            pass
        print(f"run failed: {redact(f'{type(exc).__name__}: {exc}', list(secrets))}",
              file=sys.stderr)
        return 1
    print(f"{summary.mode}: fetched={summary.fetched} deduped={summary.deduped} "
          f"kept={summary.kept} cards={summary.cards} queued={summary.queued} "
          f"seconds={summary.seconds} alerts={','.join(summary.alerts) or 'none'}")
    for error in summary.errors:
        print(f"warning: {error}", file=sys.stderr)
    return 0
