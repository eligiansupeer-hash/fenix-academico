# Fénix Académico

Motor de procesamiento académico + consola de operador.

## La regla

> **El motor es un servicio con dos modos. La consola es un cliente. La app 2 no procesa: convierte.**

- **Modo local:** `fenix serve` en `127.0.0.1:8800`, consola conectada.
- **Modo servidor:** el mismo motor en un VPS; la consola apunta a otra URL.
- Mismo contrato, cero reescritura.

## Estructura

```
contract/   esquema del paquete .fenix (lo comparten motor, consola y app 2)
engine/     servicio Python: ingesta, perfiles, validador de citas, ensamblado
tests/      pruebas del motor
```

Fuera del repo (gitignored): la consola (`desktop/`), la app 2 (`tutor/`) y los perfiles privados.

## Estado (fase 0)

| Verbo | Estado |
|---|---|
| `ingest` | implementado (PDF → texto por página) |
| `parse` | implementado (unidades, puntos, citas con página) |
| `profile` | pendiente |
| `validate` | pendiente (invariante de cita ya en `parse`) |
| `assemble` | pendiente |

## Uso

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
fenix ingest ~/catedra/teoria-intervencion-1 --proyecto ti1 --catedra "Teoría de la Intervención I"
fenix status ti1
```

`fenix ingest <carpeta> --proyecto <nombre> --verificar` agrega un informe
determinista por fuente y página (caracteres, palabras y banderas objetivas
`pagina_sin_texto`, `caracteres_reemplazo`, `ligaduras`, `texto_muy_corto`)
para auditar lo que recibe el parser. No usa LLM ni modifica `extracted.json`.

Los datos viven en `$FENIX_HOME` (por defecto `~/.fenix-academico/proyectos`).
La carpeta del proyecto **es** el estado. No hay base de datos de sesiones.

Antes de auditar, un solo comando dice si el sistema está en condiciones:

```bash
tools/verificar.sh           # ruff + tests + aceptación + cobertura del corpus
tools/verificar.sh --rapido  # sin cobertura
```

Termina en `PASS: listo para auditar` o en `FALLO` con el paso que falló.

**Qué significa PASS**: no hay regresiones en lo ya medido (tests, arnés de
verdades humanas, cobertura del corpus). **No** certifica la estructura del
parseo: el arnés compara por contención, no por jerarquía. La verdad estructural
sale de lectores independientes con rubric (ver `docs/ARQUITECTURA_INGESTA.md`
§6); el arnés es la red de no-regresión, no el certificado.

## Invariantes del ejecutor

Derivadas de tres programas reales (UTN FRBA, UNLP Informática, UNLP Jurídicas):

1. Un contenedor se reconoce por palabra completa: `Bloques:` no es `BLOQUE S`.
2. El título de una unidad nunca es un ítem numerado ni una línea de continuación.
3. La numeración de puntos es secuencial: `26.529` es una ley, no el punto 26.
4. La bibliografía **cierra** en el bloque administrativo (cronograma, modalidad, firmas).
5. Una cita sin año, `s/f` o `s.d.` no se acepta: va a `citas_rechazadas` con motivo.
6. Con familia letrada (`A - Título`) no se inventan unidades implícitas.

## Reglas de ingeniería

1. La UI no contiene lógica. Un botón = un verbo.
2. Cada etapa escribe un archivo en `work/`. Si no hay archivo, no pasó.
3. Las citas se verifican contra el texto extraído. Lo que no aparece, se descarta.
   Una cita sin año (ni `s/f`) va a `citas_rechazadas` con su motivo: nunca se descarta en silencio.
4. Nada de `.fenix` fuera del motor.

---

© Eli Gian Cortez Leonardi. Todos los derechos reservados.
