import os
import tempfile

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import settings


class Base(DeclarativeBase):
    pass


def _engine():
    kwargs = {}
    if settings.DATABASE_URL.startswith("postgresql"):
        kwargs.update(pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=1800)
        if settings.AIVEN_CA_CERT:
            path = os.path.join(tempfile.gettempdir(), "aiven-ca.pem")
            with open(path, "w") as f:
                f.write(settings.AIVEN_CA_CERT)
            kwargs["connect_args"] = {"sslmode": "verify-ca", "sslrootcert": path}
    return create_engine(settings.DATABASE_URL, **kwargs)


engine = _engine()
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def get_db():
    """One transaction per request: commit on success, roll back on error."""
    with SessionLocal() as s:
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise


def set_tenant(session, company_id):
    """Scope this transaction to one company for Postgres row-level security (used by business tables)."""
    if engine.dialect.name == "postgresql":
        session.execute(text("SELECT set_config('app.company_id', :v, true)"), {"v": str(int(company_id))})


def ensure_columns(eng):
    """Pilot-stage schema sync: add columns that exist in the models but not yet in the database.
    Nullable columns, and NOT NULL columns that have a server default, are added. Replace with Alembic migrations
    when the product stabilises."""
    from sqlalchemy import inspect
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(dialect=eng.dialect)}"
                if col.server_default is not None:
                    arg = col.server_default.arg
                    ddl += f" DEFAULT {getattr(arg, 'text', arg)}"
                    if not col.nullable:
                        ddl += " NOT NULL"
                elif not col.nullable:
                    continue
                conn.execute(text(ddl))


def fix_role_constraint(eng):
    """Allow the ORG_ADMIN role on databases created before it existed (PostgreSQL)."""
    if eng.dialect.name != "postgresql":
        return
    with eng.begin() as conn:
        conn.execute(text("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_role"))
        conn.execute(text("ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK "
                          "(role IN ('SUPER_ADMIN','ORG_ADMIN','OPERATOR','VIEWER'))"))
