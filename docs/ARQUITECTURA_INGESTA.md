# Arquitectura de pre-ingesta

Estado: propuesta para revisión (2026-12-13). El parser está congelado en el tag
`parser-2026-12-12.9` hasta cerrar el ciclo de auditoría.

## 1. Problema

Un parser único tiene que adivinar, en cada documento, qué es una unidad, qué un
punto y qué bibliografía. Cada arreglo destapa otro caso y el conocimiento queda
enterrado en ramas de código que nadie puede auditar por separado.

La corrección del SOVEREIGN: **una misma carrera y un mismo año no garantizan un
formato**. En Argentina rige la libertad de cátedra: dos materias del mismo año
pueden tener cinco formatos distintos. Cualquier diseño que agrupe por carrera,
facultad o año está condenado a fallar.

## 2. Principio

El motor determinista no cambia. Lo que cambia es **de dónde saca el
conocimiento del formato**: de un perfil declarativo, no de una rama de código.

- El motor ejecuta.
- El perfil declara.
- El gate mide.
- La humana firma.

El modelo (LLM) puede **proponer** un perfil cuando el gate falla; nunca decide
el resultado ni ve el documento entero, solo el esqueleto.

## 3. Árbol de decisión por documento

```
fuente (pdf | docx | odt)
│
├─ ¿es una fuente real?
│   ├─ NO (sin institución/carrera/año, o marcas core_v21 / «Universidad: Sin especificar»)
│   │      → excluida, motivo «fuente_sintetica» — no entra al corpus
│   └─ SÍ
│
├─ ¿tiene capa de texto? (chars/página ≥ 80)
│   ├─ NO → OCR (tesseract) → texto + marca «ocr»
│   └─ SÍ
│
├─ señales de formato (FINGERPRINT)
│   ├─ esquema de numeración de unidades y puntos
│   ├─ rótulos de contenedor (UNIDAD, BOLILLA, NÚCLEO, BLOQUE, EJE…)
│   ├─ estilo de encabezado (mayúsculas / negrita / tamaño relativo)
│   ├─ rótulos de bibliografía y reglas de continuación
│   └─ densidad (puntos por página, viñetas por punto)
│
├─ ¿hay un perfil cuyo predicado acepta este fingerprint?
│   ├─ SÍ → motor determinista con ese perfil
│   └─ NO → motor con el perfil base
│            ├─ gate ok y cobertura completa → candidato a perfil (sin IA)
│            └─ gate falla → proponer perfil (LLM, solo esqueleto)
│                            → validar: gate + regresión + cobertura
│                            → si mejora y no rompe, firmar y publicar
```

## 4. Perfil: qué es y qué no es

Un perfil es un JSON pequeño, versionado y auditable:

```json
{
  "id": "unsj-traba-2026-numerado",
  "version": 1,
  "predicado": {
    "contenedores": ["UNIDAD"],
    "numeracion_punto": "decimal",
    "bibliografia_rotulos": ["Bibliografía", "Bibliografía obligatoria"],
    "encabezado_negrita": true
  },
  "reglas": {
    "continuacion_si_termina_en": ["y", "e", "o", "de", "del", "en", "con", "por", "para", ":", ",", ";"],
    "corta_entrada": ["rotulo_conocido", "autor_con_anio"],
    "prohibido_como_punto": ["objetivos", "contenidos", "metodologia"],
    "titulo_punto": "linea_completa"
  },
  "evidencia": {
    "documentos": ["<sha256 del texto>"],
    "gate_antes": {"nivel": "dudoso", "motivos": ["codigos_punto_duplicados"]},
    "gate_despues": {"nivel": "ok", "motivos": []}
  }
}
```

- **No** contiene cátedras, carreras ni nombres de archivo como regla. `evidencia`
  puede listar documentos que lo respaldan; nunca condiciona su aplicación.
- **No** agrupa por carrera. El predicado se evalúa sobre el fingerprint del texto.
- Dos perfiles equivalentes bajo el predicado **se fusionan**: el catálogo crece
  con la cantidad de formatos distintos, no con la cantidad de programas.
- Techo operativo: 100 perfiles. Si se pasa, es señal de predicados demasiado
  finos (se están capturando excepciones, no formatos).

## 5. Costo de auditar (y por qué no se multiplica por 100)

Cada perfil nuevo paga tres filtros antes de llegar a una persona:

1. **Gate**: si no mejora el nivel de calidad, no entra.
2. **Regresión**: se corre sobre todo el corpus congelado; si rompe un documento
   ya resuelto, no entra.
3. **Cobertura**: ninguna línea del documento puede desaparecer.

Solo los perfiles que pasan los tres se auditan a mano, y se audita **un
documento por fingerprint distinto**, no uno por cátedra. La lista de `evidencia`
queda como muestra para la revisión por Muestreo.

## 6. Reglas de cambio del motor

- Ningún cambio por un solo documento: la cola de parches se ordena por
  «cuántos arregla / cuántos arriesga romper» y se aplica con neto ≥ 0.
- Los ciclos no tienen número fijo: terminan cuando **no queda ninguna** celda
  FAIL del rubric, ninguna línea perdida y ninguna regresión. Un solo error abre
  un ciclo nuevo.
- Cada versión se compara contra la anterior clasificando: falso positivo
  previo, error nuevo, efecto de la modificación.
- El parser solo se toca cuando el corpus completo está medido.
- El tag de git es la referencia; un backup en `/tmp` no cuenta.

## 7. Portabilidad (máquina local y servidor)

- Las rutas salen de `FENIX_HOME` (`proyectos/` por defecto). Sin rutas absolutas.
- El motor no importa Tk: la consola es un cliente, el motor es el servicio.
- La CLI es la interfaz estable (`ingest`, `parse`, `export`, `batch`, `status`,
  `validate`, `assemble`); la UI de escritorio consume esa CLI.
- Sin dependencias de red en el camino crítico: OCR y render son locales.
- Los perfiles viajan con el repo (`profiles/`), no con el estado de la máquina.
- `tools/aceptacion.py` busca sus datos en `FENIX_CORPUS`/`FENIX_REVISIONES`, luego en `$FENIX_HOME` y por último en el `~/Desktop` histórico de la netbook: en un servidor, pasar `--corpus`/`--revisiones` o las variables de entorno.

## 8. Fuera de alcance

- LLM en tiempo de ejecución: solo propone perfiles, nunca parsea.
- Servicios en la nube para documentos: el material no sale de la máquina.
- Un parser distinto por cátedra.

## 9. Señales, árboles interconectados y pesos

El parser recibe hoy texto plano. Eso tira a la basura la única información que
distingue un título de un párrafo: tamaño, negrita, sangría y posición. La
propuesta no es un modelo generativo (eso sería un LLM), sino **una neurona
determinista**: un puntaje lineal calibrado, con pesos legibles, que opina sobre
cada línea y cuyos errores se pueden rastrear hasta el peso que los causó.

### 9.1 Entrada enriquecida

`ingest` extrae, por línea: `texto`, `pagina`, `indice`, `tamano`, `negrita`,
`sangria`, `y0` (posición vertical), `es_vineta`. Es aditivo: `extracted.json`
conserva `texto` por página y agrega `lineas`; el parser actual lo ignora.

### 9.2 Cuatro árboles, no uno

Cada árbol responde una pregunta binaria con evidencia:

1. **Contenedor** — ¿esta línea abre una unidad? (mayúsculas, tamaño relativo,
   rótulo conocido, soledad en la línea, espacio previo).
2. **Punto** — ¿abre un ítem numerado o con viñeta? (numeral inicial, sangría,
   continuación en la línea siguiente, largo).
3. **Cita** — ¿es entrada o continuación de bibliografía? (autor con año, dos
   puntos editoriales, rango de páginas, conector colgante previo).
4. **Ruido** — ¿es pie de página, encabezado repetido, membrete?

Los árboles comparten features pero no umbrales. Cuando dos discrepan (una línea
que parece contenedor y punto a la vez), gana el de mayor margen sobre su umbral,
y la decisión queda registrada con sus evidencias.

### 9.3 Pesos

`profiles/pesos.json` guarda, por clase, los pesos de cada feature y los
umbrales. Se calibran **offline** con las verdades humanas ya firmadas (hoy 216),
maximizando F1 por clase con búsqueda coordenada determinista. El archivo lleva
`provenance`: fecha, documentos usados, F1 de cada clase y el commit del parser
con el que se midió. En runtime no se aprende nada: los pesos están fijos y se
pueden leer.

Regla: un peso que no se puede explicar en una frase no entra.

### 9.4 Qué no cambia

- El gate sigue siendo determinista y es el que decide si el documento se acepta.
- Los pesos solo proponen; la estructura final la validan el gate y la humana.
- Nada de esto corre en el parser congelado: se integra en `.10` cuando el ciclo
  de auditoría cierre.

## 10. Sistema neuro-simbólico (la "neurona" y su alrededor)

Una neurona sola no decide: puntúa. El sistema que decide es híbrido, con
**dos decodificadores independientes**, **abstención** y **restricciones duras**.
El nombre técnico es neuro-simbólico: reglas + aprendizaje calibrado + validación.

### 10.1 Los dos decodificadores

- **Simbólico** (el parser actual): reglas de estructura, rótulos y continuidad.
- **Conexionista** (`senales.py` + `ensemble.py`): árboles de decisión débiles
  sobre features de formato, votados con pesos calibrados.

Ninguno manda solo. Se comparan línea por línea:

| simbólico | conexionista | decisión |
|---|---|---|
| coincide | coincide | aceptar (confianza alta) |
| difiere | margen alto | aceptar el conexionista **si** las restricciones lo permiten |
| difiere | margen bajo | **abstenerse**: marcar `revision_humana` con la evidencia |
| sin evidencia | sin evidencia | `formato_desconocido` |

La abstención no es un fallo: es el sistema negándose a adivinar. Un documento
con `revision_humana` no puede salir `ok`.

### 10.2 Restricciones duras (el "saber decidir")

Un parseo es válido solo si cumple, sobre el documento:

1. **Monotonía**: unidades y puntos aparecen en el orden del texto.
2. **Numeración**: los códigos siguen el esquema detectado; un salto o un
   duplicado se reporta, no se corrige en silencio.
3. **Cobertura**: ninguna línea con contenido queda fuera (ya implementado).
4. **Bibliografía**: una entrada empieza por autor con año o por rótulo de obra,
   y no termina en conector.
5. **Alcance**: una cita pertenece a un punto solo si el documento lo declara.

Cuando una restricción falla, `reparar.py` propone el cambio mínimo y **no lo
aplica**: lo entrega como evidencia para el gate o para la humana.

### 10.3 Formato nuevo (open world)

Antes de parsear, el sistema mide el **fingerprint** y su distancia a los
perfiles conocidos. Si está lejos:

1. No se inventa un perfil: se activa el decodificador genérico.
2. Se emite `formato_desconocido` con las features que no matchean.
3. Se propone un perfil candidato (`inducir.py`) a partir de las correcciones
   humanas del documento; se valida con el gate y la regresión.
4. Si el perfil mejora, se publica con `provenance`; si no, queda como propuesta.

Eso es lo que evita que un formato nuevo rompa el sistema: **se degrada a
dudoso, no a basura**, y deja el camino para incorporarlo.

### 10.4 Aprendizaje (offline, fijo en runtime)

- Pesos y árboles: calibrados con las verdades humanas, validación dejando un
  documento afuera.
- Perfiles: inducidos de correcciones, validados por gate y regresión.
- En runtime no se aprende nada: los artefactos (`profiles/pesos.json`,
  `profiles/*.json`) están versionados y se pueden leer.
- Nada de esto usa un LLM en el camino crítico.

### 10.5 Garantías honestas

El sistema **no** garantiza cero errores (ningún sistema lo hace). Garantiza:

- no se cae con un formato nuevo;
- no pierde texto en silencio;
- no declara `ok` cuando no está seguro;
- todo error queda localizado, con evidencia y con el componente que lo causó.

Eso es "saber decidir y actuar": decidir con abstención, actuar con reparación
propuesta y aprendizaje offline.

## 11. Fidelidad de la entrada (requisito fundamental)

El parser no puede arreglar lo que la extracción rompió. Si el PDF o el DOCX se
convierten mal a texto, todo lo que sigue arrastra el error y no hay forma de
saber cuánto. Por eso el primer punto de contacto tiene su propio gate.

### 11.1 Extracción dual

Cada documento se extrae **dos veces, con motores distintos**:

- PDF: PyMuPDF (`get_text("text")`) y Poppler (`pdftotext -layout`).
- DOCX/ODT: texto directo del paquete (`word/document.xml`) y el PDF que produce
  LibreOffice para conservar la paginación.

No se elige uno: se comparan. La divergencia es la señal.

### 11.2 Qué se mide por página

- **Acuerdo de tokens** (Jaccard sobre palabras normalizadas): por debajo de
  `ACUERDO_MIN` (0.90) la página queda marcada.
- **Orden de lectura**: correlación de rangos de las primeras palabras de cada
  línea entre motores; una caída fuerte delata columnas intercaladas.
- **Artefactos**: palabras partidas por guion al final de línea sin reconstruir,
  ligaduras (`ﬁ`, `ﬂ`), U+FFFD, espacios perdidos (`de lacomunicación`).
- **Densidad**: caracteres por página contra la mediana del documento. Una
  página muy por debajo puede ser escaneo, pero una última hoja corta es
  normal: la densidad **sola no marca**. Para declarar la página rota se exige
  corroboración (acuerdo roto o página casi vacía); sin ella queda `dudosa`.

### 11.3 DOCX: el riesgo de reflow

Convertir DOCX a PDF cambia el flujo. Se compara el texto del paquete con el
texto del PDF: si el acuerdo es bajo, la paginación no es la del documento
original y **no se puede afirmar nada sobre páginas**. En ese caso el documento
pasa a `dudoso` con motivo `reflow_docx`, aunque el texto esté completo.

### 11.4 Regla de gate

- `fidelidad.ok` → el documento puede llegar a `ok`.
- `fidelidad.dudosa` → el documento no puede salir `ok`, aunque el parseo sea
  prolijo. Motivo: `extraccion_dudosa` + página y métrica.
- `fidelidad.rota` → se detiene y se pide intervención; no se parsea a ciegas.

El artefacto `work/fidelidad.json` guarda, por página, las dos extracciones
resumidas, las métricas y la bandera. Es determinista y se puede auditar.

### 11.5 Por qué esto va primero

Un parser perfecto sobre texto roto produce basura presentable. Un parser
moderado sobre texto fiel puede equivocarse en la estructura, pero el material
está entero y el error se ve. La fidelidad no mejora el parseo: hace que el
parseo **signifique algo**.
