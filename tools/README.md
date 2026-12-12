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

## Verdad humana vs. snapshot

Cada fila se clasifica por el origen de su verdad:

| Origen | Cuándo | ¿Es evidencia de corrección? |
|---|---|---|
| `verdad_humana` | la fila tiene texto en `correcto` | **sí** |
| `snapshot` | modo regresión, `estado = correcto` y `correcto` vacío: se usa el `parser`/`cruda` guardado | no, es la salida histórica del parser |
| `sin_verdad` | `falso`, `sin_revisar` sin texto, o cualquier fila sin `correcto` en modo aceptación | no |

El campo `parser`/`cruda` **nunca** se usa como verdad cuando `estado` es
`falso` o `sin_revisar`. Si el `.json` y el `.pasada1` tienen la misma fila
con distinto `estado`, gana la que tenga `correcto` no vacío; si ninguna lo
tiene, vale el estado del `.pasada1` (así un `falso` corregido no se degrada
a snapshot). El informe dice cuántas filas aportó el `.pasada1`.

## Modos

### `--regresion` (por defecto)

Compara el parseo nuevo contra el parseo guardado (`parser`/`cruda`) de las
filas que no tienen texto humano. Detecta que un cambio rompió algo. El
informe muestra la cobertura real, por ejemplo:

```
REGRESIÓN · referencia: parser/cruda guardados (no es verdad humana) · 150 filas · 22 con verdad humana
  unidades: 16 ok · 0 con verdad humana · 16 snapshot · 0 sin verdad
```

Código de salida: `1` si hay algún `parser_corto`, `difiere`, diferencia de
cantidad, documento faltante o error de lectura/parseo; `0` si todo lo
comparable coincide.

### `--aceptacion`

Solo las filas con `correcto` no vacío son verdad. Las demás son
`sin_verdad`: no se comparan ni cuentan como aprobadas. La primera línea es
inequívoca:

```
ACEPTACIÓN: 22 filas con verdad humana · 22 ok · cobertura 22/150 (15%) · 1 parser_largo
⚠ muestra insuficiente para afirmar aceptación
```

La advertencia aparece cuando la muestra humana cubre menos del 50 % de las
filas: un verde con cobertura baja no autoriza a decir que el parser es
correcto en general.

Códigos de salida:

| Código | Significado |
|---|---|
| `0` | todas las filas con verdad humana coinciden (`ok` o `parser_largo`) |
| `1` | alguna verdad humana da `parser_corto` o `difiere` |
| `2` | alguna verdad humana no se pudo comparar (documento faltante, error de parseo/lectura, fila sin par) |

## Clasificación

| Clase | Significado | ¿Rompe el gate de regresión? |
|---|---|---|
| `ok` | coincide tras normalizar | no |
| `parser_corto` | el parser es prefijo de la revisión: cortó el ítem | **sí** |
| `parser_largo` | la revisión es prefijo del parser, o incluye el ítem siguiente / texto de más | no |
| `difiere` | no encaja; se muestran 60 caracteres alrededor de la primera diferencia | **sí** |
| `sin_comparar` | había verdad pero no se pudo comparar | sí (doc. faltante/error) |
| `sin_verdad` | no hay texto humano (o es snapshot, en aceptación) | no |

La normalización quita separadores `──── pág. N/M ────`, unifica comillas y
guiones tipográficos, colapsa espacios, quita la numeración copiada al
principio (`5.-`, `2-`, `a)`) y la puntuación final. No borra palabras ni
reordena.

Las citas históricas se guardaron recortadas a 60 caracteres (o como
fragmento de una línea del PDF). Por eso una cita correcta suele dar
`parser_largo` y no `ok`: la revisión es solo el comienzo de la cita actual.
Se informa como `largo`, nunca como defecto silencioso.

## Cantidad y salida

En regresión se comparan las cantidades de unidades y puntos cuando hay al
menos una fila comparable. Una diferencia de cantidad se informa en
`--detalle` y rompe el gate. La cantidad de citas no se usa como gate porque
la segmentación de la bibliografía puede variar sin cambiar el texto. En
aceptación las cantidades se informan pero no deciden el código de salida:
deciden las filas con verdad humana.

Una carpeta de revisiones ausente o vacía es un skip limpio (código 0).
