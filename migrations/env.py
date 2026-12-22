import os

from alembic import context
from sqlalchemy import create_engine, pool

from order_processing.infrastructure.models import Base

# Schema migrations run as a separate CLI process, outside the async request path.
engine = create_engine(os.environ["DATABASE_URL"], poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
