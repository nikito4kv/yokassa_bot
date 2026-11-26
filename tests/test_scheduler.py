"""Scheduler: removing users after the grace period and sending expiry warnings."""
import datetime

import pytest

from src import scheduler
from src.lexicon import lexicon
from src.models import SubscriptionStatus
from tests.factories import add_subscription, get_subscription

NOW = datetime.datetime.now


def ending_in_days(days: int) -> datetime.datetime:
    """A timestamp `days` calendar days from today (noon, to stay clear of midnight edge cases)."""
    return datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=days), datetime.time(12, 0))


# --- check_expired_subscriptions (access revocation) -----------------------------

async def test_user_is_banned_and_marked_expired_after_5_day_grace(bot, session_factory):
    sub_id = await add_subscription(
        session_factory, user_id=42, status=SubscriptionStatus.active, end_date=NOW() - datetime.timedelta(days=6)
    )

    await scheduler.check_expired_subscriptions(bot, session_factory)

    bot.ban_chat_member.assert_awaited_once()
    assert bot.ban_chat_member.await_args.kwargs["user_id"] == 42
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.expired
    assert bot.send_message.await_args.kwargs["text"] == lexicon["subscription"]["expired_warning_5_days_ago"]


async def test_user_keeps_access_during_grace_period(bot, session_factory):
    sub_id = await add_subscription(
        session_factory, status=SubscriptionStatus.active, end_date=NOW() - datetime.timedelta(days=3)
    )

    await scheduler.check_expired_subscriptions(bot, session_factory)

    bot.ban_chat_member.assert_not_called()
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.active


async def test_only_active_subscriptions_are_processed(bot, session_factory):
    old = NOW() - datetime.timedelta(days=30)
    await add_subscription(session_factory, user_id=1, status=SubscriptionStatus.expired, end_date=old)
    await add_subscription(session_factory, user_id=2, status=SubscriptionStatus.pending, end_date=old)

    await scheduler.check_expired_subscriptions(bot, session_factory)

    bot.ban_chat_member.assert_not_called()


async def test_ban_failure_keeps_subscription_active_for_next_run(bot, session_factory):
    sub_id = await add_subscription(
        session_factory, status=SubscriptionStatus.active, end_date=NOW() - datetime.timedelta(days=10)
    )
    bot.ban_chat_member.side_effect = RuntimeError("can't ban an admin")

    await scheduler.check_expired_subscriptions(bot, session_factory)  # must not raise

    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.active
    bot.send_message.assert_not_called()


async def test_one_failing_user_does_not_block_the_others(bot, session_factory):
    old = NOW() - datetime.timedelta(days=10)
    bad = await add_subscription(session_factory, user_id=1, status=SubscriptionStatus.active, end_date=old)
    good = await add_subscription(session_factory, user_id=2, status=SubscriptionStatus.active, end_date=old)

    async def ban(chat_id, user_id):
        if user_id == 1:
            raise RuntimeError("boom")

    bot.ban_chat_member.side_effect = ban

    await scheduler.check_expired_subscriptions(bot, session_factory)

    assert (await get_subscription(session_factory, bad)).status == SubscriptionStatus.active
    assert (await get_subscription(session_factory, good)).status == SubscriptionStatus.expired


# --- send_expiration_warnings ----------------------------------------------------

@pytest.mark.parametrize(
    "days_left, expected_key",
    [
        (0, "expired_warning_0_days"),
        (-2, "expired_warning_0_days"),
        (1, "expires_in_3_days"),
        (3, "expires_in_3_days"),
        (4, "expires_in_7_days"),
        (7, "expires_in_7_days"),
        (8, "expires_in_14_days"),
        (14, "expires_in_14_days"),
    ],
)
async def test_warning_text_depends_on_days_left(bot, session_factory, days_left, expected_key):
    await add_subscription(session_factory, status=SubscriptionStatus.active, end_date=ending_in_days(days_left))

    await scheduler.send_expiration_warnings(bot, session_factory)

    expected = lexicon["subscription"][expected_key].replace("{days_left}", str(days_left))
    assert bot.send_message.await_args.kwargs["text"] == expected


async def test_no_warning_when_more_than_14_days_left(bot, session_factory):
    await add_subscription(session_factory, status=SubscriptionStatus.active, end_date=ending_in_days(15))

    await scheduler.send_expiration_warnings(bot, session_factory)

    bot.send_message.assert_not_called()


async def test_inactive_subscriptions_get_no_warnings(bot, session_factory):
    await add_subscription(session_factory, status=SubscriptionStatus.expired, end_date=ending_in_days(2))
    await add_subscription(session_factory, user_id=2, status=SubscriptionStatus.pending, end_date=ending_in_days(2))

    await scheduler.send_expiration_warnings(bot, session_factory)

    bot.send_message.assert_not_called()


async def test_at_most_one_warning_per_day(bot, session_factory):
    sub_id = await add_subscription(session_factory, status=SubscriptionStatus.active, end_date=ending_in_days(2))

    await scheduler.send_expiration_warnings(bot, session_factory)
    await scheduler.send_expiration_warnings(bot, session_factory)

    assert bot.send_message.await_count == 1
    assert (await get_subscription(session_factory, sub_id)).last_warning_sent == datetime.date.today()


async def test_warning_is_retried_when_sending_fails(bot, session_factory):
    sub_id = await add_subscription(session_factory, status=SubscriptionStatus.active, end_date=ending_in_days(2))
    bot.send_message.side_effect = RuntimeError("user blocked the bot")

    await scheduler.send_expiration_warnings(bot, session_factory)  # must not raise

    assert (await get_subscription(session_factory, sub_id)).last_warning_sent is None
