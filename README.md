# Movilidad ZMG: seguimiento de incidentes viales en Docker

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![Licencia MIT](https://img.shields.io/badge/licencia-MIT-lightgrey)

Aplicación web para dar seguimiento a incidentes viales de la Zona Metropolitana de Guadalajara (ZMG). Un pipeline medallón carga unos 4,500 reportes en SQLite, una API en FastAPI los entrega y un dashboard en HTML los muestra y permite registrar incidentes nuevos. Todo se levanta con un solo comando de Docker Compose.

> [!NOTE]
> Los reportes son **sintéticos** (septiembre a noviembre de 2026). Sirven para probar la aplicación y no describen lo que ocurrió en la ciudad.

![Pestaña de seguimiento](docs/capturas/01_seguimiento.png)

| Pestaña | Contenido |
|---|---|
| Seguimiento | Titular, indicadores, mapa, desglose por municipio, tipo, hora, severidad y clima, hora contra retraso y calidad de los datos |
| Recomendaciones | Índice de criticidad y tasa por habitante, mapa de criticidad, vigilancia semanal, cruces críticos de semáforo y acciones propuestas |
| Registrar incidente | Formulario con selección de ubicación en el mapa y últimos registros |

Es una versión simplificada de [caso1-movilidad-zmg](https://github.com/CCMarv/caso1-movilidad-zmg): allí los datos estaban escritos dentro del HTML; aquí todas las cifras, nombres y reglas llegan de la base.

**¿Quieres entender el código?** La [guía del código](docs/guia_codigo.md) recorre el proyecto en el orden en que viaja un dato y explica cada parte con los temas del curso.

## Contenido

- [Inicio rápido](#inicio-rápido)
- [Configuración](#configuración)
- [Arquitectura](#arquitectura)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Pruebas](#pruebas)
- [Datos](#datos)
- [Criterios de presentación](#criterios-de-presentación)
- [Ejecución local sin Docker](#ejecución-local-sin-docker)
- [Solución de problemas](#solución-de-problemas)
- [Limitaciones](#limitaciones)
- [Contribuir](#contribuir)
- [Autoría y licencia](#autoría-y-licencia)

## Inicio rápido

Requisitos: Docker con Compose y conexión a internet (Chart.js, Leaflet y los mapas base se cargan desde CDN).

```bash
docker compose up --build
```

| Dirección | Qué hay |
|---|---|
| <http://localhost:8000> | Dashboard |
| <http://localhost:8000/docs> | Documentación interactiva de la API |
| <http://localhost:8000/health> | Estado del servicio |

| Acción | Comando |
|---|---|
| Arrancar en segundo plano y esperar a que esté sano | `docker compose up --build -d --wait` |
| Detener (conserva los datos) | `docker compose down` |
| Restablecer la base a los datos iniciales (borra lo capturado) | `docker compose down -v` |
| Ejecutar las pruebas | `docker compose run --rm pipeline python -m unittest` |
| Ver el registro del pipeline | `docker compose logs pipeline` |

## Configuración

| Variable | Dónde se define | Valor | Efecto |
|---|---|---|---|
| `REFRESCO_SEG` | `docker-compose.yml` (servicio `web`) | `30` | Segundos entre consultas automáticas del dashboard |
| `DB_PATH` | `Dockerfile` | `/data/movilidad.db` | Ubicación de la base, dentro del volumen `datos_zmg` |
| `RAW_PATH` | `src/pipeline.py` | `data/raw/incidentes_zmg.csv` | CSV que ingiere el pipeline |

El puerto se cambia en `ports` de `docker-compose.yml`. Los pesos, umbrales, horas pico y límites de captura no son variables de entorno: son constantes de [src/gold.py](src/gold.py) y [src/clean.py](src/clean.py), y la API los envía a la página.

## Arquitectura

```
data/raw/incidentes_zmg.csv
      │
      ▼
┌──────────────┐                        ┌──────────────────────┐
│   pipeline   │  bronze→silver→gold    │         web          │
│ (corre y     │ ─────────┐   ┌───────► │ FastAPI + HTML/JS    │ ──► navegador :8000
│  termina)    │          ▼   │         │ (queda en ejecución) │
└──────────────┘   volumen datos_zmg    └──────────────────────┘
                     movilidad.db  ◄──── registro de incidentes
```

Los dos servicios usan la misma imagen con distinto comando. `web` arranca solo si `pipeline` termina sin errores, y Docker comprueba su salud consultando `/health`.

### Capas de datos

| Capa | Tablas | Contenido |
|---|---|---|
| Bronze | `bronze_incidentes` | Datos tal como llegan (texto), con origen (`inicial` o `web`) y fecha de ingesta. Solo se agregan filas |
| Silver | `silver_incidentes`, `silver_calidad`, `dim_zona`, `dim_tiempo` | Datos tipados y limpios, y conteo de lo descartado y corregido |
| Gold | `gold_kpis`, `gold_zona`, `gold_tipo`, `gold_grupo`, `gold_hora`, `gold_zona_hora`, `gold_semana_zona`, `gold_severidad_zona`, `gold_clima`, `gold_nodos_criticos` | Agregados que consume el dashboard |

Al registrar un incidente desde la web, la fila entra en bronze y silver y gold se recalculan en la misma transacción. Reiniciar el pipeline no duplica ni borra registros.

### API

| Método y ruta | Función |
|---|---|
| `GET /api/dashboard` | Datos y parámetros que pinta el dashboard |
| `GET /api/municipios` | Límites municipales en GeoJSON |
| `GET /api/catalogos` | Valores válidos para el formulario |
| `GET /api/incidentes?limit=20` | Últimos registros |
| `POST /api/incidentes` | Registra un incidente (responde 422 si es inválido) |
| `GET /health` | Estado del servicio |

## Estructura del repositorio

```
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── LICENSE
├── data/
│   ├── raw/               # CSV de reportes (sintético)
│   └── referencia/        # Resúmenes de la fuente real y límites municipales
├── src/
│   ├── referencia.py      # Resume la fuente del IIEG y descarga límites de INEGI
│   ├── generar_datos.py   # Genera los reportes sintéticos
│   ├── clean.py           # Reglas de limpieza (silver)
│   ├── gold.py            # Agregados (gold)
│   ├── db.py              # Conexión y transacciones de SQLite
│   └── pipeline.py        # Orquesta bronze → silver → gold
├── app/
│   ├── main.py            # API FastAPI
│   └── static/            # index.html, styles.css, dashboard.js
├── tests/                 # Pruebas del generador y del pipeline
└── docs/
    ├── guia_codigo.md     # Recorrido didáctico por el código
    ├── proyecto.md        # Documento de entrega
    └── capturas/
```

## Pruebas

```bash
docker compose run --rm pipeline python -m unittest
```

Las 18 pruebas de [tests/test_pipeline.py](tests/test_pipeline.py) crean una base temporal, así que no tocan la del volumen.

| Grupo | Qué comprueban |
|---|---|
| Datos | El CSV versionado se puede regenerar idéntico; cubre los tres meses; la lluvia sigue la temporada |
| Silver | Cada reporte queda válido o descartado; sin duplicados, valores fuera de catálogo ni coordenadas fuera del área; los retrasos imposibles toman la mediana de su tipo |
| Gold | Índice de criticidad entre 0 y 1, aportes reescalados, margen, señal y tasa por habitante; los datos respaldan la hora pico; grupos de incidente; semanas completas y rachas; cruces críticos; cada municipio tiene su límite |
| Pipeline | Repetirlo no duplica ni borra los registros capturados en la web |
| Frontend | El HTML y el JavaScript no contienen nombres de municipios ni de categorías |

## Datos

| Qué | Origen |
|---|---|
| Municipios, cruces y coordenadas | Reales, de [Siniestralimap 2015-2025](https://iieg.jalisco.gob.mx/datos-abiertos/en/dataset/sinestralimap-2015-2025) (IIEG Jalisco) |
| Horario y día de la semana de los accidentes | Reales, de la misma fuente (2023-2025) |
| Reparto entre municipios | Mitad siniestralidad (IIEG), mitad población (INEGI 2020) |
| Días con lluvia por mes | [climate-data.org](https://es.climate-data.org/location/6337/), 1991-2021 |
| Límites municipales | Marco Geoestadístico de INEGI, simplificados |
| Volumen por tipo, horario del resto de tipos, severidad, retraso, estado, fuente y fechas especiales | Supuestos, en las constantes de `src/generar_datos.py` |
| Defectos de captura (duplicados, campos vacíos, formatos distintos) | Inyectados a propósito |

La fuente real solo registra siniestros viales; los demás tipos de incidente no tienen una base real.

### Reglas de limpieza

| Problema | Qué hace silver |
|---|---|
| Fecha u hora ilegible, coordenadas vacías o fuera del área, categoría desconocida | Descarta el reporte |
| Mismo incidente repetido (fecha, hora, municipio, tipo y coordenadas) | Conserva el primero |
| Mayúsculas, acentos, espacios, alias de municipio, fecha `dd/mm/aaaa` | Normaliza |
| Retraso vacío o fuera de 0–240 | Usa la mediana de su tipo (recortar inventaría valores extremos) |
| Fuente vacía | La marca como `Sin dato` |

De 4,568 reportes recibidos quedan 4,420 válidos; la pestaña de seguimiento muestra cuántos afectó cada regla.

### Regenerar los datos

```bash
docker compose run --rm -v "${PWD}/data:/app/data" pipeline python -m src.generar_datos --registros 6000
docker compose down -v
docker compose up --build
```

Admite `--desde`, `--hasta`, `--registros` y `--semilla`. Para que el cambio sea permanente, actualiza también las constantes `DESDE`, `HASTA`, `REGISTROS` y `SEMILLA` de `src/generar_datos.py`; si no, las pruebas avisan de que el archivo no coincide. `python -m src.referencia` (mismo montaje) vuelve a descargar la fuente real y los límites; con `--solo-limites` solo los segundos.

## Criterios de presentación

Siguen las reglas de visualización del proyecto original: un solo color de foco por gráfica, ejes de magnitud desde cero, severidad en un tono ordinal, área del círculo proporcional al retraso y cada visual con una lectura calculada que declara sus límites.

| Cálculo | Definición |
|---|---|
| Índice de criticidad | 0.6 × retraso + 0.4 × volumen, cada uno reescalado entre municipios (0 = el menor, 1 = el mayor). El proyecto original dividía entre el máximo, lo que aquí dejaba el orden igual al del volumen. Diferencias menores a 0.02 se anuncian como empate |
| Hora pico | 7:00–9:59, 13:00–15:59 y 18:00–19:59 (`HORAS_PICO`), única definición para indicadores, gráficas y acciones. La página avisa si una hora de fuera supera en más de 10 % a una de dentro |
| Margen de error | 1.96 × desviación / √reportes; una diferencia menor no se destaca |
| Señal | «Indicio» si la diferencia supera su margen; «clara» si además resiste la corrección por comparar todos los municipios (Bonferroni) |
| Grupos de incidente | Dinámico: semáforo, congestión por evento, accidente, vehículo descompuesto y manifestación; pasivo: el resto. Definición del informe original |
| Vigilancia semanal | Ventanas de 7 días hacia atrás desde la última fecha; revisión si el delta contra el general crece 4 semanas seguidas |
| Reportes por 100 mil hab. | Contexto; no entra al índice de criticidad |

## Ejecución local sin Docker

Con Python 3.12:

```bash
pip install -r requirements.txt
python -m src.pipeline          # crea datos/movilidad.db
uvicorn app.main:app --reload
```

## Solución de problemas

| Problema | Solución |
|---|---|
| El puerto 8000 está ocupado | Cambia el mapeo `ports` en `docker-compose.yml`, por ejemplo `"8080:8000"` |
| Cambié el CSV y no se refleja, o la base es de una versión anterior | El CSV se ingiere una sola vez: `docker compose down -v` y `docker compose up --build` |
| `web` no arranca | `docker compose logs pipeline`: `web` espera a que el pipeline termine sin errores |
| Los mapas o gráficas no aparecen | Revisa la conexión a internet (librerías desde CDN) |

## Limitaciones

- Los datos son sintéticos: sus patrones reflejan los supuestos del generador y no permiten concluir nada sobre la movilidad real.
- El índice de criticidad es relativo a los municipios comparados, y las diferencias de retraso entre ellos son pequeñas.
- La tasa por habitante usa población residente de 2020, no la población que circula; el margen de error es una aproximación y el mapa colorea municipios completos.
- No hay autenticación: la aplicación está pensada para ejecutarse localmente.
- SQLite admite una escritura a la vez; basta para este uso, no para muchos capturistas simultáneos.
- Requiere internet para cargar las librerías de gráficas y los mapas.

## Contribuir

1. Crea una rama a partir de la principal.
2. Antes de proponer cambios, ejecuta las pruebas: `docker compose run --rm pipeline python -m unittest`.
3. No escribas cifras ni nombres de municipios o categorías en `index.html` o `dashboard.js`: deben llegar de la API (una prueba lo verifica). Las reglas nuevas van como constantes en `src/gold.py` o `src/clean.py` y se envían en `parametros`.
4. Si cambias la interfaz, actualiza las capturas de `docs/capturas/`.

## Autoría y licencia

Miguel Antonio Ruiz Vidaurri (Marv), proyecto final de Programación 4, diciembre de 2026. El documento de entrega está en [docs/proyecto.md](docs/proyecto.md).

El código se distribuye bajo la [licencia MIT](LICENSE). La licencia no cubre los datos de terceros:

- Los resúmenes de `data/referencia/` derivan de *Siniestralimap 2015-2025*, IIEG Jalisco, bajo [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (modificados).
- `data/referencia/municipios.geojson` proviene del Marco Geoestadístico (Fuente: INEGI), simplificado, bajo sus [términos de libre uso](https://www.inegi.org.mx/inegi/terminos.html). La población por municipio es la de INEGI 2020.
