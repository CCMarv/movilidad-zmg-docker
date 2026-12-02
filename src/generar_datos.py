"""Genera reportes sintéticos de incidentes viales de la ZMG.

Los municipios, cruces, coordenadas y el horario de los accidentes salen de la referencia
real (ver src/referencia.py). Todo lo demás son supuestos, reunidos en las constantes de
este archivo. Con la misma semilla y los mismos argumentos el resultado es idéntico.

Uso:
    python -m src.generar_datos [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD] [--registros N] [--semilla N]
"""
from __future__ import annotations

import argparse
import calendar
import csv
import datetime as dt
import math
import random
from collections import Counter
from pathlib import Path

from src.clean import BBOX_LAT, BBOX_LNG, ETIQUETAS, POBLACION_ZMG

# Supuesto de simulación: horas en las que el retraso se alarga. Es independiente de la
# hora pico que define el dashboard, para que cambiarla no altere los datos.
HORAS_CONGESTION = (7, 8, 13, 14, 15, 18, 19, 20)

REFERENCIA = Path("data/referencia")
SALIDA = Path("data/raw/incidentes_zmg.csv")
DESDE, HASTA = dt.date(2026, 9, 1), dt.date(2026, 11, 30)
REGISTROS, SEMILLA = 4500, 2026
COLUMNAS = (
    "ID_Reporte", "Fecha", "Zona", "Cruce", "Tipo_Incidente", "Severidad", "Tiempo_Retraso_Min",
    "Estado", "Latitud", "Longitud", "Hora", "Clima", "Fuente",
)

# ── Clima ────────────────────────────────────────────────────────────────────
# Días con lluvia por mes en Guadalajara, enero a diciembre (climate-data.org, 1991-2021).
DIAS_LLUVIA = (2, 1, 1, 1, 3, 13, 18, 17, 15, 7, 2, 1)
# Hora de inicio de la lluvia: predomina la tarde y la noche.
INICIO_LLUVIA = (3, 3, 2, 1, 1, 0, 0, 0, 0, 0, 0, 1, 2, 3, 5, 8, 11, 13, 13, 11, 9, 7, 5, 4)
DURACION_LLUVIA = (1, 2, 3, 4, 5)
PESO_DURACION = (2, 4, 3, 2, 1)
HORAS_DESPUES_LLUVIA = 3

# ── Volumen por tipo ─────────────────────────────────────────────────────────
# Forma horaria (0 a 23 h).
H_TRASLADOS = (1, 1, 1, 1, 2, 4, 9, 15, 15, 10, 8, 8, 10, 13, 15, 13, 10, 12, 15, 14, 11, 7, 4, 2)
H_LABORAL = (1, 1, 1, 1, 1, 3, 8, 13, 14, 13, 12, 11, 9, 8, 8, 7, 6, 5, 4, 3, 3, 2, 1, 1)
H_DIURNO = (1, 1, 1, 1, 1, 2, 6, 11, 13, 12, 11, 10, 10, 9, 9, 9, 8, 8, 7, 5, 4, 3, 2, 1)
H_MARCHAS = (0, 0, 0, 0, 0, 0, 1, 3, 7, 12, 14, 13, 12, 10, 8, 8, 9, 10, 9, 5, 3, 1, 0, 0)
H_TARDE = (1, 1, 0, 0, 0, 1, 3, 7, 8, 6, 6, 7, 9, 11, 12, 11, 11, 13, 16, 16, 13, 9, 5, 3)
H_PAREJO = (5, 4, 3, 3, 3, 4, 8, 10, 10, 9, 9, 9, 9, 10, 10, 10, 10, 10, 10, 9, 8, 7, 6, 5)
# Factor de lunes a domingo.
D_HABIL = (1.0, 1.0, 1.0, 1.05, 1.15, 0.75, 0.55)
D_OFICINA = (1.1, 1.1, 1.1, 1.05, 1.0, 0.45, 0.2)
D_OCIO = (0.9, 0.9, 0.95, 1.05, 1.35, 1.2, 0.8)
D_PAREJO = (1.0,) * 7

# tasa: peso relativo · h/d: forma horaria y semanal · lluvia: factor durante y poco después
# sev: probabilidad de Baja, Media, Alta · retraso: mediana en minutos con severidad Media
# horas: tiempo medio hasta resolverse · olvido: fracción que nunca se cierra
TIPOS: dict[str, dict] = {
    "Accidente": dict(tasa=22, h=None, d=None, lluvia=(1.6, 1.2), sev=(40, 40, 20), retraso=38, horas=2, olvido=.02,
                      fuente={"Policia": 45, "App movilidad": 25, "Reporte ciudadano": 20, "Proteccion civil": 10}),
    "Vehiculo descompuesto": dict(tasa=13, h=H_TRASLADOS, d=D_HABIL, lluvia=(1.6, 1.2), sev=(60, 32, 8), retraso=20, horas=1.5, olvido=.02,
                                  fuente={"App movilidad": 45, "Reporte ciudadano": 30, "Policia": 25}),
    "Bache": dict(tasa=12, h=H_DIURNO, d=D_HABIL, lluvia=(0.8, 1.0), sev=(55, 35, 10), retraso=10, horas=24 * 18, olvido=.15,
                  fuente={"Reporte ciudadano": 60, "App movilidad": 30, "Gobierno": 10}),
    "Congestion por evento": dict(tasa=9, h=H_TARDE, d=D_OCIO, lluvia=(1.4, 1.1), sev=(25, 45, 30), retraso=40, horas=2, olvido=.01,
                                  fuente={"App movilidad": 60, "Reporte ciudadano": 20, "Policia": 15, "Gobierno": 5}),
    "Semaforo descompuesto": dict(tasa=9, h=H_PAREJO, d=D_PAREJO, lluvia=(4.5, 2.5), sev=(25, 45, 30), retraso=30, horas=10, olvido=.04,
                                  fuente={"Reporte ciudadano": 35, "App movilidad": 25, "Policia": 20, "CFE": 15, "Gobierno": 5}),
    "Obra en vialidad": dict(tasa=8, h=H_LABORAL, d=D_OFICINA, lluvia=(0.5, 0.8), sev=(35, 45, 20), retraso=25, horas=24 * 25, olvido=.03,
                             fuente={"Gobierno": 75, "App movilidad": 15, "Reporte ciudadano": 10}),
    "Transporte publico detenido": dict(tasa=7, h=H_TRASLADOS, d=D_HABIL, lluvia=(1.6, 1.2), sev=(45, 40, 15), retraso=24, horas=2, olvido=.02,
                                        fuente={"App movilidad": 40, "Reporte ciudadano": 35, "Policia": 15, "Gobierno": 10}),
    "Señaletica erronea": dict(tasa=4, h=H_DIURNO, d=D_HABIL, lluvia=(1.0, 1.0), sev=(75, 20, 5), retraso=8, horas=24 * 30, olvido=.2,
                               fuente={"Reporte ciudadano": 60, "App movilidad": 25, "Gobierno": 15}),
    "Manifestacion": dict(tasa=4, h=H_MARCHAS, d=D_OFICINA, lluvia=(0.5, 0.8), sev=(20, 40, 40), retraso=55, horas=4, olvido=.01,
                          fuente={"Policia": 45, "Gobierno": 25, "App movilidad": 15, "Reporte ciudadano": 15}),
    # Solo ocurre con lluvia o poco después, por eso su tasa es mucho mayor.
    "Inundacion": dict(tasa=80, h=H_PAREJO, d=D_PAREJO, lluvia=(1.0, 0.5), sev=(15, 40, 45), retraso=50, horas=8, olvido=.03,
                       fuente={"Proteccion civil": 40, "Reporte ciudadano": 35, "App movilidad": 20, "CFE": 5}),
}
SOLO_CON_LLUVIA = ("Inundacion",)
RECURRENTES = ("Semaforo descompuesto", "Inundacion", "Bache")
PESO_RECURRENTE = 0.75          # fracción de esos reportes que cae en un punto conocido
PUNTOS_POR_CIEN_CRUCES = 1
BACHE_POR_DIA_LLUVIOSO = 0.15   # aumento por cada día con lluvia en la semana previa

# ── Calendario ───────────────────────────────────────────────────────────────
FESTIVOS = ((9, 16), (11, 16))
# (mes, días, horas, factor por tipo, municipios donde se concentra)
EVENTOS = (
    (9, (15,), range(17, 24), {"Congestion por evento": 5, "Transporte publico detenido": 1.5}, ("Guadalajara",)),
    (9, (16,), range(8, 15), {"Congestion por evento": 4}, ("Guadalajara",)),
    (10, (12,), range(5, 15), {"Congestion por evento": 8, "Transporte publico detenido": 3}, ("Guadalajara", "Zapopan")),
    (11, (28, 29, 30), range(16, 22), {"Congestion por evento": 2.5}, ("Guadalajara", "Zapopan")),
)
PESO_EVENTO = 0.8

# ── Municipios ───────────────────────────────────────────────────────────────
# Ajustes sobre la participación base, y factor de retraso (periferia con menos alternativas).
AJUSTE_MUNICIPIO = {"Manifestacion": {"Guadalajara": 3.0}, "Inundacion": {"Zapopan": 1.4, "Tlaquepaque": 1.5}}
FACTOR_RETRASO = {"Guadalajara": .95, "Zapopan": 1.0, "Tlaquepaque": 1.12, "Tonala": 1.05, "Tlajomulco": 1.18, "El Salto": 1.08}

# ── Retraso ──────────────────────────────────────────────────────────────────
FACTOR_SEVERIDAD = {"Baja": .55, "Media": 1.0, "Alta": 1.8}
FACTOR_PICO, FACTOR_LLUVIA, DISPERSION = 1.3, 1.2, 0.42

# ── Suciedad: fracción de reportes afectada ─────────────────────────────────
SUCIEDAD = {"duplicado": .015, "texto": .04, "fecha": .02, "hora": .008, "coordenadas": .01, "retraso": .015, "fuente": .02}
ALIAS_SUCIOS = {"Guadalajara": "GDL", "Tlaquepaque": "San Pedro Tlaquepaque", "Tlajomulco": "Tlajomulco de Zúñiga"}


def leer_csv(ruta: Path) -> list[dict]:
    with open(ruta, encoding="utf-8", newline="") as archivo:
        return list(csv.DictReader(archivo))


def elegir(rng: random.Random, pesos: dict):
    return rng.choices(list(pesos), weights=list(pesos.values()))[0]


def generar_lluvia(rng: random.Random, dias: list[dt.date]) -> dict[dt.date, range]:
    """Reparte en cada mes los días con lluvia que corresponden a los días cubiertos."""
    lluvia: dict[dt.date, range] = {}
    for anio, mes in sorted({(d.year, d.month) for d in dias}):
        del_mes = [d for d in dias if (d.year, d.month) == (anio, mes)]
        cuantos = round(DIAS_LLUVIA[mes - 1] * len(del_mes) / calendar.monthrange(anio, mes)[1])
        for dia in sorted(rng.sample(del_mes, cuantos)):
            inicio = rng.choices(range(24), weights=INICIO_LLUVIA)[0]
            duracion = rng.choices(DURACION_LLUVIA, weights=PESO_DURACION)[0]
            lluvia[dia] = range(inicio, min(inicio + duracion, 24))
    return lluvia


def fase_lluvia(lluvia: dict, dia: dt.date, hora: int) -> int | None:
    """0 si está lloviendo, 1 si llovió hace poco, None si no."""
    horas = lluvia.get(dia)
    if horas is None:
        return None
    if hora in horas:
        return 0
    return 1 if 0 <= hora - horas.stop < HORAS_DESPUES_LLUVIA else None


def eventos_en(dia: dt.date, hora: int):
    return (e for e in EVENTOS if dia.month == e[0] and dia.day in e[1] and hora in e[2])


def intensidades(dias: list[dt.date], lluvia: dict, accidentes: Counter):
    """Peso de cada combinación (tipo, día, hora)."""
    media_accidentes = sum(accidentes.values()) / (7 * 24)
    celdas, pesos = [], []
    for dia in dias:
        semana = 6 if (dia.month, dia.day) in FESTIVOS else dia.weekday()
        lluviosos = sum(dia - dt.timedelta(days=i) in lluvia for i in range(1, 8))
        for hora in range(24):
            fase = fase_lluvia(lluvia, dia, hora)
            for tipo, r in TIPOS.items():
                if r["h"] is None:   # accidentes: perfil real por día y franja de 2 horas
                    peso = r["tasa"] * accidentes[(semana, hora - hora % 2)] / 2 / media_accidentes
                else:
                    peso = r["tasa"] * r["h"][hora] * 24 / sum(r["h"]) * r["d"][semana]
                if fase is not None:
                    peso *= r["lluvia"][fase]
                elif tipo in SOLO_CON_LLUVIA:
                    peso = 0
                if tipo == "Bache":
                    peso *= 1 + BACHE_POR_DIA_LLUVIOSO * lluviosos
                for evento in eventos_en(dia, hora):
                    peso *= evento[3].get(tipo, 1)
                celdas.append((tipo, dia, hora))
                pesos.append(peso)
    return celdas, pesos


class Ubicaciones:
    """Elige municipio y cruce a partir de la referencia real."""

    def __init__(self, rng: random.Random, cruces: list[dict], perfil: list[dict]):
        self.rng = rng
        self.cruces: dict[str, list[dict]] = {}
        for c in cruces:
            if BBOX_LAT[0] <= float(c["latitud"]) <= BBOX_LAT[1] and BBOX_LNG[0] <= float(c["longitud"]) <= BBOX_LNG[1]:
                self.cruces.setdefault(c["municipio"], []).append(c)
        siniestros = Counter()
        for f in perfil:
            siniestros[f["municipio"]] += int(f["siniestros"])
        poblacion = sum(POBLACION_ZMG[m] for m in self.cruces)
        # Mitad por siniestralidad observada y mitad por población.
        self.base = {m: siniestros[m] / sum(siniestros.values()) / 2 + POBLACION_ZMG[m] / poblacion / 2 for m in sorted(self.cruces)}
        self.puntos: dict[tuple, list[dict]] = {}

    def municipio(self, tipo: str, dia: dt.date, hora: int) -> str:
        for evento in eventos_en(dia, hora):
            if tipo in evento[3] and self.rng.random() < PESO_EVENTO:
                return self.rng.choice(evento[4])
        ajuste = AJUSTE_MUNICIPIO.get(tipo, {})
        return elegir(self.rng, {m: p * ajuste.get(m, 1) for m, p in self.base.items()})

    def cruce(self, tipo: str, municipio: str) -> dict:
        todos = self.cruces[municipio]
        pesos = [int(c["siniestros"]) ** (1 if tipo == "Accidente" else .5) for c in todos]
        if tipo in RECURRENTES and self.rng.random() < PESO_RECURRENTE:
            clave = (tipo, municipio)
            if clave not in self.puntos:
                cuantos = max(4, len(todos) * PUNTOS_POR_CIEN_CRUCES // 100)
                self.puntos[clave] = self.rng.choices(todos, weights=pesos, k=cuantos)
            puntos = self.puntos[clave]
            return self.rng.choices(puntos, weights=[1 / (i + 1) for i in range(len(puntos))])[0]
        return self.rng.choices(todos, weights=pesos)[0]


def estado(rng: random.Random, reglas: dict, antiguedad_h: float) -> str:
    """Cuanto más antiguo el reporte, más probable que ya esté resuelto."""
    if rng.random() < reglas["olvido"]:
        return "No resuelto"
    if rng.expovariate(1 / reglas["horas"]) <= antiguedad_h:
        return "Resuelto"
    return "En proceso" if rng.random() < .55 else "No resuelto"


def reporte(rng: random.Random, tipo: str, dia: dt.date, hora: int, lluvia: dict, lugares: Ubicaciones, corte: dt.datetime) -> dict:
    reglas = TIPOS[tipo]
    llueve = fase_lluvia(lluvia, dia, hora) == 0 or tipo in SOLO_CON_LLUVIA
    if llueve:
        clima = "Lluvia"
    else:
        clima = "Nublado" if rng.random() < (.65 if dia in lluvia else .25) else "Despejado"
    municipio = lugares.municipio(tipo, dia, hora)
    cruce = lugares.cruce(tipo, municipio)
    pesos_sev = list(reglas["sev"])
    if clima == "Lluvia":
        pesos_sev[2] *= 1.4
    severidad = rng.choices(("Baja", "Media", "Alta"), weights=pesos_sev)[0]
    mediana = reglas["retraso"] * FACTOR_SEVERIDAD[severidad] * FACTOR_RETRASO[municipio]
    mediana *= (FACTOR_PICO if hora in HORAS_CONGESTION else 1) * (FACTOR_LLUVIA if clima == "Lluvia" else 1)
    retraso = min(max(round(rng.lognormvariate(math.log(mediana), DISPERSION)), 3), 240)
    momento = dt.datetime.combine(dia, dt.time(hora, rng.randrange(60)))
    return {
        "Fecha": dia.isoformat(),
        "Zona": municipio,
        "Cruce": cruce["cruce"],
        "Tipo_Incidente": tipo,
        "Severidad": severidad,
        "Tiempo_Retraso_Min": retraso,
        "Estado": estado(rng, reglas, (corte - momento).total_seconds() / 3600),
        "Latitud": f"{float(cruce['latitud']) + rng.gauss(0, .00025):.6f}",
        "Longitud": f"{float(cruce['longitud']) + rng.gauss(0, .00025):.6f}",
        "Hora": momento.strftime("%H:%M"),
        "Clima": clima,
        "Fuente": elegir(rng, reglas["fuente"]),
    }


def ensuciar(rng: random.Random, filas: list[dict]) -> list[dict]:
    """Imita los defectos de una captura real; la capa silver debe detectarlos."""
    def cuantas(clave: str) -> list[int]:
        return rng.sample(range(len(filas)), round(len(filas) * SUCIEDAD[clave]))

    # Duplicados: el mismo incidente reportado otra vez, a veces por otra fuente.
    copias = {i: dict(filas[i], Fuente=elegir(rng, TIPOS[filas[i]["Tipo_Incidente"]]["fuente"])) for i in cuantas("duplicado")}
    for i in cuantas("texto"):
        campo = rng.choice(("Zona", "Tipo_Incidente", "Severidad", "Clima", "Estado", "Fuente"))
        valor = filas[i][campo]
        variantes = [valor.upper(), valor.lower(), f"  {valor} "]
        variantes += [v for v in (ETIQUETAS.get(valor), ALIAS_SUCIOS.get(valor)) if v]
        filas[i][campo] = rng.choice(variantes)
    for i in cuantas("fecha"):
        filas[i]["Fecha"] = dt.date.fromisoformat(filas[i]["Fecha"]).strftime("%d/%m/%Y")
    for i in cuantas("hora"):
        filas[i]["Hora"] = rng.choice(("", "s/d", "25:00"))
    for i in cuantas("coordenadas"):
        lat, lon = filas[i]["Latitud"], filas[i]["Longitud"]
        filas[i]["Latitud"], filas[i]["Longitud"] = rng.choice((("", ""), ("0", "0"), (lon, lat)))
    for i in cuantas("retraso"):
        filas[i]["Tiempo_Retraso_Min"] = rng.choice(("", "-15", "999"))
    for i in cuantas("fuente"):
        filas[i]["Fuente"] = ""

    salida = []
    for i, fila in enumerate(filas):
        salida.append(fila)
        if i in copias:
            salida.append(copias[i])
    return salida


def generar(desde: dt.date = DESDE, hasta: dt.date = HASTA, registros: int = REGISTROS, semilla: int = SEMILLA) -> list[dict]:
    rng = random.Random(semilla)
    dias = [desde + dt.timedelta(days=i) for i in range((hasta - desde).days + 1)]
    perfil = leer_csv(REFERENCIA / "perfil.csv")
    accidentes: Counter = Counter()
    for f in perfil:
        accidentes[(int(f["dia_semana"]), int(f["hora_inicio"]))] += int(f["siniestros"])

    lluvia = generar_lluvia(rng, dias)
    celdas, pesos = intensidades(dias, lluvia, accidentes)
    sorteo = sorted(rng.choices(celdas, weights=pesos, k=registros), key=lambda c: (c[1], c[2]))
    lugares = Ubicaciones(rng, leer_csv(REFERENCIA / "cruces.csv"), perfil)
    corte = dt.datetime.combine(hasta + dt.timedelta(days=1), dt.time())
    filas = [reporte(rng, tipo, dia, hora, lluvia, lugares, corte) for tipo, dia, hora in sorteo]
    filas.sort(key=lambda f: (f["Fecha"], f["Hora"]))
    return [{"ID_Reporte": n, **fila} for n, fila in enumerate(ensuciar(rng, filas), start=1)]


def escribir(filas: list[dict], ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="") as archivo:
        salida = csv.DictWriter(archivo, fieldnames=COLUMNAS, lineterminator="\n")
        salida.writeheader()
        salida.writerows(filas)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="Genera reportes sintéticos de la ZMG")
    args.add_argument("--desde", type=dt.date.fromisoformat, default=DESDE)
    args.add_argument("--hasta", type=dt.date.fromisoformat, default=HASTA)
    args.add_argument("--registros", type=int, default=REGISTROS, help="incidentes antes de duplicados")
    args.add_argument("--semilla", type=int, default=SEMILLA)
    args.add_argument("--salida", type=Path, default=SALIDA)
    a = args.parse_args()
    filas = generar(a.desde, a.hasta, a.registros, a.semilla)
    escribir(filas, a.salida)
    print(f"{a.salida}: {len(filas)} reportes del {a.desde} al {a.hasta}")
