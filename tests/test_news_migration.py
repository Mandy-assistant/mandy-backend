import importlib.util
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import MetaData, create_engine

from app.db.base import Base
from app.features.news import models  # noqa: F401

MIGRATION = Path(__file__).parents[1] / "alembic/versions/7c1e4b9a2d10_add_news_tables.py"
NEWS_TABLES = {"news_articles", "news_saved_articles", "news_collection_runs"}


def load_migration():
    spec = importlib.util.spec_from_file_location("news_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_matches_models_and_downgrades():
    migration = load_migration()
    assert migration.down_revision == "0f3872221197"

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()

        news_metadata = MetaData()
        for name in NEWS_TABLES:
            Base.metadata.tables[name].to_metadata(news_metadata)

        diff = compare_metadata(MigrationContext.configure(connection), news_metadata)
        # SQLite cannot reflect partial-index predicates; ignore only that.
        diff = [d for d in diff if "uq_news_collection_runs_one_running" not in str(d)]
        assert diff == []

        with Operations.context(context):
            migration.downgrade()

        remaining = set(MetaData().reflect(connection) or []) | set(
            connection.dialect.get_table_names(connection)
        )
        assert not (remaining & NEWS_TABLES)
