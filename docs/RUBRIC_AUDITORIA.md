# Rubric de auditoría estructural (ciclo 1)

Cada check es binario y se responde **sobre el documento completo**, no sobre una
muestra. Un solo caso que falle el check lo vuelve FAIL. Toda respuesta lleva
página y fragmento textual ≤120 caracteres.

## 1. Unidades
FAIL si falta una unidad declarada, sobra una que el documento no declara, o el
título está cortado/mezclado con otro encabezado.

## 2. Puntos (exhaustivo: cualquier defecto lo vuelve FAIL)
- un punto que no es un tema del programa (fila de cronograma, bibliografía,
  encabezado de sección, folio, prosa corrida);
- un tema declarado que no quedó como punto (quedó en `cuerpo`, fusionado con
  otro, o fuera de la estructura);
- un título de punto truncado, mutilado o mezclado con prosa/bibliografía.

El check se responde mirando **todos** los puntos y **todos** los contenidos del
documento. Un lector que solo verifica una de las tres cosas y dice PASS está
aplicando el check a medias.

## 3. Bibliografía
FAIL si **alguna** entrada del documento está ausente, rechazada como
`no_es_cita`, incompleta (sin autor, año, título o páginas cuando el documento
las trae) o fusionada con otra obra.

## 4. Citas
FAIL si hay al menos una cita inventada, fusionada, huérfana, o con texto ajeno
inyectado (folio, número de página, prosa de otra sección).

> 3 y 4 son distintos: 3 mira la entrada del documento (¿está entera?), 4 mira
> lo que el parser construyó (¿está limpio?). Una entrada rechazada es 3=F y
> puede ser 4=P; un fragmento huérfano es 4=F aunque todas las entradas estén.

## 5. Calidad declarada
FAIL si el nivel o los motivos son falsos, **o** si hay un defecto de severidad
mayor que no está declarado. Un `dudoso` con motivo verdadero que oculta algo
mayor es FAIL.

## 6. Nada se pierde
FAIL si alguna línea con contenido —incluidos encabezados y rótulos de cualquier
longitud— no aparece en ningún campo ni en `descartado`. Se declara el método
exacto usado (función, versión del código y umbral).

## Procedimiento
- Dos lectores independientes por documento; no ven el trabajo del otro.
- Cada check es **exhaustivo**: cualquier defecto del objeto lo vuelve FAIL.
  Dos evidencias que describen defectos distintos no son discrepancia: gana el
  FAIL.
- Discrepancia real = los dos lectores afirman **hechos incompatibles** sobre el
  mismo objeto (uno dice que el título está completo, el otro cita el título
  cortado). En ese caso se pide al que dijo PASS que verifique la cita concreta
  del otro, y si no la puede refutar, se corrige.
- Si un lector no aporta cita, la celda queda `pendiente`, nunca se rellena con
  la evidencia del otro.
- El tercer lector solo interviene si, con este rubric, la contradicción
  persiste.
