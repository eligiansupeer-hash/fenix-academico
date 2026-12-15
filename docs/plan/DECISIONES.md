# Decisiones arquitectónicas (ADR)

## ADR-01 — Verdad v2 sigue en esquema 2 y es aditiva
- `orden_corpus` acepta strings legados y objetos
  `{texto, pertenencia, pagina, nota?, anti?}`. Canónico: objetos.
- `anti_ejemplos` acepta `{tipo, texto, nota?}`; `nota` explica por qué no es
  (p. ej. «cita que aparece en portada; no es bibliografía de estudio»).
- Plantillas viejas sin campos nuevos cargan con listas vacías; el selector las
  muestra como **DATOS INCOMPLETOS** hasta completarlas. No se migra a v3.

## ADR-02 — `orden_corpus` y `anti_ejemplos` no mutan nodos ni citas
Son datos de enseñanza/evidencia. La UI puede copiar una fila de
`orden_corpus` a `anti_ejemplos` con casilla `anti`, manteniendo texto y nota
sincronizados, pero `construir_verdad` no altera el árbol.

## ADR-03 — Fuente rectora única
La elección se centraliza en un helper (`elegir_fuente_rectora`): rol explícito
→ calidad del parseo → nombre solo como desempate. Parser, fiscal, consola,
herramientas y `verificar.sh` deben usarlo; prohibido `fuentes[0]` o priorizar
porque el nombre contenga «programa».

## ADR-04 — Fidelidad es gate, no efecto lateral
`ingest --fidelidad` no debe reescribir `extracted.json` si ya existe; medir es
solo lectura. El parseo lee `work/fidelidad.json`: rota bloquea/marca
`extraccion_rota`; dudosa marca `extraccion_dudosa` y nunca sale `ok`; ausente
deja nota `sin_fidelidad` sin impedir el parseo legado.

## ADR-05 — Contabilidad sin umbral mágico de 20 caracteres
Una línea con contenido se define por categoría (texto, rótulo, mobiliario,
separador) y no por largo. `parse`, `reparar` y el reporte comparten una única
función. Ninguna línea con contenido desaparece sin categoría o motivo; no se
inyecta texto al cuerpo a ciegas.

## ADR-06 — Expertos por elemento como asesores medidos
Se entrenan scorecards lineales L2 (Python/numpy) con calibración Platt interna
y abstención por risk-coverage/OOD. Split por documento/familia con test de no
leakage. Salida aditiva en sidecar `work/expertos.json` o CLI experimental; el
parser por defecto sigue simbólico. Si LODO/LOFO no supera baseline, queda
`experimental: true` y es un resultado válido.

## ADR-07 — Medición honesta
`evaluar_parser` conserva campos históricos y agrega literales + normalizados
diagnósticos, P/R/F1 por tipo, jerarquía y tiempo. La aceptación humana no se
edita ni se le bajan umbrales; los fallos bloqueados se documentan.

## ADR-08 — Calibración sin escribir por fe
`pesos.json`/`bosque.json` solo cambian con mejora LODO/LOFO demostrada y
provenance completo; si no mejora, se conserva `calibrado: false`.

## ADR-09 — No escribir pesos ni bosque sin mejora LODO
`calibrar_senales` mostró mejora solo en citas y caída en contenedor/punto/peor caso. Se conservan los pesos manuales con `calibrado:false`. El bosque queda pospuesto hasta contar con más gold de línea y un split por familia estable; su calibración no debe presentarse como pendiente de un simple script.
