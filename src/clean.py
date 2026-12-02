"""Reglas de limpieza (capa silver) para Caso 1 - Movilidad ZMG.

Reciben la capa bronze (todo como texto, tal como llegó) y devuelven tablas
con tipos correctos y valores validados, más un conteo de lo descartado y corregido.
"""
from __future__ import annotations

import unicodedata

import pandas as pd

BBOX_LAT = (20.40, 20.90)
BBOX_LNG = (-103.60, -103.10)
RETRASO_MIN, RETRASO_MAX = 0, 240
SEVERIDAD_ORDEN = ["Baja", "Media", "Alta"]
SIN_DATO = "Sin dato"

# Valores admitidos por campo. Los textos de la fuente se llevan a esta forma.
CATALOGOS: dict[str, list[str]] = {
    "zona": ["El Salto", "Guadalajara", "Tlajomulco", "Tlaquepaque", "Tonala", "Zapopan"],
    "tipo_incidente": [
        "Accidente", "Bache", "Congestion por evento", "Inundacion", "Manifestacion", "Obra en vialidad",
        "Semaforo descompuesto", "Señaletica erronea", "Transporte publico detenido", "Vehiculo descompuesto",
    ],
    "severidad": SEVERIDAD_ORDEN,
    "clima": ["Despejado", "Lluvia", "Nublado"],
    "estado": ["En proceso", "No resuelto", "Resuelto"],
    "fuente": ["App movilidad", "CFE", "Gobierno", "Policia", "Proteccion civil", "Reporte ciudadano"],
}
# Otras formas en que llega escrito un municipio.
ALIAS = {"san pedro tlaquepaque": "Tlaquepaque", "tlajomulco de zuniga": "Tlajomulco", "gdl": "Guadalajara"}

# La fuente viene sin acentos: nombres con los que se muestran los valores.
ETIQUETAS: dict[str, str] = {
    "Tonala": "Tonalá",
    "Semaforo descompuesto": "Semáforo descompuesto",
    "Congestion por evento": "Congestión por evento",
    "Manifestacion": "Manifestación",
    "Señaletica erronea": "Señalética errónea",
    "Transporte publico detenido": "Transporte público detenido",
    "Vehiculo descompuesto": "Vehículo descompuesto",
    "Inundacion": "Inundación",
    "Policia": "Policía",
    "Proteccion civil": "Protección civil",
}

# INEGI 2020 — proxy estable de exposicion para tasas normalizadas
POBLACION_ZMG: dict[str, int] = {
    "Guadalajara": 1_385_629,
    "Zapopan": 1_476_491,
    "Tlaquepaque": 687_127,
    "Tonala": 569_913,
    "Tlajomulco": 727_750,
    "El Salto": 230_064,
}

COLUMNAS_SILVER = [
    "id_reporte",
    "fecha",
    "hora",
    "zona",
    "cruce",
    "tipo_incidente",
    "severidad",
    "retraso_min",
    "latitud",
    "longitud",
    "clima",
    "estado",
    "fuente",
]


def normalizar_esquema(df: pd.DataFrame) -> pd.DataFrame:
    """Nombres de columna en snake_case."""
    cols = {
        c: (
            c.strip()
            .lower()
            .replace(" ", "_")
            .replace("-", "_")
            .replace("(", "")
            .replace(")", "")
        )
        for c in df.columns
    }
    return df.rename(columns=cols)


def clave(texto: str) -> str:
    """Forma comparable de un texto: sin acentos, mayúsculas ni espacios sobrantes."""
    plano = unicodedata.normalize("NFKD", str(texto))
    return " ".join("".join(c for c in plano if not unicodedata.combining(c)).casefold().split())


def normalizar_categoria(serie: pd.Series, campo: str) -> pd.Series:
    """Valor del catálogo que corresponde a cada texto; vacío (NA) si no se reconoce."""
    mapa = {clave(v): v for v in CATALOGOS[campo]}
    if campo == "zona":
        mapa |= ALIAS
    return serie.map(lambda v: mapa.get(clave(v)))


def construir_fct_incidentes(df_raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Convierte tipos, corrige lo recuperable y descarta lo que no lo es.

    Devuelve la tabla de incidentes válidos y el conteo de reglas aplicadas.
    """
    df = normalizar_esquema(df_raw.copy())
    df["id_reporte"] = pd.to_numeric(df["id_reporte"]).astype(int)
    df = df.sort_values("id_reporte").reset_index(drop=True)

    # Fecha: se admite el formato ISO y dd/mm/aaaa.
    texto_fecha = df["fecha"].astype(str).str.strip()
    iso = pd.to_datetime(texto_fecha, format="%Y-%m-%d", errors="coerce")
    otra = pd.to_datetime(texto_fecha, format="%d/%m/%Y", errors="coerce")
    fecha_convertida = iso.isna() & otra.notna()
    df["fecha"] = iso.fillna(otra).dt.strftime("%Y-%m-%d")

    # La fuente trae la hora como "HH:MM": se conserva la parte entera.
    partes = df["hora"].astype(str).str.extract(r"^\s*(\d{1,2}):(\d{2})")
    hora = pd.to_numeric(partes[0], errors="coerce")
    hora = hora.where(hora <= 23)
    momento = partes[0].str.zfill(2) + ":" + partes[1]

    df["latitud"] = pd.to_numeric(df["latitud"], errors="coerce")
    df["longitud"] = pd.to_numeric(df["longitud"], errors="coerce")
    dentro = df["latitud"].between(*BBOX_LAT) & df["longitud"].between(*BBOX_LNG)

    sin_fuente = df["fuente"].astype(str).str.strip() == ""
    texto_corregido = pd.Series(False, index=df.index)
    desconocido = pd.Series(False, index=df.index)
    for campo in CATALOGOS:
        original = df[campo].astype(str)
        limpio = normalizar_categoria(original, campo)
        if campo == "fuente":
            limpio = limpio.mask(sin_fuente, SIN_DATO)
        desconocido |= limpio.isna()
        texto_corregido |= limpio.notna() & (limpio != original) & ~(sin_fuente & (campo == "fuente"))
        df[campo] = limpio

    cruce = df["cruce"].astype(str).str.split().str.join(" ")
    df["cruce"] = cruce.mask(cruce == "", SIN_DATO)

    # Descartes: cada reporte cuenta solo en la primera regla que incumple.
    validos = pd.Series(True, index=df.index)
    calidad: list[dict] = []

    def anotar(regla: str, accion: str, filas: pd.Series) -> None:
        calidad.append({"regla": regla, "accion": accion, "registros": int(filas.sum())})

    for regla, malos in (
        ("Fecha u hora ilegible", df["fecha"].isna() | hora.isna()),
        ("Coordenadas vacías o fuera del área", ~dentro),
        ("Categoría no reconocida", desconocido),
    ):
        anotar(regla, "descartado", validos & malos)
        validos &= ~malos

    # Mismo incidente reportado más de una vez: se conserva el primero.
    firma = df.assign(momento=momento).loc[validos, ["fecha", "momento", "zona", "tipo_incidente", "latitud", "longitud"]]
    repetido = firma.duplicated().reindex(df.index, fill_value=False)
    anotar("Reporte duplicado", "descartado", repetido)
    validos &= ~repetido

    df, hora = df[validos].copy(), hora[validos]
    df["hora"] = hora.astype(int)

    # Un retraso fuera de rango es un error de captura: recortarlo inventaría un valor extremo,
    # así que recibe el mismo trato que uno vacío.
    retraso = pd.to_numeric(df["tiempo_retraso_min"], errors="coerce")
    sin_retraso = retraso.isna()
    fuera = retraso.notna() & ~retraso.between(RETRASO_MIN, RETRASO_MAX)
    retraso = retraso.mask(fuera)
    mediana_tipo = retraso.groupby(df["tipo_incidente"]).transform("median")
    df["retraso_min"] = retraso.fillna(mediana_tipo).fillna(RETRASO_MIN).round().astype(int)

    anotar("Texto con mayúsculas, acentos, espacios o alias", "corregido", texto_corregido[validos])
    anotar("Fecha en otro formato", "corregido", fecha_convertida[validos])
    anotar("Retraso vacío (mediana de su tipo)", "corregido", sin_retraso)
    anotar("Retraso fuera de rango (mediana de su tipo)", "corregido", fuera)
    anotar("Fuente vacía", "corregido", sin_fuente[validos])

    return df[COLUMNAS_SILVER].reset_index(drop=True), pd.DataFrame(calidad)


def construir_dim_tiempo(df_fct: pd.DataFrame) -> pd.DataFrame:
    fechas = pd.to_datetime(df_fct["fecha"])
    dim = pd.DataFrame({"fecha": pd.date_range(fechas.min(), fechas.max())})
    dim["anio"] = dim["fecha"].dt.year
    dim["mes"] = dim["fecha"].dt.month
    dim["dia"] = dim["fecha"].dt.day
    dim["fecha"] = dim["fecha"].dt.strftime("%Y-%m-%d")
    return dim


def construir_dim_zona(df_fct: pd.DataFrame) -> pd.DataFrame:
    dim = df_fct[["zona"]].drop_duplicates().reset_index(drop=True)
    dim["id_zona"] = dim.index + 1
    dim["poblacion"] = dim["zona"].map(POBLACION_ZMG).astype("Int64")
    return dim
