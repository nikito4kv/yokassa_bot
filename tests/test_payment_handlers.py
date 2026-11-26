"""Payment creation, amount validation and the manual 'check payment' button."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.handlers import payment_handlers as ph
from src.lexicon import lexicon
from src.models import PaymentStatus, SubscriptionStatus
from tests.factories import add_payment, add_subscription, get_payment, get_subscription


@pytest.fixture
def yookassa(monkeypatch):
    fake = MagicMock()
    fake.create.return_value = SimpleNamespace(
        id="yk-new", confirmation=SimpleNamespace(confirmation_url="https://pay.example/confirm")
    )
    monkeypatch.setattr(ph, "YooKassaPayment", fake)
    return fake


def make_state():
    state = MagicMock()
    state.set_state = AsyncMock()
    state.update_data = AsyncMock()
    state.clear = AsyncMock()
    return state


def make_message(text, user_id=1):
    return SimpleNamespace(text=text, from_user=SimpleNamespace(id=user_id), answer=AsyncMock())


# --- create_payment --------------------------------------------------------------

async def test_create_payment_stores_pending_subscription_and_payment(bot, session_factory, yookassa):
    payment, url = await ph.create_payment(1500.0, 7, session_factory, bot, datetime.timedelta(days=30))

    assert url == "https://pay.example/confirm"
    assert payment.yookassa_id == "yk-new"
    assert payment.status == PaymentStatus.pending
    sub = await get_subscription(session_factory, payment.subscription_id)
    assert sub.status == SubscriptionStatus.pending
    assert sub.user_id == 7
    assert float(sub.amount_paid) == 1500.0


async def test_create_payment_sends_amount_metadata_and_idempotence_key(bot, session_factory, yookassa):
    payment, _ = await ph.create_payment(2900.0, 7, session_factory, bot, datetime.timedelta(days=30))

    params, idempotence_key = yookassa.create.call_args.args
    assert params["amount"] == {"value": "2900.0", "currency": "RUB"}
    assert params["capture"] is True
    assert params["metadata"] == {"subscription_id": payment.subscription_id}
    assert params["confirmation"]["return_url"] == "https://t.me/test_bot"
    assert idempotence_key  # a fresh UUID per attempt


def test_all_fixed_tariffs_last_30_days():
    assert set(ph.TARIFF_DURATIONS) == {1500.0, 2900.0, 3900.0, 4900.0}
    assert all(d == datetime.timedelta(days=30) for d in ph.TARIFF_DURATIONS.values())


# --- custom amount ---------------------------------------------------------------

async def test_custom_amount_below_minimum_is_rejected(session_factory):
    message, state = make_message(str(ph.MIN_AMOUNT - 1)), make_state()

    await ph.custom_amount_handler(message, session_factory, state)

    message.answer.assert_awaited_once_with(lexicon["payment"]["min_amount_error"].format(min_amount=ph.MIN_AMOUNT))
    state.clear.assert_not_called()  # the user stays in the "enter amount" step


async def test_custom_amount_that_is_not_a_number_is_rejected(session_factory):
    message, state = make_message("a lot"), make_state()

    await ph.custom_amount_handler(message, session_factory, state)

    message.answer.assert_awaited_once_with(lexicon["payment"]["invalid_amount_error"])


async def test_valid_custom_amount_moves_to_confirmation(session_factory):
    message, state = make_message(str(ph.MIN_AMOUNT + 500)), make_state()

    await ph.custom_amount_handler(message, session_factory, state)

    state.set_state.assert_awaited_once_with(ph.FSMCreatePayment.confirming_payment)
    assert state.update_data.await_args.kwargs["amount"] == float(ph.MIN_AMOUNT + 500)
    assert state.update_data.await_args.kwargs["duration"] == datetime.timedelta(days=30)


async def test_custom_amount_nan_passes_validation_then_crashes(session_factory):
    """Known gap: float('nan') is not < MIN_AMOUNT, so it passes the minimum check and the
    handler then fails with an unhandled ValueError (int(nan)) instead of a friendly message."""
    message, state = make_message("nan"), make_state()

    with pytest.raises(ValueError):
        await ph.custom_amount_handler(message, session_factory, state)


async def test_confirmation_warns_about_overwriting_an_active_subscription():
    state, message = make_state(), SimpleNamespace(answer=AsyncMock())
    active = SimpleNamespace(end_date=datetime.datetime.now() + datetime.timedelta(days=10))

    await ph.proceed_to_payment_confirmation(message, 1500.0, state, datetime.timedelta(days=30), active)

    text = message.answer.await_args.args[0]
    assert active.end_date.strftime("%d.%m.%Y") in text
    assert "30 дней" in text and "1500" in text


async def test_confirmation_has_no_warning_without_active_subscription():
    state, message = make_state(), SimpleNamespace(answer=AsyncMock())

    await ph.proceed_to_payment_confirmation(message, 1500.0, state, datetime.timedelta(days=30))

    assert "перезапишет" not in message.answer.await_args.args[0]


# --- "I paid, check" button (polling) ---------------------------------------------

def make_query(payment_id):
    return SimpleNamespace(data=f"check_payment_{payment_id}", answer=AsyncMock())


@pytest.mark.parametrize(
    "api_status, expected_text",
    [
        ("succeeded", "Платеж успешно завершен"),
        ("pending", "все еще в обработке"),
        ("canceled", "отменен или не удался"),
        ("waiting_for_capture", "waiting_for_capture"),
    ],
)
async def test_check_payment_reports_status_but_never_activates(
    session_factory, yookassa, api_status, expected_text
):
    """The button is informational only: activation happens exclusively in the webhook."""
    sub_id = await add_subscription(session_factory)
    pay_id = await add_payment(session_factory, sub_id)
    yookassa.find_one.return_value = SimpleNamespace(status=api_status)
    query = make_query(pay_id)

    await ph.check_payment_callback_handler(query, session_factory)

    assert expected_text in query.answer.await_args_list[0].args[0]
    assert (await get_payment(session_factory, pay_id)).status == PaymentStatus.pending
    assert (await get_subscription(session_factory, sub_id)).status == SubscriptionStatus.pending


async def test_check_payment_short_circuits_for_already_processed_payment(session_factory, yookassa):
    sub_id = await add_subscription(session_factory, status=SubscriptionStatus.active)
    pay_id = await add_payment(session_factory, sub_id, status=PaymentStatus.succeeded)
    query = make_query(pay_id)

    await ph.check_payment_callback_handler(query, session_factory)

    yookassa.find_one.assert_not_called()
    assert "уже успешно обработан" in query.answer.await_args_list[0].args[0]


async def test_check_payment_unknown_id(session_factory, yookassa):
    query = make_query(12345)

    await ph.check_payment_callback_handler(query, session_factory)

    assert "не найден" in query.answer.await_args_list[0].args[0]
