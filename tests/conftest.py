"""Shared fixtures.

The suite runs fully offline: no real PostgreSQL (an in-memory SQLite database
created through aiosqlite is used instead), no Telegram, no YooKassa. The bot
is an AsyncMock and the YooKassa SDK is patched in each test.
"""
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

# The app reads its settings from the environment at import time, so set dummy
# values *before* anything from `src` is imported.
os.environ.setdefault("BOT_TOKEN", "123456:TEST")
os.environ.setdefault("GROUP_ID", "-1001234567890")
os.environ.setdefault("YOOKASSA_SHOP_ID", "test-shop")
os.environ.setdefault("YOOKASSA_SECRET_KEY", "test-secret")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASS", "test")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_PORT", "5432")
os.environ.setdefault("DB_NAME", "test")

# src/lexicon.py opens `src/locales/ru.json` relative to the working directory.
os.chdir(Path(__file__).resolve().parent.parent)

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from src.database import Base  # noqa: E402
import src.models  # noqa: E402,F401  (registers the tables on Base.metadata)


@pytest_asyncio.fixture
async def session_factory():
    """In-memory SQLite database with the real models' schema."""
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def bot():
    """A stand-in for aiogram.Bot: every API method is an AsyncMock."""
    bot = MagicMock()
    for name in (
        "ban_chat_member",
        "unban_chat_member",
        "send_message",
        "edit_message_text",
        "get_chat_member",
        "get_chat",
        "create_chat_invite_link",
        "get_me",
    ):
        setattr(bot, name, AsyncMock())
    bot.get_chat_member.return_value = MagicMock(status="left")
    bot.get_chat.return_value = MagicMock(title="Private Club")
    bot.create_chat_invite_link.return_value = MagicMock(invite_link="https://t.me/+invite123")
    bot.get_me.return_value = MagicMock(username="test_bot")
    return bot
