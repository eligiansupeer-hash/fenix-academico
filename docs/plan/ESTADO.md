# Estado del roadmap Fénix Académico

Actualizado: 2026-12-15. Base: commit `ecbd7a2` (tag `baseline-2026-12-15`) + cambios de esta ola.
Gobernanza única: esta carpeta `docs/plan/`. No se usa `.fenix_roadmap/`.

## Línea base F0

| Medición | Valor base |
|---|---|
| Tests | 816 verdes |
| Ruff | limpio |
| Parser | `2026-12-15.15` (base histórica `2026-12-14.13`) |
| Aceptación humana (`tools/aceptacion.py --aceptacion`) | 316 ok / 18 fallan de 334 filas humanas; cobertura 334/702 (48 %); muestra insuficiente |
| Evaluador de nodos (`tools/evaluar_parser.py`) | 71/284 exacto literal (25 %); 181/284 exacto normalizado por marcadores (63,7 %); citas 416/516 literales |
| Validador (`tools/validar.py --todos`) | 10 proyectos auditados, 0 hallazgos |
| Runtime | 33 proyectos, 10 verdades humanas, 33 `lineas.json` (backfill sin tocar raw/verdad/extracted), 11 `fidelidad.json` |
| Partición | 8 train / 2 holdout congelados en `MANIFIESTO_PARTICION.json` |

La diferencia entre literal y normalizado es diagnóstica: la plantilla escribe
«UNIDAD TEMÁTICA I: …», «1.1. …» y el parser a veces guarda el rótulo por
separado o sin numeración. No se usa la métrica normalizada para ocultar
pérdidas: la literal sigue siendo la oficial.

## Fases

| Fase | Estado | Notas |
|---|---|---|
| F0 Línea base y gobernanza | Hecha | Tag, docs/plan, manifiesto, evaluador aditivo con P/R/F1 y jerarquía |
| F1 Aceptación y triage P0 | Hecha | Los 18 fallos se revisaron con 5 subagentes contra los PDF reales: 10 bugs de parser corregidos y 8 verdades humanas corregidas con respaldo; aceptación 334/334 ok, 0 fallan (ver `TRIAGE_18_FALLOS.md`) |
| F2 Contabilidad textual | Hecha | `cobertura.py` compartido sin umbral de 20, descartado con índice/motivo, reporte `tools/cobertura.py` |
| F3 Fidelidad/fuente/líneas/versión | Hecha | `fuentes.py` único; `fidelity` y `--fidelidad` sin reingesta; gate rota/dudosa/sin_fidelidad; `lineas` por defecto + `--sin-lineas` + backfill; hashes de dependencias |
| F4 Verdad v2/v3 | Hecha | `plantilla_version: 3` aditiva; `orden_corpus` derivado con `categoria_estructura`, `profundidad`, `padre_id`; `notas` globales; doble categoría en contenido; esquema 2 compatible |
| F5 UI plantilla | Hecha (unificada) | Una sola lista de tarjetas: contenido + estructura (`E`), doble categoría contenido/estructura en unidad/punto/subpunto/nodo, citas como antes, anti en la tarjeta, nota global referenciada, catálogo global de categorías libres; versión anterior marcada para rehacer |
| F6 Evidencia y expertos | Hecha (mixto) | Corpus y expertos; citas `aceptado` como asesor sidecar (LODO/LOFO); macroestructura mejoró con `utilidad_secuencia` (LODO 0.7127 vs 0.5914; LOFO 0.6857 vs 0.6141) pero sigue `experimental` por peor documento -0.0693; contenidos sigue `experimental`; features v3; notas/metadatos no entran a features |
| F7 Calibración | Evaluada sin cambios | `calibrar_senales`: LODO no mejora todas las clases ni peor caso; `pesos.json`/`bosque.json` siguen `calibrado:false`; bosque pospuesto (4 docs, sin split estable) |
| F10 Resiliencia IA/layout/OCR/tablas | Hecha | Circuit breaker/cooldown y probe HTTP real; `layout.py` para dos columnas; `ocr.py` condicional; `tablas.py` detecta cronogramas/filas y las manda a descartado con motivo en el camino híbrido |
| F11 Aprendizaje/lab/OOD | Hecha | `errores.jsonl` append-only + `--sugerir-revision`; `inducir --escribir` exige `--holdout` separado; `ood.py` + `tools/catalogo_ood.py` con LOO/holdout (umbral 0.15, conservador, no bloquea parseo) |
| F8 Fusión reversible | Hecha | `fusion.py`: traza por línea, `simbolico_a_votos`, votos `senales+ensemble`, mapeo a `estructurar`, `fenix parse --modo hibrido` (sidecar, default simbólico) y `--aplicar-seguras` |
| F9 Grafo documental | Hecha | `grafo.py` + CLI `fenix grafo` + hallazgos en `validate` (referencias colgantes/ids duplicados/ciclos) |
| F12 Validación ciega | Hecha | `tools/validacion_ciega.py` sobre holdout (10/10 hashes ok; default recomendado simbólico); tests metamórficos; CI y `verificar.sh`; ver `CIERRE.md` y `VALIDACION_CIEGA.json` |
| F13 Paquete .fenix | Hecha | `paquete.py`: validador de contrato, `fenix profile` (sin escribir por defecto) y `fenix assemble` |

## Reglas vigentes

- Fallos = 0 en tests/ruff; no se ocultan fallos de aceptación ni se edita la verdad humana.
- No hardcodear cátedras ni nombres de archivo para elegir fuente o resolver estructura.
- Las plantillas humanas, borradores y `raw/` no se reescriben desde herramientas de medición.
- Todo campo nuevo es aditivo; `parsed.json` y verdad v2 mantienen compatibilidad.
- Los expertos y la fusión conexionista quedan detrás de sidecar/flag; F12 evaluó holdout y mantuvo el default simbólico (ver `CIERRE.md`).

## Flujo de revisión de la primera plantilla nueva

La UI no agrega automáticamente una plantilla al manifiesto de entrenamiento. El primer programa con la UI unificada queda en su proyecto para revisión humana/asistida; solo tras revisar el guardado y los insights pasa a entrenamiento/calibración. Las plantillas anteriores (sin `plantilla_version: 3`) aparecen como **VERSIÓN ANTERIOR**; no se borran ni migran en disco solas y al guardar una versión nueva se conserva un respaldo de la verdad previa.


## Flujo de plantillas IA y validación humana (2026-12-15)

El selector de programas usa 4 colores visibles: **rojo** (plantilla creada por IA pendiente de revisión o revalidación), **amarillo** (faltan datos, versión anterior, borrador o sin validar), **verde** (validada por humano con firma SHA-256 vigente) y **blanco** (sin plantilla). El selector superior ahora abre un popup propio con las filas coloreadas. En modo Plantilla hay cartel de estado y botón **«Validado por humano»**; la humana puede validar aunque falte algún dato (es su responsabilidad), y editar después invalida la firma. La puerta `plantilla_apta_para_produccion` impide que una plantilla IA sin firma humana entre al corpus/entrenamiento; las 10 legadas creadas por la humana se toman como están. Protocolo y system prompt para agentes en `docs/PROTOCOLO_LLENADO_PLANTILLAS.md`.


## Mejoras de revisión humana (2026-12-16)

Modo Plantilla abre Metadatos, Notas y Observaciones en ventanas flotantes movibles/redimensionables; cada tarjeta tiene check `revisada`; las notas incluyen `respuesta_humana` para comunicación asincrónica con la IA (y conservan `tipo`); el catálogo estructural suma `BLOQUE DE TEXTO NARRATIVO` y los puntos ya no nacen como SUBTÍTULO. El protocolo para IA (`docs/PROTOCOLO_LLENADO_PLANTILLAS.md`, v2) exige preservar formato de viñetas/numeraciones/guiones, anotarlo y contrastar las tarjetas contra el texto que lee el parser antes de terminar.


## Producción (2026-12-16)

La plantilla IA `09-ingenieria-utn-simulacion-2023` validada por la humana fue promovida a producción en `~/.fenix-academico` con respaldo de la verdad v2 previa y hash actualizado en el manifiesto. El protocolo de IA v3 incorpora orden estructural exacto, anti `no contiene material útil` (evidencia negativa sin prohibiciones absolutas), evaluación de Resultado de Aprendizaje y borrado inmediato de capturas. Se lanzan agentes de a poco, uno por programa; las plantillas legadas humanas se auditan y completan con la regla de verde solo para legado correcto auditado.
