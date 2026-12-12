# Arnés de aceptación del parser

`aceptacion.py` re-parsea cada documento con revisión humana guardada y
compara el resultado con el trabajo de la usuaria. Es el gate para cualquier
cambio del parser: un ítem acortado o un texto distinto hace fallar la
corrida.

## Uso

```bash
python tools/aceptacion.py            # tabla
python tools/aceptacion.py --detalle  # filas que no son ok
python tools/aceptacion.py --json     # resultado completo para máquinas
python tools/aceptacion.py --corpus ~/Desktop/corpus-programas
```

- Revisiones: `~/Desktop/verificacion-*.json`.
- Documentos: `~/Desktop/corpus-programas` por defecto. Si el nombre no está
  ahí, se busca sin distinguir mayúsculas en `~/Desktop`, en
  `programas-revision` y en `programas-para-comentar` (solo lectura). Si hay
  PDF y DOCX con el mismo nombre base, se prefiere el PDF.
- Las filas se comparan cuando la usuaria dejó una verdad: `estado =
  correcto` (vale el texto `parser`/`cruda`) o `correcto` con texto pegado.
  Las filas `falso` y las `sin_revisar` sin texto se informan pero no se
  comparan.

## Clasificación

| Clase | Significado | ¿Rompe el gate? |
|---|---|---|
| `ok` | coincide tras normalizar | no |
| `parser_corto` | el parser es prefijo de la revisión: cortó el ítem | **sí** |
| `parser_largo` | la revisión es prefijo del parser, o incluye el ítem siguiente / texto de más | no |
| `difiere` | no encaja; se muestran 60 caracteres alrededor de la primera diferencia | **sí** |
| `sin_comparar` | `falso` o `sin_revisar` sin texto de la usuaria | no |

La normalización quita separadores `──── pág. N/M ────`, unifica comillas y
guiones tipográficos, colapsa espacios, quita la numeración copiada al
principio (`5.-`, `2-`, `a)`) y la puntuación final. No borra palabras ni
reordena.

Las citas históricas se guardaron recortadas a 60 caracteres (o como
fragmento de una línea del PDF). Por eso una cita correcta suele dar
`parser_largo` y no `ok`: la revisión es solo el comienzo de la cita actual.
Se informa como `largo`, nunca como defecto silencioso.

## Cantidad y salida

Se comparan las cantidades de unidades y puntos cuando hay al menos una fila
comparable. Una diferencia de cantidad se informa en `--detalle` y rompe el
gate. La cantidad de citas no se usa como gate porque la segmentación de la
bibliografía puede variar sin cambiar el texto.

Código de salida: `1` si hay algún `parser_corto`, `difiere`, diferencia de
cantidad, documento faltante o error de lectura/parseo; `0` si todo lo
comparable coincide. Una carpeta de revisiones ausente o vacía es un skip
limpio (código 0).
