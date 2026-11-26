<div align="center">

# YooKassa Subscription Bot

**A Telegram bot that sells paid access to a private group: pay through YooKassa, get a one-time invite link, lose access when the subscription runs out.**

![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
![aiogram](https://img.shields.io/badge/aiogram-3.x-2CA5E0?logo=telegram&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?logo=postgresql&logoColor=white)
![YooKassa](https://img.shields.io/badge/payments-YooKassa-0A62F8)
![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)
[![CI](https://github.com/nikito4kv/yokassa_bot/actions/workflows/ci.yml/badge.svg)](https://github.com/nikito4kv/yokassa_bot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

</div>

---

## What it does

- **Subscription flow in the chat.** `/start` registers the user and shows a menu (Tariffs, My subscription, Help). `/plans` offers four fixed tariffs (1500, 2900, 3900, 4900 RUB, each one month) or a custom amount above a configurable minimum. `/status` shows the current expiry date and days left.
- **Payment through YooKassa.** After a confirmation step the bot creates a YooKassa payment (redirect confirmation, RUB, one-step capture, a fresh idempotence key per attempt) and sends a "Pay" button. If the user already has an active subscription, the confirmation text warns that the new period overwrites the old one.
- **Access grant.** A `payment.succeeded` webhook activates the subscription for 30 days, un-bans the user if needed and sends a single-use invite link to the private group (valid for 3 days). Users who are already in the group just get a renewal message with a button into the group.
- **Access revoke.** A scheduled job runs every hour and bans from the group everyone whose subscription ended more than 5 days ago (a 5-day grace period), marks it as expired and sends a notice.
- **Expiry reminders.** A daily job messages active subscribers once 14 or fewer days are left, with a different text at 14, 7 and 3 days (and an "expired" text after the end date, during the grace period) and a "renew" button. At most one reminder per user per day, so it is a daily nudge, not three one-off messages.
- **Misc.** Russian texts live in `src/locales/ru.json`; the bot only talks to users in private chats.

There is no admin panel or admin commands: access is managed entirely by the bot, and the texts send users to a human admin for special cases.

## How a payment flows

```
User            Bot (aiogram)            YooKassa              PostgreSQL        Private group
 |  choose tariff  |                          |                      |                  |
 |---------------->| confirm screen           |                      |                  |
 |  "Pay"          |                          |                      |                  |
 |---------------->| create Subscription(pending) ------------------>|                  |
 |                 | create payment --------->|                      |                  |
 |                 | save Payment(pending) ------------------------->|                  |
 |<-- pay link ----|                          |                      |                  |
 |  pays on YooKassa page ------------------->|                      |                  |
 |                 |<-- POST /yookassa_webhook (payment.succeeded)   |                  |
 |                 | re-fetch payment by id -->| must be "succeeded"  |                  |
 |                 | expire old active subs, activate new one (+30d), |                  |
 |                 | delete other pending attempts, commit --------->|                  |
 |                 | unban + create single-use invite link ------------------------------>|
 |<-- invite link -|                          |                      |                  |
 |  joins via link --------------------------------------------------------------------->|
 |                 |<-- chat_member update, subscription matched by link and user id     |
```

1. The user picks a tariff and confirms. The bot stores a `pending` subscription and a `pending` payment that references the YooKassa payment id.
2. YooKassa calls `POST /yookassa_webhook`. The bot does not trust the body: it asks the YooKassa API for the payment by id and continues only if its status is `succeeded`.
3. The payment is processed only if it is not already `succeeded` in the database. In one transaction the user's other active subscriptions become `expired`, the paid one becomes `active` (starts now, ends in 30 days) and the user's other pending attempts are deleted.
4. The bot sends the invite link (or the renewal message) and edits the original "pay" message in place when it knows its id.
5. The "I paid, check" button only reports the status from the YooKassa API; it never activates anything. Activation happens only in the webhook.

## Tech stack

| Area | Tools |
| --- | --- |
| Bot | Python, [aiogram 3](https://docs.aiogram.dev/) (long polling, FSM for the payment dialog) |
| Payments | [YooKassa Python SDK](https://github.com/yoomoney/yookassa-sdk-python) |
| Webhook server | aiohttp (started next to the bot, `POST /yookassa_webhook`) |
| Database | PostgreSQL 15, SQLAlchemy 2 (async, asyncpg), Alembic |
| Scheduling | APScheduler (in-process interval jobs) |
| Packaging | Docker, docker compose |
| Tests / CI | pytest, pytest-asyncio, aiosqlite, GitHub Actions |

## Project structure

```
.
├── main.py                    # entry point: asyncio.run(src.bot.main)
├── src/
│   ├── bot.py                 # wiring: dispatcher, aiohttp webhook server, scheduler jobs
│   ├── config.py              # settings from environment / .env
│   ├── database.py            # async engine and session factory
│   ├── models.py              # User, Subscription, Payment (+ status enums)
│   ├── webhooks.py            # YooKassa webhook: verify, activate, grant access
│   ├── scheduler.py           # revoke access after grace period, expiry reminders
│   ├── lexicon.py             # loads texts from src/locales/ru.json
│   ├── locales/ru.json        # all user-facing texts
│   ├── keyboards/             # reply and inline keyboards
│   └── handlers/
│       ├── user_handlers.py   # /start, /status, /help, /info
│       ├── payment_handlers.py# tariffs, custom amount, create payment, check payment
│       └── group_handlers.py  # marks subscription active when the user joins by invite link
├── alembic/                   # migrations
├── tests/                     # offline test suite
├── Dockerfile
├── docker-compose.yml         # bot + postgres:15
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```

## Quick start

### Configuration

```bash
cp .env.example .env
```

| Variable | Meaning | Example |
| --- | --- | --- |
| `BOT_TOKEN` | Telegram bot token from @BotFather | `123456:your_bot_token_here` |
| `GROUP_ID` | Integer chat id of the private group; the bot must be an admin there with rights to ban users and create invite links | `-1001234567890` |
| `YOOKASSA_SHOP_ID` | YooKassa shop id | `your_yookassa_shop_id_here` |
| `YOOKASSA_SECRET_KEY` | YooKassa secret key | `your_yookassa_secret_key_here` |
| `MIN_AMOUNT` | Minimum custom payment, RUB (the code default is 1500 when unset) | `100` |
| `DB_HOST` | `db` under docker compose, `localhost` for a local run | `db` |
| `DB_PORT` | PostgreSQL port | `5432` |
| `DB_USER`, `DB_PASS`, `DB_NAME` | PostgreSQL credentials (compose uses them to create the database) | `your_db_user`, `your_db_password`, `your_db_name` |

In the YooKassa dashboard, set the notification URL for the `payment.succeeded` event to `https://<your-domain>/yookassa_webhook`. The bot listens on port 8080; put an HTTPS reverse proxy in front of it.

### Docker

```bash
docker compose up -d --build
```

This starts the bot and PostgreSQL 15. See "Database schema" below before the first run.

### Local

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# point DB_HOST at your own PostgreSQL in .env, then:
python main.py
```

### Database schema

Migrations live in `alembic/` (`alembic upgrade head`; the connection URL is the `sqlalchemy.url` line in `alembic.ini`, it does not read `.env`). The two migrations that should create the `subscriptions` and `payments` tables are empty, so on a brand-new database `alembic upgrade head` fails when the later migrations try to add columns to tables that do not exist (see limitations). For a fresh database, create the tables from the models once:

```bash
docker compose run --rm -T bot python - <<'PY'
import asyncio
from src.database import Base, engine
import src.models

async def init():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()

asyncio.run(init())
PY
```

Afterwards `alembic stamp head` (with `sqlalchemy.url` in `alembic.ini` pointing at your database) records the migrations as applied. I have not run this against a real PostgreSQL; the same models are exercised on SQLite in the tests.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

52 tests, all passing, in about two seconds. They run offline: no Telegram, no YooKassa, no PostgreSQL. The database is in-memory SQLite (aiosqlite) built from the real models, the Telegram bot is a mock and the YooKassa SDK is patched. They cover:

- the webhook: bad JSON, ignored events, re-checking the payment with the YooKassa API, activation for 30 days, invite link and unban, renewal, clean-up of abandoned attempts;
- idempotency: the same webhook delivered twice does not extend the subscription or message the user twice;
- the scheduler: ban after the grace period, no ban inside it, failures of one user not blocking others, reminder texts by days left, one reminder per day;
- payment creation, amount validation, the "check payment" button and the join-by-invite-link handler.

CI (`.github/workflows/ci.yml`) runs the suite on Python 3.12 for every push and pull request.

## Status & limitations

A working small project that was built for one private community. It is not a general-purpose billing system. What to know before reusing it:

- **Fixed period, no stacking.** Every payment buys exactly 30 days, whatever the amount (a custom amount of 5000 RUB gives the same 30 days as 1500). A renewal restarts the period from the moment of payment, so unused days of the old subscription are lost (the user is warned on the confirmation screen).
- **No recurring billing.** Users pay manually each period; the bot only reminds them.
- **Webhook trust model.** The webhook is not authenticated (no signature or IP allow-list); the protection is the re-check against the YooKassa API by payment id. The paid amount is not compared with the ordered one.
- **Failure after commit.** The database is committed before Telegram is called. If Telegram fails at that moment the user has paid and is active, but a YooKassa retry sees the payment as already processed and does not resend the invite link (covered by a test that documents this).
- **Duplicate delivery is only handled sequentially.** There is no row lock, so two truly simultaneous deliveries of the same webhook are not guarded.
- **Money is a float.** Amounts are handled as `float`; the custom-amount check does not reject `nan` (the handler then raises an unhandled `ValueError`; also covered by a test).
- **Migrations.** The first two migrations are empty, so Alembic cannot build the schema from scratch (see "Database schema"). Dependencies in `requirements.txt` are not pinned.
- **Deployment details.** The aiohttp server is hard-coded to `localhost:8080`, which is probably not reachable through the published port inside Docker without a proxy in the same network namespace; the host and port are not configurable. SQL echo is on (`echo=True`), so every query is logged.
- **Scheduler.** APScheduler runs inside the bot process; the interval jobs first fire one interval after start, so very frequent restarts can postpone them.
- **Content.** The bundled texts in `src/locales/ru.json` are neutral placeholders in Russian only; adapt them (and the tariff button labels) for your own community.
- **Tests.** SQLite instead of PostgreSQL, and handler functions are called directly rather than through the aiogram dispatcher, so there is no end-to-end test.

## License

[MIT](LICENSE)

---

<div align="center">

Built by [Nikita Lapa](https://github.com/nikito4kv) · built with an AI-assisted workflow

</div>
