import os

from alembic import context
from sqlalchemy import create_engine, pool

from order_processing.infrastructure.tables import metadata

# Schema migrations run as a separate CLI process, outside the async request path.
engine = create_engine(os.environ["DATABASE_URL"], poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
