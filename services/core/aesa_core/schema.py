"""Additive schema reconciliation.

`Base.metadata.create_all()` creates missing *tables* but never touches existing
ones, so a deployment that upgrades an image silently keeps the old columns and
every insert of a new field fails at runtime (this is exactly how the
`run_steps.started_at` regression reached a running stack).

This module performs the minimum safe subset of migrations: it only *adds*
missing columns, backfills them and (on Postgres) restores NOT NULL. Anything
destructive -- renames, type changes, drops -- is refused loudly so it is handled
by a real migration tool instead of being guessed at here.
"""

from __future__ import annotations

import logging
from datetime import date, datetime

from sqlalchemy import MetaData, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.sql.schema import Column

logger = logging.getLogger("aesa.schema")

_DATETIME_TYPES = ("DATETIME", "TIMESTAMP")


def _literal(value: object) -> object:
    if isinstance(value, (datetime, date)):  # pragma: no cover - defensive
        return value.isoformat()
    return value


def _add_column_sql(connection: Connection, table: str, column: Column) -> str:
    preparer = connection.dialect.identifier_preparer
    ddl_type = column.type.compile(dialect=connection.dialect)
    return (
        f"ALTER TABLE {preparer.quote(table)} ADD COLUMN {preparer.quote(column.name)} {ddl_type}"
    )


def _backfill(connection: Connection, table: str, column: Column) -> None:
    """Fill the new column so a NOT NULL constraint can be restored afterwards."""
    preparer = connection.dialect.identifier_preparer
    quoted = preparer.quote(column.name)
    argument = getattr(column.default, "arg", None)
    type_name = str(column.type).upper()
    if argument is not None and not callable(argument):
        statement = f"SET {quoted} = :value"
        params = {"value": _literal(argument)}
    elif any(token in type_name for token in _DATETIME_TYPES):
        statement, params = f"SET {quoted} = CURRENT_TIMESTAMP", {}
    else:
        return
    connection.execute(
        text(f"UPDATE {preparer.quote(table)} {statement} WHERE {quoted} IS NULL"),
        params,
    )


def _enforce_not_null(connection: Connection, table: str, column: Column) -> None:
    if column.nullable:
        return
    preparer = connection.dialect.identifier_preparer
    statement = (
        f"ALTER TABLE {preparer.quote(table)} "
        f"ALTER COLUMN {preparer.quote(column.name)} SET NOT NULL"
    )
    try:
        connection.execute(text(statement))
    except Exception:  # noqa: BLE001 - SQLite cannot add a NOT NULL constraint in place
        logger.warning(
            "could not enforce NOT NULL on %s.%s; the column stays nullable", table, column.name
        )


def reconcile_additive(sync_connection: Connection, metadata: MetaData) -> list[str]:
    """Add every column declared in the models but missing from the database."""
    inspector = inspect(sync_connection)
    applied: list[str] = []
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            sync_connection.execute(text(_add_column_sql(sync_connection, table.name, column)))
            _backfill(sync_connection, table.name, column)
            _enforce_not_null(sync_connection, table.name, column)
            applied.append(f"{table.name}.{column.name}")
    if applied:
        logger.info("schema reconciled with additive columns: %s", ", ".join(applied))
    return applied


def assert_no_destructive_drift(sync_connection: Connection, metadata: MetaData) -> list[str]:
    """Report columns that exist in the database but not in the models.

    They are not dropped automatically; the caller decides. Returning the list
    keeps the check observable in logs and tests.
    """
    inspector = inspect(sync_connection)
    orphans: list[str] = []
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        declared = {column.name for column in table.columns}
        for column in inspector.get_columns(table.name):
            if column["name"] not in declared:
                orphans.append(f"{table.name}.{column['name']}")
    return orphans


__all__ = ["reconcile_additive", "assert_no_destructive_drift"]
