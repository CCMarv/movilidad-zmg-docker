---
title: "Movilidad ZMG: seguimiento de incidentes viales"
subtitle: "Proyecto final — Aplicación web con base de datos en Docker"
author: "Miguel Antonio Ruiz Vidaurri"
date: "Diciembre de 2026"
---

# 1. Problema a solucionar

Los reportes de incidentes viales de la Zona Metropolitana de Guadalajara (ZMG) llegan como una lista plana en una hoja de cálculo. Así es difícil dar seguimiento a qué zonas, horas, tipos de incidente o condiciones climáticas concentran más retraso, y decidir dónde conviene intervenir primero. Además, cada reporte nuevo obligaría a rehacer el análisis a mano.

# 2. Objetivos del proyecto

- Consolidar tres meses de reportes (septiembre a noviembre de 2026) en una base de datos mediante un pipeline medallón (bronze, silver y gold).
- Ofrecer una herramienta web de seguimiento continuo y una página que proponga dónde intervenir, con todas sus cifras y nombres leídos de la base.
- Permitir registrar nuevos incidentes y que los indicadores se recalculen y se actualicen solos en pantalla.
- Levantar toda la aplicación en contenedores Docker con un solo comando y con datos persistentes.

# 3. Herramientas a utilizar

| Herramienta | Uso |
|---|---|
| Docker y Docker Compose | Imagen, servicios, volumen persistente y verificación de salud |
| Python 3.12 | Lenguaje del pipeline y de la API |
| pandas 2.3.3 | Lectura del CSV, limpieza y agregación |
| SQLite | Base de datos relacional en un archivo |
| FastAPI y Uvicorn | API y servidor web |
| HTML, CSS y JavaScript | Interfaz del dashboard |
| Chart.js 4.4.4 | Gráficas |
| Leaflet 1.9.4 y OpenStreetMap | Mapas |

# 4. Arquitectura de la aplicación

```
 CSV de reportes
        |
        v
 +--------------+                          +----------------------+
 |  pipeline    |   bronze, silver, gold   |        web           |
 |  corre una   | -----> volumen <-------> |  FastAPI + HTML/JS   | <--> navegador
 |  vez         |        datos_zmg         |  puerto 8000         |
 +--------------+        movilidad.db      +----------------------+
```

## 4.1 Contenedores

Se construye **una sola imagen** y Docker Compose la usa en dos servicios:

- **pipeline:** ejecuta `python -m src.pipeline`, carga la base y termina.
- **web:** ejecuta Uvicorn. Con `depends_on: service_completed_successfully` solo arranca si el pipeline terminó bien. Tiene una verificación de salud sobre `/health`.

Ambos montan el volumen `datos_zmg` en `/data`, por lo que la base sobrevive a reinicios y reconstrucciones. El contenedor corre con un usuario sin privilegios.

## 4.2 Pipeline medallón

| Capa | Contenido |
|---|---|
| Bronze | Datos crudos como texto, con su origen (`inicial` o `web`) y fecha de ingesta |
| Silver | Datos tipados y limpios, conteo de calidad y dimensiones de zona y tiempo |
| Gold | Diez tablas agregadas: indicadores, municipio, tipo, grupo de incidente, hora, municipio por hora, municipio por semana, severidad, clima y cruces críticos |

## 4.3 API

| Ruta | Función |
|---|---|
| `GET /` | Entrega el dashboard |
| `GET /api/dashboard` | Datos de las capas gold y silver, y parámetros de cálculo, en formato JSON |
| `GET /api/municipios` | Límites municipales para el mapa de criticidad |
| `GET /api/catalogos` | Opciones del formulario |
| `GET /api/incidentes` | Últimos registros |
| `POST /api/incidentes` | Registra un incidente |
| `GET /health` | Estado del servicio |

# 5. Descripción del desarrollo

**Punto de partida.** El proyecto simplifica el repositorio `caso1-movilidad-zmg`, cuyo dashboard HTML tenía los datos escritos dentro del propio archivo. Una primera versión usaba Streamlit; se reemplazó por una versión de ese HTML conectada a la base de datos.

**Etapa 1: datos.** Los 500 registros originales provenían de una demostración visual: cubrían un solo mes y sus valores no guardaban relación entre sí. Se reemplazaron por cerca de 4,500 reportes sintéticos de tres meses. Como referencia real se usó *Siniestralimap 2015-2025* del IIEG Jalisco ([CC BY 4.0](https://iieg.jalisco.gob.mx/datos-abiertos/en/dataset/sinestralimap-2015-2025)), de donde salen los municipios, cruces, coordenadas y el horario de los accidentes; los días de lluvia por mes vienen de climate-data.org. Esa fuente solo registra siniestros, así que el comportamiento de los demás tipos, la severidad, el retraso y el estado son supuestos propios. El generador usa una semilla fija y siempre produce el mismo archivo.

**Etapa 2: limpieza y pipeline medallón.** Los datos incluyen defectos a propósito, como los de una captura real. Bronze los guarda tal como llegan; silver normaliza textos y fechas, sustituye los retrasos vacíos o imposibles por la mediana de su tipo, y descarta duplicados y registros sin hora o ubicación válidas. De 4,568 reportes recibidos quedan 4,420 válidos, y la propia página muestra cuántos afectó cada regla. Silver y gold se reconstruyen a partir de bronze dentro de una transacción, y el archivo se ingiere una sola vez.

**Etapa 3: API.** FastAPI lee las tablas gold y las entrega en JSON. El registro de incidentes valida fecha, hora, rangos, coordenadas y valores de catálogo; si algo no cumple, responde con el código 422 y no guarda nada.

**Etapa 4: interfaz.** Se partió del diseño del HTML original, que estaba organizado como un reporte narrativo en tres actos, y se reorganizó como herramienta de seguimiento con tres pestañas: seguimiento, recomendaciones y registro. Solo la pestaña de recomendaciones interpreta los datos. La página consulta la base cada 30 segundos (configurable con `REFRESCO_SEG`) y vuelve a dibujar cuando algo cambió.

Las cifras, los nombres de zonas y categorías, y los textos que los mencionan se generan con JavaScript a partir de la API. Los pesos del índice, las horas pico, el percentil crítico y los límites de captura se definen una sola vez en Python y se envían en la respuesta. El mapa usa Leaflet; los cruces de los datos sintéticos corresponden a ubicaciones reales.

**Etapa 5: auditoría de la presentación.** Con los datos nuevos se revisó la página contra los lineamientos de visualización del proyecto original (Tufte, Munzner y Knaflic). Varios textos arrastraban supuestos del conjunto anterior: se hablaba de «concentración» con 3 de 10 cruces, se recomendaban tres horas sueltas cuando la carga forma franjas y se señalaban diferencias de retraso menores que su margen de error. Se corrigieron esas lecturas; se dejó un solo color de foco por gráfica, la severidad al 100 % en un solo tono y el área de los puntos del mapa proporcional al retraso; y se recuperaron la dispersión de hora contra retraso, el mapa de criticidad (con límites de INEGI) y la vigilancia semanal.

Una segunda revisión cerró las inconsistencias que quedaban. La hora pico pasó a tener una sola definición (7:00–9:59, 13:00–15:59 y 18:00–19:59). El índice de criticidad ahora reescala cada componente entre el municipio menor y el mayor, porque dividir entre el máximo, como en el original, hacía que el orden coincidiera con el del volumen. Los retrasos imposibles dejaron de recortarse a 240 minutos, cada diferencia de retraso indica si es solo un indicio o una señal clara, y se incorporaron los grupos de incidentes dinámicos y pasivos del informe original.

**Etapa 6: contenedores.** Se escribió el `Dockerfile` sobre `python:3.12-slim` y el `docker-compose.yml` con los dos servicios y el volumen.

**Verificación.** Dieciocho pruebas automáticas comprueban que el archivo de datos se puede regenerar, que cada reporte queda como válido o descartado, que silver no tiene duplicados ni valores fuera de catálogo, que la lluvia sigue la temporada, el índice y sus aportes, la tasa por habitante, las semanas y rachas, los límites municipales, la hora pico, los grupos de incidente, el trato de los retrasos imposibles, los cruces críticos, que repetir el pipeline no duplica registros y que el HTML y el JavaScript no contienen nombres de municipios ni de categorías. Además se comprobó que un registro inválido devuelve 422, y que un registro válido persiste después de `docker compose restart` y de `down` seguido de `up`.

```bash
docker compose up --build
docker compose run --rm pipeline python -m unittest
```

# 6. Resultados

La aplicación levanta con `docker compose up --build` y queda disponible en `http://localhost:8000`. Con los datos iniciales muestra 4,420 incidentes válidos, un retraso promedio de 37.9 minutos, un percentil 90 de 83 minutos y cerca de 2,795 horas de retraso acumulado. Como los datos son sintéticos, estas cifras demuestran el funcionamiento de la aplicación y no son hallazgos sobre la ciudad.

## 6.1 Seguimiento

![Seguimiento: titular, indicadores, mapa de incidentes, retraso por municipio y tipo de incidente](capturas/01_seguimiento.png)

![Seguimiento: reportes por hora, hora contra retraso y reportes por municipio y hora](capturas/01b_seguimiento.png)

![Seguimiento: composición por severidad, clima y calidad de los datos](capturas/01c_seguimiento.png)

La página abre con un titular calculado y cinco indicadores. Cada gráfica tiene una lectura debajo: qué municipios se apartan del promedio más que su margen de error (Tlajomulco y Tlaquepaque por encima, Guadalajara por debajo, los tres solo como indicio), la diferencia entre el tipo que más retrasa por reporte (inundación) y el que más horas acumula (accidente), y cuánto reúne la hora pico (48 %). Los incidentes del grupo dinámico promedian 18.9 minutos más que los pasivos, aunque la inundación, el tipo más lento, es pasiva. La lectura del clima aclara que el mayor retraso con lluvia se explica en parte por las inundaciones y que es una asociación, no una causa. Al pie se declaran las fuentes y que los datos son sintéticos.

## 6.2 Recomendaciones

![Recomendaciones: ranking por índice de criticidad y mapa de criticidad](capturas/02_recomendaciones.png)

![Recomendaciones: vigilancia semanal, cruces críticos y propuesta de intervención](capturas/02b_recomendaciones.png)

El índice de criticidad combina retraso (60 %) y volumen (40 %), cada uno reescalado entre municipios. Lo encabezan Tlajomulco (0.681) y Tlaquepaque (0.678), prácticamente empatados. Al ser relativo, 7.1 minutos de diferencia recorren todo el peso del retraso y un cero indica el menor valor, no la ausencia de problemas; la página lo advierte. Se añade la tasa por 100 mil habitantes como contexto. Un cruce es crítico cuando acumula al menos dos fallas de semáforo con un retraso igual o mayor al percentil 90 de ese tipo: hay nueve, que reúnen 28 de las 52 fallas graves. Las tres acciones propuestas son auditar esos cruces, reforzar la hora pico y vigilar cada semana el retraso de Tlajomulco y Tlaquepaque; ningún municipio cumple hoy la regla de cuatro semanas seguidas al alza.

## 6.3 Registro de incidentes

![Pestaña de registro: formulario con un incidente recién guardado](capturas/03_registro_guardado.png)

El usuario llena el formulario, indica el cruce y puede elegir la ubicación con un clic en el mapa. Al guardar, el registro aparece en la tabla, el total aumenta y las demás pestañas se recalculan.

# 7. Reflexión sobre la actividad

El proceso ayuda mucho a tener un flujo estructurado y a definir claramente cada elemento para poder trabajarlo de forma independiente. En este proyecto, la generación de datos, la limpieza, los agregados, la API y la interfaz quedaron en piezas separadas, que se comunican mediante tablas y respuestas JSON. En alcances más grandes, esto haría enteramente posible dividir las tareas para que varias personas trabajen simultáneamente.

La implementación de una base de datos y de contenedores además mejora las capacidades del proyecto y lo vuelve portable, con una base para crecer. El dashboard dejó de tener los datos escritos dentro del HTML: ahora se registran incidentes, los indicadores se recalculan y todo se levanta con un solo comando. Las transacciones evitan que dos capturas simultáneas se estorben, y el volumen conserva la información aunque los contenedores se reemplacen. Para crecer a muchos capturistas simultáneos habría que cambiar SQLite, que admite una sola escritura a la vez.

El proceso también mostró que lograr que la aplicación funcione no basta. Al cambiar los datos, varias lecturas de la página seguían apoyadas en supuestos anteriores; revisarlas obligó a definir cada regla en un solo lugar, a declarar los límites de cada cifra y a respaldar el comportamiento con pruebas automáticas.

# 8. Reflexión sobre el curso y retroalimentación de la materia

El curso presenta muchos temas que aparentemente están desconectados, pero tienen en común que permiten un mejor aprovechamiento de los recursos y una mayor agencia sobre los elementos con los que el software debe operar. En este proyecto se pudieron ver juntos: los contenedores fijan el entorno de ejecución, el pipeline ordena el recorrido del dato, la concurrencia y las transacciones protegen la base y la API la conecta con el navegador.

Mi principal retroalimentación sería llevar una problemática sencilla durante todo el curso e ir desarrollando una solución que utilice todos los elementos. Cada tema agregaría una pieza a la misma aplicación, y así se podría visualizar con más facilidad cómo se integran los bloques presentados.

# Limitaciones

- Los datos son sintéticos: sus patrones reflejan los supuestos del generador y no permiten concluir nada sobre la movilidad real.
- La fuente de referencia solo registra siniestros viales; los demás tipos de incidente no tienen una base real.
- El índice de criticidad es relativo a los municipios comparados y las diferencias de retraso entre ellos son pequeñas.
- La tasa por habitante usa población residente de 2020, no la población que circula; el margen de error es una aproximación y el mapa colorea municipios completos.
- La aplicación no tiene autenticación y está pensada para ejecutarse localmente.
- Requiere internet para cargar las librerías de gráficas y los mapas.
