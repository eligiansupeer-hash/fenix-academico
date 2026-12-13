# Cola de parches (propuestas, no aprobadas)

Regla: ningún parche se aplica por un solo documento. Se ordena por
«cuántos arregla / cuántos arriesga romper» y se aplica con neto ≥ 0 sin
empeorar un caso ya resuelto. El parser está congelado en
`parser-2026-12-12.9` hasta que el ciclo 1 cierre con doble lectura.

| # | parche | arregla | arriesga | estado |
|---|---|---|---|---|
| P1 | El gate no puede declarar `ok` con defectos reales | 7 | — | medir tras `.10` |
| P2 | Bibliografía rechazada como `no_es_cita` | 6 | — | pendiente |
| P3 | Encabezados y secciones en algún campo | 7 | — | pendiente |
| P4 | Puntos inventados desde cronogramas/tablas | 5 | — | pendiente |
| P5 | Temas que quedan en `cuerpo` en vez de puntos | 5 | — | pendiente |
| P6 | Dos obras fusionadas en una cita | 4 | — | pendiente |
| P7 | Fragmentos huérfanos como cita propia | 3 | — | pendiente |
| P8 | Categoría `None` o contradictoria | 3 | — | pendiente |
| P9 | Metadatos que contradicen el documento | 3 | — | pendiente |
| P10 | Truncamientos de prosa y títulos | 6 | — | pendiente |
| P11 | Viñetas de contenido fusionadas en un solo punto | 1 (04) | ¿01? | **nuevo**, ver abajo |

## P11 — fusión de viñetas (04-comunicación)

El documento lista 2 contenidos en la unidad 1, ~3 en la 2 y ~2 en la 3
(**7 en total**); el parser emite **3 puntos**, uno por unidad, con todo el
contenido concatenado. La regla de continuación de líneas de `.8`
(`_vineta_continua_wrap`) unió también el inicio de la viñeta siguiente.

Evidencia: `04-comunicacion-comunitaria-facso`, pág. 2, líneas
«-Comunicación comunitaria…» / «-El proyecto político comunicacional…».

Criterio de arreglo: una línea que **empieza con viñeta** abre ítem nuevo;
solo las líneas de continuación (sin viñeta, en minúscula o cortadas a mitad
de palabra) se pegan al ítem abierto. Validar contra 01 y 03, donde el merge
sí era correcto.

## Cierre del ciclo 1 (2026-12-13)

7 documentos, 42 celdas, doble lectura en todas (A+B en 5, A+C en 2), sin
pendientes. **33 celdas FAIL, 9 PASS.** El ciclo **no cierra** y no podía
cerrar: los defectos son estructurales y estaban desde `.5`.

Distribución: unidades 6/7 PASS. Todo lo demás falla salvo bibliografía de
02-derecho y citas de 06-anatomía.

### Evidencia por familia (para ordenar el `.10`)

| familia | documentos | evidencia |
|---|---|---|
| P2 bibliografía rechazada | 6 | «Tortora y Derrickson» (`no_es_cita`), «Pearson Educación.2004» como cita propia, «en prensa» como título |
| P6 obras fusionadas | 4 | Azuero+INDEC dentro de Leiva; 6 obras de Colombres a Gonzalez de la Rocha; BADENES+RICCAP |
| P12 tablas destruidas | 2 | 37 líneas de la tabla de evaluación en 03-investigación; 4 encabezados en 02 |
| P11 viñetas fusionadas | 1 | 7 contenidos → 3 puntos en 04 |
| P4 cronograma como puntos | 2 | 35 puntos de fechas en 05; PROFESOR TITULAR en 03-plan |
| P1 gate miente | 7 | `ok` con títulos vacíos, fusiones y unidad ausente |
| P3 encabezados sin campo | 7 | encabezados cortos fuera de todo campo |

### Orden propuesto para `.10` (una ola, una medición)

1. **P1** (gate honesto) — sin esto, todo lo demás puede seguir mintiendo.
2. **P11** (viñeta que abre ítem) — arregla 04 y no toca 01/03.
3. **P6** (corte de obra en «Apellido (año)» interno) — arregla 4 documentos.
4. **P2** (aceptar entradas sin año o con formato editorial) — arregla 6.
5. **P12** (tabla: filas a `descartado`, nunca al cuerpo) — arregla 2.
6. **P3** (encabezados a metadatos o cuerpo) — arregla 7.

Cada parche se mide con: arnés 216, cobertura 0, `fenix validate`, y los casos
citados por los lectores. Si un parche empeora un documento ya resuelto, no
entra (neto ≥ 0).
