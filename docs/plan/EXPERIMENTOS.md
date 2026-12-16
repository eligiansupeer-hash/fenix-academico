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

## E-004 — F6 corpus de evidencia y expertos
- Corpus offline: 10 documentos (8 train / 2 holdout), 10.131 ejemplos; 1 no alineado, 0 conflictos. Anti-ejemplos: 0 en plantillas actuales (campos aún vacíos).
- Citas LODO F1 0.9025 vs baseline 0.836, pero peor documento -0.3795.
- Contenidos LODO F1 0.5554 vs baseline 0.5986 (mejora -0.0432).
- Macroestructura LODO F1 0.4967 vs baseline 0.5914 (mejora -0.0947).
- Los tres quedan `experimental: true`; no se consumen por defecto ni reemplazan al parser. Artefactos en `profiles/expertos/`.
- Sidecar `fenix expertos <proyecto>` escribe solo `work/expertos.json`.

## E-005 — F7 calibración de señales (solo lectura)
- `python tools/calibrar_senales.py` (sin `--escribir`) sobre 4 documentos de verdad de línea.
- Medias F1 manual vs LODO: contenedor 0.337 vs 0.301, punto 0.564 vs 0.321, cita 0.683 vs 0.851 (solo cita mejora).
- Veredicto: no mejora todas las clases humanas y el peor caso cae más de 0.05. No se escribe `profiles/pesos.json`.
- `profiles/bosque.json` no se calibra aún: no hay script ni muestra suficiente; ambos siguen `calibrado:false`.
- `ruido.sesgo` es -3.0 (documentado, no se cambia).

## E-006 — F10/F11 parcial
- Circuit breaker en `proveedores.py`: proveedor fallido entra en cooldown 30 s y se salta; `probar_proveedores` informa HTTP real/motivo.
- `lab/neuro/perfiles.debe_aprender` devuelve False si hay verdad del mismo documento (`motivo=sin_holdout`), evitando promoción in-sample; tests actualizados y nuevo test de rechazo.

## E-007 — UI modo enfoque Formato/Anti
- Al abrir Formato o Anti se ocultan metadatos/observaciones/revisor/tarjetas y el bloque abierto ocupa todo el alto disponible del panel Plantilla; no se cambia el tamaño de la ventana.
- Botón «← Volver» y clic en el encabezado restauran tarjetas y layout; cambiar entre Formato y Anti mantiene el enfoque.

## E-008 — Tarjetas estructurales y jerarquía documental
- `verdad.NIVELES_ESTRUCTURALES`: TÍTULO PRINCIPAL, SUBTÍTULO, SECCIÓN, SUBSECCIÓN, APARTADO, SUBAPARTADO, EPÍGRAFE, SUBEPÍGRAFE, INCISO, SUBINCISO, PÁRRAFO, SUBPÁRRAFO, PIE DE PÁGINA, ENCABEZADO.
- `orden_corpus[].nivel` aditivo (clave canónica); plantillas viejas sin `nivel` siguen válidas.
- UI Plantilla: conmutador tarjetas de contenido / tarjetas estructurales; cada tarjeta estructural muestra número, texto, nivel, pertenencia, página, nota y anti, con ↑↓×.
- `evidencia.py` usa `nivel` como clase de macroestructura con origen `orden_corpus`.

## E-009 — Color por nivel jerárquico
- Paleta de 14 fondos/bordes distintos para los niveles estructurales; la tarjeta y la insignia de orden toman el color al elegir el nivel y se actualizan al moverla o cambiarla.
- Test verifica 14 fondos y bordes únicos y normalización de etiquetas.

## E-010 — UI unificada, categorías libres y notas globales
- Tarjetas de contenido+estructura en una sola lista; `E` crea estructura; doble categoría en unidad/punto/subpunto/nodo; citas conservan su categoría; anti y nota en la misma tarjeta.
- Catálogo `$FENIX_HOME/categorias.json`; nuevas categorías se guardan y aparecen en otros documentos.
- `verdad.notas` globales con migración de notas inline/observaciones viejas; `plantilla_version: 3`; selector marca VERSIÓN ANTERIOR para plantillas previas.
- Evidencia v2 incluye contexto estructural y utilidad aprendida por categoría (sin leakage); 857 tests verdes.

## E-011 — Insumos de notas humanas
- `tools/notas.py` lee `verdad.notas`, clasifica de forma genérica (citas/estructura/anti/general) y escribe `$FENIX_HOME/notas/insights.jsonl` con referencia, qué vi, motivo, contenido demandado y test/fixture sugerido.
- Cada insight queda `pendiente_revision_humana` y `no_entra_a_expertos: true`; no modifica la verdad ni escribe en `evidencia/`.

## E-012 — F9/F10/F11/F13 y plantillas legacy
- F9: grafo documental con detección de referencias colgantes, ids duplicados y ciclos; en runtime 1 proyecto con 2 referencias colgantes fue detectado por el grafo.
- F10: reordenador geométrico de dos columnas y OCR condicional solo en páginas sin texto; módulos probados con PDF sintético y tesseract simulado.
- F11: errores.jsonl append-only y ranking de revisión (`--sugerir-revision`) sin modificar verdad.
- F13: perfil/fingerprint y assemble `.fenix` validados contra el contrato.
- Plantillas legacy: 10 plantillas suman 284 nodos y 516 citas recuperables; 0 anti/notas/estructura. El corpus de evidencia se reconstruyó con ellas (10.131 ejemplos; expertos siguen experimentales).

## E-013 — F8 fusión reversible y F10 tablas
- `fusion.py` agrega traza simbólica por línea, `simbolico_a_votos`, `votos_conexionistas` (senales + bosque con abstención) y el sidecar `work/parsed_hibrido.json`; `parsed.json` simbólico queda intacto.
- `--modo hibrido` probado de punta a punta en CLI; `--aplicar-seguras` conserva texto; `--modo simbolico` es default.
- `tablas.py` detecta cronogramas/filas de tabla/metadatos docentes y las manda a descartado con motivo en híbrido; tests sintéticos verifican que no nacen puntos y que no se pierde texto.

## E-014 — F11 holdout y OOD
- `evaluar_holdout` separa diagnóstico in-sample de aceptación; `tools/inducir.py --escribir` rechaza publicar sin `--holdout` separado.
- `tools/catalogo_ood.py` con fingerprints reales: train LOO 0/8 conocidos (distancia media 0.4022), holdout 0/2 (0.4722) con umbral 0.15. Es conservador; se documenta como límite y no bloquea el parseo.

## E-015 — F12 validación ciega
- `tools/validacion_ciega.py --salida docs/plan/VALIDACION_CIEGA.json`: 10/10 hashes del manifiesto ok.
- Holdout: `02-humanidades-una-sistema-educativo-2016` simbólico 0/17 nodos normalizados, híbrido 0/17; `03-sociales-uba-luhmann-sociologia-2017` simbólico 12/13, híbrido 0/13; pérdidas 0.
- Decisión: mantener default simbólico (`f1_macro_nodos_menor`, `nodos_normalizados_menor`, `cobertura_baja`). Tests metamórficos/adversarios agregados; CI y `verificar.sh` actualizados.

## E-016 — Corrección de banda de abstención del experto de citas
- Diagnóstico: el fold LODO `09-ingenieria-utn-simulacion-2023` tenía 14 citas positivas y 103 negativas; el modelo entrenado sin ese documento asignaba probabilidades 0.78–0.80 a las positivas, pero la banda interna 0.10–0.88 las abstenía todas (recall 0, F1 macro 0.5).
- Cambio: `_umbrales_por_riesgo` devuelve la banda neutra fija 0.42–0.58 (el fallback previo); se conserva la abstención por rango OOD.
- Resultado con los mismos 8 documentos train (sin tocar holdout): citas LODO F1 macro 0.8756 vs baseline 0.836 (+0.0396), peor delta -0.0104, cobertura 0.9516; LOFO 0.8690 vs 0.8393 (+0.0297). Estado `aceptado` como asesor sidecar. Contenidos (LODO 0.5252 vs 0.5986) y macroestructura (0.4931 vs 0.5914) siguen `experimental`.

## E-017 — Triage de 18 fallos y cierre de aceptación
- 5 subagentes independientes revisaron 18 fallos (máx. 4 cada uno) contra PDF reales, revisiones humanas y parser en memoria.
- 10 bugs de parser corregidos (portada `NÚCLEO`, títulos de unidad partidos, viñetas `✔` que abren puntos, citas FACCIUTO/CEIC/Espacio Editorial, sección `ASIGNACIÓN DE TAREAS`) con `tests/test_parser_casos_reales.py`.
- 8 verdades humanas corregidas con respaldo (01 B61; 04 puntos 1.1/2.1/3.1 y B5; 08 4.b/8.f/B17), más ajustes de formato en 01 unidad 4 y punto 2.1.
- Aceptación humana: 334 ok / 334 filas, 0 fallan; suite 896 passed; `evaluar_parser` sin regresión; `validar --todos` 0 hallazgos. Parser `2026-12-15.14`.

## E-018 — Estructura aprendida: secuencias, marcas solas y sin restricción por página
- Portada: reemplazada la prohibición por página por contexto estructural de bloque de metadatos (vecinos etiqueta:valor). Test de programa de dos páginas con `NÚCLEO I` en la primera hoja: se parsea como unidad.
- Marca sola: `UNIDAD` en una línea + título en la siguiente (y variante con numeral `I:`) crea la unidad correctamente. Test de citas duplicadas en la misma unidad/documento: se conservan 2 citas con IDs distintos (no se deduplica).
- Experto de estructura: FEATURES v3 con `utilidad_secuencia`; `_prior_secuencias` aprende del train 61 secuencias `previa>actual` con `n`, `positivos`, `utilidad` y `consecuencia` (`sube_utilidad`/`baja_utilidad`), guardadas en `profiles/expertos/macroestructura.json`. Macroestructura LODO F1 0.7127 vs baseline 0.5914 (+0.1213); LOFO 0.6857 vs 0.6141 (+0.0716); peor delta -0.0693 (sigue `experimental` porque no cumple el límite de -0.05 en el peor documento). Citas sigue `aceptado` (LODO 0.8756, LOFO 0.8690); contenidos sigue `experimental`. Parser `2026-12-15.15`.
