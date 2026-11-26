"""YooKassa webhook: payment confirmation, subscription activation, idempotency."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from src import webhooks
from src.lexicon import lexicon
from src.models import Payment, PaymentStatus, SubscriptionStatus
from tests.factories import add_payment, add_subscription, get_payment, get_subscription

SUCCEEDED_EVENT = {"event": "payment.succeeded", "object": {"id": "yk-1"}}


def make_request(bot, session_factory, body=None, json_error=False):
    request = MagicMock()
    request.app = {"bot": bot, "async_session": session_factory}
    if json_error:
        request.json = AsyncMock(side_effect=ValueError("bad json"))
    else:
        request.json = AsyncMock(return_value=body)
    return request


@pytest.fixture
def yookassa(monkeypatch):
    """Patch the YooKassa SDK used by the webhook: the API 'confirms' success by default."""
    fake = MagicMock()
    fake.find_one.return_value = SimpleNamespace(status="succeeded")
    monkeypatch.setattr(webhooks, "YooKassaPayment", fake)
    return fake


async def seed_pending(session_factory, user_id=1, bot_message_id=None, yookassa_id="yk-1"):
    sub_id = await add_subscription(session_factory, user_id=user_id)
    pay_id = await add_payment(
        session_factory, sub_id, yookassa_id=yookassa_id, user_id=user_id, bot_message_id=bot_message_id
    )
    return sub_id, pay_id


# --- request validation ---------------------------------------------------------

async def test_invalid_json_returns_400(bot, session_factory, yookassa):
    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, json_error=True))
    assert response.status == 400


async def test_other_events_are_ignored(bot, session_factory, yookassa):
    sub_id, _ = await seed_pending(session_factory)
    body = {"event": "payment.canceled", "object": {"id": "yk-1"}}

    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, body))

    assert response.status == 200
    yookassa.find_one.assert_not_called()
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending


async def test_webhook_is_rechecked_against_yookassa_api(bot, session_factory, yookassa):
    """A forged 'succeeded' webhook must not activate anything if the API says otherwise."""
    sub_id, pay_id = await seed_pending(session_factory)
    yookassa.find_one.return_value = SimpleNamespace(status="pending")

    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert response.status == 400
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending
    assert (await get_payment(session_factory, pay_id)).status == PaymentStatus.pending
    bot.create_chat_invite_link.assert_not_called()


async def test_yookassa_api_error_returns_500_and_changes_nothing(bot, session_factory, yookassa):
    sub_id, _ = await seed_pending(session_factory)
    yookassa.find_one.side_effect = RuntimeError("network down")

    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert response.status == 500
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending


async def test_unknown_payment_id_is_acknowledged_without_side_effects(bot, session_factory, yookassa):
    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert response.status == 200
    bot.send_message.assert_not_called()
    bot.create_chat_invite_link.assert_not_called()


# --- activation -----------------------------------------------------------------

async def test_successful_payment_activates_subscription_for_30_days(bot, session_factory, yookassa):
    sub_id, pay_id = await seed_pending(session_factory)
    before = datetime.datetime.now()

    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert response.status == 200
    sub = await get_subscription(session_factory, sub_id)
    assert sub.status == SubscriptionStatus.active
    assert before + datetime.timedelta(days=30) <= sub.end_date <= datetime.datetime.now() + datetime.timedelta(days=30)
    assert (await get_payment(session_factory, pay_id)).status == PaymentStatus.succeeded


async def test_new_member_gets_unbanned_and_single_use_invite_link(bot, session_factory, yookassa):
    sub_id, _ = await seed_pending(session_factory)  # no bot_message_id -> a new message is sent

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    bot.unban_chat_member.assert_awaited_once()
    assert bot.create_chat_invite_link.await_args.kwargs["member_limit"] == 1
    assert (await get_subscription(session_factory, sub_id)).invite_link == "https://t.me/+invite123"
    bot.send_message.assert_awaited_once()
    assert "https://t.me/+invite123" in bot.send_message.await_args.kwargs["text"]
    bot.edit_message_text.assert_not_called()


async def test_payment_message_is_edited_in_place_when_known(bot, session_factory, yookassa):
    await seed_pending(session_factory, bot_message_id=555)

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    bot.edit_message_text.assert_awaited_once()
    assert bot.edit_message_text.await_args.kwargs["message_id"] == 555
    bot.send_message.assert_not_called()


async def test_existing_group_member_gets_renewal_message_not_unban(bot, session_factory, yookassa):
    bot.get_chat_member.return_value = MagicMock(status="member")
    sub_id, _ = await seed_pending(session_factory, bot_message_id=7)

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    bot.unban_chat_member.assert_not_called()
    assert bot.edit_message_text.await_args.kwargs["text"] == lexicon["subscription"]["renewed_successfully"]
    assert (await get_subscription(session_factory, sub_id)).invite_link is None


async def test_renewal_expires_old_subscription_and_restarts_period(bot, session_factory, yookassa):
    """Current behaviour: the new period starts now, so unused days of the old one are lost."""
    old_end = datetime.datetime.now() + datetime.timedelta(days=20)
    old_id = await add_subscription(session_factory, user_id=1, status=SubscriptionStatus.active, end_date=old_end)
    new_id, _ = await seed_pending(session_factory)

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert (await get_subscription(session_factory, old_id)).status == SubscriptionStatus.expired
    new_sub = await get_subscription(session_factory, new_id)
    assert new_sub.status == SubscriptionStatus.active
    assert new_sub.end_date < old_end + datetime.timedelta(days=30)  # not stacked on the 20 leftover days


async def test_period_is_fixed_to_30_days_whatever_amount_was_paid(bot, session_factory, yookassa):
    sub_id = await add_subscription(session_factory, amount=4900)
    await add_payment(session_factory, sub_id)

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    sub = await get_subscription(session_factory, sub_id)
    assert sub.end_date - sub.start_date <= datetime.timedelta(days=30, seconds=1)


async def test_other_pending_attempts_of_same_user_are_cleaned_up(bot, session_factory, yookassa):
    await seed_pending(session_factory, user_id=1)
    # an abandoned earlier attempt of the same user, and a pending attempt of someone else
    stale_id = await add_subscription(session_factory, user_id=1)
    await add_payment(session_factory, stale_id, yookassa_id="yk-stale", user_id=1)
    other_id = await add_subscription(session_factory, user_id=2)
    await add_payment(session_factory, other_id, yookassa_id="yk-other", user_id=2)

    await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert await get_subscription(session_factory, stale_id) is None
    async with session_factory() as session:
        remaining = (await session.execute(select(Payment.yookassa_id))).scalars().all()
    assert "yk-stale" not in remaining
    assert "yk-other" in remaining
    assert (await get_subscription(session_factory, other_id)).status == SubscriptionStatus.pending


# --- idempotency and failure modes ----------------------------------------------

async def test_duplicate_webhook_does_not_extend_or_notify_twice(bot, session_factory, yookassa):
    sub_id, _ = await seed_pending(session_factory)
    request = make_request(bot, session_factory, SUCCEEDED_EVENT)

    await webhooks.yookassa_webhook_handler(request)
    first_end = (await get_subscription(session_factory, sub_id)).end_date
    sends_after_first = bot.send_message.await_count
    response = await webhooks.yookassa_webhook_handler(request)

    assert response.status == 200
    assert (await get_subscription(session_factory, sub_id)).end_date == first_end
    assert bot.send_message.await_count == sends_after_first
    assert bot.create_chat_invite_link.await_count == 1


async def test_orphan_payment_without_subscription_is_not_marked_succeeded(bot, session_factory, yookassa):
    pay_id = await add_payment(session_factory, subscription_id=999)

    response = await webhooks.yookassa_webhook_handler(make_request(bot, session_factory, SUCCEEDED_EVENT))

    assert response.status == 200
    assert (await get_payment(session_factory, pay_id)).status == PaymentStatus.pending
    bot.create_chat_invite_link.assert_not_called()


async def test_telegram_failure_after_commit_loses_the_invite_on_retry(bot, session_factory, yookassa):
    """Known gap: the DB is committed before Telegram is called. If Telegram fails, the
    exception bubbles up (HTTP 500, YooKassa retries), but the retry sees the payment as
    already processed and never sends the invite link."""
    sub_id, _ = await seed_pending(session_factory)
    bot.create_chat_invite_link.side_effect = RuntimeError("telegram is down")
    request = make_request(bot, session_factory, SUCCEEDED_EVENT)

    with pytest.raises(RuntimeError):
        await webhooks.yookassa_webhook_handler(request)

    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.active
    bot.create_chat_invite_link.side_effect = None
    await webhooks.yookassa_webhook_handler(request)  # the retry does nothing
    bot.send_message.assert_not_called()
    bot.edit_message_text.assert_not_called()
