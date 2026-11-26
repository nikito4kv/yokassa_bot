"""Tiny helpers to seed subscriptions and payments."""
import datetime
import decimal

from src.models import Payment, PaymentStatus, Subscription, SubscriptionStatus


async def add_subscription(
    session_factory,
    user_id=1,
    status=SubscriptionStatus.pending,
    end_date=None,
    amount=1500,
    invite_link=None,
    last_warning_sent=None,
) -> int:
    now = datetime.datetime.now()
    async with session_factory() as session:
        sub = Subscription(
            user_id=user_id,
            status=status,
            start_date=now,
            end_date=end_date or now + datetime.timedelta(days=30),
            amount_paid=decimal.Decimal(amount),
            invite_link=invite_link,
            last_warning_sent=last_warning_sent,
        )
        session.add(sub)
        await session.commit()
        return sub.id


async def add_payment(
    session_factory,
    subscription_id,
    yookassa_id="yk-1",
    user_id=1,
    status=PaymentStatus.pending,
    bot_message_id=None,
) -> int:
    async with session_factory() as session:
        payment = Payment(
            yookassa_id=yookassa_id,
            user_id=user_id,
            status=status,
            subscription_id=subscription_id,
            bot_message_id=bot_message_id,
        )
        session.add(payment)
        await session.commit()
        return payment.id


async def get_subscription(session_factory, sub_id):
    async with session_factory() as session:
        return await session.get(Subscription, sub_id)


async def get_payment(session_factory, payment_id):
    async with session_factory() as session:
        return await session.get(Payment, payment_id)
