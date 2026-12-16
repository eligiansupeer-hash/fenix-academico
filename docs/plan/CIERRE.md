# Cierre de la ola F0–F13 (documentación y evidencia)

Fecha: 2026-12-15. Base: `docs/plan/MANIFIESTO_PARTICION.json` (8 train / 2 holdout).
El holdout se evaluó **una sola vez** al cierre con `tools/validacion_ciega.py`;
no se usó para ajustar hiperparámetros, pesos, perfiles ni umbrales.

## Qué se logró

| Fase | Estado | Evidencia principal |
|---|---|---|
| F0 | Hecha | docs/plan, baseline, partición 8/2, evaluador aditivo |
| F1 | Bloqueada por re-firma humana | 18 fallos conocidos; 4 filas de 04-comunicación requieren firma; no se tocó verdad ni umbral |
| F2 | Hecha | `cobertura.py`, `tools/cobertura.py`, descartes con motivo |
| F3 | Hecha | `fuentes.py`, fidelidad sin reingesta, gate, `lineas.json`, hashes |
| F4 | Hecha | verdad v3 aditiva, doble categoría, notas globales, respaldo v2 |
| F5 | Hecha | UI unificada de tarjetas, categorías libres, anti inline, versión anterior |
| F6 | Mixto | corpus 10 docs/10.131 ejemplos; citas `aceptado` como asesor sidecar (LODO/LOFO tras corregir banda de abstención); contenidos/macroestructura siguen `experimental`; no reemplazan al parser |
| F7 | Evaluada sin cambios | `pesos.json`/`bosque.json` siguen `calibrado:false` |
| F8 | Hecha | `fusion.py`: traza por línea, votos simbólicos, `senales+ensemble`, `--modo hibrido`, `--aplicar-seguras`; default simbólico |
| F9 | Hecha | `grafo.py` + `fenix grafo` + hallazgos en `validate` |
| F10 | Hecha | cooldown/probe HTTP, `layout.py`, `ocr.py` condicional, `tablas.py` (cronogramas/tablas a descartado) |
| F11 | Hecha | `errores.jsonl` append-only, ranking `--sugerir-revision`, holdout obligatorio en `inducir --escribir`, catálogo OOD LOO |
| F12 | Hecha | validación ciega sobre holdout, tests metamórficos/adversarios, CI y `verificar.sh` actualizados |
| F13 | Hecha | `paquete.py`, `fenix profile`/`assemble`, validador de contrato `.fenix` |

## Validación ciega (holdout congelado)

- SHA-256 de las 10 verdades del manifiesto: **10/10 coinciden** (`VALIDACION_CIEGA.json`).
- `02-humanidades-una-sistema-educativo-2016`: simbólico 0/17 nodos normalizados; híbrido 0/17; pérdidas 0.
- `03-sociales-uba-luhmann-sociologia-2017`: simbólico 12/13 nodos normalizados; híbrido 0/13; pérdidas 0.
- Default recomendado: **simbólico**. Motivos: `f1_macro_nodos_menor`, `nodos_normalizados_menor`, `cobertura_baja`.
- No se promovió el modo híbrido ni los expertos; ambos quedan experimentales hasta nueva evidencia.

## OOD (F11)

`tools/catalogo_ood.py` construyó catálogo solo con los 8 fingerprints de train y midió:
- Train LOO: 0/8 conocidos con umbral 0.15; distancia media 0.4022, máxima 0.5441.
- Holdout: 0/2 conocidos; distancia media 0.4722, máxima 0.5278.

El detector con umbral 0.15 es conservador (alerta mucho); se documenta como límite
y **no bloquea el parseo**. No se ajustó el umbral mirando el holdout.

## Riesgos residuales

1. Aceptación humana sigue roja por 18 filas, 4 bloqueadas por re-firma humana de `04-comunicacion-comunitaria-facso`.
2. El parser simbólico conserva brechas de título/cita (p. ej. holdout 02 sin nodos normalizados).
3. El modo híbrido y los expertos de contenidos/macroestructura siguen experimentales; el experto de citas quedó `aceptado` como asesor sidecar con LODO/LOFO, sin cambiar el default simbólico.
4. OOD con umbral 0.15 produce muchas alertas; falta calibrarlo con más familias sin tocar holdout.
5. F10 cubre tablas/cronogramas en el camino híbrido y helpers; el default simbólico no cambió
   para no arriesgar regresiones sin evidencia. P4/P12 siguen pendientes de un parche medido del parser.
6. La primera plantilla nueva con la UI v3 se revisa antes de entrar al corpus; las 10 viejas
   conservan 284 nodos y 516 citas recuperables.

## Rollback

Cada etapa es reversible por commit (`git revert <sha>`). Los artefactos nuevos no
sobrescriben verdad/raw/plantillas; las escrituras de `fenix copy/backup` viejas siguen
en `work/` con respaldo. El default del parser es y sigue siendo `--modo simbolico`.

## Comandos de reproducción

```bash
cd ~/proyectos/fenix-academico
. .venv/bin/activate
python -m pytest -q
ruff check .
python tools/validacion_ciega.py --salida docs/plan/VALIDACION_CIEGA.json
python tools/catalogo_ood.py
tools/verificar.sh --rapido   # aceptación roja conocida y documentada, no oculta
```

## Actualización posterior a F12

Después de la evaluación ciega se corrigió solo la banda de abstención del
experto de citas (ver E-016/ADR-17), usando LODO/LOFO sobre los 8 documentos de
train. No se volvió a usar el holdout para ajustar ni promover el default; el
parser sigue en modo simbólico. El estado del experto de citas pasó a
`aceptado` como asesor sidecar; contenidos y macroestructura siguen
`experimental` porque no superan el baseline.

## Actualización 2026-12-15 (posterior al triage)

- Se retiró la restricción por página en portada (reemplazada por bloque estructural de metadatos), se agregó soporte de marca sola (`UNIDAD` + título en la línea siguiente), y se fijó test de citas duplicadas conservadas.
- El experto de macroestructura aprendió secuencias `previa>actual` con conteos y consecuencias (`utilidad_secuencia`, FEATURES v3): LODO 0.7127 vs 0.5914, LOFO 0.6857 vs 0.6141, aunque queda `experimental` por peor delta -0.0693. Citas sigue `aceptado`; parser `2026-12-15.15`.
