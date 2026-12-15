# Informe del plan de mejoras integrado (Gémini + subagente comparador)

Actualizado: 2026-12-15. Último commit de código/docs: ver `git log -1`.
Tests: **859 passed**; `ruff check .` limpio.

## 1. Qué se integró en esta etapa

### UI unificada de tarjetas
- Una sola lista de tarjetas en Plantilla; se quitó la captura duplicada de
  “Formato del corpus”, “Anti-ejemplos” y observaciones separadas.
- Riel: U/P/Sp/B/N + **E** para tarjeta estructural.
- Tarjetas de contenido (`unidad`, `punto`, `subpunto`, `nodo`) con **doble
  categoría**: contenido + estructura. Citas conservan su categoría propia.
- Botones reutilizados: **hijo, padre, tío, hermano, ↑, ↓, borrar, nota**.
- Anti es una marca en la misma tarjeta con selector “no es”; se exporta a
  `anti_ejemplos` sin duplicar el texto.
- Notas en una sola sección global: **qué vi / motivo / contenido que demanda**,
  referenciadas a la tarjeta o generales; se guardan en `verdad.notas`.
- `ENCABEZADO`/`PIE DE PÁGINA`/`TÍTULO`/`SUBTÍTULO` y categorías libres.
- Subtítulos sin padre se cuelgan del TÍTULO vigente por orden
  (`autoparentar_estructura`), respetando padres explícitos.

### Categorías libres
- Catálogo global `$FENIX_HOME/categorias.json` con ámbitos `contenido` y
  `estructura`.
- Una categoría nueva se registra al salir del combo/guardar y aparece en los
  demás documentos; se normaliza para no duplicar mayúsculas/tildes.
- Las categorías estructurales alimentan la evidencia (clase de macroestructura
  y contexto de sección).

### Backend y verdad v2/v3
- `plantilla_version: 3` aditiva; `esquema` sigue en 2 y `validar` acepta
  plantillas viejas.
- `construir_verdad` deriva desde las tarjetas: `nodos`/`citas`,
  `orden_corpus` (solo tarjetas con categoría estructural, con `profundidad` y
  `padre_id`), `anti_ejemplos` y `notas`; guarda `tarjetas_ui` como proyección.
- `unificar_tarjetas_ui` migra en memoria plantillas viejas: contenido +
  `orden_corpus` (enganchado a la tarjeta si coincide o como estructura nueva) +
  `anti_ejemplos` + notas inline/observaciones.
- Al guardar una plantilla vieja se conserva un respaldo `verdad.v2-...json`.
- El selector de programas muestra las plantillas previas como **VERSIÓN
  ANTERIOR** (no las borra ni las reescribe).

### Expertos y notas
- Features v2 con `utilidad_contexto`: se aprende de las categorías
  estructurales del train (LODO/LOFO, sin leakage) y se usa para comparar dos
  secciones del mismo documento; la inferencia detecta el contexto desde las
  líneas originales.
- Las notas humanas nunca entran como features ni como texto de entrenamiento.
- `tools/notas.py` convierte `verdad.notas` en
  `$FENIX_HOME/notas/insights.jsonl` (clasificación genérica, destino, test/
  fixture sugerido, `estado=pendiente_revision_humana`, `no_entra_a_expertos`).

### Flujo de la primera plantilla nueva
- La UI no agrega automáticamente plantillas al manifiesto de entrenamiento.
- El primer programa con la UI unificada queda en su proyecto para revisión
  antes de entrar al corpus/entrenamiento; después de corregir el backend si
  hace falta, los siguientes pueden sistematizarse.

## 2. Estado del roadmap consolidado

| Fase | Estado | Detalle |
|---|---|---|
| F0 Línea base y gobernanza | Hecha | docs/plan, tag, partición 8/2, evaluador con normalizado/P-R-F1/jerarquía |
| F1 Aceptación humana | Pendiente/bloqueada | 18 fallos clasificados; 4 bloqueados por re-firma humana (04-comunicación); no se editó verdad ni umbrales |
| F2 Contabilidad textual | Hecha | `cobertura.py`, sin umbral de 20, descartado con índice/motivo, `tools/cobertura.py` |
| F3 Fidelidad/fuente/líneas/versión | Hecha | `fuentes.py` único; `fidelity`/`--fidelidad` sin reingesta; gate rota/dudosa; 33 proyectos con `lineas.json`; hashes de dependencias |
| F4 Verdad v2/v3 | Hecha | doble categoría, `categoria_estructura`, `nivel`, `notas`, `plantilla_version` aditiva |
| F5 UI de plantilla | Hecha (unificada) | tarjetas de contenido+estructura, categorías libres, notas globales, anti en tarjeta, versión anterior |
| F6 Evidencia y expertos | Hecha experimental | corpus offline, LODO/LOFO, features v2 con utilidad de contexto; 3 expertos siguen experimentales porque no superan baseline sin caer en peor documento |
| F7 Calibración | Evaluada sin cambios | `calibrar_senales` solo mejora citas y cae en contenedor/punto/peor caso; `pesos.json`/`bosque.json` siguen calibrado:false |
| F8 Fusión reversible y trazas | Pendiente | falta traza por línea y modo híbrido CLI; default sigue simbólico |
| F9 Grafo documental | Pendiente | falta módulo de grafo/restricciones adicionales y validación profunda |
| F10 Resiliencia IA/layout/OCR/tablas | Parcial | circuit breaker/cooldown de proveedores y HTTP real en probe; faltan layout, OCR condicional y tablas/cronogramas |
| F11 Aprendizaje activo/OOD | Parcial | bloqueado aprendizaje in-sample con verdad presente (`sin_holdout`); faltan memoria append-only de errores, ranking de revisión, holdout en inducir y catálogo OOD |
| F12 Validación ciega y cierre | Pendiente | holdout congelado sin evaluar en F12; falta CI/validación final y criterio de promoción de modo por defecto |
| F13 Paquete .fenix/profile/assemble | Pendiente | validador de contrato y `profile`/`assemble` pendientes |

## 3. Hallazgos del informe de Gémini / subagente que siguen vigentes

- La aceptación humana sigue roja por verdades viejas (re-firma pendiente); no
  es un fallo oculto.
- La cadena conexionista (`senales`, `ensemble`, `decidir`, `estructurar`,
  `perfiles`, `riesgo`) sigue desconectada del default y sin calibrar; no se
  cableó a ciegas.
- Faltan layout/OCR/tablas para documentos difíciles; `tesseract` no se invoca
  todavía.
- Falta evaluación ciega final del holdout y validación adversarial F12.
- La primera plantilla con la UI nueva debe revisarse antes de incorporarla al
  conjunto de entrenamiento.

## 4. Nota sobre plantillas anteriores

Las 10 plantillas existentes conservan su `verdad.json` intacto y aparecen en
el selector como **VERSIÓN ANTERIOR**. El borrador abierto de
`03-sociales-uba-luhmann-sociologia-2017` se migró en memoria y el autoguardado
lo pasó al formato v3 preservando tarjetas, citas, notas y anti; la verdad
guardada anterior sigue respaldada y al guardar una versión nueva se crea un
respaldo automático `verdad.v2-<fecha>.json`.
