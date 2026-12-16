# Tareas y triage F1

## Fallos de aceptación (18 de 334 filas humanas)

Comando de reproducción: `python tools/aceptacion.py --aceptacion --detalle`.

### 04-comunicacion-comunitaria-facso (4 fallos) — BLOQUEADO POR VERDAD HUMANA

- `punto 1.1`, `2.1`, `3.1`: `parser_corto`. La verdad firmada concatenaba dos
  viñetas; la ola .10 corrigió el parser (P11) y dejó la propuesta de re-firma en
  `~/Desktop/verificacion-04-comunicacion-comunitaria-facso.json.propuesta_ola10`.
- `cita B5`: `difiere`; la propuesta separa BADENES de RICCAP (P6).
- **Acción:** no editar la verdad ni bajar el umbral. Requiere re-firma humana de
  4 filas; documentado en `docs/VERDADES_SUPERADAS.md`.

### 01-teoria-intervencion-iii-unsj (10 fallos)

- Falsos aún presentes: `unidad 3` (`difiere`), `punto 1.1`, `punto 4.1`.
- Etiquetas/rótulos: `unidad 4` (la verdad incluye «UNIDAD TEMÁTICA IV:» y el
  parser guarda el título sin el rótulo), `punto 2.1` (diferencia de mayúsculas
  y artículo inicial: «Cuestión Social…» vs «La Cuestión Social…»).
- Citas: `B10`, `B11` (orden/identidad distinta), `B39`, `B61`, `B70`
  (colas de bibliografía cortadas por el parser).
- **Acción:** separar casos de verdad obsoleta (posible `.pasada1` con estado
  `falso` discutible) de bugs de cola de cita; no tocar verdad sin firma.

### 08-economia-politica-2026-unsj (4 fallos)

- `punto 4.b` `parser_corto`, `cita B17` cola cortada.
- `punto 5.2` falso aún presente.
- `punto 8.f` `difiere`: la verdad conserva la letra «F- » inicial; el parser la
  normaliza.
- **Acción:** evaluar si son verdades con formato de etiqueta o bugs reales;
  cualquier cambio de parser debe probar regresión en las 101 filas que pasan.

### Sin filas / documento faltante (deuda de datos, no bug)

- `01-anatomia-y-fisiologia`, `06-anatomia-fisiologia.docx`,
  `02-politica-social-2026`, `03-planificacion-economia-politica-2026`.
- No cuentan como fallo de parser; requieren completar/ubicar la verdad humana.

## Tareas de implementación

- [x] F0: docs/plan, tag, manifiesto de partición, evaluador aditivo.
- [x] F1: ficha por bug, test mínimo sin datos personales, corrección conservadora.
      Los 18 fallos fueron triados contra PDF reales: 10 bugs de parser y 8 verdades humanas corregidas con respaldo; aceptación 334/334.
- [x] F2: `linea_con_contenido` único, contabilidad por categoría, reporte CLI.
- [x] F3: fuente rectora única; `--fidelidad` sin reingesta; gate; backfill líneas;
      hashes del parser.
- [x] F4: verdad v2 con orden_corpus/anti_ejemplos/nota/anti.
- [ ] F5: prellenar orden desde árbol, pegado múltiple, anti-ejemplo desde revisor.
- [x] UI puntual: casilla anti en Formato del corpus que copia a Anti-ejemplos,
      nota adjunta en ambos bloques con explicación de por qué no es.
- [x] UI enfoque: abrir Formato/Anti tapa tarjetas y usa todo el panel de
      Plantilla; ← Volver restaura el layout (sin agrandar la ventana).
- [x] UI tarjetas estructurales: conmutador contenido/estructura y campo
      `nivel` con 14 niveles jerárquicos; alimenta el corpus de evidencia
      (macroestructura, clase = nivel) y se valida en verdad v2.
- [x] UI color por nivel estructural (fondo, borde e insignia distintos)
      para detectar de un vistazo un nivel mal asignado.
- [x] F6: corpus de evidencia y expertos LODO/LOFO (experimentales; no reemplazan parser).
- [x] F7: calibración evaluada sin escribir; sin mejora LODO, pesos/bosque siguen `calibrado:false`.
- [x] F8: fusión reversible con traza por línea, modo híbrido sidecar y default simbólico.
- [x] F9: grafo documental + `fenix grafo` + hallazgos en `validate`.
- [x] F10: proveedores, layout de columnas, OCR condicional y tablas/cronogramas a descartado.
- [x] F11: errores.jsonl, ranking, holdout obligatorio en inducir y catálogo OOD LOO.
- [x] F12: validación ciega de holdout, tests metamórficos, CI/verificar y CIERRE.md.
- [x] F13: paquete `.fenix`, profile y assemble.
- [x] F10 parcial: cooldown de proveedores y HTTP real en probe.
- [x] F11 parcial: bloqueo de aprendizaje in-sample con verdad presente.

- [x] UI unificada: tarjetas de contenido y estructura en una lista, doble categoría,
      categorías libres globales, notas globales, anti en tarjeta, migración v2→v3
      y selector marca VERSIÓN ANTERIOR.

- [x] Herramienta `tools/notas.py`: convierte notas humanas en insights estructurados (`pendiente_revision_humana`), sin tocar la verdad ni alimentar expertos.
- [x] F8 fusión reversible; F9 grafo documental; F12 validación ciega; F13 paquete .fenix.

- [x] F9 grafo documental (`grafo.py`, `fenix grafo`, integración en validate).
- [x] F13 profile/assemble y validador de contrato `.fenix` en Python puro.
- [x] F10 parcial layout de dos columnas + OCR condicional (flags `--layout`/`--ocr`).
- [x] F11 parcial memoria `errores.jsonl` + `--sugerir-revision`.
- [x] F8 fusión reversible/trazas, F10 tablas/cronogramas, F11 holdout/OOD, F12 validación ciega/CI/CIERRE.
- [x] Plantillas legacy: `tools/plantillas_legacy.py` y `docs/plan/PLANTILLAS_LEGACY.md`; 10 plantillas con 284 nodos/516 citas recuperables, 0 anti/notas valiosas por rehacer ahora.

- [x] Plantillas por IA con revisión humana: origen `ia`, firma SHA-256 de validación humana, selector propio con colores (rojo IA pendiente, amarillo faltan datos/sin validar, verde validado, blanco sin plantilla), popup superior coloreado, botón «Validado por humano» (permite validar incompletas bajo responsabilidad humana), invalidación al editar y puerta de producción en el corpus; 10 legadas tomadas como están.
- [x] Bug UI: restaurado el bloque desplegable «Observaciones para el sistema» en Plantilla (antes `_pl_observaciones` quedaba `None` y guardar borraba observaciones).
- [x] Protocolo/system prompt de llenado de plantillas para IA en `docs/PROTOCOLO_LLENADO_PLANTILLAS.md` (reglas, auditoría propia de 11 checks, notas de razonamiento y operación aislada de UI).

- [x] UI revisión: Metadatos, Notas y Observaciones como ventanas flotantes movibles/redimensionables; check `revisada` por tarjeta (persistente y fuera de la firma); campo `respuesta_humana` en notas y `tipo` conservado; selector estructural con todos los niveles y `BLOQUE DE TEXTO NARRATIVO` (puntos ya no nacen SUBTÍTULO).
- [x] Protocolo IA v2: formato literal de viñetas/enumeraciones/guiones + nota `formato_vinetas`; contraste final contra texto del parser + nota `texto_parser`; categoría narrativa; auditoría ampliada a 13 checks.

- [x] Selector de programas: relee la carpeta al abrir el popup (26/26 en corpus-pruebas); el caso de un solo programa era la ventana aislada con un solo PDF y la ventana real con proceso anterior.
- [x] Protocolo v3: orden estructural exacto, anti_tipo `no contiene material útil` (sin prohibiciones absolutas), evaluación de Resultado de Aprendizaje y borrado inmediato de capturas; excepción trazable de verde para legado humano auditado correcto.
- [x] Plantilla IA 09-ingenieria-utn-simulacion-2023 promovida a producción (validada por humana, firma íntegra, respaldo de verdad v2 y borrador previos, hash actualizado en manifiesto).
