import fcntl
import json
import logging
import os
import threading

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import SingletonThreadPool, StaticPool

from app.config import get_settings
from app.paths import resolve_sqlite_db_path

logger = logging.getLogger(__name__)
settings = get_settings()
_is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False, "timeout": 30} if _is_sqlite else {}
# A request keeps its connection while it waits for a node: the default 15 let one hung node stall the panel.
engine = create_engine(settings.database_url, connect_args=connect_args, pool_size=10, max_overflow=60)


WAL_SIZE_LIMIT_BYTES = 64 * 1024 * 1024


def apply_sqlite_connection_pragmas(cursor) -> None:
    """Apply standard SQLite pragmas for panel databases (WAL, busy timeout, FK enforcement)."""
    cursor.execute("PRAGMA page_count")
    if cursor.fetchone()[0] == 0:
        # Only an empty file accepts it, and only before WAL; older files: services/db_compaction.py.
        cursor.execute("PRAGMA auto_vacuum=INCREMENTAL")
    cursor.execute("PRAGMA journal_mode=WAL")
    # One big purge or VACUUM must not leave a WAL of its size on disk forever.
    cursor.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT_BYTES}")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.execute("PRAGMA foreign_keys=ON")


@event.listens_for(Engine, "connect")
def _add_unicode_lower(dbapi_connection, _connection_record) -> None:
    """``func.ulower`` for search: the built-in lower() skips Cyrillic but indexes depend on it, so it stays."""
    if hasattr(dbapi_connection, "create_function"):
        dbapi_connection.create_function("ulower", 1, lambda value: value and str(value).lower(), deterministic=True)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    if not _is_sqlite:
        return
    cursor = dbapi_connection.cursor()
    apply_sqlite_connection_pragmas(cursor)
    cursor.close()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def resolve_main_db_path() -> Path:
    return resolve_sqlite_db_path(get_settings().database_url, default_relative="data/adminpanel.db")


@contextmanager
def _migration_transaction() -> Iterator[Connection]:
    """One real transaction per migration step, DDL included.

    pysqlite never emits BEGIN before DDL, so under ``engine.begin()`` a CREATE TABLE commits
    on its own and a crash mid table-rebuild leaves ``<table>_new`` behind for the next start.
    """
    # Shared-connection pools (in-memory SQLite) would roll the transaction back as soon as
    # a nested inspect(engine) returns that same connection.
    if engine.dialect.name != "sqlite" or isinstance(engine.pool, (SingletonThreadPool, StaticPool)):
        with engine.begin() as conn:
            yield conn
        return
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.connection.dbapi_connection.in_transaction:
                conn.exec_driver_sql("ROLLBACK")
            raise
        conn.exec_driver_sql("COMMIT")


def _table_columns(conn: Connection, table: str) -> set[str]:
    return {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table}")')}


_migrations_lock_guard = threading.RLock()
_migrations_lock_depth = 0


@contextmanager
def migrations_lock() -> Iterator[None]:
    """Serialize startup schema work across uvicorn workers sharing one SQLite file.

    Re-entrant within a process: flock on a second descriptor of the same file would block on itself.
    """
    global _migrations_lock_depth
    with _migrations_lock_guard:
        if _migrations_lock_depth:
            _migrations_lock_depth += 1
            try:
                yield
            finally:
                _migrations_lock_depth -= 1
            return
        db_file = engine.url.database if engine.dialect.name == "sqlite" else None
        if not db_file or db_file == ":memory:" or db_file.startswith("file:"):
            yield
            return
        lock_path = Path(f"{db_file}.migrate.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(fd, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                logger.info("DB migration: waiting for another worker to finish migrations (%s)", lock_path)
                fcntl.flock(fd, fcntl.LOCK_EX)
            _migrations_lock_depth = 1
            try:
                yield
            finally:
                _migrations_lock_depth = 0
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _migrate_vpn_configs_node_scope() -> None:
    """Recreate vpn_configs with per-node scope (node_id + unique per node)."""
    inspector = inspect(engine)
    if "vpn_configs" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("vpn_configs")}
    if "node_id" in cols:
        return

    from app.models import Node, VpnType
    from app.services.node_adapter import LocalNodeAdapter, RemoteNodeAdapter
    from app.services.node_manager import get_active_node_id, get_api_key_plain
    from app.services.node_transport import node_uses_tls

    db = SessionLocal()
    try:
        local = db.query(Node).filter(Node.is_local.is_(True)).first()
        if not local:
            logger.warning("DB migration: skip vpn_configs node scope — local node missing")
            return

        active_id = get_active_node_id(db) or local.id
        node_clients: dict[int, tuple[set[str], set[str]]] = {}

        local_adapter = LocalNodeAdapter()
        node_clients[local.id] = (
            set(local_adapter.list_openvpn_clients()),
            set(local_adapter.list_wireguard_clients()),
        )
        for node in db.query(Node).filter(Node.is_local.is_(False)).all():
            api_key = get_api_key_plain(node)
            if not api_key:
                continue
            try:
                adapter = RemoteNodeAdapter(
                    host=node.host,
                    port=node.port,
                    api_key=api_key,
                    mtls_enabled=node_uses_tls(node),
                    node_id=node.id,
                )
                node_clients[node.id] = (
                    set(adapter.list_openvpn_clients()),
                    set(adapter.list_wireguard_clients()),
                )
            except Exception:
                logger.debug("DB migration: skip node %s client scan", node.id, exc_info=True)

        def resolve_node_id(client_name: str, vpn_type: str) -> int:
            for node_id, (ovpn, wg) in node_clients.items():
                if vpn_type == VpnType.openvpn.value and client_name in ovpn:
                    return node_id
                if vpn_type == VpnType.wireguard.value and client_name in wg:
                    return node_id
            return active_id

        with _migration_transaction() as conn:
            if "node_id" in _table_columns(conn, "vpn_configs"):
                return
            old_rows = conn.execute(
                text(
                    "SELECT id, client_name, vpn_type, owner_id, cert_expire_days, description, "
                    "created_at, updated_at FROM vpn_configs"
                )
            ).mappings().all()
            conn.execute(text("DROP TABLE IF EXISTS vpn_configs_new"))
            conn.execute(
                text(
                    """
                    CREATE TABLE vpn_configs_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        node_id INTEGER NOT NULL,
                        client_name VARCHAR(32) NOT NULL,
                        vpn_type VARCHAR(16) NOT NULL,
                        owner_id INTEGER NOT NULL,
                        cert_expire_days INTEGER,
                        description VARCHAR(255),
                        created_at DATETIME,
                        updated_at DATETIME,
                        FOREIGN KEY(node_id) REFERENCES nodes (id),
                        FOREIGN KEY(owner_id) REFERENCES users (id),
                        UNIQUE (node_id, client_name, vpn_type)
                    )
                    """
                )
            )
            for row in old_rows:
                node_id = resolve_node_id(row["client_name"], row["vpn_type"])
                conn.execute(
                    text(
                        """
                        INSERT INTO vpn_configs_new (
                            id, node_id, client_name, vpn_type, owner_id,
                            cert_expire_days, description, created_at, updated_at
                        ) VALUES (
                            :id, :node_id, :client_name, :vpn_type, :owner_id,
                            :cert_expire_days, :description, :created_at, :updated_at
                        )
                        """
                    ),
                    {**dict(row), "node_id": node_id},
                )
            conn.execute(text("DROP TABLE vpn_configs"))
            conn.execute(text("ALTER TABLE vpn_configs_new RENAME TO vpn_configs"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_vpn_configs_node_id ON vpn_configs (node_id)"))
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_vpn_configs_client_name ON vpn_configs (client_name)")
            )
        logger.info("DB migration: vpn_configs scoped by node_id (%d rows)", len(old_rows))
    finally:
        db.close()


def _scan_node_clients(db) -> dict[int, tuple[set[str], set[str]]]:
    """OpenVPN/WireGuard client names per node for the legacy policy layout (best effort)."""
    from app.models import Node
    from app.services.node_adapter import LocalNodeAdapter, RemoteNodeAdapter
    from app.services.node_manager import get_api_key_plain
    from app.services.node_transport import node_uses_tls

    clients: dict[int, tuple[set[str], set[str]]] = {}
    local = db.query(Node).filter(Node.is_local.is_(True)).first()
    if local is not None:
        try:
            local_adapter = LocalNodeAdapter()
            clients[local.id] = (
                set(local_adapter.list_openvpn_clients()),
                set(local_adapter.list_wireguard_clients()),
            )
        except Exception:
            logger.debug("DB migration: local node client scan failed", exc_info=True)
    for node in db.query(Node).filter(Node.is_local.is_(False)).all():
        api_key = get_api_key_plain(node)
        if not api_key:
            continue
        try:
            adapter = RemoteNodeAdapter(
                host=node.host,
                port=node.port,
                api_key=api_key,
                mtls_enabled=node_uses_tls(node),
                node_id=node.id,
            )
            clients[node.id] = (
                set(adapter.list_openvpn_clients()),
                set(adapter.list_wireguard_clients()),
            )
        except Exception:
            logger.debug("DB migration: skip node %s client scan", node.id, exc_info=True)
    return clients


def _migrate_access_policy_node_scope() -> None:
    """Add node_id to openvpn/wg access policy tables (per-node client policies).

    Legacy rows were one per client for the whole panel. They are placed on every node
    that actually lists the client (the policy is read per node, so the local-only
    default lost the blocks of remote-node clients); a client found nowhere stays on
    the local node.
    """
    inspector = inspect(engine)
    tables = ("openvpn_access_policy", "wg_access_policy")
    if not all(t in inspector.get_table_names() for t in tables):
        return
    if all("node_id" in {col["name"] for col in inspector.get_columns(t)} for t in tables):
        return

    from app.models import Node

    db = SessionLocal()
    try:
        local = db.query(Node).filter(Node.is_local.is_(True)).first()
        if not local:
            local = db.query(Node).order_by(Node.id).first()
        if not local:
            logger.warning("DB migration: skip access policy node scope — no nodes")
            return
        default_node_id = local.id
        node_clients = _scan_node_clients(db)

        def _policy_node_ids(
            table: str, client_name: str, names_by_node: dict[int, set[str]]
        ) -> tuple[list[int], bool]:
            lookup = (client_name or "").strip().lower() if table == "wg_access_policy" else (client_name or "")
            found = [node_id for node_id, names in names_by_node.items() if lookup in names]
            return (found, False) if found else ([default_node_id], True)

        def _recreate_policy_table(table: str, columns: str) -> None:
            columns_sql = (
                "node_id, client_name, is_temp_blocked, is_permanent_blocked,"
                " block_reason, block_started_at, block_days, block_until,"
                " traffic_limit_bytes, traffic_limit_period_days, updated_by, updated_at"
                + (", expires_at" if table == "wg_access_policy" else "")
            )
            params_sql = (
                ":node_id, :client_name, :is_temp_blocked, :is_permanent_blocked,"
                " :block_reason, :block_started_at, :block_days, :block_until,"
                " :traffic_limit_bytes, :traffic_limit_period_days, :updated_by, :updated_at"
                + (", :expires_at" if table == "wg_access_policy" else "")
            )
            with _migration_transaction() as conn:
                if "node_id" in _table_columns(conn, table):
                    return
                old_rows = conn.execute(text(f"SELECT {columns} FROM {table}")).mappings().all()
                conn.execute(text(f"DROP TABLE IF EXISTS {table}_new"))
                conn.execute(
                    text(
                        f"""
                        CREATE TABLE {table}_new (
                            id INTEGER NOT NULL PRIMARY KEY,
                            node_id INTEGER NOT NULL,
                            client_name VARCHAR(64) NOT NULL,
                            expires_at DATETIME,
                            is_temp_blocked BOOLEAN,
                            is_permanent_blocked BOOLEAN,
                            block_reason VARCHAR(32),
                            block_started_at DATETIME,
                            block_days INTEGER,
                            block_until DATETIME,
                            traffic_limit_bytes BIGINT,
                            traffic_limit_period_days INTEGER,
                            updated_by VARCHAR(64),
                            updated_at DATETIME,
                            FOREIGN KEY(node_id) REFERENCES nodes (id),
                            UNIQUE (node_id, client_name)
                        )
                        """
                        if table == "wg_access_policy"
                        else f"""
                        CREATE TABLE {table}_new (
                            id INTEGER NOT NULL PRIMARY KEY,
                            node_id INTEGER NOT NULL,
                            client_name VARCHAR(64) NOT NULL,
                            is_temp_blocked BOOLEAN,
                            is_permanent_blocked BOOLEAN,
                            block_reason VARCHAR(32),
                            block_started_at DATETIME,
                            block_days INTEGER,
                            block_until DATETIME,
                            traffic_limit_bytes BIGINT,
                            traffic_limit_period_days INTEGER,
                            updated_by VARCHAR(64),
                            updated_at DATETIME,
                            FOREIGN KEY(node_id) REFERENCES nodes (id),
                            UNIQUE (node_id, client_name)
                        )
                        """
                    )
                )
                first_insert = f"INSERT INTO {table}_new (id, {columns_sql}) VALUES (:id, {params_sql})"
                extra_insert = f"INSERT INTO {table}_new ({columns_sql}) VALUES ({params_sql})"
                wireguard = table == "wg_access_policy"
                names_by_node = {
                    node_id: (
                        {(name or "").strip().lower() for name in wireguard_names}
                        if wireguard
                        else set(openvpn_names)
                    )
                    for node_id, (openvpn_names, wireguard_names) in node_clients.items()
                }
                not_found = 0
                for row in old_rows:
                    target_ids, missing = _policy_node_ids(table, row["client_name"], names_by_node)
                    not_found += 1 if missing else 0
                    conn.execute(text(first_insert), {**dict(row), "node_id": target_ids[0]})
                    for extra_node_id in target_ids[1:]:
                        conn.execute(text(extra_insert), {**dict(row), "node_id": extra_node_id})
                conn.execute(text(f"DROP TABLE {table}"))
                conn.execute(text(f"ALTER TABLE {table}_new RENAME TO {table}"))
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_node_id ON {table} (node_id)"))
                conn.execute(
                    text(f"CREATE INDEX IF NOT EXISTS ix_{table}_client_name ON {table} (client_name)")
                )
            logger.info("DB migration: %s scoped by node_id (%d rows)", table, len(old_rows))
            if not_found:
                logger.info(
                    "DB migration: %s — %d policy rows kept on the local node (client not found on any node)",
                    table,
                    not_found,
                )

        _recreate_policy_table(
            "openvpn_access_policy",
            "id, client_name, is_temp_blocked, is_permanent_blocked, block_reason, "
            "block_started_at, block_days, block_until, traffic_limit_bytes, "
            "traffic_limit_period_days, updated_by, updated_at",
        )
        _recreate_policy_table(
            "wg_access_policy",
            "id, client_name, expires_at, is_temp_blocked, is_permanent_blocked, block_reason, "
            "block_started_at, block_days, block_until, traffic_limit_bytes, "
            "traffic_limit_period_days, updated_by, updated_at",
        )
    finally:
        db.close()


def _migrate_awg2_access_policy_table() -> None:
    inspector = inspect(engine)
    if "amneziawg2_access_policies" in inspector.get_table_names():
        cols = {col["name"] for col in inspector.get_columns("amneziawg2_access_policies")}
        if "access_until" not in cols:
            with _migration_transaction() as conn:
                conn.execute(text("ALTER TABLE amneziawg2_access_policies ADD COLUMN access_until DATETIME"))
            logger.info("DB migration: added amneziawg2_access_policies.access_until")
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE amneziawg2_access_policies (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    client_name VARCHAR(64) NOT NULL,
                    access_until DATETIME,
                    is_temp_blocked BOOLEAN,
                    is_permanent_blocked BOOLEAN,
                    block_reason VARCHAR(32),
                    block_started_at DATETIME,
                    block_days INTEGER,
                    block_until DATETIME,
                    traffic_limit_bytes BIGINT,
                    traffic_limit_period_days INTEGER,
                    updated_by VARCHAR(64),
                    updated_at DATETIME,
                    FOREIGN KEY(node_id) REFERENCES nodes (id),
                    UNIQUE (node_id, client_name)
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_amneziawg2_access_policies_node_id "
                "ON amneziawg2_access_policies (node_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_amneziawg2_access_policies_client_name "
                "ON amneziawg2_access_policies (client_name)"
            )
        )
    logger.info("DB migration: created amneziawg2_access_policies table")


def _migrate_unlock_codes_tables() -> None:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    if "unlock_codes" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE unlock_codes (
                        id INTEGER NOT NULL PRIMARY KEY,
                        code VARCHAR(32) NOT NULL,
                        grant_days INTEGER NOT NULL,
                        protocols TEXT NOT NULL DEFAULT '[]',
                        mode VARCHAR(8) NOT NULL,
                        max_redemptions INTEGER NOT NULL,
                        redemption_count INTEGER NOT NULL DEFAULT 0,
                        allowed_client_names TEXT NOT NULL DEFAULT '[]',
                        target_user_id INTEGER,
                        code_expires_at DATETIME,
                        created_by_user_id INTEGER,
                        created_at DATETIME,
                        revoked_at DATETIME,
                        CONSTRAINT uq_unlock_codes_code UNIQUE (code),
                        CONSTRAINT ck_unlock_codes_code_len CHECK (length(code) BETWEEN 8 AND 32),
                        CONSTRAINT ck_unlock_codes_mode CHECK (mode IN ('single', 'multi')),
                        FOREIGN KEY(created_by_user_id) REFERENCES users (id)
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_unlock_codes_code ON unlock_codes (code)"))
        logger.info("DB migration: created unlock_codes table")
    else:
        unlock_cols = {col["name"] for col in inspector.get_columns("unlock_codes")}
        if "redemption_count" not in unlock_cols:
            with _migration_transaction() as conn:
                conn.execute(
                    text(
                        "ALTER TABLE unlock_codes "
                        "ADD COLUMN redemption_count INTEGER NOT NULL DEFAULT 0"
                    )
                )
                if "unlock_code_redemptions" in tables:
                    conn.execute(
                        text(
                            """
                            UPDATE unlock_codes
                            SET redemption_count = (
                                SELECT COUNT(*)
                                FROM unlock_code_redemptions
                                WHERE unlock_code_redemptions.code_id = unlock_codes.id
                            )
                            """
                        )
                    )
            logger.info("DB migration: added unlock_codes.redemption_count")

        inspector = inspect(engine)
        unlock_cols = {col["name"] for col in inspector.get_columns("unlock_codes")}
        if "allowed_client_names" not in unlock_cols:
            with _migration_transaction() as conn:
                conn.execute(
                    text(
                        "ALTER TABLE unlock_codes "
                        "ADD COLUMN allowed_client_names TEXT NOT NULL DEFAULT '[]'"
                    )
                )
            logger.info("DB migration: added unlock_codes.allowed_client_names")

        inspector = inspect(engine)
        unlock_cols = {col["name"] for col in inspector.get_columns("unlock_codes")}
        if "target_user_id" not in unlock_cols:
            with _migration_transaction() as conn:
                conn.execute(text("ALTER TABLE unlock_codes ADD COLUMN target_user_id INTEGER"))
            logger.info("DB migration: added unlock_codes.target_user_id")

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    if "unlock_code_redemptions" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE unlock_code_redemptions (
                        id INTEGER NOT NULL PRIMARY KEY,
                        code_id INTEGER NOT NULL,
                        user_id INTEGER,
                        client_name VARCHAR(64) NOT NULL,
                        node_id INTEGER,
                        redeemed_at DATETIME,
                        FOREIGN KEY(code_id) REFERENCES unlock_codes (id) ON DELETE CASCADE,
                        FOREIGN KEY(user_id) REFERENCES users (id),
                        FOREIGN KEY(node_id) REFERENCES nodes (id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_code_id "
                    "ON unlock_code_redemptions (code_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_user_id "
                    "ON unlock_code_redemptions (user_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_client_name "
                    "ON unlock_code_redemptions (client_name)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_node_id "
                    "ON unlock_code_redemptions (node_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_unlock_code_redemptions_code_user "
                    "ON unlock_code_redemptions (code_id, user_id) "
                    "WHERE user_id IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_unlock_code_redemptions_code_client_node_orphan "
                    "ON unlock_code_redemptions (code_id, client_name, node_id) "
                    "WHERE user_id IS NULL"
                )
            )
        logger.info("DB migration: created unlock_code_redemptions table")
    else:
        _migrate_unlock_redemptions_user_scope()


def _unlock_redemptions_user_scope_ready(inspector) -> bool:
    cols = {col["name"] for col in inspector.get_columns("unlock_code_redemptions")}
    if "user_id" not in cols:
        return False
    index_names = {index.get("name") for index in inspector.get_indexes("unlock_code_redemptions")}
    if not {
        "uq_unlock_code_redemptions_code_user",
        "uq_unlock_code_redemptions_code_client_node_orphan",
    }.issubset(index_names):
        return False
    for constraint in inspector.get_unique_constraints("unlock_code_redemptions"):
        cols = set(constraint.get("column_names") or [])
        if cols == {"code_id", "client_name", "node_id"}:
            return False
        if constraint.get("name") == "uq_unlock_code_redemptions_code_client_node":
            return False
    return True


def _migrate_unlock_redemptions_user_scope() -> None:
    """Add user-scoped redemption audit and mixed uniqueness rules."""
    inspector = inspect(engine)
    if "unlock_code_redemptions" not in inspector.get_table_names():
        return
    if _unlock_redemptions_user_scope_ready(inspector):
        return

    from app.models import Node

    db = SessionLocal()
    try:
        fallback_node = db.query(Node).filter(Node.is_local.is_(True)).first()
        if fallback_node is None:
            fallback_node = db.query(Node).order_by(Node.id).first()
        fallback_node_id = fallback_node.id if fallback_node is not None else None
    finally:
        db.close()

    with _migration_transaction() as conn:
        if _unlock_redemptions_user_scope_ready(inspect(conn)):
            return
        cols = _table_columns(conn, "unlock_code_redemptions")
        conn.execute(text("DROP TABLE IF EXISTS unlock_code_redemptions_new"))
        if fallback_node_id is not None:
            conn.execute(
                text(
                    """
                    UPDATE unlock_code_redemptions
                    SET node_id = :node_id
                    WHERE node_id IS NULL
                    """
                ),
                {"node_id": fallback_node_id},
            )
        # Drop rows that still cannot satisfy NOT NULL node_id.
        conn.execute(text("DELETE FROM unlock_code_redemptions WHERE node_id IS NULL"))
        if "user_id" in cols:
            # Keep one row per (code_id, user_id) for user-scoped redeems and one per
            # (code_id, client_name, node_id) for orphan client redeems.
            conn.execute(
                text(
                    """
                    DELETE FROM unlock_code_redemptions
                    WHERE id NOT IN (
                        SELECT MIN(id)
                        FROM unlock_code_redemptions
                        WHERE user_id IS NOT NULL
                        GROUP BY code_id, user_id
                        UNION
                        SELECT MIN(id)
                        FROM unlock_code_redemptions
                        WHERE user_id IS NULL
                        GROUP BY code_id, client_name, node_id
                    )
                    """
                )
            )
        else:
            conn.execute(
                text(
                    """
                    DELETE FROM unlock_code_redemptions
                    WHERE id NOT IN (
                        SELECT MIN(id)
                        FROM unlock_code_redemptions
                        GROUP BY code_id, client_name, node_id
                    )
                    """
                )
            )
        conn.execute(
            text(
                """
                CREATE TABLE unlock_code_redemptions_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    code_id INTEGER NOT NULL,
                    user_id INTEGER,
                    client_name VARCHAR(64) NOT NULL,
                    node_id INTEGER NOT NULL,
                    redeemed_at DATETIME,
                    FOREIGN KEY(code_id) REFERENCES unlock_codes (id) ON DELETE CASCADE,
                    FOREIGN KEY(user_id) REFERENCES users (id),
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        if "user_id" in cols:
            conn.execute(
                text(
                    """
                    INSERT INTO unlock_code_redemptions_new (
                        id, code_id, user_id, client_name, node_id, redeemed_at
                    )
                    SELECT id, code_id, user_id, client_name, node_id, redeemed_at
                    FROM unlock_code_redemptions
                    """
                )
            )
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO unlock_code_redemptions_new (
                        id, code_id, user_id, client_name, node_id, redeemed_at
                    )
                    SELECT id, code_id, NULL, client_name, node_id, redeemed_at
                    FROM unlock_code_redemptions
                    """
                )
            )
        conn.execute(text("DROP TABLE unlock_code_redemptions"))
        conn.execute(text("ALTER TABLE unlock_code_redemptions_new RENAME TO unlock_code_redemptions"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_code_id "
                "ON unlock_code_redemptions (code_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_user_id "
                "ON unlock_code_redemptions (user_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_client_name "
                "ON unlock_code_redemptions (client_name)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_node_id "
                "ON unlock_code_redemptions (node_id)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_unlock_code_redemptions_code_user "
                "ON unlock_code_redemptions (code_id, user_id) "
                "WHERE user_id IS NOT NULL"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_unlock_code_redemptions_code_client_node_orphan "
                "ON unlock_code_redemptions (code_id, client_name, node_id) "
                "WHERE user_id IS NULL"
            )
        )
    logger.info("DB migration: unlock_code_redemptions user-scoped uniqueness enabled")


def _unlock_redemptions_node_nullable(inspector) -> bool:
    cols = {col["name"]: col for col in inspector.get_columns("unlock_code_redemptions")}
    node_col = cols.get("node_id")
    return node_col is not None and bool(node_col.get("nullable", True))


def _migrate_unlock_redemptions_nullable_node() -> None:
    """Let owner redemptions outlive the last node (node_id NULL)."""
    inspector = inspect(engine)
    if "unlock_code_redemptions" not in inspector.get_table_names():
        return
    if _unlock_redemptions_node_nullable(inspector):
        return

    with _migration_transaction() as conn:
        if _unlock_redemptions_node_nullable(inspect(conn)):
            return
        conn.execute(text("DROP TABLE IF EXISTS unlock_code_redemptions_new"))
        conn.execute(
            text(
                """
                CREATE TABLE unlock_code_redemptions_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    code_id INTEGER NOT NULL,
                    user_id INTEGER,
                    client_name VARCHAR(64) NOT NULL,
                    node_id INTEGER,
                    redeemed_at DATETIME,
                    FOREIGN KEY(code_id) REFERENCES unlock_codes (id) ON DELETE CASCADE,
                    FOREIGN KEY(user_id) REFERENCES users (id),
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO unlock_code_redemptions_new (
                    id, code_id, user_id, client_name, node_id, redeemed_at
                )
                SELECT id, code_id, user_id, client_name, node_id, redeemed_at
                FROM unlock_code_redemptions
                """
            )
        )
        conn.execute(text("DROP TABLE unlock_code_redemptions"))
        conn.execute(text("ALTER TABLE unlock_code_redemptions_new RENAME TO unlock_code_redemptions"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_code_id "
                "ON unlock_code_redemptions (code_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_user_id "
                "ON unlock_code_redemptions (user_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_client_name "
                "ON unlock_code_redemptions (client_name)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_unlock_code_redemptions_node_id "
                "ON unlock_code_redemptions (node_id)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_unlock_code_redemptions_code_user "
                "ON unlock_code_redemptions (code_id, user_id) "
                "WHERE user_id IS NOT NULL"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_unlock_code_redemptions_code_client_node_orphan "
                "ON unlock_code_redemptions (code_id, client_name, node_id) "
                "WHERE user_id IS NULL"
            )
        )
    logger.info("DB migration: unlock_code_redemptions.node_id nullable for owner-scoped redemptions")


def _migrate_node_resource_sample_table() -> None:
    inspector = inspect(engine)
    if "node_resource_sample" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE node_resource_sample (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    cpu_percent FLOAT DEFAULT 0,
                    memory_percent FLOAT DEFAULT 0,
                    memory_used_mb INTEGER DEFAULT 0,
                    memory_total_mb INTEGER DEFAULT 0,
                    disk_percent FLOAT DEFAULT 0,
                    load_1 FLOAT,
                    load_5 FLOAT,
                    load_15 FLOAT,
                    created_at DATETIME,
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_node_resource_sample_node_id ON node_resource_sample (node_id)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_node_resource_sample_created_at ON node_resource_sample (created_at)")
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_node_resource_sample_node_created "
                "ON node_resource_sample (node_id, created_at)"
            )
        )
    logger.info("DB migration: created node_resource_sample table")


def _migrate_connection_count_samples_table() -> None:
    inspector = inspect(engine)
    if "connection_count_samples" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE connection_count_samples (
                    id INTEGER NOT NULL PRIMARY KEY,
                    node_id INTEGER NOT NULL,
                    openvpn_count INTEGER DEFAULT 0,
                    wireguard_count INTEGER DEFAULT 0,
                    amneziawg2_count INTEGER DEFAULT 0,
                    created_at DATETIME,
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_connection_count_samples_node_id "
                "ON connection_count_samples (node_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_connection_count_samples_created_at "
                "ON connection_count_samples (created_at)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_connection_count_samples_node_created "
                "ON connection_count_samples (node_id, created_at)"
            )
        )
    logger.info("DB migration: created connection_count_samples table")


def _migrate_connection_count_samples_awg2_column() -> None:
    inspector = inspect(engine)
    if "connection_count_samples" not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns("connection_count_samples")}
    if "amneziawg2_count" in existing:
        return
    with _migration_transaction() as conn:
        conn.execute(text(
            "ALTER TABLE connection_count_samples ADD COLUMN amneziawg2_count INTEGER DEFAULT 0"
        ))
    logger.info("DB migration: added connection_count_samples.amneziawg2_count")


def _migrate_connection_count_samples_deduped_columns() -> None:
    inspector = inspect(engine)
    if "connection_count_samples" not in inspector.get_table_names():
        return
    existing = {c["name"] for c in inspector.get_columns("connection_count_samples")}
    additions = (
        ("openvpn_deduped_count", "INTEGER"),
        ("wireguard_deduped_count", "INTEGER"),
        ("amneziawg2_deduped_count", "INTEGER"),
    )
    missing = [(name, col_type) for name, col_type in additions if name not in existing]
    if not missing:
        return
    with _migration_transaction() as conn:
        for name, col_type in missing:
            conn.execute(
                text(f"ALTER TABLE connection_count_samples ADD COLUMN {name} {col_type}")
            )
    logger.info("DB migration: added connection_count_samples deduped columns")


def _migrate_active_web_session_table() -> None:
    inspector = inspect(engine)
    if "active_web_session" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE active_web_session (
                    id INTEGER NOT NULL PRIMARY KEY,
                    session_id VARCHAR(64) NOT NULL,
                    username VARCHAR(80) NOT NULL,
                    remote_addr VARCHAR(64),
                    user_agent VARCHAR(255),
                    created_at DATETIME,
                    last_seen_at DATETIME,
                    UNIQUE (session_id)
                )
                """
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_active_web_session_session_id ON active_web_session (session_id)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_active_web_session_username ON active_web_session (username)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_active_web_session_last_seen_at ON active_web_session (last_seen_at)")
        )
    logger.info("DB migration: created active_web_session table")


def _migrate_panel_resource_sample_source() -> None:
    """Tag panel resource rows by writer so host snapshots never mix with backend CPU."""
    inspector = inspect(engine)
    if "panel_resource_sample" not in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        columns = _table_columns(conn, "panel_resource_sample")
        if "source" in columns:
            return
        conn.execute(
            text(
                "ALTER TABLE panel_resource_sample ADD COLUMN source VARCHAR(32) "
                "NOT NULL DEFAULT 'panel_full'"
            )
        )
        conn.execute(
            text(
                "UPDATE panel_resource_sample SET source = 'host_snapshot' "
                "WHERE COALESCE(backend_memory_mb, 0) = 0 "
                "AND COALESCE(backend_workers, 0) = 0 "
                "AND COALESCE(total_panel_memory_mb, 0) = 0 "
                "AND (COALESCE(host_cpu_percent, 0) <> 0 OR COALESCE(host_memory_percent, 0) <> 0)"
            )
        )
        logger.info("DB migration: added panel_resource_sample.source")


def _migrate_panel_resource_sample_table() -> None:
    inspector = inspect(engine)
    if "panel_resource_sample" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE panel_resource_sample (
                    id INTEGER NOT NULL PRIMARY KEY,
                    backend_cpu_percent FLOAT DEFAULT 0,
                    backend_memory_mb INTEGER DEFAULT 0,
                    backend_workers INTEGER DEFAULT 0,
                    nginx_memory_mb INTEGER,
                    total_panel_memory_mb INTEGER DEFAULT 0,
                    created_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_panel_resource_sample_created_at "
                "ON panel_resource_sample (created_at)"
            )
        )
    logger.info("DB migration: created panel_resource_sample table")


def _migrate_stage2_admin_productivity() -> None:
    """Stage 2: config tags, client templates, active_web_session.revoked_at."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    if "config_tags" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE config_tags (
                        id INTEGER NOT NULL PRIMARY KEY,
                        node_id INTEGER NOT NULL,
                        name VARCHAR(64) NOT NULL,
                        color VARCHAR(16),
                        created_at DATETIME,
                        UNIQUE (node_id, name),
                        FOREIGN KEY(node_id) REFERENCES nodes (id)
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_config_tags_node_id ON config_tags (node_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_config_tags_name ON config_tags (name)"))
        logger.info("DB migration: created config_tags table")

    if "vpn_config_tag_links" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE vpn_config_tag_links (
                        id INTEGER NOT NULL PRIMARY KEY,
                        vpn_config_id INTEGER NOT NULL,
                        tag_id INTEGER NOT NULL,
                        UNIQUE (vpn_config_id, tag_id),
                        FOREIGN KEY(vpn_config_id) REFERENCES vpn_configs (id) ON DELETE CASCADE,
                        FOREIGN KEY(tag_id) REFERENCES config_tags (id) ON DELETE CASCADE
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_vpn_config_tag_links_vpn_config_id "
                    "ON vpn_config_tag_links (vpn_config_id)"
                )
            )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_vpn_config_tag_links_tag_id ON vpn_config_tag_links (tag_id)")
            )
        logger.info("DB migration: created vpn_config_tag_links table")

    if "client_templates" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE client_templates (
                        id INTEGER NOT NULL PRIMARY KEY,
                        node_id INTEGER NOT NULL,
                        name VARCHAR(64) NOT NULL,
                        vpn_type VARCHAR(16) NOT NULL,
                        cert_expire_days INTEGER,
                        traffic_limit_value FLOAT,
                        traffic_limit_unit VARCHAR(8),
                        traffic_limit_period_days INTEGER,
                        description_template VARCHAR(255),
                        sort_order INTEGER DEFAULT 0,
                        is_builtin INTEGER DEFAULT 0,
                        created_at DATETIME,
                        UNIQUE (node_id, name),
                        FOREIGN KEY(node_id) REFERENCES nodes (id)
                    )
                    """
                )
            )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_client_templates_node_id ON client_templates (node_id)")
            )
        logger.info("DB migration: created client_templates table")

    inspector = inspect(engine)
    if "active_web_session" in inspector.get_table_names():
        cols = {col["name"] for col in inspector.get_columns("active_web_session")}
        if "revoked_at" not in cols:
            with _migration_transaction() as conn:
                conn.execute(text("ALTER TABLE active_web_session ADD COLUMN revoked_at DATETIME"))
            logger.info("DB migration: added active_web_session.revoked_at")


def _migrate_user_reminder_logs_table() -> None:
    inspector = inspect(engine)
    if "user_reminder_logs" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE user_reminder_logs (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    reminder_type VARCHAR(32) NOT NULL,
                    dedup_key VARCHAR(128) NOT NULL,
                    sent_at DATETIME,
                    UNIQUE (user_id, reminder_type, dedup_key),
                    FOREIGN KEY(user_id) REFERENCES users (id)
                )
                """
            )
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_user_reminder_logs_user_id ON user_reminder_logs (user_id)")
        )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_user_reminder_logs_sent_at ON user_reminder_logs (sent_at)")
        )
    logger.info("DB migration: created user_reminder_logs table")


def _migrate_node_sync_groups_table() -> None:
    inspector = inspect(engine)
    if "node_sync_groups" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE node_sync_groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name VARCHAR(128) NOT NULL,
                    shared_domain VARCHAR(255) NOT NULL,
                    shared_domain_wireguard VARCHAR(255),
                    primary_node_id INTEGER NOT NULL REFERENCES nodes(id),
                    replica_node_ids TEXT NOT NULL DEFAULT '[]',
                    sync_mode VARCHAR(32) NOT NULL DEFAULT 'manual_full',
                    sync_status VARCHAR(20) NOT NULL DEFAULT 'unknown',
                    last_sync_at DATETIME,
                    last_verify_at DATETIME,
                    last_sync_task_id VARCHAR(32),
                    last_sync_error TEXT,
                    last_verify_result TEXT,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX ix_node_sync_groups_primary ON node_sync_groups(primary_node_id)"))
        logger.info("DB migration: created node_sync_groups table")


def _migrate_node_sync_groups_wireguard_domain() -> None:
    """Separate WireGuard/AmneziaWG shared domain (like AntiZapret OPENVPN_HOST / WIREGUARD_HOST)."""
    inspector = inspect(engine)
    if "node_sync_groups" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("node_sync_groups")}
    if "shared_domain_wireguard" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE node_sync_groups ADD COLUMN shared_domain_wireguard VARCHAR(255)"))
        # Existing groups used one domain for both protocols — keep that behaviour.
        conn.execute(
            text(
                "UPDATE node_sync_groups SET shared_domain_wireguard = shared_domain "
                "WHERE shared_domain_wireguard IS NULL OR shared_domain_wireguard = ''"
            )
        )
        logger.info("DB migration: added node_sync_groups.shared_domain_wireguard")


def _migrate_node_sync_groups_sync_mode() -> None:
    """Keep only the two real sync modes: `auto`; everything else falls back to `manual_full`."""
    inspector = inspect(engine)
    if "node_sync_groups" not in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        result = conn.execute(
            text(
                """
                UPDATE node_sync_groups
                SET sync_mode = CASE
                    WHEN lower(trim(COALESCE(sync_mode, ''))) = 'auto' THEN 'auto'
                    ELSE 'manual_full'
                END
                WHERE sync_mode IS NULL OR sync_mode NOT IN ('auto', 'manual_full')
                """
            )
        )
        if result.rowcount:
            logger.info(
                "DB migration: normalized node_sync_groups.sync_mode (%s rows)", result.rowcount
            )


def _migrate_node_sync_groups_awaiting_first_sync() -> None:
    """Groups that never had a full sync must not get the primary's keys by a side operation."""
    with _migration_transaction() as conn:
        columns = _table_columns(conn, "node_sync_groups")
        if not columns or "awaiting_first_sync" in columns:
            return
        conn.execute(text("ALTER TABLE node_sync_groups ADD COLUMN awaiting_first_sync BOOLEAN NOT NULL DEFAULT 0"))
        conn.execute(text("UPDATE node_sync_groups SET awaiting_first_sync = 1 WHERE last_sync_at IS NULL"))
        logger.info("DB migration: added node_sync_groups.awaiting_first_sync")


def _migrate_vpn_configs_ha_links() -> None:
    inspector = inspect(engine)
    if "vpn_configs" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("vpn_configs")}
    with _migration_transaction() as conn:
        if "sync_group_id" not in cols:
            conn.execute(
                text("ALTER TABLE vpn_configs ADD COLUMN sync_group_id INTEGER REFERENCES node_sync_groups(id)")
            )
            logger.info("DB migration: added vpn_configs.sync_group_id")
        if "ha_primary_config_id" not in cols:
            conn.execute(
                text(
                    "ALTER TABLE vpn_configs ADD COLUMN ha_primary_config_id INTEGER REFERENCES vpn_configs(id)"
                )
            )
            logger.info("DB migration: added vpn_configs.ha_primary_config_id")


def _migrate_webhook_delivery_table() -> None:
    inspector = inspect(engine)
    if "webhook_delivery" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE webhook_delivery (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_action VARCHAR(64) NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    url VARCHAR(512) NOT NULL,
                    destination_type VARCHAR(16) NOT NULL DEFAULT 'http',
                    status VARCHAR(20) NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_status_code INTEGER,
                    last_error TEXT,
                    next_retry_at DATETIME,
                    created_at DATETIME NOT NULL,
                    delivered_at DATETIME
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX ix_webhook_delivery_event_action ON webhook_delivery (event_action)"))
        conn.execute(text("CREATE INDEX ix_webhook_delivery_status ON webhook_delivery (status)"))
        conn.execute(text("CREATE INDEX ix_webhook_delivery_next_retry_at ON webhook_delivery (next_retry_at)"))
        conn.execute(text("CREATE INDEX ix_webhook_delivery_created_at ON webhook_delivery (created_at)"))
        logger.info("DB migration: created webhook_delivery table")


def _migrate_webauthn_credentials_table() -> None:
    inspector = inspect(engine)
    if "webauthn_credentials" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE webauthn_credentials (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    credential_id VARCHAR(512) NOT NULL,
                    public_key TEXT NOT NULL,
                    sign_count INTEGER NOT NULL DEFAULT 0,
                    transports TEXT,
                    aaguid VARCHAR(64),
                    nickname VARCHAR(128) NOT NULL DEFAULT 'Passkey',
                    created_at DATETIME NOT NULL,
                    last_used_at DATETIME,
                    CONSTRAINT uq_webauthn_credential_id UNIQUE (credential_id)
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX ix_webauthn_credentials_user_id ON webauthn_credentials (user_id)"))
        conn.execute(
            text("CREATE INDEX ix_webauthn_credentials_credential_id ON webauthn_credentials (credential_id)")
        )
        logger.info("DB migration: created webauthn_credentials table")


def _migrate_webhook_delivery_destination_type() -> None:
    inspector = inspect(engine)
    if "webhook_delivery" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("webhook_delivery")}
    if "destination_type" in existing:
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "ALTER TABLE webhook_delivery ADD COLUMN destination_type VARCHAR(16) NOT NULL DEFAULT 'http'"
            )
        )
        conn.execute(text("CREATE INDEX ix_webhook_delivery_destination_type ON webhook_delivery (destination_type)"))
        logger.info("DB migration: added webhook_delivery.destination_type")


def _migrate_alert_rules_table() -> None:
    inspector = inspect(engine)
    if "alert_rules" in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE alert_rules (
                    id INTEGER NOT NULL PRIMARY KEY,
                    name VARCHAR(128) NOT NULL,
                    metric VARCHAR(64) NOT NULL,
                    operator VARCHAR(8) NOT NULL DEFAULT 'gt',
                    threshold FLOAT NOT NULL,
                    node_id INTEGER,
                    cooldown_minutes INTEGER NOT NULL DEFAULT 30,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_triggered_at DATETIME,
                    created_at DATETIME,
                    updated_at DATETIME,
                    FOREIGN KEY(node_id) REFERENCES nodes (id)
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_alert_rules_node_id ON alert_rules (node_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_alert_rules_enabled ON alert_rules (enabled)"))
    logger.info("DB migration: created alert_rules table")


def _migrate_openvpn_buffer_guard_tables() -> None:
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    created: list[str] = []
    with _migration_transaction() as conn:
        if "openvpn_buffer_guard_settings" not in table_names:
            conn.execute(
                text(
                    """
                    CREATE TABLE openvpn_buffer_guard_settings (
                        id INTEGER NOT NULL PRIMARY KEY,
                        node_id INTEGER NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 0,
                        mode VARCHAR(32) NOT NULL DEFAULT 'notify',
                        threshold_count INTEGER NOT NULL DEFAULT 40,
                        window_seconds INTEGER NOT NULL DEFAULT 60,
                        escalate_after_seconds INTEGER NOT NULL DEFAULT 30,
                        cooldown_minutes INTEGER NOT NULL DEFAULT 15,
                        temp_ban_minutes INTEGER NOT NULL DEFAULT 60,
                        watch_units_json TEXT NOT NULL DEFAULT '["antizapret-udp","vpn-udp"]',
                        updated_at DATETIME,
                        UNIQUE (node_id),
                        FOREIGN KEY(node_id) REFERENCES nodes (id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_openvpn_buffer_guard_settings_node_id "
                    "ON openvpn_buffer_guard_settings (node_id)"
                )
            )
            created.append("openvpn_buffer_guard_settings")
        if "openvpn_buffer_guard_events" not in table_names:
            conn.execute(
                text(
                    """
                    CREATE TABLE openvpn_buffer_guard_events (
                        id INTEGER NOT NULL PRIMARY KEY,
                        node_id INTEGER NOT NULL,
                        created_at DATETIME,
                        unit VARCHAR(64) NOT NULL,
                        common_name VARCHAR(128),
                        real_address VARCHAR(128),
                        error_count INTEGER NOT NULL DEFAULT 0,
                        window_seconds INTEGER NOT NULL DEFAULT 60,
                        mode VARCHAR(32) NOT NULL,
                        actions_json TEXT NOT NULL DEFAULT '[]',
                        result VARCHAR(32) NOT NULL DEFAULT 'failed',
                        detail TEXT,
                        manual INTEGER NOT NULL DEFAULT 0,
                        ban_expires_at DATETIME,
                        FOREIGN KEY(node_id) REFERENCES nodes (id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_openvpn_buffer_guard_events_node_id "
                    "ON openvpn_buffer_guard_events (node_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_openvpn_buffer_guard_events_created_at "
                    "ON openvpn_buffer_guard_events (created_at)"
                )
            )
            created.append("openvpn_buffer_guard_events")
    if created:
        logger.info("DB migration: created %s", ", ".join(created))


_PERF_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("wg_access_policy", "ix_wg_access_policy_expires_at", ("expires_at",)),
    ("openvpn_access_policy", "ix_openvpn_access_policy_access_until", ("access_until",)),
    ("amneziawg2_access_policies", "ix_amneziawg2_access_policies_access_until", ("access_until",)),
    ("openvpn_buffer_guard_events", "ix_openvpn_buffer_guard_events_ban_expires_at", ("ban_expires_at",)),
    ("vpn_configs", "ix_vpn_configs_owner_active", ("owner_id", "ha_primary_config_id")),
    ("unlock_codes", "ix_unlock_codes_target_user_id", ("target_user_id",)),
    ("client_portal_tokens", "ix_client_portal_tokens_created_by_user_id", ("created_by_user_id",)),
    ("user_portal_tokens", "ix_user_portal_tokens_created_by_user_id", ("created_by_user_id",)),
    ("user_access_requests", "ix_user_access_requests_reviewed_by_id", ("reviewed_by_id",)),
    ("user_messages", "ix_user_messages_admin_id", ("admin_id",)),
    ("telegram_request_bans", "ix_telegram_request_bans_banned_by_id", ("banned_by_id",)),
)


def _migrate_perf_indexes() -> None:
    """Индексы под горячие фильтры и внешние ключи пользователей.

    `create_all` не добавляет индексы к уже существующим таблицам, поэтому старые
    БД доводим здесь. Без них воркеры сроков и банов каждую минуту сканируют
    таблицы целиком, а квота конфигов — всю `vpn_configs`. Вызывать после
    пересозданий таблиц и добавления колонок: индекс не создаётся на отсутствующей
    колонке и теряется при пересборке таблицы.
    """
    tables = set(inspect(engine).get_table_names())
    with _migration_transaction() as conn:
        for table, index, columns in _PERF_INDEXES:
            if table not in tables:
                continue
            existing = {row[1] for row in conn.exec_driver_sql(f'PRAGMA index_list("{table}")')}
            if index in existing:
                continue
            if set(columns) - _table_columns(conn, table):
                continue
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS {index} ON {table} ({', '.join(columns)})"))
            logger.info("DB migration: created %s index", index)


def migrate_factory_buffer_guard_thresholds(conn) -> int:
    from app.services.openvpn_buffer_guard import recommended_threshold

    rows = conn.execute(
        text(
            "SELECT id, mode FROM openvpn_buffer_guard_settings "
            "WHERE threshold_count = 500 AND window_seconds = 60"
        )
    ).fetchall()
    updated = 0
    for row_id, mode in rows:
        new_thr = recommended_threshold(mode)
        conn.execute(
            text(
                "UPDATE openvpn_buffer_guard_settings "
                "SET threshold_count = :thr WHERE id = :id"
            ),
            {"thr": new_thr, "id": row_id},
        )
        updated += 1
    return updated


_BUFFER_GUARD_THRESHOLDS_MARKER = "migration_openvpn_buffer_guard_factory_thresholds_done"


def _migrate_openvpn_buffer_guard_factory_thresholds() -> None:
    """One-shot: 500/60 was the old factory default; later the admin may pick it on purpose."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "openvpn_buffer_guard_settings" not in tables or "app_settings" not in tables:
        return
    with _migration_transaction() as conn:
        if conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _BUFFER_GUARD_THRESHOLDS_MARKER},
        ).scalar():
            return
        updated = migrate_factory_buffer_guard_thresholds(conn)
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _BUFFER_GUARD_THRESHOLDS_MARKER},
        )
    if updated:
        logger.info(
            "DB migration: openvpn_buffer_guard factory thresholds updated rows=%s",
            updated,
        )


def _migrate_user_traffic_sample_node_created_index() -> None:
    inspector = inspect(engine)
    if "user_traffic_sample" not in inspector.get_table_names():
        return
    existing = {idx["name"] for idx in inspector.get_indexes("user_traffic_sample")}
    if "ix_user_traffic_sample_node_created" in existing:
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_traffic_sample_node_created "
                "ON user_traffic_sample (node_id, created_at)"
            )
        )
    logger.info("DB migration: created ix_user_traffic_sample_node_created index")


def _migrate_node_resource_sample_node_created_index() -> None:
    if "node_resource_sample" not in inspect(engine).get_table_names():
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_node_resource_sample_node_created "
                "ON node_resource_sample (node_id, created_at)"
            )
        )


def _migrate_refresh_tokens_family_index() -> None:
    with _migration_transaction() as conn:
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_refresh_tokens_family_id ON refresh_tokens (family_id)")
        )


def migrate_traffic_session_state_node_scoped_key(conn) -> bool:
    """HA replicas share WireGuard peers, so session_key is unique per node, not globally."""
    conn_inspector = inspect(conn)
    if "traffic_session_state" not in conn_inspector.get_table_names():
        return False
    indexes = {idx["name"]: idx for idx in conn_inspector.get_indexes("traffic_session_state")}
    if "uq_traffic_session_state_node_session" in indexes:
        return False
    legacy = indexes.get("ix_traffic_session_state_session_key")
    if legacy and legacy.get("unique"):
        conn.execute(text("DROP INDEX ix_traffic_session_state_session_key"))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_traffic_session_state_session_key "
            "ON traffic_session_state (session_key)"
        )
    )
    conn.execute(
        text(
            "CREATE UNIQUE INDEX uq_traffic_session_state_node_session "
            "ON traffic_session_state (node_id, session_key)"
        )
    )
    return True


def _migrate_traffic_session_state_node_scoped_key() -> None:
    with _migration_transaction() as conn:
        migrated = migrate_traffic_session_state_node_scoped_key(conn)
    if migrated:
        logger.info("DB migration: traffic_session_state session_key is now unique per node")


def _migrate_traffic_session_state_active_index() -> None:
    """Collector reads active sessions every minute; finished history must not be scanned for that."""
    with _migration_transaction() as conn:
        if "traffic_session_state" not in inspect(conn).get_table_names():
            return
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_traffic_session_state_node_active "
                "ON traffic_session_state (node_id) WHERE is_active = 1"
            )
        )


def _migrate_user_traffic_sample_node_client_index() -> None:
    """Traffic overview sums a 30d window per client without sorting every sample."""
    with _migration_transaction() as conn:
        if "user_traffic_sample" not in inspect(conn).get_table_names():
            return
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_traffic_sample_node_client_created "
                "ON user_traffic_sample "
                "(node_id, common_name, protocol_type, created_at, delta_received, delta_sent)"
            )
        )


def _migrate_user_traffic_sample_drop_name_indexes() -> None:
    """Every sum by client name also names the nodes, so the (node_id, common_name, ...) index serves it."""
    with _migration_transaction() as conn:
        if "user_traffic_sample" not in inspect(conn).get_table_names():
            return
        conn.execute(text("DROP INDEX IF EXISTS ix_user_traffic_sample_name_created"))
        conn.execute(text("DROP INDEX IF EXISTS ix_user_traffic_sample_common_name"))


def _migrate_client_portal_tokens_active_unique() -> None:
    """One active (revoked_at IS NULL) portal token per (node_id, client_name)."""
    inspector = inspect(engine)
    if "client_portal_tokens" not in inspector.get_table_names():
        return
    index_names = {idx.get("name") for idx in inspector.get_indexes("client_portal_tokens")}
    if "uq_client_portal_tokens_active_node_client" in index_names:
        return

    with _migration_transaction() as conn:
        # Keep newest active row per client; revoke older duplicates.
        conn.execute(
            text(
                """
                UPDATE client_portal_tokens
                SET revoked_at = CURRENT_TIMESTAMP
                WHERE revoked_at IS NULL
                  AND id NOT IN (
                    SELECT MAX(id)
                    FROM client_portal_tokens
                    WHERE revoked_at IS NULL
                    GROUP BY node_id, client_name
                  )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE UNIQUE INDEX uq_client_portal_tokens_active_node_client
                ON client_portal_tokens (node_id, client_name)
                WHERE revoked_at IS NULL
                """
            )
        )
    logger.info("DB migration: unique active client_portal_tokens per node+client")


_PORTAL_LINK_CREATOR_CLEANUP_MARKER = "migration_client_portal_links_creator_cleanup_done"


def _migrate_revoke_unmanaged_client_portal_links() -> None:
    """One-shot: links issued under view-only access lose meaning once only owners and admins manage them.

    Links without a creator stay: an admin's links survive the admin's deletion.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if not {"client_portal_tokens", "users", "vpn_configs", "app_settings"} <= tables:
        return
    with _migration_transaction() as conn:
        if conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _PORTAL_LINK_CREATOR_CLEANUP_MARKER},
        ).scalar():
            return
        revoked = conn.execute(
            text(
                """
                UPDATE client_portal_tokens
                SET revoked_at = CURRENT_TIMESTAMP
                WHERE revoked_at IS NULL
                  AND created_by_user_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1
                    FROM vpn_configs vc
                    JOIN users u ON u.id = client_portal_tokens.created_by_user_id
                    WHERE vc.node_id = client_portal_tokens.node_id
                      AND vc.client_name = client_portal_tokens.client_name
                      AND vc.ha_primary_config_id IS NULL
                      AND (u.role = 'admin' OR vc.owner_id = u.id)
                  )
                """
            )
        ).rowcount
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _PORTAL_LINK_CREATOR_CLEANUP_MARKER},
        )
    if revoked:
        logger.info("DB migration: revoked client portal links without manage rights rows=%s", revoked)


_USER_PORTAL_EXPIRED_LINKS_MARKER = "migration_user_portal_expired_links_revoked_done"


def _migrate_revoke_expired_user_portal_links() -> None:
    """One-shot: subscriber links lost their term, so the ones already past it must not open again."""
    if not {"user_portal_tokens", "app_settings"} <= set(inspect(engine).get_table_names()):
        return
    from app.services.portal_link_settings import get_portal_link_ttl_days

    with Session(bind=engine) as session:
        ttl_days = get_portal_link_ttl_days(session)
    with _migration_transaction() as conn:
        if conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _USER_PORTAL_EXPIRED_LINKS_MARKER},
        ).scalar():
            return
        revoked = 0
        if ttl_days > 0:
            revoked = conn.execute(
                text(
                    """
                    UPDATE user_portal_tokens
                    SET revoked_at = CURRENT_TIMESTAMP
                    WHERE revoked_at IS NULL AND created_at <= datetime('now', :term)
                    """
                ),
                {"term": f"-{ttl_days} days"},
            ).rowcount
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _USER_PORTAL_EXPIRED_LINKS_MARKER},
        )
    if revoked:
        logger.info("DB migration: revoked expired user portal links rows=%s", revoked)


def _migrate_user_portal_tokens_table() -> None:
    """Create user_portal_tokens and enforce one active token per user."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "user_portal_tokens" not in tables:
        with _migration_transaction() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE user_portal_tokens (
                        id INTEGER NOT NULL PRIMARY KEY,
                        token VARCHAR(64) NOT NULL,
                        user_id INTEGER NOT NULL,
                        created_by_user_id INTEGER,
                        created_at DATETIME,
                        revoked_at DATETIME,
                        CONSTRAINT uq_user_portal_token UNIQUE (token),
                        FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
                        FOREIGN KEY(created_by_user_id) REFERENCES users (id)
                    )
                    """
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_portal_tokens_token ON user_portal_tokens (token)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_portal_tokens_user_id ON user_portal_tokens (user_id)"))
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_user_portal_tokens_active_user
                    ON user_portal_tokens (user_id)
                    WHERE revoked_at IS NULL
                    """
                )
            )
        logger.info("DB migration: created user_portal_tokens table")
        return

    index_names = {idx.get("name") for idx in inspector.get_indexes("user_portal_tokens")}
    if "uq_user_portal_tokens_active_user" in index_names:
        return

    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                UPDATE user_portal_tokens
                SET revoked_at = CURRENT_TIMESTAMP
                WHERE revoked_at IS NULL
                  AND id NOT IN (
                    SELECT MAX(id)
                    FROM user_portal_tokens
                    WHERE revoked_at IS NULL
                    GROUP BY user_id
                  )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE UNIQUE INDEX uq_user_portal_tokens_active_user
                ON user_portal_tokens (user_id)
                WHERE revoked_at IS NULL
                """
            )
        )
    logger.info("DB migration: unique active user_portal_tokens per user")


def run_db_migrations() -> None:
    """Lightweight SQLite migrations for columns added after initial deploy."""
    with migrations_lock():
        _run_db_migrations()


def _migrate_nodes_columns() -> None:
    """Bring nodes up to the model: later migrations load Node via the ORM, which selects every mapped column."""
    inspector = inspect(engine)
    if "nodes" in inspector.get_table_names():
        existing = {col["name"] for col in inspector.get_columns("nodes")}
        if "api_key_rotated_at" not in existing:
            with _migration_transaction() as conn:
                conn.execute(text("ALTER TABLE nodes ADD COLUMN api_key_rotated_at DATETIME"))
            logger.info("DB migration: added nodes.api_key_rotated_at")
    _migrate_nodes_mtls_enabled()
    _migrate_nodes_transport()
    _migrate_nodes_ssh_fields()
    _migrate_nodes_openvpn_remote_hosts()
    _migrate_nodes_wireguard_use_first_remote()
    _migrate_nodes_openvpn_multihome()
    _migrate_nodes_openvpn_restart_pending()
    _migrate_nodes_openvpn_tuning_intent()
    _migrate_nodes_proxy_fields()
    _migrate_nodes_portal_label()
    _migrate_nodes_api_key_pending()
    _migrate_nodes_client_templates_seeded()


def _run_db_migrations() -> None:
    _migrate_nodes_columns()
    _migrate_admin_panel_notification_states()
    _migrate_users_bell_notify_categories()
    _migrate_user_access_requests_cooldown_waived()
    _migrate_alert_rules_table()
    _migrate_openvpn_buffer_guard_tables()
    _migrate_openvpn_buffer_guard_factory_thresholds()
    _migrate_node_sync_groups_table()
    _migrate_node_sync_groups_wireguard_domain()
    _migrate_node_sync_groups_sync_mode()
    _migrate_node_sync_groups_awaiting_first_sync()
    _migrate_vpn_configs_ha_links()
    _migrate_vpn_configs_node_scope()
    _migrate_access_policy_node_scope()
    _migrate_awg2_access_policy_table()
    _migrate_unlock_codes_tables()
    _migrate_unlock_redemptions_nullable_node()
    _migrate_client_portal_tokens_active_unique()
    _migrate_user_portal_tokens_table()
    _migrate_node_resource_sample_table()
    _migrate_connection_count_samples_table()
    _migrate_connection_count_samples_awg2_column()
    _migrate_connection_count_samples_deduped_columns()
    _migrate_panel_resource_sample_table()
    _migrate_active_web_session_table()
    _migrate_stage2_admin_productivity()
    _migrate_user_reminder_logs_table()
    _migrate_webhook_delivery_table()
    _migrate_webauthn_credentials_table()
    _migrate_webhook_delivery_destination_type()
    _migrate_user_traffic_sample_node_created_index()
    _migrate_node_resource_sample_node_created_index()
    _migrate_traffic_session_state_node_scoped_key()
    _migrate_traffic_session_state_active_index()
    _migrate_user_traffic_sample_node_client_index()
    _migrate_user_traffic_sample_drop_name_indexes()
    _migrate_drop_qr_download_tables()
    inspector = inspect(engine)
    migrations = {
        "wg_access_policy": [
            ("traffic_limit_bytes", "BIGINT"),
            ("traffic_limit_period_days", "INTEGER"),
            ("runtime_pending", "BOOLEAN DEFAULT 0"),
        ],
        "amneziawg2_access_policies": [
            ("access_until", "DATETIME"),
            ("traffic_limit_bytes", "BIGINT"),
            ("traffic_limit_period_days", "INTEGER"),
            ("runtime_pending", "BOOLEAN DEFAULT 0"),
        ],
        "openvpn_access_policy": [
            ("access_until", "DATETIME"),
            ("cooldown_until", "DATETIME"),
            ("traffic_limit_bytes", "BIGINT"),
            ("traffic_limit_period_days", "INTEGER"),
        ],
        "panel_resource_sample": [
            ("watchdog_memory_mb", "INTEGER"),
            ("frontend_dev_memory_mb", "INTEGER"),
            ("host_cpu_percent", "FLOAT DEFAULT 0"),
            ("host_memory_percent", "FLOAT DEFAULT 0"),
            ("host_memory_used_mb", "INTEGER DEFAULT 0"),
            ("host_memory_total_mb", "INTEGER DEFAULT 0"),
            ("host_disk_percent", "FLOAT DEFAULT 0"),
            ("host_load_1", "FLOAT"),
            ("local_node_memory_mb", "INTEGER DEFAULT 0"),
            ("total_stack_memory_mb", "INTEGER DEFAULT 0"),
            ("local_vpn_core_memory_mb", "INTEGER DEFAULT 0"),
            ("legacy_antizapret_memory_mb", "INTEGER DEFAULT 0"),
            ("node_agent_memory_mb", "INTEGER DEFAULT 0"),
            ("managed_vpn_memory_mb", "INTEGER DEFAULT 0"),
        ],
        "vpn_configs": [
            ("device", "VARCHAR(32)"),
            ("os", "VARCHAR(32)"),
            ("cert_expires_at", "DATETIME"),
            ("expires_at", "DATETIME"),
        ],
        "background_task": [
            ("owner", "VARCHAR(64)"),
        ],
        "alert_rules": [
            ("active_since", "DATETIME"),
            ("resolved_at", "DATETIME"),
        ],
        "server_reboot_requests": [
            ("owner", "VARCHAR(64)"),
        ],
        "refresh_tokens": [
            ("family_id", "VARCHAR(32)"),
            ("revoked_at", "DATETIME"),
            ("revoke_reason", "VARCHAR(16)"),
        ],
        "users": [
            ("totp_secret_encrypted", "VARCHAR(512)"),
            ("totp_enabled", "INTEGER DEFAULT 0"),
            ("totp_backup_codes_encrypted", "VARCHAR(1024)"),
            ("telegram_id", "VARCHAR(32)"),
            ("tg_notify_events", "TEXT"),
            ("config_quota", "INTEGER"),
            ("can_create_configs", "INTEGER DEFAULT 1"),
            ("can_manage_configs", "INTEGER DEFAULT 0"),
            ("visible_vpn_profiles", "TEXT"),
            ("timezone", "VARCHAR(64) DEFAULT ''"),
            ("last_client_timezone", "VARCHAR(64) DEFAULT ''"),
            ("noc_daily_time", "VARCHAR(5) DEFAULT ''"),
            ("noc_weekly_dow", "VARCHAR(1) DEFAULT ''"),
            ("noc_weekly_time", "VARCHAR(5) DEFAULT ''"),
            ("access_until", "DATETIME"),
            ("token_version", "INTEGER DEFAULT 0"),
        ],
    }
    with _migration_transaction() as conn:
        for table, columns in migrations.items():
            if table not in inspector.get_table_names():
                continue
            existing = {col["name"] for col in inspector.get_columns(table)}
            for name, col_type in columns:
                if name in existing:
                    continue
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}"))
                logger.info("DB migration: added %s.%s", table, name)
    if "refresh_tokens" in inspector.get_table_names():
        _migrate_refresh_tokens_family_index()
    _migrate_panel_resource_sample_source()

    _migrate_user_config_access_table()
    _migrate_viewer_role_to_user()
    _migrate_user_telegram_backfill()
    _migrate_revoke_ambiguous_client_portal_links()
    _migrate_user_totp_last_used_step()
    _migrate_user_access_until_backfill()
    _migrate_users_provisioning()
    _migrate_user_provisioning_stage2()
    _migrate_admin_panel_notification_state_updated_at()
    _migrate_admin_panel_notifications_autoincrement()
    _migrate_admin_panel_notification_event_mappings()
    _migrate_users_stage3()
    _migrate_users_commercial()
    _migrate_users_traffic_used_bytes()
    _migrate_user_action_logs_user_id_index()
    _migrate_user_traffic_sample_name_norm_index()
    _migrate_user_traffic_sample_drop_node_id_index()
    _migrate_config_quota_floor()
    _migrate_user_messages()
    _migrate_user_messages_attachment()
    _migrate_user_messages_read_by_user()
    # Index only after the table rebuilds and user-message schema creation.
    _migrate_perf_indexes()
    _migrate_user_message_cards()
    _migrate_telegram_widgets()
    _migrate_user_portal_banner()
    _migrate_revoke_unmanaged_client_portal_links()
    _migrate_revoke_expired_user_portal_links()


def _migrate_users_provisioning() -> None:
    """Add user provisioning columns, subject_key, and user_node_assignments."""
    with _migration_transaction() as conn:
        tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
        if "users" in tables:
            cols = _table_columns(conn, "users")
            alters = [
                ("client_base_name", "VARCHAR(28)"),
                ("plan_config_indexes", "TEXT"),
                ("desired_protocols", "TEXT"),
                ("panel_login_enabled", "BOOLEAN DEFAULT 1"),
                ("provision_state", "VARCHAR(16) DEFAULT 'unmanaged'"),
            ]
            for name, typ in alters:
                if name not in cols:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {typ}"))
                    logger.info("DB migration: added users.%s", name)
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_client_base_name_lower "
                    "ON users (lower(client_base_name)) WHERE client_base_name IS NOT NULL"
                )
            )

        if "background_task" in tables:
            bt = _table_columns(conn, "background_task")
            if "subject_key" not in bt:
                conn.execute(text("ALTER TABLE background_task ADD COLUMN subject_key VARCHAR(64)"))
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_background_task_subject_key "
                        "ON background_task (subject_key)"
                    )
                )
                logger.info("DB migration: added background_task.subject_key")

        if "user_node_assignments" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE user_node_assignments (
                        id INTEGER NOT NULL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        node_id INTEGER NOT NULL REFERENCES nodes(id),
                        UNIQUE (user_id, node_id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_node_assignments_user_id "
                    "ON user_node_assignments (user_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_node_assignments_node_id "
                    "ON user_node_assignments (node_id)"
                )
            )
            logger.info("DB migration: created user_node_assignments table")


def _migrate_user_provisioning_stage2() -> None:
    """Stage 2: admin_panel_notifications, provisioning_presets, user_access_requests,
    telegram_request_bans, telegram_user_archive; users.last_read_notification_id."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    with _migration_transaction() as conn:
        if "admin_panel_notifications" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE admin_panel_notifications (
                        id INTEGER NOT NULL PRIMARY KEY,
                        category VARCHAR(16) NOT NULL,
                        level VARCHAR(16) NOT NULL DEFAULT 'info',
                        event_type VARCHAR(64) NOT NULL,
                        title VARCHAR(200) NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        action_payload TEXT,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_admin_panel_notifications_category "
                    "ON admin_panel_notifications (category)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_admin_panel_notifications_event_type "
                    "ON admin_panel_notifications (event_type)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_admin_panel_notifications_created_at "
                    "ON admin_panel_notifications (created_at)"
                )
            )
            logger.info("DB migration: created admin_panel_notifications table")

        if "provisioning_presets" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE provisioning_presets (
                        id INTEGER NOT NULL PRIMARY KEY,
                        name VARCHAR(64) NOT NULL UNIQUE,
                        node_ids TEXT NOT NULL DEFAULT '[]',
                        protocols TEXT NOT NULL DEFAULT '[]',
                        config_count INTEGER NOT NULL DEFAULT 1,
                        config_quota INTEGER,
                        traffic_limit_bytes BIGINT,
                        access_days INTEGER,
                        is_default INTEGER NOT NULL DEFAULT 0,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_provisioning_presets_name "
                    "ON provisioning_presets (name)"
                )
            )
            logger.info("DB migration: created provisioning_presets table")

        if "user_access_requests" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE user_access_requests (
                        id INTEGER NOT NULL PRIMARY KEY,
                        request_type VARCHAR(16) NOT NULL,
                        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                        telegram_id VARCHAR(32) NOT NULL,
                        telegram_username VARCHAR(64),
                        telegram_name VARCHAR(128),
                        requested_count INTEGER NOT NULL DEFAULT 1,
                        user_note VARCHAR(256),
                        status VARCHAR(16) NOT NULL DEFAULT 'pending',
                        admin_message_refs TEXT,
                        reviewed_by_id INTEGER REFERENCES users(id),
                        reviewed_at DATETIME,
                        reject_reason VARCHAR(256),
                        delivered_at DATETIME,
                        receipt_file_id VARCHAR(256),
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_access_requests_request_type "
                    "ON user_access_requests (request_type)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_access_requests_user_id "
                    "ON user_access_requests (user_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_access_requests_telegram_id "
                    "ON user_access_requests (telegram_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_access_requests_status "
                    "ON user_access_requests (status)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_access_requests_created_at "
                    "ON user_access_requests (created_at)"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_request_per_tg_type "
                    "ON user_access_requests (telegram_id, request_type) WHERE status = 'pending'"
                )
            )
            logger.info("DB migration: created user_access_requests table")

        if "telegram_request_bans" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE telegram_request_bans (
                        telegram_id VARCHAR(32) NOT NULL PRIMARY KEY,
                        banned_by_id INTEGER REFERENCES users(id),
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        note VARCHAR(256)
                    )
                    """
                )
            )
            logger.info("DB migration: created telegram_request_bans table")

        if "telegram_user_archive" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE telegram_user_archive (
                        id INTEGER NOT NULL PRIMARY KEY,
                        telegram_id VARCHAR(32) NOT NULL,
                        username VARCHAR(64) NOT NULL,
                        created_at DATETIME,
                        deleted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        last_access_until DATETIME,
                        last_term_days INTEGER
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_telegram_user_archive_telegram_id "
                    "ON telegram_user_archive (telegram_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_telegram_user_archive_deleted_at "
                    "ON telegram_user_archive (deleted_at)"
                )
            )
            logger.info("DB migration: created telegram_user_archive table")

    if "users" in tables:
        with _migration_transaction() as conn:
            if "last_read_notification_id" not in _table_columns(conn, "users"):
                conn.execute(
                    text(
                        "ALTER TABLE users ADD COLUMN last_read_notification_id INTEGER"
                    )
                )
                logger.info("DB migration: added users.last_read_notification_id")

    # access_request_* писались с category=tasks из‑за неверных ключей EVENT_CATEGORY.
    if "admin_panel_notifications" in tables:
        with _migration_transaction() as conn:
            result = conn.execute(
                text(
                    "UPDATE admin_panel_notifications SET category = 'requests' "
                    "WHERE event_type LIKE 'access_request_%' AND category != 'requests'"
                )
            )
            fixed = result.rowcount or 0
            if fixed:
                logger.info(
                    "DB migration: reclassified %s access_request notifications → requests",
                    fixed,
                )

    # Заголовки и категории событий, которых не было в BELL_TITLES / EVENT_CATEGORY.
    if "admin_panel_notifications" in tables:
        with _migration_transaction() as conn:
            titles = {
                "user_provision_applied": "Выдача конфигов",
                "openvpn_buffer_guard": "OpenVPN: перегрузка буфера",
            }
            fixed = 0
            for event_type, title in titles.items():
                result = conn.execute(
                    text(
                        "UPDATE admin_panel_notifications SET title = :title "
                        "WHERE event_type = :event_type AND title <> :title"
                    ),
                    {"title": title, "event_type": event_type},
                )
                fixed += result.rowcount or 0
            result = conn.execute(
                text(
                    "UPDATE admin_panel_notifications SET category = 'services' "
                    "WHERE event_type = 'openvpn_buffer_guard' AND category <> 'services'"
                )
            )
            fixed += result.rowcount or 0
            if fixed:
                logger.info("DB migration: refreshed %s notification titles", fixed)


def _migrate_admin_panel_notification_state_updated_at() -> None:
    """Add updated_at to per-admin notification state rows (SSE fingerprint)."""
    with _migration_transaction() as conn:
        exists = conn.execute(
            text(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='admin_panel_notification_states'"
            )
        ).fetchone()
        if not exists:
            return
        if "updated_at" in _table_columns(conn, "admin_panel_notification_states"):
            return
        conn.execute(
            text("ALTER TABLE admin_panel_notification_states ADD COLUMN updated_at DATETIME")
        )
        logger.info("DB migration: added admin_panel_notification_states.updated_at")


def _migrate_admin_panel_notifications_autoincrement() -> None:
    """Make notification ids monotonic after a full purge and keep watermarks valid."""
    inspector = inspect(engine)
    if "admin_panel_notifications" not in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        ddl = str(
            conn.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type='table' "
                    "AND name='admin_panel_notifications'"
                )
            ).scalar()
            or ""
        )
        if "AUTOINCREMENT" not in ddl.upper():
            notification_index_sql = [
                str(row[0])
                for row in conn.execute(
                    text(
                        "SELECT sql FROM sqlite_master WHERE type='index' "
                        "AND tbl_name='admin_panel_notifications' AND sql IS NOT NULL"
                    )
                ).all()
            ]
            states: tuple[set[str], list[str]] | None = None
            states_exists = conn.execute(
                text(
                    "SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='admin_panel_notification_states'"
                )
            ).fetchone()
            if states_exists:
                state_columns = _table_columns(conn, "admin_panel_notification_states")
                state_index_sql = [
                    str(row[0])
                    for row in conn.execute(
                        text(
                            "SELECT sql FROM sqlite_master WHERE type='index' "
                            "AND tbl_name='admin_panel_notification_states' AND sql IS NOT NULL"
                        )
                    ).all()
                ]
                states = (state_columns, state_index_sql)
                conn.execute(
                    text("DROP TABLE IF EXISTS admin_panel_notification_states_backup")
                )
                conn.execute(
                    text(
                        "CREATE TABLE admin_panel_notification_states_backup "
                        "AS SELECT * FROM admin_panel_notification_states"
                    )
                )
                conn.execute(text("DROP TABLE admin_panel_notification_states"))

            conn.execute(text("DROP TABLE IF EXISTS admin_panel_notifications_new"))
            conn.execute(
                text(
                    """
                    CREATE TABLE admin_panel_notifications_new (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        category VARCHAR(16) NOT NULL,
                        level VARCHAR(16) NOT NULL DEFAULT 'info',
                        event_type VARCHAR(64) NOT NULL,
                        title VARCHAR(200) NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        action_payload TEXT,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO admin_panel_notifications_new (
                        id, category, level, event_type, title, message, action_payload, created_at
                    )
                    SELECT id, category, level, event_type, title, message, action_payload, created_at
                    FROM admin_panel_notifications
                    """
                )
            )
            conn.execute(text("DROP TABLE admin_panel_notifications"))
            conn.execute(
                text("ALTER TABLE admin_panel_notifications_new RENAME TO admin_panel_notifications")
            )
            for sql in notification_index_sql:
                conn.execute(text(sql))
            for index_name, columns in (
                ("ix_admin_panel_notifications_category", "category"),
                ("ix_admin_panel_notifications_event_type", "event_type"),
                ("ix_admin_panel_notifications_created_at", "created_at"),
                ("ix_admin_panel_notifications_category_id", "category, id"),
            ):
                conn.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS {index_name} "
                        f"ON admin_panel_notifications ({columns})"
                    )
                )

            if states is not None:
                conn.execute(
                    text(
                        """
                        CREATE TABLE admin_panel_notification_states (
                            id INTEGER NOT NULL PRIMARY KEY,
                            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                            notification_id INTEGER NOT NULL
                                REFERENCES admin_panel_notifications(id) ON DELETE CASCADE,
                            read_at DATETIME,
                            hidden_at DATETIME,
                            snoozed_until DATETIME,
                            updated_at DATETIME,
                            CONSTRAINT uq_apns_user_notification UNIQUE (user_id, notification_id)
                        )
                        """
                    )
                )
                updated_expr = "s.updated_at" if "updated_at" in states[0] else "NULL"
                conn.execute(
                    text(
                        f"""
                        INSERT INTO admin_panel_notification_states (
                            id, user_id, notification_id, read_at, hidden_at, snoozed_until, updated_at
                        )
                        SELECT s.id, s.user_id, s.notification_id, s.read_at, s.hidden_at,
                               s.snoozed_until, {updated_expr}
                        FROM admin_panel_notification_states_backup s
                        WHERE EXISTS (SELECT 1 FROM users u WHERE u.id = s.user_id)
                          AND EXISTS (
                              SELECT 1 FROM admin_panel_notifications n WHERE n.id = s.notification_id
                          )
                        """
                    )
                )
                conn.execute(text("DROP TABLE admin_panel_notification_states_backup"))
                for sql in states[1]:
                    conn.execute(text(sql))
                for index_name, columns in (
                    ("ix_apns_user_hidden", "user_id, hidden_at"),
                    ("ix_apns_user_snooze", "user_id, snoozed_until"),
                ):
                    conn.execute(
                        text(
                            f"CREATE INDEX IF NOT EXISTS {index_name} "
                            f"ON admin_panel_notification_states ({columns})"
                        )
                    )
            logger.info("DB migration: admin_panel_notifications rebuilt with AUTOINCREMENT")

        max_id = int(
            conn.execute(
                text("SELECT COALESCE(MAX(id), 0) FROM admin_panel_notifications")
            ).scalar()
            or 0
        )
        if max_id == 0:
            reset = conn.execute(
                text(
                    "UPDATE users SET last_read_notification_id = 0 "
                    "WHERE last_read_notification_id IS NOT NULL AND last_read_notification_id > 0"
                )
            ).rowcount or 0
            if reset:
                logger.info("DB migration: reset %s stale notification watermarks", reset)
        else:
            seq_row = conn.execute(
                text("SELECT seq FROM sqlite_sequence WHERE name = 'admin_panel_notifications'")
            ).fetchone()
            if seq_row is None:
                conn.execute(
                    text(
                        "INSERT INTO sqlite_sequence (name, seq) "
                        "VALUES ('admin_panel_notifications', :seq)"
                    ),
                    {"seq": max_id},
                )
            elif int(seq_row[0] or 0) < max_id:
                conn.execute(
                    text(
                        "UPDATE sqlite_sequence SET seq = :seq "
                        "WHERE name = 'admin_panel_notifications'"
                    ),
                    {"seq": max_id},
                )
            clamped = conn.execute(
                text(
                    "UPDATE users SET last_read_notification_id = :max_id "
                    "WHERE last_read_notification_id IS NOT NULL AND last_read_notification_id > :max_id"
                ),
                {"max_id": max_id},
            ).rowcount or 0
            if clamped:
                logger.info("DB migration: clamped %s notification watermarks", clamped)


def _migrate_admin_panel_notification_event_mappings() -> None:
    """Align titles and categories of older bell rows with the current event registry."""
    fixes: dict[str, tuple[str | None, str]] = {
        "traffic_limit_block": ("Лимит трафика: блокировка", "services"),
        "traffic_limit_unblock": ("Лимит трафика: разблокировка", "services"),
        "bulk_user_nodes": ("Массовая операция с серверами", "tasks"),
        "config_recreate": ("Пересоздан конфиг", "tasks"),
        "user_grace_cleanup": ("Истёк доступ: удалить конфиги?", "tasks"),
        "user_cert_expiry_reminder": ("Напоминание: сертификат пользователя", "services"),
        "user_access_expiry_reminder": ("Напоминание: доступ пользователя", "services"),
        "user_traffic_limit_reminder": ("Напоминание: лимит трафика пользователя", "services"),
        "user_temp_block_reminder": ("Напоминание: временная блокировка пользователя", "services"),
        "portal_ambiguous_client_names": ("Одноимённые клиенты у разных владельцев", "security"),
        "tg_login_unlinked": ("Вход с непривязанным Telegram", "security"),
        "tg_mini_login_unlinked": ("Mini App: вход с непривязанным Telegram", "security"),
        "tg_unlinked": ("Вход с непривязанным Telegram", "security"),
        "client_ban": ("Блокировка / разблокировка клиента", "tasks"),
        "user_message": (None, "requests"),
    }
    inspector = inspect(engine)
    if "admin_panel_notifications" not in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        for event_type, (title, category) in fixes.items():
            if title is None:
                conn.execute(
                    text(
                        "UPDATE admin_panel_notifications SET category = :category "
                        "WHERE event_type = :event_type AND category <> :category"
                    ),
                    {"category": category, "event_type": event_type},
                )
            else:
                conn.execute(
                    text(
                        "UPDATE admin_panel_notifications SET title = :title, category = :category "
                        "WHERE event_type = :event_type "
                        "AND (title <> :title OR category <> :category)"
                    ),
                    {"title": title, "category": category, "event_type": event_type},
                )


def _migrate_users_bell_notify_categories() -> None:
    """Личная подписка админа на категории уведомлений в панели (колокольчик и лента)."""
    with _migration_transaction() as conn:
        if "bell_notify_categories" not in _table_columns(conn, "users"):
            conn.execute(text("ALTER TABLE users ADD COLUMN bell_notify_categories TEXT"))
            logger.info("DB migration: added users.bell_notify_categories")


def _migrate_user_messages_attachment() -> None:
    """Фото в переписке (чек оплаты) — Telegram file_id вложения."""
    with _migration_transaction() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_messages'")
        ).fetchone()
        if not exists:
            return
        if "reply_text" not in _table_columns(conn, "user_messages"):
            conn.execute(text("ALTER TABLE user_messages ADD COLUMN reply_text TEXT"))
        if "attachment_file_id" not in _table_columns(conn, "user_messages"):
            conn.execute(text("ALTER TABLE user_messages ADD COLUMN attachment_file_id TEXT"))
            logger.info("DB migration: added user_messages.attachment_file_id")


def _migrate_user_access_requests_cooldown_waived() -> None:
    """Признак «админ снял кулдаун после отказа»."""
    with _migration_transaction() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_access_requests'")
        ).fetchone()
        if not exists:
            return
        if "cooldown_waived" not in _table_columns(conn, "user_access_requests"):
            conn.execute(
                text(
                    "ALTER TABLE user_access_requests ADD COLUMN cooldown_waived BOOLEAN NOT NULL DEFAULT 0"
                )
            )
            logger.info("DB migration: added user_access_requests.cooldown_waived")


def _migrate_admin_panel_notification_states() -> None:
    """Личное состояние уведомлений админа (прочитано / скрыто / отложено)."""
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS admin_panel_notification_states (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    notification_id INTEGER NOT NULL
                        REFERENCES admin_panel_notifications(id) ON DELETE CASCADE,
                    read_at DATETIME,
                    hidden_at DATETIME,
                    snoozed_until DATETIME,
                    CONSTRAINT uq_apns_user_notification UNIQUE (user_id, notification_id)
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_apns_user_hidden "
                "ON admin_panel_notification_states (user_id, hidden_at)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_apns_user_snooze "
                "ON admin_panel_notification_states (user_id, snoozed_until)"
            )
        )
    logger.info("DB migration: ensured admin_panel_notification_states table")


def _migrate_user_portal_banner() -> None:
    """Stage 4: users.portal_banner_text / portal_banner_at (баннер портала)."""
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return
    with _migration_transaction() as conn:
        cols = _table_columns(conn, "users")
        for name, typ in [("portal_banner_text", "TEXT"), ("portal_banner_at", "DATETIME")]:
            if name not in cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {typ}"))
                logger.info("DB migration: added users.%s", name)


def _migrate_users_stage3() -> None:
    """Stage 3: user suspend/traffic-limit columns and unlock_codes.comment."""
    inspector = inspect(engine)
    # get_table_names() returns list[str] — must use set(...), not {r[0] for r in ...}
    # (r[0] would be the first character of each name, so "users" never matches).
    tables = set(inspector.get_table_names())

    with _migration_transaction() as conn:
        if "users" in tables:
            cols = _table_columns(conn, "users")
            for name, typ in [
                ("suspended_at", "DATETIME"),
                ("suspend_reason", "VARCHAR(200)"),
                ("suspend_reason_visible", "BOOLEAN DEFAULT 0"),
                ("traffic_limit_bytes", "BIGINT"),
                ("traffic_counter_reset_at", "DATETIME"),
                ("traffic_limit_blocked", "BOOLEAN DEFAULT 0"),
            ]:
                if name not in cols:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {typ}"))
                    logger.info("DB migration: added users.%s", name)
        if "unlock_codes" in tables:
            cols = _table_columns(conn, "unlock_codes")
            if "comment" not in cols:
                conn.execute(text("ALTER TABLE unlock_codes ADD COLUMN comment VARCHAR(128)"))
                logger.info("DB migration: added unlock_codes.comment")
        if "provisioning_presets" in tables:
            cols = _table_columns(conn, "provisioning_presets")
            if "traffic_limit_bytes" not in cols:
                conn.execute(text("ALTER TABLE provisioning_presets ADD COLUMN traffic_limit_bytes BIGINT"))
                logger.info("DB migration: added provisioning_presets.traffic_limit_bytes")
        if "background_task" in tables:
            cols = _table_columns(conn, "background_task")
            if "input" not in cols:
                conn.execute(text("ALTER TABLE background_task ADD COLUMN input TEXT"))
                logger.info("DB migration: added background_task.input")


def _migrate_users_traffic_used_bytes() -> None:
    """users.traffic_used_bytes; subscribers with a limit start from what the statistics still remember."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables:
        return
    with _migration_transaction() as conn:
        if "traffic_used_bytes" in _table_columns(conn, "users"):
            return
        conn.execute(text("ALTER TABLE users ADD COLUMN traffic_used_bytes BIGINT NOT NULL DEFAULT 0"))
        logger.info("DB migration: added users.traffic_used_bytes")
        if not {"vpn_configs", "user_traffic_sample", "user_traffic_stat_protocol"} <= tables:
            return
        limited = conn.execute(
            text(
                "SELECT id, traffic_counter_reset_at FROM users "
                "WHERE traffic_limit_bytes IS NOT NULL AND traffic_counter_reset_at IS NOT NULL"
            )
        ).all()
        for user_id, since in limited:
            conn.execute(
                text(
                    """
                    UPDATE users SET traffic_used_bytes = COALESCE((
                        SELECT SUM(COALESCE(s.delta_received, 0) + COALESCE(s.delta_sent, 0))
                        FROM (
                            SELECT DISTINCT p.node_id, p.common_name
                            FROM vpn_configs c
                            JOIN user_traffic_stat_protocol p
                              ON p.node_id = c.node_id
                             AND LOWER(TRIM(p.common_name)) = LOWER(TRIM(c.client_name))
                            WHERE c.owner_id = :user_id
                        ) n
                        JOIN user_traffic_sample s
                          ON s.node_id = n.node_id AND s.common_name = n.common_name
                        WHERE s.created_at >= :since
                    ), 0)
                    WHERE id = :user_id
                    """
                ),
                {"user_id": user_id, "since": since},
            )
        logger.info("DB migration: filled users.traffic_used_bytes rows=%s", len(limited))


def _migrate_users_commercial() -> None:
    """Stage 5: users.note + user_action_logs.target_user_id (история по абоненту)."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with _migration_transaction() as conn:
        if "users" in tables:
            cols = _table_columns(conn, "users")
            if "note" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN note TEXT"))
                logger.info("DB migration: added users.note")
        if "user_action_logs" in tables:
            cols = _table_columns(conn, "user_action_logs")
            if "target_user_id" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE user_action_logs ADD COLUMN target_user_id "
                        "INTEGER REFERENCES users(id)"
                    )
                )
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_user_action_logs_target_user_id "
                        "ON user_action_logs (target_user_id)"
                    )
                )
                logger.info("DB migration: added user_action_logs.target_user_id")


def _migrate_user_action_logs_user_id_index() -> None:
    """Индекс на user_action_logs.user_id: без него обнуление истории при удалении
    абонента (purge_user_before_delete) делает full-scan под write-локом SQLite и
    на минуты блокирует всех писателей панели (``database is locked``)."""
    inspector = inspect(engine)
    if "user_action_logs" not in inspector.get_table_names():
        return
    indexes = {idx.get("name") for idx in inspector.get_indexes("user_action_logs")}
    if "ix_user_action_logs_user_id" in indexes:
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_action_logs_user_id "
                "ON user_action_logs (user_id)"
            )
        )
    logger.info("DB migration: added user_action_logs.user_id index")


def _migrate_user_traffic_sample_drop_node_id_index() -> None:
    """ix_user_traffic_sample_node_id is a strict prefix of ix_user_traffic_sample_node_created."""
    with _migration_transaction() as conn:
        index_names = {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'user_traffic_sample'"
            )
        }
        if (
            "ix_user_traffic_sample_node_id" not in index_names
            or "ix_user_traffic_sample_node_created" not in index_names
        ):
            return
        conn.execute(text("DROP INDEX IF EXISTS ix_user_traffic_sample_node_id"))
    logger.info("DB migration: dropped redundant ix_user_traffic_sample_node_id index")


def _migrate_user_traffic_sample_name_norm_index() -> None:
    """Индекс по lower(trim(common_name)): очистка статистики при переиспользовании
    имени (purge_traffic_history_for_reused_name) иначе сканирует всю таблицу
    трафика под write-локом SQLite."""
    inspector = inspect(engine)
    if "user_traffic_sample" not in inspector.get_table_names():
        return
    indexes = {idx.get("name") for idx in inspector.get_indexes("user_traffic_sample")}
    if "ix_user_traffic_sample_node_name_norm" in indexes:
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_traffic_sample_node_name_norm "
                "ON user_traffic_sample (node_id, lower(trim(common_name)))"
            )
        )
    logger.info("DB migration: added user_traffic_sample node/name-norm index")


def _plan_index_count(raw: str | None) -> int:
    """Сколько имён в плане: длина ``plan_config_indexes`` (невалидные элементы пропускаем)."""
    try:
        data = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return 0
    if not isinstance(data, list):
        return 0
    count = 0
    for item in data:
        try:
            int(item)
        except (TypeError, ValueError):
            continue
        count += 1
    return count


_CONFIG_QUOTA_FLOOR_MARKER = "migration_config_quota_floor_done"


def _migrate_config_quota_floor() -> None:
    """One-shot: «лимит имён» не ниже числа имён плана.

    Одобрение «ещё один конфиг» расширяло план, но не квоту — у абонента
    получалось ``3 / 2`` и самосервис блокировался. Явную квоту (>0) поднимаем
    до размера плана; ``None``/0 — «общий лимит панели», их не трогаем.

    Строго один прогон за маркером: квоту, выставленную админом, повторный
    старт возвращать не должен.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "app_settings" not in tables:
        return
    with _migration_transaction() as conn:
        already_done = conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _CONFIG_QUOTA_FLOOR_MARKER},
        ).scalar()
        if already_done:
            return
        rows = conn.execute(
            text(
                "SELECT id, plan_config_indexes FROM users "
                "WHERE config_quota IS NOT NULL AND config_quota > 0"
            )
        ).fetchall()
        raised = 0
        for user_id, raw in rows:
            names = _plan_index_count(raw)
            if names <= 0:
                continue
            result = conn.execute(
                text(
                    "UPDATE users SET config_quota = :names "
                    "WHERE id = :user_id AND config_quota < :names"
                ),
                {"names": names, "user_id": user_id},
            )
            raised += result.rowcount or 0
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _CONFIG_QUOTA_FLOOR_MARKER},
        )
        if raised:
            logger.info("DB migration: raised config_quota to plan size for %s user(s)", raised)


def _migrate_user_messages() -> None:
    """Stage 7: user_messages (чат абонент ↔ админ) + users.chat_mode_since."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with _migration_transaction() as conn:
        if "user_messages" not in tables:
            conn.execute(
                text(
                    """
                    CREATE TABLE user_messages (
                        id INTEGER NOT NULL PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        direction VARCHAR(8) NOT NULL,
                        admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                        text TEXT NOT NULL,
                        telegram_message_id BIGINT,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        read_by_admin_at DATETIME
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_messages_user_created "
                    "ON user_messages (user_id, created_at)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_messages_unread "
                    "ON user_messages (user_id) "
                    "WHERE direction = 'in' AND read_by_admin_at IS NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_messages_tg "
                    "ON user_messages (user_id, telegram_message_id) "
                    "WHERE telegram_message_id IS NOT NULL"
                )
            )
            logger.info("DB migration: created user_messages table")
        if "users" in tables:
            cols = _table_columns(conn, "users")
            if "chat_mode_since" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN chat_mode_since DATETIME"))
                logger.info("DB migration: added users.chat_mode_since")


def _migrate_user_messages_read_by_user() -> None:
    """Отметка «абонент прочитал ответ администратора» (Mini App)."""
    with _migration_transaction() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_messages'")
        ).fetchone()
        if not exists:
            return
        if "read_by_user_at" not in _table_columns(conn, "user_messages"):
            conn.execute(text("ALTER TABLE user_messages ADD COLUMN read_by_user_at DATETIME"))
            logger.info("DB migration: added user_messages.read_by_user_at")
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_messages_unread_for_user "
                "ON user_messages (user_id) "
                "WHERE direction = 'out' AND read_by_user_at IS NULL"
            )
        )


def _migrate_user_message_cards() -> None:
    """Stage 8: user_message_cards (ответы админа реплаем из Telegram)."""
    inspector = inspect(engine)
    if "user_message_cards" in set(inspector.get_table_names()):
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE user_message_cards (
                    id INTEGER NOT NULL PRIMARY KEY,
                    admin_chat_id VARCHAR(32) NOT NULL,
                    message_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_message_cards_tg "
                "ON user_message_cards (admin_chat_id, message_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_user_message_cards_user "
                "ON user_message_cards (user_id)"
            )
        )
        logger.info("DB migration: created user_message_cards table")


def _migrate_telegram_widgets() -> None:
    """Bot API 10.4: сообщения-виджеты и их владелец."""
    inspector = inspect(engine)
    if "telegram_widgets" in set(inspector.get_table_names()):
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE telegram_widgets (
                    id INTEGER NOT NULL PRIMARY KEY,
                    chat_id VARCHAR(32) NOT NULL,
                    message_id BIGINT NOT NULL,
                    telegram_id VARCHAR(32) NOT NULL,
                    kind VARCHAR(32) NOT NULL,
                    ref_id INTEGER,
                    last_state VARCHAR(1024),
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_telegram_widgets_message "
                "ON telegram_widgets (chat_id, message_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_telegram_widgets_tg_kind "
                "ON telegram_widgets (telegram_id, kind)"
            )
        )
        logger.info("DB migration: created telegram_widgets table")


def _migrate_user_config_access_table() -> None:
    """Rename viewer_config_access → user_config_access (preserve grants)."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "user_config_access" in tables:
        return
    if "viewer_config_access" not in tables:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE viewer_config_access RENAME TO user_config_access"))
        logger.info("DB migration: renamed viewer_config_access → user_config_access")


def _migrate_viewer_role_to_user() -> None:
    """Convert legacy role=viewer rows to user with create disabled."""
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("users")}
    with _migration_transaction() as conn:
        if "can_create_configs" in cols:
            result = conn.execute(
                text(
                    "UPDATE users SET role = 'user', can_create_configs = 0 "
                    "WHERE role = 'viewer'"
                )
            )
        else:
            result = conn.execute(text("UPDATE users SET role = 'user' WHERE role = 'viewer'"))
        if result.rowcount:
            logger.info("DB migration: converted %s viewer user(s) to user", result.rowcount)


def _migrate_nodes_mtls_enabled() -> None:
    """Add per-node mTLS flag and one-shot backfill from deprecated global NODE_AGENT_MTLS_ENABLED."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    with _migration_transaction() as conn:
        if "mtls_enabled" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN mtls_enabled INTEGER DEFAULT 0"))
            logger.info("DB migration: added nodes.mtls_enabled")
            cols.add("mtls_enabled")
            if get_settings().node_agent_mtls_enabled:
                conn.execute(
                    text("UPDATE nodes SET mtls_enabled = 1 WHERE is_local = 0")
                )
                logger.info("DB migration: backfilled nodes.mtls_enabled for remote nodes")
        # After transport column exists, never force mtls_enabled from the deprecated global flag —
        # transport is the source of truth (see _migrate_nodes_transport / _sync_nodes_transport_flags).


def _migrate_nodes_transport() -> None:
    """Add nodes.transport and one-shot backfill from mtls_enabled."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "transport" not in cols:
        with _migration_transaction() as conn:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN transport VARCHAR(16) DEFAULT 'http'"))
            conn.execute(
                text(
                    "UPDATE nodes SET transport = CASE WHEN mtls_enabled = 1 THEN 'mtls' ELSE 'http' END"
                )
            )
            logger.info("DB migration: added nodes.transport and backfilled from mtls_enabled")
    _sync_nodes_transport_flags()


def _migrate_nodes_ssh_fields() -> None:
    """Add SSH transport columns for node connection settings."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    with _migration_transaction() as conn:
        if "ssh_host" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_host VARCHAR(255)"))
            logger.info("DB migration: added nodes.ssh_host")
        if "ssh_port" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_port INTEGER NOT NULL DEFAULT 22"))
            logger.info("DB migration: added nodes.ssh_port")
        if "ssh_username" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_username VARCHAR(128)"))
            logger.info("DB migration: added nodes.ssh_username")
        if "ssh_private_key_encrypted" not in cols:
            conn.execute(
                text("ALTER TABLE nodes ADD COLUMN ssh_private_key_encrypted TEXT NOT NULL DEFAULT ''")
            )
            logger.info("DB migration: added nodes.ssh_private_key_encrypted")
        if "ssh_passphrase_encrypted" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_passphrase_encrypted TEXT NOT NULL DEFAULT ''"))
            logger.info("DB migration: added nodes.ssh_passphrase_encrypted")
        if "ssh_remote_agent_host" not in cols:
            conn.execute(
                text("ALTER TABLE nodes ADD COLUMN ssh_remote_agent_host VARCHAR(255) NOT NULL DEFAULT '127.0.0.1'")
            )
            logger.info("DB migration: added nodes.ssh_remote_agent_host")
        if "ssh_remote_agent_port" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_remote_agent_port INTEGER"))
            logger.info("DB migration: added nodes.ssh_remote_agent_port")
        if "ssh_host_key" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN ssh_host_key TEXT NOT NULL DEFAULT ''"))
            logger.info("DB migration: added nodes.ssh_host_key")
            # One-shot: lift pins previously stored in node_metadata.ssh_host_key
            try:
                rows = conn.execute(text("SELECT id, node_metadata FROM nodes")).mappings().all()
                for row in rows:
                    raw = row.get("node_metadata") or "{}"
                    try:
                        meta = json.loads(raw) if isinstance(raw, str) else {}
                    except Exception:
                        continue
                    if not isinstance(meta, dict):
                        continue
                    pinned = str(meta.get("ssh_host_key") or "").strip()
                    if not pinned:
                        continue
                    conn.execute(
                        text("UPDATE nodes SET ssh_host_key = :key WHERE id = :id"),
                        {"key": pinned, "id": row["id"]},
                    )
            except Exception:
                logger.debug("DB migration: skip ssh_host_key metadata backfill", exc_info=True)


def _sync_nodes_transport_flags() -> None:
    """Keep transport and mtls_enabled aligned; heal empty transport from legacy flag."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "transport" not in cols or "mtls_enabled" not in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(
            text(
                "UPDATE nodes SET transport = CASE WHEN mtls_enabled = 1 THEN 'mtls' ELSE 'http' END "
                "WHERE transport IS NULL OR TRIM(transport) = ''"
            )
        )
        conn.execute(
            text(
                "UPDATE nodes SET mtls_enabled = CASE WHEN LOWER(TRIM(transport)) = 'mtls' THEN 1 ELSE 0 END "
                "WHERE LOWER(TRIM(transport)) IN ('http', 'mtls')"
            )
        )


def _migrate_nodes_openvpn_remote_hosts() -> None:
    """Add per-node OpenVPN multi-remote hosts JSON column."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "openvpn_remote_hosts" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN openvpn_remote_hosts TEXT"))
        logger.info("DB migration: added nodes.openvpn_remote_hosts")


def _migrate_nodes_wireguard_use_first_remote() -> None:
    """Opt-in: first OpenVPN remote also becomes WIREGUARD_HOST (proxy.sh)."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "wireguard_use_first_remote" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN wireguard_use_first_remote INTEGER DEFAULT 0"))
        logger.info("DB migration: added nodes.wireguard_use_first_remote")


def _migrate_nodes_openvpn_multihome() -> None:
    """Add per-node OpenVPN multihome flag (multi-IP reply source)."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "openvpn_multihome" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN openvpn_multihome INTEGER DEFAULT 0"))
        logger.info("DB migration: added nodes.openvpn_multihome")


def _migrate_nodes_openvpn_tuning_intent() -> None:
    """Намерение панели по OpenVPN-тюнингу (duplicate-cn / подробные логи).

    AntiZapret хранит OPENVPN_DUPLICATE / OPENVPN_LOG в setup, но применяет их только при
    установке. Панель правит server conf напрямую, поэтому ей нужно помнить выбор, чтобы
    вернуть его после повторного setup.sh.
    """
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {c["name"] for c in inspector.get_columns("nodes")}
    missing = [name for name in ("openvpn_duplicate_cn", "openvpn_detailed_logs") if name not in cols]
    if not missing:
        return
    with _migration_transaction() as conn:
        for name in missing:
            conn.execute(text(f"ALTER TABLE nodes ADD COLUMN {name} BOOLEAN"))
            logger.info("DB migration: added nodes.%s", name)


def _migrate_nodes_openvpn_restart_pending() -> None:
    """Add HA replica flag: OpenVPN restart still owed after a server identity change."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "openvpn_restart_pending" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN openvpn_restart_pending INTEGER DEFAULT 0"))
        logger.info("DB migration: added nodes.openvpn_restart_pending")


def _migrate_nodes_proxy_fields() -> None:
    """Add node_kind / destination_ip / linked_vpn_node_id for proxy nodes (wave 1)."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    with _migration_transaction() as conn:
        if "node_kind" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN node_kind VARCHAR(16) DEFAULT 'vpn'"))
            conn.execute(text("UPDATE nodes SET node_kind = 'vpn' WHERE node_kind IS NULL OR node_kind = ''"))
            logger.info("DB migration: added nodes.node_kind")
        if "destination_ip" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN destination_ip VARCHAR(64)"))
            logger.info("DB migration: added nodes.destination_ip")
        if "linked_vpn_node_id" not in cols:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN linked_vpn_node_id INTEGER REFERENCES nodes(id)"))
            logger.info("DB migration: added nodes.linked_vpn_node_id")


def _migrate_nodes_portal_label() -> None:
    """Add optional client-facing node name for the user portal."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "portal_label" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN portal_label VARCHAR(128)"))
        logger.info("DB migration: added nodes.portal_label")


def _migrate_nodes_api_key_pending() -> None:
    """Add the in-flight API key slot used by node key rotation."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "api_key_pending_encrypted" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN api_key_pending_encrypted VARCHAR(512) NOT NULL DEFAULT ''"))
        logger.info("DB migration: added nodes.api_key_pending_encrypted")


def _migrate_nodes_client_templates_seeded() -> None:
    """Add per-node marker: built-in client templates already seeded."""
    inspector = inspect(engine)
    if "nodes" not in inspector.get_table_names():
        return
    cols = {col["name"] for col in inspector.get_columns("nodes")}
    if "client_templates_seeded" in cols:
        return
    with _migration_transaction() as conn:
        conn.execute(text("ALTER TABLE nodes ADD COLUMN client_templates_seeded INTEGER DEFAULT 0"))
        logger.info("DB migration: added nodes.client_templates_seeded")


def _migrate_drop_qr_download_tables() -> None:
    """Drop tables of the removed QR one-time links feature."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    dropped = [name for name in ("qr_download_audit_logs", "qr_download_tokens") if name in tables]
    if not dropped:
        return
    with _migration_transaction() as conn:
        for name in dropped:
            conn.execute(text(f"DROP TABLE IF EXISTS {name}"))
            logger.info("DB migration: dropped table %s", name)


_POLICY_DEADLINE_BY_VPN_TYPE = {
    "openvpn": ("openvpn_access_policy", "access_until", False),
    "wireguard": ("wg_access_policy", "expires_at", True),
    "amneziawg2": ("amneziawg2_access_policies", "access_until", True),
}


def _backfill_subscription_deadline(conn, user_id: int, now: datetime) -> object | None:
    """Latest owned profile deadline, or None if any profile is unlimited or all have expired.

    A subscription limits every owned profile (apply_user_subscription_expiry seeds missing
    deadlines and blocks them), so adopting one while a profile is unlimited would block it.
    """
    configs = conn.execute(
        text(
            """
            SELECT DISTINCT node_id, client_name, vpn_type
            FROM vpn_configs
            WHERE owner_id = :uid AND ha_primary_config_id IS NULL
            """
        ),
        {"uid": user_id},
    ).mappings().all()
    latest_raw = None
    latest = None
    for config in configs:
        spec = _POLICY_DEADLINE_BY_VPN_TYPE.get(config["vpn_type"].lower())
        raw_name = config["client_name"].strip()
        if spec is None or not raw_name:
            continue
        table, column, lowercase = spec
        raw = conn.execute(
            text(f"SELECT {column} FROM {table} WHERE node_id = :nid AND client_name = :cn"),
            {"nid": config["node_id"], "cn": raw_name.lower() if lowercase else raw_name},
        ).scalar()
        if raw is None:
            return None
        value = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
        if latest is None or value > latest:
            latest, latest_raw = value, raw
    if latest is None or latest.replace(tzinfo=None) <= now.replace(tzinfo=None):
        return None
    return latest_raw


_USER_ACCESS_UNTIL_BACKFILL_MARKER = "migration_user_access_until_backfill_done"


def _migrate_user_access_until_backfill() -> None:
    """One-shot: set users.access_until from max child policy deadline when still NULL.

    Guarded by an app_settings marker, not just `access_until IS NULL`: a client
    may legitimately hold a deadline while its owner is unlimited (confirmed
    override, ownership change), and re-running would adopt that client date as
    the owner's subscription — possibly already expired.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables:
        return
    user_cols = {col["name"] for col in inspector.get_columns("users")}
    if "access_until" not in user_cols:
        return
    if "vpn_configs" not in tables or "app_settings" not in tables:
        return
    with _migration_transaction() as conn:
        already_done = conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _USER_ACCESS_UNTIL_BACKFILL_MARKER},
        ).scalar()
        if already_done:
            return
        user_ids = conn.execute(
            text(
                """
                SELECT DISTINCT u.id
                FROM users u
                INNER JOIN vpn_configs vc ON vc.owner_id = u.id
                WHERE u.access_until IS NULL AND vc.ha_primary_config_id IS NULL
                """
            )
        ).scalars().all()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for user_id in user_ids:
            max_deadline = _backfill_subscription_deadline(conn, user_id, now)
            if max_deadline is None:
                continue
            conn.execute(
                text("UPDATE users SET access_until = :deadline WHERE id = :id AND access_until IS NULL"),
                {"deadline": max_deadline, "id": user_id},
            )
            logger.info("DB migration: backfilled users.access_until for user id=%s", user_id)
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _USER_ACCESS_UNTIL_BACKFILL_MARKER},
        )


_USER_TELEGRAM_BACKFILL_MARKER = "migration_user_telegram_backfill_done"
_PORTAL_AMBIGUOUS_NAMES_MARKER = "migration_portal_ambiguous_client_names_done"


def _migrate_user_telegram_backfill() -> None:
    """One-shot: backfill telegram_id from tg_* usernames for legacy Telegram-login users.

    The marker keeps an admin's later unlink from being undone on the next start; ids already
    held by another account are skipped instead of tripping the unique index.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "app_settings" not in tables:
        return
    cols = {col["name"] for col in inspector.get_columns("users")}
    if "telegram_id" not in cols:
        return
    with _migration_transaction() as conn:
        if conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _USER_TELEGRAM_BACKFILL_MARKER},
        ).scalar():
            return
        rows = conn.execute(
            text("SELECT id, username, telegram_id FROM users WHERE username LIKE 'tg_%'")
        ).mappings().all()
        taken = {
            str(value)
            for value in conn.execute(text("SELECT telegram_id FROM users WHERE telegram_id IS NOT NULL")).scalars()
            if value
        }
        for row in rows:
            if row["telegram_id"]:
                continue
            username = row["username"]
            if not username.startswith("tg_"):
                continue
            tg_id = username[3:].strip()
            if not tg_id or tg_id in taken:
                continue
            taken.add(tg_id)
            conn.execute(
                text("UPDATE users SET telegram_id = :tg_id WHERE id = :id"),
                {"tg_id": tg_id, "id": row["id"]},
            )
            logger.info("DB migration: backfilled telegram_id for user id=%s", row["id"])
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _USER_TELEGRAM_BACKFILL_MARKER},
        )


def _migrate_user_totp_last_used_step() -> None:
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return
    if "totp_last_used_step" in {col["name"] for col in inspector.get_columns("users")}:
        return
    with _migration_transaction() as conn:
        if "totp_last_used_step" not in _table_columns(conn, "users"):
            conn.execute(text("ALTER TABLE users ADD COLUMN totp_last_used_step INTEGER"))
            logger.info("DB migration: added users.totp_last_used_step")


def _migrate_revoke_ambiguous_client_portal_links() -> None:
    """One-shot: revoke client portal links whose name is held by several owners on one node.

    Such a link resolves by node + client_name and would expose every owner's profiles.
    The admin gets a bell notification and must rename one of the clients.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if not {"client_portal_tokens", "vpn_configs", "app_settings"} <= tables:
        return
    with _migration_transaction() as conn:
        if conn.execute(
            text("SELECT value FROM app_settings WHERE key = :key"),
            {"key": _PORTAL_AMBIGUOUS_NAMES_MARKER},
        ).scalar():
            return
        groups = conn.execute(
            text(
                """
                SELECT node_id, lower(client_name) AS lowered
                FROM vpn_configs
                WHERE ha_primary_config_id IS NULL
                GROUP BY node_id, lower(client_name)
                HAVING COUNT(DISTINCT COALESCE(owner_id, -1)) > 1
                """
            )
        ).all()
        revoked = 0
        for node_id, lowered in groups:
            revoked += conn.execute(
                text(
                    """
                    UPDATE client_portal_tokens
                    SET revoked_at = CURRENT_TIMESTAMP
                    WHERE revoked_at IS NULL AND node_id = :node_id AND lower(client_name) = :lowered
                    """
                ),
                {"node_id": node_id, "lowered": lowered},
            ).rowcount
        conn.execute(
            text("INSERT INTO app_settings (key, value) VALUES (:key, '1')"),
            {"key": _PORTAL_AMBIGUOUS_NAMES_MARKER},
        )
    if not groups:
        return
    logger.warning("DB migration: ambiguous client names=%s, revoked portal links=%s", len(groups), revoked)
    if "admin_panel_notifications" not in tables:
        return
    from app.services.admin_panel_notifications import write_admin_panel_notification

    with Session(bind=engine) as session:
        write_admin_panel_notification(
            session,
            event_type="portal_ambiguous_client_names",
            title="Одноимённые клиенты у разных владельцев",
            message=(
                f"Найдено имён: {len(groups)}. Ссылки портала этих клиентов отозваны ({revoked}): "
                "переименуйте одного из клиентов и выпустите ссылку заново."
            ),
            level="warning",
        )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
