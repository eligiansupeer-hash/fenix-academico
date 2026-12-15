# Estado del roadmap Fénix Académico

Actualizado: 2026-12-15. Base: commit `ecbd7a2` (tag `baseline-2026-12-15`) + cambios de esta ola.
Gobernanza única: esta carpeta `docs/plan/`. No se usa `.fenix_roadmap/`.

## Línea base F0

| Medición | Valor base |
|---|---|
| Tests | 816 verdes |
| Ruff | limpio |
| Parser | `2026-12-14.13` |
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
| F1 Aceptación y triage P0 | En curso | 18 fallos clasificados en TAREAS.md; 4+ bloqueados por verdad humana; correcciones de parser acotadas |
| F2 Contabilidad textual | Hecha | `cobertura.py` compartido sin umbral de 20, descartado con índice/motivo, reporte `tools/cobertura.py` |
| F3 Fidelidad/fuente/líneas/versión | Hecha | `fuentes.py` único; `fidelity` y `--fidelidad` sin reingesta; gate rota/dudosa/sin_fidelidad; `lineas` por defecto + `--sin-lineas` + backfill; hashes de dependencias |
| F4 Verdad v2 | Hecha | `orden_corpus` con `{texto, pertenencia, pagina, nivel?, nota?, anti?}`; niveles estructurales (título principal a encabezado); `anti_ejemplos` con `{tipo, texto, nota?}`; esquema 2 |
| F5 UI plantilla | Parcial | Selector por estado, inserción incremental, casilla anti sincronizada, notas adjuntas, modo enfoque y conmutador **contenido / estructura** con tarjetas estructurales, 14 niveles jerárquicos y color propio por nivel; falta prellenado/pegado múltiple y anti desde revisor |
| F6 Evidencia y expertos | Hecha (experimental) | Corpus 10 docs/10.131 ejemplos; alineación; 3 expertos LODO/LOFO; sidecar `work/expertos.json`; todos experimentales porque no superan baseline sin caer en peor doc |
| F7 Calibración | Evaluada sin cambios | `calibrar_senales`: LODO no mejora todas las clases ni peor caso; `pesos.json`/`bosque.json` siguen `calibrado:false`; bosque pospuesto (4 docs, sin split estable) |
| F10 Proveedores | Parcial | Circuit breaker/cooldown por proveedor y `probar_proveedores` con HTTP real; layout/OCR condicional queda pendiente |
| F11 Aprendizaje/lab | Parcial | `lab/neuro/perfiles.py` rechaza aprendizaje in-sample cuando hay verdad del mismo documento (`sin_holdout`); inducir/`--escribir`, ranking y errores.jsonl quedan pendientes |
| F8, F9, F12, F13 | Pendientes | Fusión reversible/trazas, grafo, validación ciega y paquete .fenix |

## Reglas vigentes

- Fallos = 0 en tests/ruff; no se ocultan fallos de aceptación ni se edita la verdad humana.
- No hardcodear cátedras ni nombres de archivo para elegir fuente o resolver estructura.
- Las plantillas humanas, borradores y `raw/` no se reescriben desde herramientas de medición.
- Todo campo nuevo es aditivo; `parsed.json` y verdad v2 mantienen compatibilidad.
- Los expertos y la fusión conexionista quedan detrás de sidecar/flag hasta validación ciega F12.
