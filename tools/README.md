# Arnés de regresión y aceptación del parser

`aceptacion.py` re-parsea cada documento con revisión guardada y la compara
con el trabajo de la usuaria. Tiene **dos modos separados**, porque no es lo
mismo detectar una regresión que afirmar que el parser es correcto.

## Uso

```bash
python tools/aceptacion.py --regresion   # por defecto; gate de regresión
python tools/aceptacion.py --aceptacion  # solo verdad humana
python tools/aceptacion.py --detalle     # agrega las filas que no son ok
python tools/aceptacion.py --json        # resultado completo para máquinas
python tools/aceptacion.py --corpus ~/Desktop/corpus-programas
```

- Revisiones: `~/Desktop/verificacion-*.json` y, si existen, sus
  `.json.pasada1`.
- Documentos: `~/Desktop/corpus-programas` por defecto. Si el nombre no está
  ahí, se busca sin distinguir mayúsculas en `~/Desktop`, en
  `programas-revision` y en `programas-para-comentar` (solo lectura). Si hay
  PDF y DOCX con el mismo nombre base, se prefiere el PDF.

## Verdad humana, snapshot y firmadas sin registro

Cada fila se clasifica por el origen de su verdad y por el campo `revision`
que dejó la interfaz:

| Origen | Cuándo | ¿Es evidencia de corrección? |
|---|---|---|
| `verdad_humana` | hay texto en `correcto`, o `estado = correcto` con `revision = individual` | **sí** |
| `verdad_humana` negativa | `estado = falso` con `revision = individual`: esa entrada **no** debe existir en el parseo nuevo | **sí** (negativa) |
| `snapshot` | `revision = masiva`: se confirmó en bloque, sin lectura ítem por ítem; se usa el `parser`/`cruda` guardado | no |
| `desconocida` | `estado = correcto` y `revision` ausente (firmada sin registro) | no: se informa aparte y no entra en la cobertura |
| `sin_verdad` | `sin_revisar` sin texto, o `falso` sin revisión individual | no |

`estado = correcto` + `revision = individual` significa que la persona leyó y
firmó **ese texto concreto**; no es circular: es una confirmación explícita
sobre una cadena. En una fila `falso` + `individual`, el texto de `correcto`
describe el reemplazo y la verdad negativa se verifica contra
`parser`/`cruda`: esa entrada no debe seguir existiendo. El campo
`parser`/`cruda` **nunca** se usa como verdad positiva en filas `falso` o
`sin_revisar` sin registro individual. Las unidades y los puntos históricos no
tienen `revision`: se cuentan como `firmadas sin registro`, con columna
propia, y no se descartan en silencio.

Si el `.json` y el `.pasada1` tienen la misma fila con distinto `estado`, gana
la que tenga `correcto` no vacío; si ninguna lo tiene, vale el estado del
`.pasada1` (así un `falso` corregido no se degrada a snapshot del parser). El
informe dice cuántas filas aportó el `.pasada1`.

## Citas: comparación por contenido

La segmentación cambia con el parser (por ejemplo, 56 → 60 citas), así que el
`indice` viejo ya no identifica la misma cita. Las citas se buscan **por
contenido** en el conjunto nuevo:

- verdad positiva exacta → `ok`;
- verdad recortada por la UI (90 caracteres) o con un resto de línea pegado
  al principio → `ok_prefijo`, si está contenida en alguna cita nueva;
- verdad negativa (`falso`) → `ok_ausente` si ya no existe como cita suelta;
  si sigue existiendo suelta → `difiere`.

Nunca se compara una cita por índice.

## Verdad negativa en unidades y puntos: por texto, no por código

Una fila `falso` + `individual` afirma que **ese texto no debe existir**. Se
busca el texto guardado en `parser` contra **todas** las filas nuevas del
mismo tipo, con la normalización habitual. El código no identifica la entrada:
pudo reutilizarse para un ítem legítimo distinto.

| Situación | Clase | ¿Falla? |
|---|---|---|
| el texto no aparece en ninguna fila | `ok_ausente` | no |
| el texto sigue exacto en una fila | `difiere` | **sí** (la causa dice en qué código) |
| el texto aparece dentro de una fila más larga | `presente_dentro_de` | **sí** (la causa dice en qué código y muestra el fragmento) |

Ejemplo: si `punto 1.3` se marcó como falso porque el parser mostraba el
título de la unidad, y el parser corregido ahora tiene un `1.3` legítimo con
otro texto, la verdad negativa pasa (`ok_ausente`). Que exista un `1.3`
distinto es correcto.

Las citas mantienen su regla propia: como la UI las recorta a 90 caracteres,
una verdad negativa que aparece dentro de una cita más larga no se considera
un defecto; solo falla si sigue existiendo como cita suelta.

## Salidas

`--regresion` muestra la cobertura real y la tabla de siempre:

```
REGRESIÓN · referencia: parser/cruda guardados (no es verdad humana) · 150 filas · 78 con verdad humana · 68 firmadas sin registro · 1 snapshot
  unidades: 0 ok · 0 con verdad humana · 0 snapshot · 16 firmadas sin registro · 0 sin verdad
  puntos: 22 ok · 22 con verdad humana · 0 snapshot · 52 firmadas sin registro · 0 sin verdad
  citas: 57 ok · 56 con verdad humana · 1 snapshot · 0 firmadas sin registro · 3 sin verdad
```

`--aceptacion` solo cuenta las filas con verdad humana y muestra tres
columnas explícitas:

```
ACEPTACIÓN: 78 filas con verdad humana · 78 ok · cobertura 78/150 (52%) · 46 ok_prefijo · 7 ok_ausente
tipo      | verdad humana | firmadas s/registro | sin verdad | snapshot
unidades  |             0 |                  16 |          0 |        0
puntos    |            22 |                  52 |          0 |        0
citas     |            56 |                   0 |          3 |        1
```

Si la muestra humana cubre menos del 50 % de las filas aparece
`⚠ muestra insuficiente para afirmar aceptación`: un verde con cobertura baja
no autoriza a decir que el parser es correcto en general.

Códigos de salida de `--aceptacion`:

| Código | Significado |
|---|---|
| `0` | todas las filas con verdad humana coinciden (`ok`, `ok_prefijo`, `ok_ausente` o `parser_largo`) |
| `1` | alguna verdad humana da `parser_corto`, `difiere` o `presente_dentro_de` |
| `2` | alguna verdad humana no se pudo comparar (documento faltante, error de parseo/lectura, fila sin par) |

En `--regresion` el código es `1` si hay algún `parser_corto`, `difiere`,
diferencia de cantidad, documento faltante o error de lectura/parseo; `0` si
todo lo comparable coincide.

## Clasificación de ítems (unidades y puntos)

| Clase | Significado | ¿Rompe el gate de regresión? |
|---|---|---|
| `ok` | coincide tras normalizar | no |
| `parser_corto` | el parser es prefijo de la revisión: cortó el ítem | **sí** |
| `parser_largo` | la revisión es prefijo del parser, o incluye el ítem siguiente / texto de más | no |
| `difiere` | no encaja; se muestran 60 caracteres alrededor de la primera diferencia | **sí** |
| `presente_dentro_de` | verdad negativa que sigue dentro de una fila más larga | **sí** |
| `sin_comparar` | había verdad pero no se pudo comparar | sí (doc. faltante/error) |
| `sin_verdad` | no hay texto humano ni snapshot | no |
| `desconocida` | firmada sin registro de revisión | no |

La normalización quita separadores `──── pág. N/M ────`, unifica comillas y
guiones tipográficos, colapsa espacios, quita la numeración copiada al
principio (`5.-`, `2-`, `a)`) y la puntuación final. No borra palabras ni
reordena.

## Cantidad y salida

En regresión se comparan las cantidades de unidades y puntos cuando hay al
menos una fila comparable. Una diferencia de cantidad se informa en
`--detalle` y rompe el gate. La cantidad de citas no se usa como gate porque
la segmentación de la bibliografía puede variar sin cambiar el texto. En
aceptación las cantidades se informan pero no deciden el código de salida:
deciden las filas con verdad humana.

Una carpeta de revisiones ausente o vacía es un skip limpio (código 0).
