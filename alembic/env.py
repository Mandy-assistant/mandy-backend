from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

from app.db.base import Base
from app.core.config import settings
from app.features.auth.models import OTP
from app.features.email.models import GmailConnection
from app.features.news.models import NewsArticleRecord, NewsCollectionRun, SavedArticle
from app.features.mail.models import JobEmail
from app.features.push.models import NotificationPreference, PushSubscription

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = settings.DATABASE_URL

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(
        settings.DATABASE_URL,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()