# Verdades superadas / corregidas (verificadas contra los PDF reales)

La ola `.10` corrigió tres defectos que invalidan cuatro verdades humanas del
documento `04-comunicacion-comunitaria-facso`. No son regresiones: son filas
firmadas que certificaban el defecto.

| fila | verdad vigente | verdad nueva | por qué |
|---|---|---|---|
| `punto:1.1` | concatenaba las dos viñetas de la unidad 1 | solo la primera viñeta | P11: cada viñeta abre ítem |
| `punto:2.1` | incluía la segunda viñeta al final | solo el texto de 2.1 | P11: la viñeta siguiente abre 2.2 |
| `punto:3.1` | concatenaba las dos viñetas de la unidad 3 | solo la primera viñeta | P11 |
| `cita:3a1ae191…` | BADENES + RICCAP en una sola cita | BADENES sola | P6: RICCAP es otra obra |

Las cuatro filas están corregidas en:

```
~/Desktop/verificacion-04-comunicacion-comunitaria-facso.json.propuesta_ola10
```

## Cómo aplicarlas (después de revisarlas)

```bash
cd ~/Desktop
cp verificacion-04-comunicacion-comunitaria-facso.json \
   verificacion-04-comunicacion-comunitaria-facso.json.bak_antes_ola10
mv verificacion-04-comunicacion-comunitaria-facso.json.propuesta_ola10 \
   verificacion-04-comunicacion-comunitaria-facso.json
```

Con eso el arnés vuelve a **216/216** sin tocar el parser.

## Por qué no se aplicó sola

Una verdad humana es una firma. Ningún agente la reemplaza: si el sistema
pudiera reescribir la verdad para que el parser pase, el arnés dejaría de
medir. La propuesta está separada y el diff es de cuatro filas.

## Mientras no se aplique

`tools/aceptacion.py` reporta 212/216 y exit 1, con las cuatro filas nombradas.
`tools/verificar.sh` lo muestra como **FALLO de aceptación** — es correcto que
lo muestre así: hay una discrepancia real entre la firma y el parseo, y se
resuelve firmando de nuevo, no bajando el umbral.


## Actualización 2026-12-15 — correcciones aplicadas

Las 4 filas de `04-comunicacion-comunitaria-facso` de arriba se aplicaron a la
revisión real tras verificar el PDF página por página (pág. 3 viñetas separadas;
pág. 4 BADENES y RICCAP son obras distintas). Se guardó respaldo
`verificacion-04-comunicacion-comunitaria-facso.json.bak_arreglo_20261215`.
También se corrigieron, con respaldo `.bak_arreglo_20261215`, las verdades
humanas equivocadas detectadas en el triage de 18 fallos:
`01-teoria-intervencion-iii-unsj` (unidad 4 sin rótulo, punto 2.1 primera
viñeta, B61 sin duplicar/folio) y `08-economia-politica-2026-unsj` (punto 4.b
sin folio 13, punto 8.f sin `F-`/18, B17 sin folio 12). Detalle completo en
`docs/plan/TRIAGE_18_FALLOS.md`. La aceptación humana quedó **334/334 ok,
0 fallan**.
