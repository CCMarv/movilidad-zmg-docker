# Guía del código: cómo funciona Movilidad ZMG

Esta guía recorre el proyecto en el orden en que viaja un dato: del archivo CSV a los contenedores, de bronze a gold, de la base a la API y de la API al navegador. Sirve para estudiar el código y para explicarlo en una exposición.

Cada sección tiene tres partes:

- **Qué hace** la pieza y el fragmento de código que la resume, con enlace al archivo y la línea.
- Un recuadro **Tema del curso** que nombra el concepto, dónde aparece y por qué se eligió.
- **Decisiones y casos límite**: por qué está hecho así y qué pasaría de otra manera.

Los enlaces apuntan a la línea donde empieza cada fragmento. Si el código cambia, el nombre de la función sigue siendo la referencia buena.

## Contenido

0. [Mapa general](#0-mapa-general)
1. [Docker: empaquetar y orquestar](#1-docker-empaquetar-y-orquestar)
2. [Origen de los datos](#2-origen-de-los-datos)
3. [Bronze: guardar lo que llega](#3-bronze-guardar-lo-que-llega)
4. [Silver: limpiar y validar](#4-silver-limpiar-y-validar)
5. [Gold: agregar para el dashboard](#5-gold-agregar-para-el-dashboard)
6. [La base de datos y la concurrencia](#6-la-base-de-datos-y-la-concurrencia)
7. [La API con FastAPI](#7-la-api-con-fastapi)
8. [El navegador](#8-el-navegador)
9. [Pruebas](#9-pruebas)
10. [Un incidente de principio a fin](#10-un-incidente-de-principio-a-fin)
11. [Glosario](#11-glosario)

---

## 0. Mapa general

```
              ┌────────────────────── imagen movilidad-zmg ──────────────────────┐
CSV ──► servicio pipeline:  bronze ──► silver ──► gold ──┐                       │
              │                                          ▼                       │
              │                           volumen datos_zmg (movilidad.db)       │
              │                                          ▲                       │
navegador ◄─► servicio web: FastAPI ── lee gold ─────────┘                       │
              │             └── POST /api/incidentes: bronze + reconstruir ──────┘
```

| Tema del curso | Dónde aparece |
|---|---|
| Docker y Compose | [Dockerfile](../Dockerfile), [docker-compose.yml](../docker-compose.yml), [.dockerignore](../.dockerignore) |
| Pipeline medallón | [src/pipeline.py](../src/pipeline.py), [src/clean.py](../src/clean.py), [src/gold.py](../src/gold.py) |
| Concurrencia y transacciones | [src/db.py](../src/db.py), [app/main.py](../app/main.py), [app/static/dashboard.js](../app/static/dashboard.js) |
| API y web | [app/main.py](../app/main.py), [app/static/](../app/static/) |

Una idea atraviesa todo el proyecto: **cada regla vive en un solo lugar**. Las constantes se definen en Python (`src/clean.py`, `src/gold.py`), la API las envía y la página las usa. Así el HTML no contiene ni cifras ni nombres de municipios, y cambiar una regla no exige tocar tres archivos.

---

## 1. Docker: empaquetar y orquestar

### 1.1 La imagen: `Dockerfile`

[Dockerfile](../Dockerfile#L1) describe cómo construir la imagen, paso a paso. Cada instrucción crea una **capa**; Docker reutiliza las capas que no cambiaron.

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/movilidad.db

WORKDIR /app

# Las dependencias van antes que el código para aprovechar la caché de capas.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY app/ ./app/
COPY tests/ ./tests/
COPY data/ ./data/
```

- `python:3.12-slim` es una imagen base pequeña con Python ya instalado.
- `ENV` fija variables para todos los contenedores: `PYTHONUNBUFFERED` hace que los `print` aparezcan de inmediato en `docker compose logs`, y `DB_PATH` indica dónde vive la base ([src/db.py:11](../src/db.py#L11) la lee con `os.getenv`).
- **Orden de capas:** `requirements.txt` se copia e instala antes que el código. Cuando una capa cambia, Docker rehace esa y todas las que le siguen. Si solo cambia `app/main.py`, se reconstruye desde `COPY app/` hacia abajo y se reutiliza la capa de `pip install` (la más lenta), así que tarda segundos. Si cambia `requirements.txt`, se rehace desde su `COPY`: se vuelven a instalar las dependencias y a copiar todo el código.
- `--no-cache-dir` evita guardar la caché de pip dentro de la imagen.

```dockerfile
# Usuario sin privilegios, dueño de la carpeta donde vive la base.
RUN useradd --create-home appuser && mkdir /data && chown appuser /data
USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- `USER appuser`: el proceso no corre como `root`. Si alguien aprovechara una falla de la aplicación, tendría menos permisos dentro del contenedor.
- `/data` pertenece a `appuser` porque ahí se monta el volumen y SQLite necesita escribir.
- `--host 0.0.0.0`: dentro del contenedor, `localhost` solo es visible para el propio contenedor; escuchar en todas las interfaces permite que el puerto publicado llegue a Uvicorn.
- `CMD` es el comando por defecto. El servicio `pipeline` lo sustituye por otro (ver 1.2).

[.dockerignore](../.dockerignore#L1) excluye del *contexto de construcción* lo que la imagen no necesita (`.git`, `__pycache__`, la base local `datos`, `docs`). La construcción es más rápida y no se filtran archivos ajenos.

### 1.2 Los servicios: `docker-compose.yml`

[docker-compose.yml](../docker-compose.yml#L1) define **una imagen y dos servicios**:

```yaml
services:
  # Corre una vez: CSV -> bronze -> silver -> gold, y termina.
  pipeline:
    build: .
    image: movilidad-zmg
    command: python -m src.pipeline
    volumes:
      - datos_zmg:/data

  # Sirve la API y el dashboard. Espera a que el pipeline termine bien.
  web:
    image: movilidad-zmg
    pull_policy: never
    depends_on:
      pipeline:
        condition: service_completed_successfully
```

- `pipeline` construye la imagen (`build: .`) y le pone nombre; `web` reutiliza esa misma imagen. `pull_policy: never` impide que Compose intente descargarla de Docker Hub.
- `command` sustituye el `CMD` del Dockerfile: la misma imagen hace dos trabajos distintos.
- `depends_on` con `service_completed_successfully` convierte el arranque en una secuencia: `web` solo inicia si el pipeline **terminó** con código de salida 0. Si la limpieza falla, la web no sirve datos a medias.

```yaml
    environment:
      # Segundos entre consultas automáticas del dashboard.
      REFRESCO_SEG: 30
    ports:
      - "8000:8000"
    volumes:
      - datos_zmg:/data
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 10s
      timeout: 5s
      retries: 3
      start_period: 5s
    restart: unless-stopped

volumes:
  datos_zmg:
```

- `environment` configura sin reconstruir la imagen: [app/main.py:33](../app/main.py#L33) lee `REFRESCO_SEG`.
- `ports` publica el puerto: `"anfitrión:contenedor"`.
- **Volumen nombrado** `datos_zmg`: los dos servicios montan el mismo almacenamiento en `/data`. El contenedor es desechable, el volumen no: la base sobrevive a `down`, `restart` y reconstrucciones. Solo `down -v` lo borra.
- `healthcheck`: Docker ejecuta el comando cada 10 s dentro del contenedor y marca el servicio como *healthy* o *unhealthy*. Se usa Python porque la imagen `slim` no trae `curl`. `/health` no solo responde: consulta la base, así que comprueba la aplicación completa.
- `restart: unless-stopped`: si Uvicorn se cae, Docker lo levanta otra vez.

### 1.3 Ciclo de vida

| Comando | Qué pasa |
|---|---|
| `docker compose up --build` | Construye la imagen, crea el volumen si no existe, corre `pipeline`, espera a que termine y arranca `web` |
| `docker compose up -d --wait` | Igual, en segundo plano, y no devuelve el control hasta que `web` esté *healthy* |
| `docker compose down` | Borra contenedores y red; **conserva** el volumen |
| `docker compose down -v` | Borra también el volumen: la base vuelve al CSV inicial |
| `docker compose run --rm pipeline python -m unittest` | Contenedor temporal con otro comando; `--rm` lo elimina al terminar |

La diferencia entre las dos formas de `down` está en dónde viven los datos. Los incidentes registrados no se guardan dentro de los contenedores, sino en el volumen: borrar los contenedores no los toca, y al siguiente `up` los nuevos montan el mismo `/data`. Con `-v` desaparece el volumen, y el pipeline parte de una base vacía que llena otra vez con el CSV.

**Decisiones y casos límite**

- **`web` espera a que el pipeline termine, no solo a que arranque.** Un `depends_on` sin `condition` solo ordena el inicio: `web` arrancaría sin esperar el resultado, aunque el pipeline fallara. Con un volumen vacío no existirían las tablas, `/health` fallaría y el servicio quedaría *unhealthy*. Con un volumen de una ejecución anterior sería menos visible: serviría los datos viejos como si todo estuviera bien.

> **Tema del curso: contenedores, imágenes y volúmenes.** La imagen es la receta inmutable; el contenedor, una ejecución desechable; el volumen, el estado que debe persistir. Separar estos tres es lo que permite reconstruir la aplicación sin perder los incidentes capturados. Compose describe todo en un archivo declarativo, así que cualquiera reproduce el entorno con un comando.

---

## 2. Origen de los datos

Antes del pipeline hay dos programas que se ejecutan a mano, no en cada arranque:

- [src/referencia.py](../src/referencia.py#L48) descarga *Siniestralimap* (IIEG) y lo resume en `data/referencia/cruces.csv` y `perfil.csv`; también descarga los límites municipales de INEGI y los simplifica con el algoritmo de Douglas-Peucker ([`simplificar`](../src/referencia.py#L80)).
- [src/generar_datos.py](../src/generar_datos.py#L291) produce `data/raw/incidentes_zmg.csv` con unos 4,500 reportes sintéticos.

El generador es **reproducible**: todo el azar sale de un solo `random.Random(semilla)`.

```python
def generar(desde: dt.date = DESDE, hasta: dt.date = HASTA, registros: int = REGISTROS, semilla: int = SEMILLA) -> list[dict]:
    rng = random.Random(semilla)
```

Con la misma semilla sale el mismo archivo, byte por byte; una prueba lo comprueba (sección 9).

Además, [`ensuciar`](../src/generar_datos.py#L258) inyecta a propósito los defectos de una captura real, en las proporciones de `SUCIEDAD`. Cada uno tiene una regla en silver (sección 4) que lo atiende:

| Defecto inyectado | Qué hace silver |
|---|---|
| El mismo incidente repetido, a veces con otra fuente | Lo descarta como duplicado; la fuente no forma parte de la comparación |
| Mayúsculas, espacios, acentos o alias de municipio (`GDL`) | Lo lleva al valor del catálogo |
| Fecha como `dd/mm/aaaa` | La lee con el segundo formato admitido |
| Hora vacía, `"s/d"` o `"25:00"` | Descarta el reporte |
| Coordenadas vacías, en cero o invertidas | Descarta el reporte por caer fuera del área |
| Retraso vacío, `-15` o `999` | Usa la mediana de su tipo de incidente |
| Fuente vacía | La marca como `Sin dato` |

Por ejemplo, así se inyectan los retrasos:

```python
    for i in cuantas("retraso"):
        filas[i]["Tiempo_Retraso_Min"] = rng.choice(("", "-15", "999"))
```

Sin estos defectos, la capa silver no tendría nada que demostrar.

**Decisiones y casos límite**

- **El azar sale de una instancia propia, no del módulo `random`.** Las funciones globales (`random.choice`, `random.random`…) comparten un solo estado en todo el programa: cualquier otro código que las llamara movería la secuencia y el archivo saldría distinto. `random.Random(semilla)` tiene su estado aparte, y como `rng` se pasa de función en función, queda a la vista quién consume azar.

---

## 3. Bronze: guardar lo que llega

El orquestador es [src/pipeline.py](../src/pipeline.py#L66). Su función `ejecutar` hace todo dentro de **una transacción**:

```python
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
```

Bronze guarda **todo como texto**, sin corregir nada, más dos columnas de linaje: `origen` (`inicial` o `web`) e `ingestado_en` ([`crear_bronze`](../src/pipeline.py#L27)).

```python
def insertar_bronze(con: sqlite3.Connection, registros: list[dict], origen: str) -> None:
    """Bronze solo agrega filas: guarda el dato como texto, sin corregirlo."""
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    columnas = [*COLUMNAS_BRONZE, "origen", "ingestado_en"]
    con.executemany(
        f"INSERT INTO bronze_incidentes ({', '.join(columnas)}) VALUES ({', '.join('?' * len(columnas))})",
        [(*(str(r[c]) for c in COLUMNAS_BRONZE), origen, ahora) for r in registros],
    )
```

- Los valores van como parámetros `?`, nunca pegados al texto SQL: así un cruce llamado `O'Higgins` no rompe la consulta ni permite inyección SQL.
- `executemany` inserta miles de filas en una sola llamada.

**Idempotencia.** El CSV se ingiere una sola vez:

```python
def ingestar_archivo(con: sqlite3.Connection, ruta: Path) -> int:
    """Carga el archivo inicial una sola vez, para no duplicar al reiniciar."""
    if con.execute("SELECT 1 FROM bronze_incidentes WHERE origen = 'inicial' LIMIT 1").fetchone():
        return 0
```

Cada `docker compose up` vuelve a correr el pipeline. Gracias a esta comprobación, correrlo una o diez veces deja la base igual ([src/pipeline.py:45](../src/pipeline.py#L45)).

**Reconstrucción.** Silver y gold no se actualizan fila por fila: se **recalculan completas a partir de bronze** ([`reconstruir`](../src/pipeline.py#L54)). Es más simple y garantiza que una regla nueva de limpieza se aplique también a los datos viejos. La misma función la usa la API al registrar un incidente.

```python
def reconstruir(con: sqlite3.Connection) -> int:
    """Recalcula silver y gold a partir de bronze. La usan el pipeline y la API."""
    silver, calidad = construir_fct_incidentes(leer(con, "SELECT * FROM bronze_incidentes"))
```

**Decisiones y casos límite**

- **Bronze no usa números ni fechas.** Convertir al ingresar obligaría a rechazar o alterar `"s/d"`, `"25:00"` o `05/09/2026` antes de guardarlos. Como `TEXT`, queda exactamente lo que llegó, y silver decide qué se puede recuperar.
- **Sin la comprobación de `ingestar_archivo`, cada arranque duplicaría el CSV.** Silver descartaría las copias como duplicados, así que los incidentes válidos no cambiarían; pero bronze crecería en cada `up`, y la página mostraría cada vez más reportes recibidos y descartados que nunca existieron.
- **Reconstruir todo cambia rapidez por simplicidad.** La ventaja es que silver y gold siempre corresponden a bronze y a las reglas vigentes, sin código aparte para actualizar. El costo es que registrar un solo incidente reprocesa todo el historial mientras se tiene el permiso de escritura (sección 6). Con unos miles de filas es aceptable; el trabajo crece con cada reporte, y con muchos más convendría actualizar solo lo afectado.

> **Tema del curso: arquitectura medallón.** Bronze es la fuente de verdad inmutable (solo se agrega); silver, la versión confiable; gold, la lista para consumir. Como bronze nunca se corrige, cualquier error de limpieza se arregla cambiando la regla y reconstruyendo, sin perder el dato original.

---

## 4. Silver: limpiar y validar

[src/clean.py](../src/clean.py#L104) convierte bronze en una tabla tipada y confiable con pandas. Primero define las reglas como constantes: área válida, rango del retraso y **catálogos** de valores admitidos.

```python
BBOX_LAT = (20.40, 20.90)
BBOX_LNG = (-103.60, -103.10)
RETRASO_MIN, RETRASO_MAX = 0, 240
```

**Normalizar texto.** `"  TLAQUEPAQUE "`, `"San Pedro Tlaquepaque"` y `"tlaquepaque"` deben ser el mismo municipio. [`clave`](../src/clean.py#L90) quita acentos, mayúsculas y espacios sobrantes; [`normalizar_categoria`](../src/clean.py#L96) busca esa clave en el catálogo (más los alias) y deja vacío lo que no reconoce.

```python
def normalizar_categoria(serie: pd.Series, campo: str) -> pd.Series:
    """Valor del catálogo que corresponde a cada texto; vacío (NA) si no se reconoce."""
    mapa = {clave(v): v for v in CATALOGOS[campo]}
    if campo == "zona":
        mapa |= ALIAS
    return serie.map(lambda v: mapa.get(clave(v)))
```

**Convertir tipos sin romperse.** `errors="coerce"` convierte lo ilegible en `NaN`/`NaT` en lugar de lanzar una excepción. Así las fechas admiten dos formatos:

```python
    iso = pd.to_datetime(texto_fecha, format="%Y-%m-%d", errors="coerce")
    otra = pd.to_datetime(texto_fecha, format="%d/%m/%Y", errors="coerce")
```

Sin `errors="coerce"`, un solo valor ilegible lanzaría `ValueError`, la transacción se revertiría y el pipeline entero fallaría por una fila. La hora tiene además dos filtros previos: una expresión regular extrae `HH:MM`, así que `"s/d"` queda vacío por no coincidir; `"25:00"` sí coincide, y lo elimina `hora.where(hora <= 23)`.

**Descartar y contar.** Cada regla anota cuántos registros afectó, y cada reporte cuenta solo en la primera regla que incumple: la máscara `validos` se anota como `validos & malos` y enseguida excluye esas filas (`validos &= ~malos`), de modo que las reglas siguientes ya no las cuentan. Ese conteo es la tabla `silver_calidad`, que la página muestra.

```python
    for regla, malos in (
        ("Fecha u hora ilegible", df["fecha"].isna() | hora.isna()),
        ("Coordenadas vacías o fuera del área", ~dentro),
        ("Categoría no reconocida", desconocido),
    ):
        anotar(regla, "descartado", validos & malos)
        validos &= ~malos
```

Todo es **vectorizado**: `validos` es una serie de booleanos y `&`, `|`, `~` operan sobre todas las filas a la vez, sin bucles por fila.

**Duplicados.** Dos reportes con la misma fecha, hora, municipio, tipo y coordenadas son el mismo incidente; `duplicated()` conserva el primero ([src/clean.py:161](../src/clean.py#L161)).

**Imputar el retraso.** Un retraso vacío o imposible (fuera de 0–240) toma la mediana de su tipo de incidente. Recortar `999` a `240` inventaría un valor extremo; la mediana del tipo es un valor típico.

```python
    retraso = pd.to_numeric(df["tiempo_retraso_min"], errors="coerce")
    sin_retraso = retraso.isna()
    fuera = retraso.notna() & ~retraso.between(RETRASO_MIN, RETRASO_MAX)
    retraso = retraso.mask(fuera)
    mediana_tipo = retraso.groupby(df["tipo_incidente"]).transform("median")
    df["retraso_min"] = retraso.fillna(mediana_tipo).fillna(RETRASO_MIN).round().astype(int)
```

`groupby(...).transform("median")` devuelve una serie del mismo largo que `df`, con la mediana del grupo de cada fila, lista para `fillna`.

**Dimensiones.** [`construir_dim_tiempo`](../src/clean.py#L187) y [`construir_dim_zona`](../src/clean.py#L197) crean tablas de apoyo (calendario completo y municipios con su población), al estilo de un modelo estrella.

**Decisiones y casos límite**

- **La mediana se calcula por tipo, no sobre todos los reportes.** El retraso depende mucho del tipo de incidente: una manifestación suele detener el tránsito mucho más que una señalética errónea. Una mediana general alargaría los reportes de los tipos leves, acortaría los de los graves y acercaría entre sí los promedios que el dashboard compara.

> **Tema del curso: calidad de datos.** Silver no confía en la entrada: valida contra catálogos, convierte tipos de forma tolerante, elimina duplicados e imputa con un criterio explícito. Y deja evidencia de lo que hizo: un dato descartado sin contarlo es un dato perdido sin explicación.

---

## 5. Gold: agregar para el dashboard

[src/gold.py](../src/gold.py#L1) produce tablas pequeñas, ya calculadas, para que la API solo tenga que leerlas. Empieza con las constantes que definen las reglas de negocio:

```python
# Única definición de hora pico: la usan los indicadores, las gráficas y las acciones.
HORAS_PICO = (7, 8, 9, 13, 14, 15, 18, 19)
# La definición se revisa si una hora de fuera supera en más de esta fracción a una de dentro.
HOLGURA_PICO = 0.1
PESO_RETRASO, PESO_VOLUMEN = 0.6, 0.4
PERCENTIL_CRITICO = 0.9
```

Cada tabla es una función que recibe silver y devuelve un DataFrame. El diccionario `TABLAS` las reúne, y `reconstruir` lo recorre para crearlas todas:

```python
TABLAS = {
    "gold_kpis": kpis,
    "gold_zona": por_zona,
    "gold_tipo": por_tipo,
```

Para calcular una tabla nueva basta escribir la función y añadir una línea aquí ([src/gold.py:193](../src/gold.py#L193)); para mostrarla hay más pasos, descritos al final de esta sección.

**Agregaciones con nombre.** El patrón más repetido es `groupby` + `agg`:

```python
def por_tipo(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("tipo_incidente")["retraso_min"].agg(incidentes="count", retraso_prom="mean", minutos="sum")
```

**El índice de criticidad** ([`por_zona`](../src/gold.py#L101)) combina retraso y volumen. Están en unidades y magnitudes distintas (decenas de minutos frente a cientos de reportes): sumados directamente, el volumen decidiría casi todo el resultado y los pesos no significarían nada. Por eso cada uno se **reescala** entre 0 (el menor municipio) y 1 (el mayor) antes de ponderarlo:

```python
def reescalar(serie: pd.Series) -> pd.Series:
    """0 para el menor valor y 1 para el mayor; 0 para todos si son iguales."""
    amplitud = serie.max() - serie.min()
    return (serie - serie.min()) / amplitud if amplitud else serie * 0.0
```

El caso `else` cubre que todos los municipios tengan el mismo valor (o que solo haya uno): la amplitud es 0 y dividir daría `0/0`, es decir `NaN`, que se propagaría al índice. Si nadie se distingue en ese componente, aporta 0 a todos.

```python
    g["aporte_retraso"] = PESO_RETRASO * reescalar(g["retraso_prom"])
    g["aporte_volumen"] = PESO_VOLUMEN * reescalar(g["incidentes"])
    g["ic"] = g["aporte_retraso"] + g["aporte_volumen"]
```

**Margen de error.** Un promedio de pocos reportes es menos confiable. [`margen`](../src/gold.py#L42) calcula 1.96 × desviación / √n (95 % aproximado); la página solo destaca una diferencia si la supera, y la llama «clara» si además resiste la corrección de Bonferroni por comparar seis municipios a la vez.

**Cruces críticos** ([`nodos_criticos`](../src/gold.py#L174)): fallas de semáforo cuyo retraso alcanza el percentil 90, agrupadas por cruce, con al menos `MIN_EVENTOS_NODO` eventos.

**Cómo agregar una tabla al dashboard.** Por ejemplo, `gold_fuente`, con los reportes de cada fuente:

1. En [src/gold.py](../src/gold.py#L193), escribir `por_fuente(df)`, que recibe silver y devuelve un DataFrame, y registrarla en `TABLAS` como `"gold_fuente": por_fuente`. El pipeline y la API ya la crean y la recalculan.
2. En [`dashboard`](../app/main.py#L101), añadir la consulta al diccionario: `"fuentes": consultar(con, "SELECT * FROM gold_fuente")`, dentro de la misma transacción.
3. En [index.html](../app/static/index.html), poner un elemento vacío con su `id`.
4. En [dashboard.js](../app/static/dashboard.js), escribir la función que lo llena con `d.fuentes` y llamarla desde `pintarSeguimiento`. Los nombres salen de los datos (con `t()` para etiquetas y texto seguro), nunca escritos a mano.
5. Añadir una prueba en [tests/test_pipeline.py](../tests/test_pipeline.py) y reconstruir con `docker compose up --build`.

> **Tema del curso: capa gold y separación de responsabilidades.** Los cálculos pesados ocurren una vez, al escribir, y no en cada consulta. La API solo hace `SELECT`, y la página solo dibuja. Las constantes de este archivo son la única fuente de verdad: la API las envía en `parametros` y el navegador no define umbrales propios.

---

## 6. La base de datos y la concurrencia

La aplicación tiene varios actores que tocan la misma base al mismo tiempo: el pipeline, cada petición a la API y, dentro de la API, varias peticiones simultáneas. Esta sección explica cómo se evita que se estorben.

### 6.1 Conexiones: `conectar`

```python
def conectar(ruta: Path | None = None) -> sqlite3.Connection:
    ruta = Path(ruta or DB_PATH)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: las transacciones se abren y cierran explícitamente.
    con = sqlite3.connect(ruta, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con
```

- `isolation_level=None` desactiva las transacciones implícitas del módulo `sqlite3`: el código decide exactamente dónde empieza y termina cada una.
- `timeout=10`: si la base está bloqueada por otro, esta conexión **espera** hasta 10 segundos en lugar de fallar de inmediato.
- Cada petición abre **su propia conexión** y la cierra en `finally` ([src/db.py:14](../src/db.py#L14)). Un objeto de conexión de `sqlite3` no debe compartirse entre hilos.

### 6.2 Transacciones: todo o nada

```python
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
```

[`transaccion`](../src/db.py#L23) es un **administrador de contexto**: se usa con `with`, y garantiza que el bloque termine en `COMMIT` si todo salió bien o en `ROLLBACK` si hubo cualquier excepción. Al registrar un incidente se inserta en bronze y se recrean 14 tablas; si algo falla a la mitad, la base queda exactamente como estaba.

Se atrapa `BaseException` y no solo `Exception` para revertir también ante interrupciones como `KeyboardInterrupt`. El `raise` posterior vuelve a lanzar el error original: la función no lo oculta, solo limpia antes de dejarlo pasar. Gracias a eso, el `422` que la API lanza dentro del bloque llega al cliente, y no se intenta un `COMMIT` después del `ROLLBACK`.

Por la misma razón, [`reemplazar_tabla`](../src/db.py#L43) no usa `DataFrame.to_sql`: esa función confirma por su cuenta y rompería la transacción.

### 6.3 `BEGIN IMMEDIATE` como candado

SQLite permite muchos lectores a la vez, pero **un solo escritor**. Con un `BEGIN` normal (diferido), la transacción no pide el permiso de escritura hasta su primera escritura. Imagina dos capturistas que guardan al mismo tiempo:

| Paso | Petición A | Petición B |
|---|---|---|
| 1 | `BEGIN`; lee `MAX(id) + 1` = 4569 | `BEGIN`; lee `MAX(id) + 1` = 4569 |
| 2 | Toma el permiso de escritura e inserta; para confirmar, espera a que B suelte su lectura | Intenta escribir: el permiso lo tiene A, así que espera a A |

Cada una espera a la otra: es un **interbloqueo** (*deadlock*). SQLite lo detecta y cancela a B con `database is locked`, así que un capturista ve un error sin haber hecho nada mal. Y sin un motor que lo detectara, ambas guardarían el id 4569: una **condición de carrera**.

`BEGIN IMMEDIATE` pide el permiso de escritura **al inicio**. La petición B espera (gracias a `timeout=10`) hasta que A confirma, y entonces lee `MAX(id)` ya actualizado: 4570. El candado convierte la sección crítica en una secuencia.

```python
        with transaccion(con):
            validos = leer_catalogos(con)
            ...
            nuevo_id = con.execute(
                "SELECT COALESCE(MAX(CAST(id_reporte AS INTEGER)), 0) + 1 FROM bronze_incidentes"
            ).fetchone()[0]
            ...
            insertar_bronze(con, [registro], "web")
            total = reconstruir(con)
```

([app/main.py:164](../app/main.py#L164))

### 6.4 Lecturas consistentes

`/api/dashboard` hace trece consultas. Sin transacción, un registro podría terminar entre la lectura de `gold_kpis` y la de `gold_zona`, y la página mostraría un total que no cuadra con el desglose. Por eso la lectura completa va dentro de un `BEGIN … COMMIT`: todas las tablas corresponden al mismo momento ([app/main.py:105](../app/main.py#L105)).

```python
        # Una sola transacción de lectura: todas las tablas corresponden al mismo momento.
        con.execute("BEGIN")
```

### 6.5 ¿Quién atiende las peticiones en paralelo?

Las rutas de [app/main.py](../app/main.py#L100) están escritas con `def`, no con `async def`. FastAPI ejecuta las funciones `def` en un **grupo de hilos** (*thread pool*), así que varias peticiones se atienden a la vez sin bloquear el servidor mientras una espera a SQLite. Es la opción adecuada porque `sqlite3` es una biblioteca bloqueante: con `async def`, una consulta lenta detendría el bucle de eventos y con él todas las demás peticiones. Lo mismo pasaría con la espera del candado: un registro que aguardara su turno podría congelar el servidor entero hasta 10 segundos.

La coordinación entre esos hilos no la hace Python con `threading.Lock`, sino la propia base: conexión propia por petición, `BEGIN IMMEDIATE` para escribir y `timeout` para esperar turno.

### 6.6 Concurrencia en el navegador

El navegador también tiene su problema de carrera. Puede haber dos consultas en camino, por ejemplo la periódica y la que se fuerza al guardar un incidente. Si la más antigua termina **después**, pintaría datos viejos, sin el incidente recién guardado, encima de los nuevos. [`refrescar`](../app/static/dashboard.js#L595) numera cada consulta y descarta las respuestas que ya no son la última:

```javascript
async function refrescar() {
  const turno = ++ultimaPeticion;
  limites ??= await api('/api/municipios');
  const datos = await api('/api/dashboard');
  if (turno !== ultimaPeticion) return;           // hay una consulta más reciente en curso
```

Y [`ciclo`](../app/static/dashboard.js#L622) cancela el temporizador pendiente con `clearTimeout` antes de programar el siguiente, para que guardar un incidente (que fuerza una consulta) no deje dos ciclos corriendo en paralelo.

> **Tema del curso: concurrencia, secciones críticas y transacciones.** Leer el último id y escribir el siguiente es una sección crítica: si dos actores la ejecutan intercalados, el resultado es incorrecto. Las herramientas son las del curso, aplicadas a una base de datos: un candado exclusivo (`BEGIN IMMEDIATE`), espera con límite (`timeout`), atomicidad (todo o nada) y aislamiento (una lectura ve un solo momento). Adquirir el candado antes de leer, y no a la mitad, es lo que evita el interbloqueo.

---

## 7. La API con FastAPI

[app/main.py](../app/main.py#L35) crea la aplicación, activa la compresión y sirve los archivos estáticos:

```python
app = FastAPI(title="Movilidad ZMG", description="Incidentes viales de la Zona Metropolitana de Guadalajara")
# El dashboard se consulta cada pocos segundos: comprimir reduce mucho el tráfico.
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory=ESTATICOS), name="static")
```

Un **middleware** se ejecuta en todas las peticiones; aquí comprime con GZip las respuestas de más de 1 KB, como el JSON del dashboard.

### 7.1 Validación con Pydantic

El cuerpo de `POST /api/incidentes` se declara como un modelo. FastAPI lo valida **antes** de ejecutar la función; si algo no cumple, responde `422` con el detalle de cada campo y la función ni siquiera se llama.

```python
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
```

Los límites (`RETRASO_MAX`, `BBOX_LAT`…) se importan de `src/clean.py`: la API y la limpieza usan las mismas reglas. Así, una hora `"25:00"` no cumple el `pattern` y se rechaza con `422` antes de abrir la base.

`zona`, `tipo_incidente`, `clima`, `estado` y `fuente` son `str` en el modelo y se comprueban después, ya dentro de la transacción ([app/main.py:165](../app/main.py#L165)), con [`leer_catalogos`](../app/main.py#L56). Es la misma función que alimenta las listas del formulario, de modo que lo que se ofrece y lo que se acepta no pueden diferir. Los valores admitidos vienen de la constante `CATALOGOS` de `src/clean.py`; de la base solo se leen los cruces ya registrados, que son sugerencias y no restringen la captura.

### 7.2 Rutas

| Ruta | Función | Qué hace |
|---|---|---|
| `GET /` | [`inicio`](../app/main.py#L86) | Entrega `index.html` |
| `GET /health` | [`salud`](../app/main.py#L91) | Cuenta los incidentes; la usa el *healthcheck* de Docker |
| `GET /api/dashboard` | [`dashboard`](../app/main.py#L101) | Lee las tablas gold en una transacción y añade `parametros` |
| `GET /api/municipios` | [`municipios`](../app/main.py#L136) | Entrega el GeoJSON de límites |
| `GET /api/catalogos` | [`catalogos`](../app/main.py#L142) | Valores válidos para el formulario |
| `GET /api/incidentes` | [`ultimos_incidentes`](../app/main.py#L151) | Últimos registros; `limit` validado con `Query(ge=1, le=500)` |
| `POST /api/incidentes` | [`registrar_incidente`](../app/main.py#L160) | Valida, inserta en bronze y reconstruye; responde `201` |

### 7.3 `parametros`: las reglas viajan con los datos

```python
def parametros(tipos: list[str]) -> dict:
    """Reglas de cálculo y presentación: el frontend no define valores propios."""
    return {
        "horas_pico": gold.HORAS_PICO,
        "peso_retraso": gold.PESO_RETRASO,
        "peso_volumen": gold.PESO_VOLUMEN,
```

([app/main.py:63](../app/main.py#L63)) Si mañana la hora pico cambia, se edita una constante en `gold.py` y la tarjeta, el titular, la gráfica y la acción propuesta cambian juntas. Escritas también en JavaScript, habría dos copias de cada regla, y olvidar una haría que la página explicara un cálculo distinto del que hizo el servidor.

FastAPI genera además la documentación interactiva en `/docs` a partir de los modelos y las rutas.

> **Tema del curso: APIs REST.** Cada recurso tiene su ruta; `GET` lee sin efectos y `POST` crea. Los códigos de estado comunican el resultado: `201` creado, `422` datos inválidos. Validar en la frontera (Pydantic) mantiene el resto del código libre de comprobaciones defensivas.

---

## 8. El navegador

### 8.1 Un HTML sin datos

[app/static/index.html](../app/static/index.html#L15) solo tiene la estructura: tarjetas, lienzos y tablas vacías con un `id`. Un comentario lo deja explícito:

```html
<!-- Esta página no contiene datos: todo elemento con id se llena desde /api (ver dashboard.js). -->
```

Chart.js y Leaflet se cargan desde CDN; `styles.css` define la presentación.

### 8.2 `dashboard.js`: consultar, comparar, pintar

[`api`](../app/static/dashboard.js#L31) envuelve `fetch` y convierte los errores de FastAPI (incluido el detalle del 422) en mensajes legibles:

```javascript
async function api(ruta, opciones) {
  const r = await fetch(ruta, opciones);
  const cuerpo = await r.json().catch(() => null);
  if (!r.ok) {
```

[`refrescar`](../app/static/dashboard.js#L595) pide `/api/dashboard` y solo vuelve a dibujar si la respuesta cambió. Compara el JSON completo con la *huella* anterior. Si repintara siempre, cada 30 segundos se destruirían y crearían de nuevo las gráficas y las capas de los mapas: habría parpadeo y se cerraría la ventana emergente que alguien estuviera leyendo.

```javascript
  const nueva = JSON.stringify(datos);
  if (nueva !== huella) {
    P = datos.parametros;
    pintarSeguimiento(datos);
```

[`ciclo`](../app/static/dashboard.js#L622) repite la consulta cada `P.refresco_seg` segundos. Si la API no responde, conserva lo último y muestra un aviso. El número recorre este camino:

1. `docker-compose.yml` define la variable `REFRESCO_SEG: 30` en el servicio `web`.
2. [app/main.py:33](../app/main.py#L33) la lee con `os.getenv` (30 si no existe) y la convierte a entero.
3. `parametros` la envía como `refresco_seg` en `/api/dashboard`.
4. El navegador guarda `P = datos.parametros`.
5. `ciclo` la multiplica por 1000 para `setTimeout`. Si aún no ha llegado ninguna respuesta, usa `REINTENTO_SEG`, de 10 segundos.

```javascript
  temporizador = setTimeout(ciclo, (P.refresco_seg ?? REINTENTO_SEG) * 1000);
```

**Seguridad básica:** el texto que viene de la base pasa por [`esc`](../app/static/dashboard.js#L8) antes de insertarse con `innerHTML`. El campo `cruce` es libre: sin escapar, alguien podría registrar `<img src=x onerror="...">` como cruce, y ese código se ejecutaría en el navegador de todos los que abrieran la página (un ataque XSS almacenado). `esc` convierte `<`, `>`, `&` y las comillas en entidades, así que se ve como texto.

### 8.3 El formulario

[`prepararFormulario`](../app/static/dashboard.js#L553) llena las listas desplegables con `/api/catalogos`, aplica los límites que envió la API y, al guardar, hace el `POST` y fuerza una consulta inmediata:

```javascript
      const r = await api('/api/incidentes', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(datos)});
```

Un clic en el mapa de Leaflet llena latitud y longitud.

> **Tema del curso: cliente y servidor.** El servidor entrega datos (JSON) y el cliente decide cómo mostrarlos. La comunicación es asíncrona (`async`/`await` con `fetch`): mientras espera la respuesta, la página sigue respondiendo. El sondeo periódico (*polling*) es la forma más simple de mantener la vista al día.

---

## 9. Pruebas

[tests/test_pipeline.py](../tests/test_pipeline.py#L1) usa `unittest` de la biblioteca estándar. Las pruebas que necesitan una base la crean en una carpeta temporal. Así no alteran los incidentes capturados en el volumen y siempre parten del mismo estado, el CSV inicial: el resultado no depende de lo que alguien haya registrado antes.

```python
class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.TemporaryDirectory()
        cls.addClassCleanup(carpeta.cleanup)
        cls.ruta = Path(carpeta.name) / "prueba.db"
        cls.resumen = ejecutar(cls.ruta)
```

`setUpClass` corre el pipeline una sola vez para las 16 pruebas de la clase; `addClassCleanup` borra la carpeta al final.

| Qué protegen | Pruebas |
|---|---|
| Datos | `test_el_archivo_versionado_se_puede_regenerar`, `test_periodo_de_tres_meses`, `test_la_lluvia_sigue_la_temporada` |
| Medallón y calidad | `test_cada_reporte_queda_valido_o_descartado`, `test_silver_queda_limpia`, `test_retraso_fuera_de_rango_no_crea_extremos` |
| Reglas de gold | índice, aportes, señal, hora pico, grupos, semanas, racha, cruces críticos, límites municipales |
| Idempotencia y persistencia | `test_repetir_no_duplica_ni_borra_registros_web` |
| Regla de diseño | `test_frontend_sin_valores_de_la_base`: falla si `index.html` o `dashboard.js` contienen un nombre de municipio o categoría |

La prueba de idempotencia reproduce lo que hace la API (transacción, `insertar_bronze`, `reconstruir`) y comprueba que volver a correr el pipeline no ingiere el CSV otra vez ni borra el registro web:

```python
            self.assertEqual(
                ejecutar(ruta),
                {"ingestados_ahora": 0, "bronze": inicial["bronze"] + 1, "silver": inicial["silver"] + 1},
            )
```

Se ejecutan dentro del contenedor, con las mismas versiones que producción:

```bash
docker compose run --rm pipeline python -m unittest
```

**Decisiones y casos límite**

- **La regla de diseño se vigila de forma literal.** `test_frontend_sin_valores_de_la_base` falla si `index.html` o `dashboard.js` contienen como palabra un municipio, tipo de incidente, severidad, clima o fuente presente en la base, o su etiqueta con acentos. Basta escribir uno en un título, una condición (`if (zona === '...')`) o incluso un comentario. La solución es tomar el valor de la respuesta de la API.

---

## 10. Un incidente de principio a fin

Qué ocurre cuando alguien guarda un bache en Guadalajara a las 8:15:

1. **Navegador.** El formulario arma un objeto, convierte los números y envía `POST /api/incidentes` con JSON.
2. **Uvicorn** recibe la petición y FastAPI la asigna a un hilo del *thread pool*.
3. **Pydantic** valida fecha, hora, rangos y coordenadas. Si algo falla: `422` y fin.
4. **`registrar_incidente`** abre una conexión y una transacción `BEGIN IMMEDIATE`. Si otro registro está en curso, espera su turno.
5. Comprueba los catálogos, calcula el siguiente `id_reporte` e **inserta en bronze** como texto, con `origen = 'web'`.
6. **`reconstruir`** lee todo bronze, aplica las reglas de silver y recrea las tablas gold.
7. **`COMMIT`**: los cambios se vuelven visibles para todos a la vez. Si algo falló en los pasos 5 o 6, `ROLLBACK` y la base queda intacta.
8. La API responde `201` con el id y el nuevo total.
9. **Navegador.** Muestra el mensaje, ejecuta `ciclo()` y pide `/api/dashboard`; la huella cambió, así que repinta indicadores, gráficas y mapas.
10. Los demás navegadores abiertos verán el cambio en su siguiente consulta (máximo `REFRESCO_SEG` segundos).
11. **Persistencia.** El registro vive en `movilidad.db`, dentro del volumen `datos_zmg`: sobrevive a `docker compose down` y a `up --build`, y el pipeline no lo duplica al volver a correr.

---

## 11. Glosario

| Término | Significado en este proyecto |
|---|---|
| Imagen | Plantilla inmutable construida con el `Dockerfile` (`movilidad-zmg`) |
| Contenedor | Ejecución de una imagen; desechable |
| Volumen | Almacenamiento que Docker conserva entre contenedores (`datos_zmg`) |
| Healthcheck | Comando con el que Docker decide si un servicio está sano |
| Bronze / silver / gold | Capas del pipeline: crudo, limpio, agregado |
| Idempotente | Que ejecutarlo varias veces produce el mismo resultado que una |
| Transacción | Grupo de operaciones que se confirma completo o no se aplica |
| `BEGIN IMMEDIATE` | Transacción que toma el permiso de escritura al iniciar |
| Condición de carrera | Resultado incorrecto que depende del orden en que se intercalan dos actores |
| Interbloqueo | Dos actores esperando cada uno a que el otro libere un recurso |
| Thread pool | Grupo de hilos con el que FastAPI ejecuta las rutas `def` |
| Middleware | Código que procesa todas las peticiones o respuestas (aquí, GZip) |
| 422 | Código HTTP de datos con formato válido pero contenido inaceptable |
| Imputar | Sustituir un valor faltante o imposible por uno estimado |
| Reescalar (mín-máx) | Llevar valores a 0–1: 0 el menor, 1 el mayor |
| Margen de error | Cuánto podría variar un promedio por azar (aquí, ≈95 %) |
