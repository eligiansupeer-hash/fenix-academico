# Validación adaptativa y árbitro documental

## Problema

El revisor de plantillas (`fiscal`) comparaba el texto humano contra el
documento extraído con reglas demasiado rígidas y marcaba como errores cosas
que el documento realmente contenía:

- palabras partidas por un salto de línea (`Intervenció n` vs `Intervención`);
- citas que cruzan una página;
- encabezados de unidad repetidos que se confundían con membrete;
- citas repetidas en el programa, contadas como copia-pega de la plantilla;
- nombres nuevos de núcleo/eje (`contenido`, etc.) tratados como categoría
  inválida;
- un año de una cita bibliográfica confundido con el año académico.

Además, dos hallazgos distintos dentro del mismo contenedor compartían la
misma clave de revisión, así que marcar uno como falso positivo podía ocultar
al otro.

## Reglas corregidas (evidencia primero)

`engine/fenix_engine/fiscal.py` ahora:

1. Busca presencia también ignorando espacios, para palabras partidas, y usa
   una ventana de similitud del tamaño del texto buscado (no el doble).
2. Solo elimina membrete cuando la línea se repite en el **mismo borde**
   (arriba o abajo) de varias páginas y no es un encabezado estructural; no
   toca repeticiones del cuerpo.
3. No reporta cita duplicada si el documento contiene la cita repetida tantas
   veces como la plantilla.
4. Acepta un tipo de nodo libre si aparece en el texto del documento.
5. Solo toma años de portada o con rótulo explícito (año lectivo/académico/
   cursada), excluyendo años dentro de citas bibliográficas.
6. Incluye la huella del ítem en la clave de revisión cuando varios hallazgos
   distintos pueden caer en el mismo contenedor.

## Arquitectura de justificación y arbitraje

`engine/fenix_engine/arbitraje.py`:

- **`justificar(hallazgo, verdad, paginas)`**: devuelve la regla que disparó
  el hallazgo, el texto de la plantilla, la página y línea del documento,
  el veredicto determinista, la confianza, el motivo y una **pregunta puntual**
  para revisar (por ejemplo: «en la página 1 línea 3 el documento dice X; la
  plantilla tiene Y; ¿son la misma cita aunque esté partida?»).
- **`arbitrar_ia(...)`**: usa el pool de proveedores del motor
  (`engine/fenix_engine/proveedores.py`: Numes/DeepSeek, Gemini, Inferway,
  Groq, OpenRouter, Crowllm, Experiential, etc.; solo HTTP 200 con JSON). El
  system prompt es fijo y determinista. La IA solo clasifica en
  `real | falso_positivo | dudoso`; si alega `falso_positivo` **debe citar
  textualmente** un fragmento y el módulo verifica que esa cita exista en el
  documento extraído. Si no existe, el veredicto se degrada a `dudoso`.
  Las respuestas válidas se cachean.
- **`aprender_de_revisiones(...)`**: lee las marcas humanas
  `provenance.revision` de las verdades de los proyectos y calcula qué falsos
  positivos históricos siguen vigentes, cuáles fueron eliminados por las
  reglas nuevas y qué códigos conviene priorizar para arbitraje. Escribe
  `$FENIX_HOME/aprendizaje/politica_validador.json`.
- **Límite explícito del aprendizaje**: la política nunca borra hallazgos ni
  exime globalmente un código. Un falso positivo solo se acepta con evidencia
  textual del documento o una regla estructural justificada. La plantilla y el
  documento original nunca se modifican.

La consola (`console/verificador.py`) muestra el «Por qué» de cada hallazgo
con el veredicto y la página/línea en el revisor.

## Uso

```bash
python tools/validar.py <proyecto>            # justificación determinista
python tools/validar.py <proyecto> --ia       # + árbitro IA verificado
python tools/validar.py --todos               # todos los proyectos
python tools/validar.py --aprender            # aprende de marcas humanas
python tools/validar.py --probar-api          # prueba el pool de proveedores
```

## Resultado medido (2026-12-15)

- 9 proyectos con verdad humana auditados: **0 hallazgos** (antes había
  hallazgos que la usuaria marcó como falsos positivos).
- De las **15 marcas de falso positivo** guardadas en `provenance.revision`,
  **0 siguen vigentes** y **15 quedaron eliminadas** por las reglas corregidas.
- Prueba real del árbitro IA con Gemini sobre una diferencia de año en una
  cita: respondió `real`, citó el año del documento y respetó el esquema JSON.
- Pruebas: `tests/test_fiscal.py` (52), `tests/test_arbitraje.py` (10) y
  `tests/test_neuro_lab.py` (6) verdes; ruff limpio.
