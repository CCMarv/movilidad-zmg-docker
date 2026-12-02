"""Pruebas del generador de datos y del pipeline.

Uso:
    python -m unittest
"""
import json
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src import generar_datos
from src.clean import BBOX_LAT, BBOX_LNG, CATALOGOS, ETIQUETAS, POBLACION_ZMG, RETRASO_MAX, RETRASO_MIN
from src.db import conectar, consultar, transaccion
from src.gold import (
    HOLGURA_PICO, HORAS_PICO, MIN_EVENTOS_NODO, PESO_RETRASO, PESO_VOLUMEN, TIPOS_DINAMICOS, ZONAS_PRIORITARIAS,
    racha_creciente,
)
from src.pipeline import RAW_PATH, ejecutar, insertar_bronze, reconstruir


LIMITES = Path(__file__).parents[1] / "data" / "referencia" / "municipios.geojson"


class GeneradorTest(unittest.TestCase):
    def test_el_archivo_versionado_se_puede_regenerar(self):
        with tempfile.TemporaryDirectory() as carpeta:
            copia = Path(carpeta) / "copia.csv"
            generar_datos.escribir(generar_datos.generar(), copia)
            self.assertEqual(copia.read_text(encoding="utf-8"), RAW_PATH.read_text(encoding="utf-8"))


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.TemporaryDirectory()
        cls.addClassCleanup(carpeta.cleanup)
        cls.ruta = Path(carpeta.name) / "prueba.db"
        cls.resumen = ejecutar(cls.ruta)
        cls.con = conectar(cls.ruta)
        cls.addClassCleanup(cls.con.close)

    def filas(self, sql):
        return consultar(self.con, sql)

    def valor(self, sql):
        return self.con.execute(sql).fetchone()[0]

    def test_cada_reporte_queda_valido_o_descartado(self):
        reglas = self.filas("SELECT * FROM silver_calidad")
        descartados = sum(r["registros"] for r in reglas if r["accion"] == "descartado")
        self.assertGreater(descartados, 0)
        self.assertGreater(sum(r["registros"] for r in reglas if r["accion"] == "corregido"), 0)
        self.assertEqual(self.valor("SELECT COUNT(*) FROM silver_incidentes") + descartados, self.resumen["bronze"])

    def test_silver_queda_limpia(self):
        for campo, admitidos in CATALOGOS.items():
            presentes = {f[campo] for f in self.filas(f"SELECT DISTINCT {campo} FROM silver_incidentes")}
            self.assertLessEqual(presentes, {*admitidos, "Sin dato"} if campo == "fuente" else set(admitidos), campo)
        self.assertEqual({f["zona"] for f in self.filas("SELECT zona FROM gold_zona")}, set(CATALOGOS["zona"]))
        fuera = self.valor(
            f"SELECT COUNT(*) FROM silver_incidentes WHERE latitud NOT BETWEEN {BBOX_LAT[0]} AND {BBOX_LAT[1]} "
            f"OR longitud NOT BETWEEN {BBOX_LNG[0]} AND {BBOX_LNG[1]}"
        )
        self.assertEqual(fuera, 0)
        repetidos = self.filas(
            "SELECT 1 FROM silver_incidentes GROUP BY fecha, hora, zona, tipo_incidente, latitud, longitud HAVING COUNT(*) > 1"
        )
        self.assertEqual(repetidos, [])

    def test_periodo_de_tres_meses(self):
        k = self.filas("SELECT * FROM gold_kpis")[0]
        self.assertEqual((k["fecha_min"], k["fecha_max"]), (generar_datos.DESDE.isoformat(), generar_datos.HASTA.isoformat()))

    def test_la_lluvia_sigue_la_temporada(self):
        dias = [
            f["dias"] for f in self.filas(
                "SELECT substr(fecha, 6, 2) AS mes, COUNT(DISTINCT fecha) AS dias FROM silver_incidentes "
                "WHERE clima = 'Lluvia' GROUP BY mes ORDER BY mes"
            )
        ]
        self.assertEqual(dias, sorted(dias, reverse=True))
        self.assertEqual(self.valor("SELECT COUNT(*) FROM silver_incidentes WHERE tipo_incidente = 'Inundacion' AND clima <> 'Lluvia'"), 0)

    def test_indice_de_criticidad_y_prioridad(self):
        zonas = self.filas("SELECT * FROM gold_zona ORDER BY ic DESC, zona")
        self.assertTrue(all(0 <= z["ic"] <= 1 for z in zonas))
        self.assertEqual([z["prioritaria"] for z in zonas], [int(i < ZONAS_PRIORITARIAS) for i in range(len(zonas))])

    def test_aportes_margen_y_tasa(self):
        zonas = self.filas("SELECT * FROM gold_zona")
        for z in zonas:
            self.assertAlmostEqual(z["aporte_retraso"] + z["aporte_volumen"], z["ic"])
            self.assertGreater(z["margen"], 0)
            self.assertAlmostEqual(z["tasa_100k"], z["incidentes"] / POBLACION_ZMG[z["zona"]] * 100_000)

    def test_aportes_reescalados(self):
        zonas = self.filas("SELECT * FROM gold_zona")
        for campo, peso in (("aporte_retraso", PESO_RETRASO), ("aporte_volumen", PESO_VOLUMEN)):
            valores = [z[campo] for z in zonas]
            self.assertAlmostEqual(min(valores), 0)
            self.assertAlmostEqual(max(valores), peso)

    def test_senal_coherente_con_el_margen(self):
        for z in self.filas("SELECT * FROM gold_zona"):
            self.assertIn(z["senal"], ("", "indicio", "clara"))
            self.assertEqual(bool(z["senal"]), abs(z["delta"]) > z["margen"])

    def test_los_datos_respaldan_la_hora_pico(self):
        horas = {f["hora"]: f["incidentes"] for f in self.filas("SELECT * FROM gold_hora")}
        menor = min(horas[h] for h in HORAS_PICO)
        self.assertLessEqual(max(n for h, n in horas.items() if h not in HORAS_PICO), menor * (1 + HOLGURA_PICO))

    def test_grupos_de_incidente(self):
        grupos = self.filas("SELECT * FROM gold_grupo")
        self.assertEqual(sum(g["incidentes"] for g in grupos), self.resumen["silver"])
        dinamico = next(g for g in grupos if g["grupo"] == "Dinámico")
        self.assertEqual(set(dinamico["tipos"].split("|")), set(TIPOS_DINAMICOS))

    def test_retraso_fuera_de_rango_no_crea_extremos(self):
        mal = self.filas(
            "SELECT s.retraso_min, s.tipo_incidente FROM silver_incidentes s "
            "JOIN bronze_incidentes b ON CAST(b.id_reporte AS INTEGER) = s.id_reporte "
            f"WHERE b.tiempo_retraso_min <> '' AND CAST(b.tiempo_retraso_min AS REAL) NOT BETWEEN {RETRASO_MIN} AND {RETRASO_MAX}"
        )
        self.assertTrue(mal)
        self.assertTrue(all(RETRASO_MIN < f["retraso_min"] < RETRASO_MAX for f in mal))
        por_tipo = {}
        for f in mal:
            por_tipo.setdefault(f["tipo_incidente"], set()).add(f["retraso_min"])
        self.assertTrue(all(len(v) == 1 for v in por_tipo.values()))

    def test_semanas_completas(self):
        dias = self.valor("SELECT dias FROM gold_kpis")
        semanas = [f["semana"] for f in self.filas("SELECT DISTINCT semana FROM gold_semana_zona ORDER BY semana")]
        self.assertEqual(len(semanas), dias // 7)
        inicios = [date.fromisoformat(s) for s in semanas]
        self.assertTrue(all(b - a == timedelta(days=7) for a, b in zip(inicios, inicios[1:])))
        self.assertEqual(inicios[-1] + timedelta(days=6), generar_datos.HASTA)
        self.assertEqual(
            self.valor("SELECT SUM(incidentes) FROM gold_semana_zona"),
            self.valor(f"SELECT COUNT(*) FROM silver_incidentes WHERE fecha >= '{semanas[0]}'"),
        )

    def test_la_racha_cuenta_aumentos_seguidos(self):
        semanas = pd.DataFrame({"semana": list("abcde"), "zona": "x", "delta": [5.0, 1.0, 2.0, 3.0, 4.0]})
        self.assertEqual(racha_creciente(semanas, "x"), 3)
        self.assertEqual(racha_creciente(semanas.assign(delta=[1.0, 2.0, 3.0, 4.0, 0.0]), "x"), 0)
        self.assertEqual(racha_creciente(semanas, "sin reportes"), 0)

    def test_cada_municipio_tiene_limite(self):
        mapa = json.loads(LIMITES.read_text(encoding="utf-8"))
        self.assertEqual(sorted(f["properties"]["zona"] for f in mapa["features"]), sorted(CATALOGOS["zona"]))

    def test_cruces_criticos(self):
        nodos = self.filas("SELECT * FROM gold_nodos_criticos")
        limite = self.valor("SELECT p90_semaforo FROM gold_kpis")
        self.assertTrue(nodos)
        for n in nodos:
            self.assertGreaterEqual(n["eventos"], MIN_EVENTOS_NODO)
            self.assertGreaterEqual(n["retraso_prom"], limite)
        self.assertEqual(sum(z["nodos"] for z in self.filas("SELECT nodos FROM gold_zona")), len(nodos))

    def test_frontend_sin_valores_de_la_base(self):
        valores = set()
        for campo in ("zona", "tipo_incidente", "severidad", "clima", "fuente"):
            valores |= {f[campo] for f in self.filas(f"SELECT DISTINCT {campo} FROM silver_incidentes")}
        valores |= {ETIQUETAS[v] for v in valores if v in ETIQUETAS}
        estaticos = Path(__file__).parents[1] / "app" / "static"
        for archivo in ("index.html", "dashboard.js"):
            texto = (estaticos / archivo).read_text(encoding="utf-8")
            escritos = sorted(v for v in valores if re.search(rf"\b{re.escape(v)}\b", texto))
            self.assertEqual(escritos, [], archivo)


class RepeticionTest(unittest.TestCase):
    def test_repetir_no_duplica_ni_borra_registros_web(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "prueba.db"
            inicial = ejecutar(ruta)
            nuevo = {
                "id_reporte": inicial["bronze"] + 1, "fecha": "2026-12-01", "zona": "Guadalajara", "cruce": "Calle 1 / Calle 2",
                "tipo_incidente": "Bache", "severidad": "Alta", "tiempo_retraso_min": 30, "estado": "En proceso",
                "latitud": 20.67, "longitud": -103.34, "hora": "08:15", "clima": "Lluvia", "fuente": "Gobierno",
            }
            con = conectar(ruta)
            try:
                with transaccion(con):
                    insertar_bronze(con, [nuevo], "web")
                    reconstruir(con)
            finally:
                con.close()
            self.assertEqual(
                ejecutar(ruta),
                {"ingestados_ahora": 0, "bronze": inicial["bronze"] + 1, "silver": inicial["silver"] + 1},
            )


if __name__ == "__main__":
    unittest.main()
