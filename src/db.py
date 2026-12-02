"""Acceso a SQLite."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

DB_PATH = Path(os.getenv("DB_PATH", "datos/movilidad.db"))


def conectar(ruta: Path | None = None) -> sqlite3.Connection:
    ruta = Path(ruta or DB_PATH)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: las transacciones se abren y cierran explícitamente.
    con = sqlite3.connect(ruta, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def transaccion(con: sqlite3.Connection):
    """Todo o nada. IMMEDIATE evita que dos escrituras se crucen."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def consultar(con: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(fila) for fila in con.execute(sql, params)]


def leer(con: sqlite3.Connection, sql: str) -> pd.DataFrame:
    return pd.read_sql_query(sql, con)


def reemplazar_tabla(con: sqlite3.Connection, nombre: str, df: pd.DataFrame) -> None:
    """Recrea una tabla con el contenido del DataFrame, sin hacer commit.

    No se usa DataFrame.to_sql porque confirma por su cuenta y rompería la
    transacción que envuelve la reconstrucción de silver y gold.
    """

    def tipo(serie: pd.Series) -> str:
        if pd.api.types.is_integer_dtype(serie) or pd.api.types.is_bool_dtype(serie):
            return "INTEGER"
        if pd.api.types.is_float_dtype(serie):
            return "REAL"
        return "TEXT"

    def nativo(valor):
        if pd.isna(valor):
            return None
        return valor.item() if hasattr(valor, "item") else valor

    columnas = ", ".join(f'"{c}" {tipo(df[c])}' for c in df.columns)
    marcas = ", ".join("?" for _ in df.columns)
    con.execute(f'DROP TABLE IF EXISTS "{nombre}"')
    con.execute(f'CREATE TABLE "{nombre}" ({columnas})')
    con.executemany(
        f'INSERT INTO "{nombre}" VALUES ({marcas})',
        [tuple(nativo(v) for v in fila) for fila in df.itertuples(index=False, name=None)],
    )
