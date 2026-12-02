"""Construye la referencia real que usa el generador de datos.

Fuente: IIEG Jalisco, "Siniestralimap 2015-2025", licencia CC BY 4.0.
https://iieg.jalisco.gob.mx/datos-abiertos/en/dataset/sinestralimap-2015-2025

Escribe resúmenes pequeños en data/referencia/, para trabajar sin internet:
    cruces.csv         cruces con coordenadas y número de siniestros (2015-2025)
    perfil.csv         siniestros por municipio, día de la semana y franja de 2 h (2023-2025)
    municipios.geojson límites municipales simplificados, para el mapa de criticidad
                       (Fuente: INEGI, Marco Geoestadístico)

Uso:
    python -m src.referencia                 # descarga todo
    python -m src.referencia --solo-limites  # solo los límites, sin tocar los CSV
"""
from __future__ import annotations

import csv
import io
import json
import statistics
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

URL = (
    "https://iieg.jalisco.gob.mx/datos-abiertos/dataset/f8d6ac8d-b97a-4a38-9867-98a58b5c90d6/"
    "resource/1e55c212-d849-402a-847c-0bc1d388fb9c/download/siniestralimap_2015-2025.csv"
)
CARPETA = Path("data/referencia")
ANIOS_PERFIL = ("2023", "2024", "2025")
DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
# Nombre en la fuente -> nombre usado en este proyecto (sin acentos, como el resto de los datos).
MUNICIPIOS = {
    "Guadalajara": "Guadalajara",
    "Zapopan": "Zapopan",
    "San Pedro Tlaquepaque": "Tlaquepaque",
    "Tonalá": "Tonala",
    "Tlajomulco de Zúñiga": "Tlajomulco",
    "El Salto": "El Salto",
}
URL_LIMITES = "https://gaia.inegi.org.mx/wscatgeo/v2/geo/mgem/14/{}"
CLAVES_INEGI = ("039", "070", "097", "098", "101", "120")
TOLERANCIA = 0.0005      # grados (~50 m): suficiente para un mapa metropolitano


def descargar() -> list[dict]:
    """Una fila por siniestro: la fuente repite el siniestro por cada persona involucrada."""
    with urllib.request.urlopen(URL, timeout=180) as respuesta:
        texto = respuesta.read().decode("utf-8-sig")
    unicos: dict[str, dict] = {}
    for fila in csv.DictReader(io.StringIO(texto)):
        unicos.setdefault(fila["Id"], fila)
    return [f for f in unicos.values() if f["mun"] in MUNICIPIOS]


def resumir_cruces(filas: list[dict]) -> list[tuple]:
    puntos: dict[tuple, list] = defaultdict(list)
    for f in filas:
        calles = (f["calle_1"].strip(), f["calle_2"].strip())
        if not (f["x"] and f["y"]) or not all(calles) or "Desconocido" in calles:
            continue
        cruce = " / ".join(sorted(calles))
        puntos[(MUNICIPIOS[f["mun"]], cruce)].append((float(f["y"]), float(f["x"])))
    return [
        (municipio, cruce, f"{statistics.median(p[0] for p in ps):.6f}", f"{statistics.median(p[1] for p in ps):.6f}", len(ps))
        for (municipio, cruce), ps in sorted(puntos.items())
    ]


def resumir_perfil(filas: list[dict]) -> list[tuple]:
    conteo: Counter = Counter()
    for f in filas:
        if f["anio"] in ANIOS_PERFIL and f["dia_sem"] in DIAS and f["rango_hora"][:2].isdigit():
            conteo[(MUNICIPIOS[f["mun"]], DIAS.index(f["dia_sem"]), int(f["rango_hora"][:2]))] += 1
    return [(*clave, n) for clave, n in sorted(conteo.items())]


def simplificar(puntos: list, tolerancia: float) -> list:
    """Douglas-Peucker: conserva los vértices que se apartan de la recta más que la tolerancia."""
    conservar = {0, len(puntos) - 1}
    pendientes = [(0, len(puntos) - 1)]
    while pendientes:
        i, j = pendientes.pop()
        (x1, y1), (x2, y2) = puntos[i], puntos[j]
        dx, dy = x2 - x1, y2 - y1
        largo = (dx * dx + dy * dy) ** 0.5
        mayor, indice = 0.0, None
        for k in range(i + 1, j):
            x, y = puntos[k]
            # Anillo cerrado: si los extremos coinciden se mide la distancia al punto.
            d = abs(dy * (x - x1) - dx * (y - y1)) / largo if largo else ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
            if d > mayor:
                mayor, indice = d, k
        if indice is not None and mayor > tolerancia:
            conservar.add(indice)
            pendientes += [(i, indice), (indice, j)]
    return [[round(puntos[k][0], 5), round(puntos[k][1], 5)] for k in sorted(conservar)]


def descargar_limites() -> dict:
    """Polígonos municipales de INEGI, simplificados y con el nombre usado en el proyecto."""
    rasgos = []
    for clave in CLAVES_INEGI:
        with urllib.request.urlopen(URL_LIMITES.format(clave), timeout=60) as respuesta:
            rasgo = json.load(respuesta)["features"][0]
        poligonos = [
            [anillo for anillo in (simplificar(a, TOLERANCIA) for a in poligono) if len(anillo) >= 4]
            for poligono in rasgo["geometry"]["coordinates"]
        ]
        rasgos.append({
            "type": "Feature",
            "properties": {"zona": MUNICIPIOS[rasgo["properties"]["nomgeo"]], "cvegeo": f"14{clave}"},
            "geometry": {"type": "MultiPolygon", "coordinates": [p for p in poligonos if p]},
        })
    return {"type": "FeatureCollection", "features": rasgos}


def escribir_limites() -> None:
    CARPETA.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA / "municipios.geojson"
    with open(ruta, "w", encoding="utf-8", newline="\n") as archivo:
        json.dump(descargar_limites(), archivo, ensure_ascii=False, separators=(",", ":"))
    print(f"{ruta}: {ruta.stat().st_size / 1024:.0f} KB")


def escribir(nombre: str, encabezado: tuple, filas: list[tuple]) -> None:
    CARPETA.mkdir(parents=True, exist_ok=True)
    with open(CARPETA / nombre, "w", encoding="utf-8", newline="") as archivo:
        salida = csv.writer(archivo, lineterminator="\n")
        salida.writerow(encabezado)
        salida.writerows(filas)
    print(f"{CARPETA / nombre}: {len(filas)} filas")


if __name__ == "__main__":
    escribir_limites()
    if "--solo-limites" in sys.argv[1:]:
        sys.exit()
    siniestros = descargar()
    print(f"{len(siniestros)} siniestros únicos en los municipios considerados")
    escribir("cruces.csv", ("municipio", "cruce", "latitud", "longitud", "siniestros"), resumir_cruces(siniestros))
    escribir("perfil.csv", ("municipio", "dia_semana", "hora_inicio", "siniestros"), resumir_perfil(siniestros))
