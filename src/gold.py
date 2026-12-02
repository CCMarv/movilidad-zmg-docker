"""Capa gold: tablas agregadas que consume el dashboard."""
from __future__ import annotations

from statistics import NormalDist

import pandas as pd

from src.clean import POBLACION_ZMG, SIN_DATO

# Única definición de hora pico: la usan los indicadores, las gráficas y las acciones.
HORAS_PICO = (7, 8, 9, 13, 14, 15, 18, 19)
# La definición se revisa si una hora de fuera supera en más de esta fracción a una de dentro.
HOLGURA_PICO = 0.1
PESO_RETRASO, PESO_VOLUMEN = 0.6, 0.4
PERCENTIL_CRITICO = 0.9
ZONAS_PRIORITARIAS = 2
# Dos índices que difieren menos que esto se consideran empatados.
IC_EMPATE = 0.02
# Amplitud del margen de error del retraso promedio (aproximadamente 95 %).
Z_MARGEN = 1.96
# Semanas seguidas con el delta en aumento que ameritan revisión técnica.
SEMANAS_REVISION = 4
MIN_EVENTOS_NODO = 2
PATRON_SEMAFORO = "Semaforo"
PATRON_INFRAESTRUCTURA = "Semaforo|Bache"
PATRON_INUNDACION = "Inundacion"
# Grupos del informe original del proyecto. Todo tipo que no es dinámico se considera pasivo.
TIPOS_DINAMICOS = (
    "Semaforo descompuesto", "Congestion por evento", "Accidente", "Vehiculo descompuesto", "Manifestacion",
)
GRUPOS = ("Dinámico", "Pasivo")


def semaforos(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["tipo_incidente"].str.contains(PATRON_SEMAFORO)]


def p90_semaforo(df: pd.DataFrame) -> float:
    return float(semaforos(df)["retraso_min"].quantile(PERCENTIL_CRITICO))


def margen(desv, n, z: float = Z_MARGEN):
    """Margen de error aproximado de un promedio."""
    return (z * desv / n ** 0.5).fillna(0.0)


def reescalar(serie: pd.Series) -> pd.Series:
    """0 para el menor valor y 1 para el mayor; 0 para todos si son iguales."""
    amplitud = serie.max() - serie.min()
    return (serie - serie.min()) / amplitud if amplitud else serie * 0.0


def kpis(df: pd.DataFrame) -> pd.DataFrame:
    fallas = semaforos(df)
    return pd.DataFrame([{
        "total": len(df),
        "media_por_zona": len(df) / df["zona"].nunique(),
        "dias": (pd.Timestamp(df["fecha"].max()) - pd.Timestamp(df["fecha"].min())).days + 1,
        "retraso_promedio": float(df["retraso_min"].mean()),
        "retraso_p90": float(df["retraso_min"].quantile(PERCENTIL_CRITICO)),
        "pct_hora_pico": float(df["hora"].isin(HORAS_PICO).mean() * 100),
        "retraso_total_h": float(df["retraso_min"].sum() / 60),
        "fallas_semaforo": len(fallas),
        "fallas_graves": int((fallas["retraso_min"] >= p90_semaforo(df)).sum()),
        "p90_semaforo": p90_semaforo(df),
        "fecha_min": df["fecha"].min(),
        "fecha_max": df["fecha"].max(),
    }])


def por_semana_zona(df: pd.DataFrame) -> pd.DataFrame:
    """Retraso semanal por zona frente al general de la misma semana.

    Las semanas son ventanas de 7 días contadas hacia atrás desde la última fecha;
    los días sobrantes al inicio no forman una semana completa y se omiten.
    """
    fechas = pd.to_datetime(df["fecha"])
    fin = fechas.max()
    atras = (fin - fechas).dt.days // 7
    completas = ((fin - fechas.min()).days + 1) // 7
    base = df[atras < completas].copy()
    base["semana"] = (fin - pd.to_timedelta(atras[atras < completas] * 7 + 6, unit="D")).dt.strftime("%Y-%m-%d")
    g = base.groupby(["semana", "zona"])["retraso_min"].agg(incidentes="count", retraso_prom="mean").reset_index()
    g["retraso_general"] = g["semana"].map(base.groupby("semana")["retraso_min"].mean()).astype(float)
    g["delta"] = g["retraso_prom"] - g["retraso_general"]
    return g


def racha_creciente(semanas: pd.DataFrame, zona: str) -> int:
    """Aumentos seguidos del delta semanal de una zona que llegan hasta la última semana."""
    delta = semanas[semanas["zona"] == zona].set_index("semana")["delta"]
    serie = [delta.get(s) for s in sorted(semanas["semana"].unique())]
    racha = 0
    for anterior, actual in zip(serie[-2::-1], serie[::-1]):
        if anterior is None or actual is None or actual <= anterior:
            break
        racha += 1
    return racha


def por_zona(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("zona")["retraso_min"].agg(incidentes="count", retraso_prom="mean", desv="std").reset_index()
    g["delta"] = g["retraso_prom"] - df["retraso_min"].mean()
    desv = g.pop("desv")
    g["margen"] = margen(desv, g["incidentes"])
    # Señal: "clara" resiste la corrección por comparar todas las zonas a la vez (Bonferroni).
    z_claro = NormalDist().inv_cdf(1 - 0.025 / len(g))
    distancia = g["delta"].abs()
    g["senal"] = ""
    g.loc[distancia > g["margen"], "senal"] = "indicio"
    g.loc[distancia > margen(desv, g["incidentes"], z_claro), "senal"] = "clara"
    g["aporte_retraso"] = PESO_RETRASO * reescalar(g["retraso_prom"])
    g["aporte_volumen"] = PESO_VOLUMEN * reescalar(g["incidentes"])
    g["ic"] = g["aporte_retraso"] + g["aporte_volumen"]
    # Contexto de exposición: reportes del periodo por cada 100 mil habitantes (no entra al índice).
    g["tasa_100k"] = g["incidentes"] / g["zona"].map(POBLACION_ZMG).astype(float) * 100_000
    # Zona crítica: retrasa más que el promedio Y tiene más volumen que el promedio por zona.
    g["es_critica"] = ((g["delta"] > 0) & (g["incidentes"] > g["incidentes"].mean())).astype(int)
    g["nodos"] = g["zona"].map(nodos_criticos(df)["zona"].value_counts()).fillna(0).astype(int)
    semanas = por_semana_zona(df)
    g["racha"] = g["zona"].map(lambda z: racha_creciente(semanas, z)).astype(int)
    g = g.sort_values(["ic", "zona"], ascending=[False, True]).reset_index(drop=True)
    g["prioritaria"] = (g.index < ZONAS_PRIORITARIAS).astype(int)
    return g


def por_tipo(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("tipo_incidente")["retraso_min"].agg(incidentes="count", retraso_prom="mean", minutos="sum")
    g["horas_total"] = g.pop("minutos") / 60
    return g.reset_index().sort_values("retraso_prom", ascending=False)


def por_grupo(df: pd.DataFrame) -> pd.DataFrame:
    grupo = df["tipo_incidente"].isin(TIPOS_DINAMICOS).map({True: GRUPOS[0], False: GRUPOS[1]})
    g = df.assign(grupo=grupo).groupby("grupo")["retraso_min"].agg(
        incidentes="count", retraso_prom="mean", desv="std", minutos="sum"
    )
    g["margen"] = margen(g.pop("desv"), g["incidentes"])
    g["horas_total"] = g.pop("minutos") / 60
    g["tipos"] = df.assign(grupo=grupo).groupby("grupo")["tipo_incidente"].agg(lambda t: "|".join(sorted(set(t))))
    return g.reset_index()


def por_hora(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("hora")["retraso_min"].agg(incidentes="count", retraso_mediana="median")
    return g.reset_index()


def por_zona_hora(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby(["zona", "hora"]).size().reset_index(name="incidentes")


def por_severidad_zona(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby(["zona", "severidad"]).size().reset_index(name="incidentes")


def por_clima(df: pd.DataFrame) -> pd.DataFrame:
    inundacion = df["tipo_incidente"].str.contains(PATRON_INUNDACION)
    base = df.assign(
        falla=df["tipo_incidente"].str.contains(PATRON_INFRAESTRUCTURA),
        inundacion=inundacion,
        retraso_resto=df["retraso_min"].where(~inundacion),
    )
    g = base.groupby("clima").agg(
        incidentes=("id_reporte", "count"),
        tasa_falla=("falla", "mean"),
        tasa_inundacion=("inundacion", "mean"),
        retraso_prom=("retraso_min", "mean"),
        retraso_sin_inundacion=("retraso_resto", "mean"),
    )
    return g.reset_index().sort_values("incidentes", ascending=False)


def nodos_criticos(df: pd.DataFrame) -> pd.DataFrame:
    """Cruces con fallas de semáforo graves y repetidas.

    Falla grave: su retraso alcanza el percentil crítico de los semáforos.
    """
    fallas = semaforos(df)
    graves = fallas[fallas["retraso_min"] >= p90_semaforo(df)]
    g = graves[graves["cruce"] != SIN_DATO].groupby(["zona", "cruce"]).agg(
        eventos=("id_reporte", "count"),
        retraso_prom=("retraso_min", "mean"),
        retraso_max=("retraso_min", "max"),
        ultima_fecha=("fecha", "max"),
        latitud=("latitud", "median"),
        longitud=("longitud", "median"),
    )
    g = g[g["eventos"] >= MIN_EVENTOS_NODO].reset_index()
    return g.sort_values(["eventos", "retraso_prom", "cruce"], ascending=[False, False, True])


TABLAS = {
    "gold_kpis": kpis,
    "gold_zona": por_zona,
    "gold_tipo": por_tipo,
    "gold_grupo": por_grupo,
    "gold_hora": por_hora,
    "gold_zona_hora": por_zona_hora,
    "gold_semana_zona": por_semana_zona,
    "gold_severidad_zona": por_severidad_zona,
    "gold_clima": por_clima,
    "gold_nodos_criticos": nodos_criticos,
}
