"""Group join handler and the text lexicon."""
from types import SimpleNamespace

from src.handlers.group_handlers import chat_member_handler
from src.lexicon import get_text, lexicon
from src.models import SubscriptionStatus
from tests.factories import add_subscription, get_subscription

LINK = "https://t.me/+invite123"


def join_event(user_id, link=LINK, status="member"):
    return SimpleNamespace(
        new_chat_member=SimpleNamespace(status=status, user=SimpleNamespace(id=user_id)),
        invite_link=SimpleNamespace(invite_link=link) if link else None,
    )


async def test_joining_with_the_personal_invite_link_activates_the_subscription(session_factory):
    sub_id = await add_subscription(session_factory, user_id=5, invite_link=LINK)

    await chat_member_handler(join_event(5), session_factory)

    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.active


async def test_someone_elses_invite_link_does_not_activate_anything(session_factory):
    sub_id = await add_subscription(session_factory, user_id=5, invite_link=LINK)

    await chat_member_handler(join_event(user_id=6), session_factory)  # a different user used the link

    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending


async def test_join_without_invite_link_is_ignored(session_factory):
    sub_id = await add_subscription(session_factory, user_id=5, invite_link=LINK)

    await chat_member_handler(join_event(5, link=None), session_factory)

    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending


def test_get_text_formats_placeholders_and_falls_back_to_default():
    assert "5р" in get_text("payment.min_amount_error", min_amount=5)
    assert get_text("payment.no_such_key", default="fallback") == "fallback"


def test_lexicon_keys_used_by_the_scheduler_exist():
    keys = lexicon["subscription"]
    for key in (
        "expired_warning_5_days_ago",
        "expired_warning_0_days",
        "expires_in_3_days",
        "expires_in_7_days",
        "expires_in_14_days",
    ):
        assert key in keys
