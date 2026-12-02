"""API y servidor web del dashboard de Movilidad ZMG."""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import gold
from src.clean import BBOX_LAT, BBOX_LNG, CATALOGOS, ETIQUETAS, RETRASO_MAX, RETRASO_MIN, SEVERIDAD_ORDEN
from src.db import conectar, consultar, transaccion
from src.pipeline import insertar_bronze, reconstruir

ESTATICOS = Path(__file__).parent / "static"
LIMITES = Path(__file__).parents[1] / "data" / "referencia" / "municipios.geojson"
# Procedencia que se muestra al pie de las páginas.
FUENTE_DATOS = (
    "Datos sintéticos para probar la aplicación, más los incidentes capturados en ella; no describen lo ocurrido "
    "en la ciudad. Cruces, coordenadas y horario de accidentes toman como referencia Siniestralimap 2015-2025 "
    "(IIEG Jalisco, CC BY 4.0). Límites municipales: Fuente: INEGI, Marco Geoestadístico (simplificados). "
    "Población: INEGI 2020."
)
CAMPOS_CATALOGO = ("zona", "tipo_incidente", "clima", "estado", "fuente")
CRUCE_MAX = 120
# Cada cuántos segundos el dashboard vuelve a consultar la base.
REFRESCO_SEG = int(os.getenv("REFRESCO_SEG", "30"))

app = FastAPI(title="Movilidad ZMG", description="Incidentes viales de la Zona Metropolitana de Guadalajara")
# El dashboard se consulta cada pocos segundos: comprimir reduce mucho el tráfico.
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory=ESTATICOS), name="static")


class IncidenteNuevo(BaseModel):
    fecha: dt.date
    hora: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", examples=["08:30"])
    zona: str
    cruce: str = Field(min_length=3, max_length=CRUCE_MAX, examples=["Calle 1 / Calle 2"])
    tipo_incidente: str
    severidad: Literal["Baja", "Media", "Alta"]
    retraso_min: int = Field(ge=RETRASO_MIN, le=RETRASO_MAX)
    latitud: float = Field(ge=BBOX_LAT[0], le=BBOX_LAT[1])
    longitud: float = Field(ge=BBOX_LNG[0], le=BBOX_LNG[1])
    clima: str
    estado: str
    fuente: str


def leer_catalogos(con) -> dict[str, list[str]]:
    """Valores admitidos en la captura, más los cruces ya registrados como sugerencia."""
    catalogos = {campo: CATALOGOS[campo] for campo in (*CAMPOS_CATALOGO, "severidad")}
    catalogos["cruce"] = [f["cruce"] for f in consultar(con, "SELECT DISTINCT cruce FROM silver_incidentes ORDER BY 1")]
    return catalogos


def parametros(tipos: list[str]) -> dict:
    """Reglas de cálculo y presentación: el frontend no define valores propios."""
    return {
        "horas_pico": gold.HORAS_PICO,
        "peso_retraso": gold.PESO_RETRASO,
        "peso_volumen": gold.PESO_VOLUMEN,
        "percentil": round(gold.PERCENTIL_CRITICO * 100),
        "holgura_pico": gold.HOLGURA_PICO,
        "ic_empate": gold.IC_EMPATE,
        "semanas_revision": gold.SEMANAS_REVISION,
        "fuente_datos": FUENTE_DATOS,
        "min_eventos_nodo": gold.MIN_EVENTOS_NODO,
        "cruce_max": CRUCE_MAX,
        "tipos_semaforo": [t for t in tipos if re.search(gold.PATRON_SEMAFORO, t)],
        "tipos_infraestructura": [t for t in tipos if re.search(gold.PATRON_INFRAESTRUCTURA, t)],
        "severidades": SEVERIDAD_ORDEN,
        "limites": {"retraso_min": (RETRASO_MIN, RETRASO_MAX), "latitud": BBOX_LAT, "longitud": BBOX_LNG},
        "etiquetas": ETIQUETAS,
        "refresco_seg": REFRESCO_SEG,
    }


@app.get("/", include_in_schema=False)
def inicio():
    return FileResponse(ESTATICOS / "index.html")


@app.get("/health")
def salud():
    con = conectar()
    try:
        total = con.execute("SELECT total FROM gold_kpis").fetchone()[0]
    finally:
        con.close()
    return {"estado": "ok", "incidentes": total}


@app.get("/api/dashboard")
def dashboard():
    """Todo lo que pinta el dashboard, leído de las capas gold y silver."""
    con = conectar()
    try:
        # Una sola transacción de lectura: todas las tablas corresponden al mismo momento.
        con.execute("BEGIN")
        datos = {
            "kpis": consultar(con, "SELECT * FROM gold_kpis")[0],
            "zonas": consultar(con, "SELECT * FROM gold_zona ORDER BY ic DESC, zona"),
            "tipos": consultar(con, "SELECT * FROM gold_tipo ORDER BY retraso_prom DESC"),
            "grupos": consultar(con, "SELECT * FROM gold_grupo ORDER BY grupo"),
            "horas": consultar(con, "SELECT * FROM gold_hora ORDER BY hora"),
            "zona_hora": consultar(con, "SELECT * FROM gold_zona_hora"),
            "semanas": consultar(con, "SELECT * FROM gold_semana_zona ORDER BY semana, zona"),
            "severidad_zona": consultar(con, "SELECT * FROM gold_severidad_zona"),
            "clima": consultar(con, "SELECT * FROM gold_clima ORDER BY incidentes DESC"),
            "nodos": consultar(con, "SELECT * FROM gold_nodos_criticos ORDER BY eventos DESC, retraso_prom DESC, cruce"),
            "calidad": {
                "recibidos": con.execute("SELECT COUNT(*) FROM bronze_incidentes").fetchone()[0],
                "reglas": consultar(con, "SELECT * FROM silver_calidad"),
            },
            "incidentes": consultar(
                con,
                "SELECT id_reporte, hora, zona, cruce, tipo_incidente, severidad, retraso_min, latitud, longitud "
                "FROM silver_incidentes ORDER BY id_reporte",
            ),
        }
        con.execute("COMMIT")
    finally:
        con.close()
    datos["parametros"] = parametros([t["tipo_incidente"] for t in datos["tipos"]])
    return datos


@app.get("/api/municipios")
def municipios():
    """Límites municipales (GeoJSON) del mapa de criticidad."""
    return FileResponse(LIMITES, media_type="application/geo+json")


@app.get("/api/catalogos")
def catalogos():
    con = conectar()
    try:
        return leer_catalogos(con)
    finally:
        con.close()


@app.get("/api/incidentes")
def ultimos_incidentes(limit: int = Query(20, ge=1, le=500)):
    con = conectar()
    try:
        return consultar(con, "SELECT * FROM silver_incidentes ORDER BY id_reporte DESC LIMIT ?", (limit,))
    finally:
        con.close()


@app.post("/api/incidentes", status_code=201)
def registrar_incidente(incidente: IncidenteNuevo):
    """Agrega a bronze y reconstruye silver y gold en una sola transacción."""
    con = conectar()
    try:
        with transaccion(con):
            validos = leer_catalogos(con)
            for campo in CAMPOS_CATALOGO:
                valor = getattr(incidente, campo)
                if valor not in validos[campo]:
                    raise HTTPException(422, f"Valor no reconocido en '{campo}': {valor}")
            nuevo_id = con.execute(
                "SELECT COALESCE(MAX(CAST(id_reporte AS INTEGER)), 0) + 1 FROM bronze_incidentes"
            ).fetchone()[0]
            registro = incidente.model_dump(mode="json")
            registro["id_reporte"] = nuevo_id
            registro["tiempo_retraso_min"] = registro.pop("retraso_min")
            insertar_bronze(con, [registro], "web")
            total = reconstruir(con)
    finally:
        con.close()
    return {"id_reporte": nuevo_id, "total": total}
