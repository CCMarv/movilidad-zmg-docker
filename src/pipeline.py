"""Pipeline medallón: CSV -> bronze -> silver -> gold, todo en SQLite.

Uso:
    python -m src.pipeline
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src import gold
from src.clean import construir_dim_tiempo, construir_dim_zona, construir_fct_incidentes, normalizar_esquema
from src.db import DB_PATH, conectar, leer, reemplazar_tabla, transaccion

RAW_PATH = Path(os.getenv("RAW_PATH", "data/raw/incidentes_zmg.csv"))

COLUMNAS_BRONZE = [
    "id_reporte", "fecha", "zona", "cruce", "tipo_incidente", "severidad", "tiempo_retraso_min",
    "estado", "latitud", "longitud", "hora", "clima", "fuente",
]


def crear_bronze(con: sqlite3.Connection) -> None:
    columnas = ", ".join(f"{c} TEXT" for c in COLUMNAS_BRONZE)
    con.execute(
        f"CREATE TABLE IF NOT EXISTS bronze_incidentes ({columnas}, "
        "origen TEXT NOT NULL, ingestado_en TEXT NOT NULL)"
    )


def insertar_bronze(con: sqlite3.Connection, registros: list[dict], origen: str) -> None:
    """Bronze solo agrega filas: guarda el dato como texto, sin corregirlo."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    columnas = [*COLUMNAS_BRONZE, "origen", "ingestado_en"]
    con.executemany(
        f"INSERT INTO bronze_incidentes ({', '.join(columnas)}) VALUES ({', '.join('?' * len(columnas))})",
        [(*(str(r[c]) for c in COLUMNAS_BRONZE), origen, ahora) for r in registros],
    )


def ingestar_archivo(con: sqlite3.Connection, ruta: Path) -> int:
    """Carga el archivo inicial una sola vez, para no duplicar al reiniciar."""
    if con.execute("SELECT 1 FROM bronze_incidentes WHERE origen = 'inicial' LIMIT 1").fetchone():
        return 0
    df = normalizar_esquema(pd.read_csv(ruta, dtype=str, keep_default_na=False))
    insertar_bronze(con, df.to_dict("records"), "inicial")
    return len(df)


def reconstruir(con: sqlite3.Connection) -> int:
    """Recalcula silver y gold a partir de bronze. La usan el pipeline y la API."""
    silver, calidad = construir_fct_incidentes(leer(con, "SELECT * FROM bronze_incidentes"))
    reemplazar_tabla(con, "silver_incidentes", silver)
    reemplazar_tabla(con, "silver_calidad", calidad)
    reemplazar_tabla(con, "dim_zona", construir_dim_zona(silver))
    reemplazar_tabla(con, "dim_tiempo", construir_dim_tiempo(silver))
    for nombre, construir in gold.TABLAS.items():
        reemplazar_tabla(con, nombre, construir(silver))
    return len(silver)


def ejecutar(db_path: Path = DB_PATH, raw_path: Path = RAW_PATH) -> dict:
    con = conectar(db_path)
    try:
        with transaccion(con):
            crear_bronze(con)
            nuevos = ingestar_archivo(con, raw_path)
            en_silver = reconstruir(con)
        en_bronze = con.execute("SELECT COUNT(*) FROM bronze_incidentes").fetchone()[0]
    finally:
        con.close()
    return {"ingestados_ahora": nuevos, "bronze": en_bronze, "silver": en_silver}


if __name__ == "__main__":
    resumen = ejecutar()
    print("Pipeline completado:", ", ".join(f"{k}={v}" for k, v in resumen.items()))
