# Experimentos

## E-001 — Línea base F0 (2026-12-15)
- Commit base `ecbd7a2`, tag `baseline-2026-12-15`; parser `2026-12-14.13`.
- `python -m pytest -q` → 816 passed.
- `ruff check .` → limpio.
- `python tools/aceptacion.py --aceptacion --detalle` → 316 ok / 18 fallan / 334 humanas; cobertura 48 %.
- `python tools/evaluar_parser.py --json` → nodos 71/284 literal, 181/284 normalizado; citas 416/516 literal.
- `python tools/validar.py --todos` → 10 proyectos, 0 hallazgos.

## E-002 — Normalización de marcadores del evaluador
- Se agregó `normalizar_marcadores` (normalización de plantilla + quita rótulo
  de nivel al inicio) como métrica diagnóstica; no reemplaza la literal.
- Resultado 181/284, menor que la estimación previa de 205/284 porque el
  evaluador exige mismo `tipo` y coincidencia completa tras normalizar; no se
  relaja para maquillar la cifra. La brecha se explica en ESTADO.md.

## E-003 — F2 contabilidad y F3 fuente/fidelidad/líneas
- `tools/cobertura.py --todos` ejecutado en solo lectura sobre 33 proyectos; reporta categorías por línea y desconocidas con página/índice (diagnóstico, sin cambiar parsed).
- Suite completa: 834 tests verdes; ruff limpio.
