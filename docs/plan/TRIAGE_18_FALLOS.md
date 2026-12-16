# Triage de los 18 fallos de aceptación (2026-12-15)

Cinco subagentes revisaron de a máximo 4 errores cada uno contra los PDF reales
(`~/Desktop/corpus-programas`), las revisiones humanas (`~/Desktop/verificacion-*.json`)
y el parser en memoria (sin escribir nada en esa etapa). Después se corrigió el
parser y se actualizaron las verdades humanas verificadas con respaldo
`.bak_arreglo_20261215`.

## Veredicto

- **10 errores de parser corregidos**:
  - `01-teoria`: portada `NÚCLEO III` tomada como unidad; título de unidad 4
    cortado en “Una perspectiva”; puntos sintéticos 1.1/2.1/4.1 por viñetas `✔`
    ignoradas; citas B10/B11 (FACCIUTO partida/perdida y Revista Katálysis),
    B39 (fragmento `CEIC,` cortando DE MARINIS) y B70 (pie editorial
    `Espacio Editorial, Buenos Aires` separado).
  - `08-economia`: sección administrativa `8. ASIGNACIÓN DE TAREAS` tomada como
    puntos 5.1/5.2 (`PROFESOR TITULAR` / `JEFE DE TRABAJOS PRACTICOS`).
- **8 errores de verdad humana corregidos**:
  - `01-teoria`: B61 tenía la cita de AQUÍN duplicada en `correcto` (y folio 15
    en `cruda`); se dejó una sola cita (PDF pág. 14). Además se ajustaron los
    `correcto` de unidad 4 (sin rótulo `UNIDAD TEMÁTICA IV:`) y punto 2.1
    (primera viñeta real; PDF pág. 10), que estaban mezclados con el bug de
    parser.
  - `04-comunicacion`: puntos 1.1, 2.1, 3.1 y cita B5 fusionaban viñetas/obras
    que el PDF muestra separadas (págs. 3-4); se aplicó la `propuesta_ola10`.
  - `08-economia`: punto 4.b traía el folio `13`; punto 8.f traía el prefijo
    `F-` y el folio `18`; cita B17 traía el folio `12` (PDF págs. 11-12, 17).

## Verificación posterior

- `tools/aceptacion.py --aceptacion --detalle`: **334 ok / 334 filas con verdad
  humana, 0 fallan** (cobertura 334/702; muestra todavía incompleta).
- Suite completa: **896 passed**, `ruff check .` limpio.
- `tools/evaluar_parser.py`: totales sin regresión (71/284 literales,
  181/284 normalizados; citas 416/516 literales).
- `tools/validar.py --todos`: 10 proyectos, 0 hallazgos.
- Backups de las 3 revisiones editadas:
  `~/Desktop/verificacion-01-teoria-intervencion-iii-unsj.json.bak_arreglo_20261215`,
  `~/Desktop/verificacion-04-comunicacion-comunitaria-facso.json.bak_arreglo_20261215`,
  `~/Desktop/verificacion-08-economia-politica-2026-unsj.json.bak_arreglo_20261215`.
- Parser: `2026-12-15.14` (hash actualizado). No se volvió a usar el holdout
  estructural para ajustar; las correcciones se verificaron contra los PDF de
  los 3 documentos implicados (todos de train) y la aceptación humana global.
