#!/usr/bin/env bash
# Estado del sistema en un comando. Pensado para correr antes de auditar:
# si esto no da PASS, la consola no está para firmar.
#
#   tools/verificar.sh          # pruebas completas
#   tools/verificar.sh --rapido # sin cobertura del corpus (más rápido)
set -uo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ" || exit 2
# shellcheck disable=SC1091
. .venv/bin/activate || { echo "FALLO: falta .venv"; exit 2; }

RAPIDO=0
[ "${1:-}" = "--rapido" ] && RAPIDO=1
fallos=0
paso() { printf '\n== %s\n' "$1"; }
ok()   { printf 'OK   %s\n' "$1"; }
mal()  { printf 'FALLO %s\n' "$1"; fallos=$((fallos + 1)); }

paso "versión del parser"
VERSION=$(python - <<'PY'
from fenix_engine.parse import PARSER_VERSION
print(PARSER_VERSION)
PY
) || { mal "no se pudo importar el motor"; exit 2; }
echo "parser $VERSION"

paso "ruff"
if ruff check . >/tmp/fenix_verificar_ruff.txt 2>&1; then ok ruff; else mal ruff; tail -5 /tmp/fenix_verificar_ruff.txt; fi

paso "tests"
if python -m pytest -q >/tmp/fenix_verificar_pytest.txt 2>&1; then
  ok "$(tail -1 /tmp/fenix_verificar_pytest.txt)"
else
  mal "tests"; tail -20 /tmp/fenix_verificar_pytest.txt
fi

paso "aceptación (verdades humanas)"
if python tools/aceptacion.py --aceptacion >/tmp/fenix_verificar_aceptacion.txt 2>&1; then
  ok "$(head -1 /tmp/fenix_verificar_aceptacion.txt)"
else
  mal "aceptación"; sed -n '1,12p' /tmp/fenix_verificar_aceptacion.txt
  echo "   si las filas que fallan están en docs/VERDADES_SUPERADAS.md, hay que re-firmarlas (no es regresión)"
fi

paso "validación de contratos y grafo documental"
if python tools/validar.py --todos >/tmp/fenix_verificar_validar.txt 2>&1; then
  ok "$(tail -1 /tmp/fenix_verificar_validar.txt)"
else
  mal "validate"; tail -12 /tmp/fenix_verificar_validar.txt
fi

paso "fidelidad (gate sin extracciones rotas)"
if python - <<'PYFID' >/tmp/fenix_verificar_fidelidad.txt 2>&1
import json, os
from pathlib import Path
home = Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico"))
rotas = []
dudosas = 0
total = 0
for ruta in sorted((home / "proyectos").glob("*/work/fidelidad.json")):
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        continue
    total += 1
    docs = datos.get("documentos") or {}
    if docs.get("rota"):
        rotas.append(ruta.parent.parent.name)
    dudosas += int(docs.get("dudosa") or 0)
print(f"fidelidad: {total} proyecto(s) medidos · dudosos {dudosas} · rotos {len(rotas)}")
if rotas:
    print("rotos:", ", ".join(rotas))
raise SystemExit(0 if not rotas else 1)
PYFID
then ok "$(tail -1 /tmp/fenix_verificar_fidelidad.txt)"; else mal "fidelidad"; cat /tmp/fenix_verificar_fidelidad.txt; fi

if [ "$RAPIDO" -eq 0 ]; then
  paso "cobertura del corpus (ninguna línea perdida)"
  if python - <<'PY' >/tmp/fenix_verificar_cobertura.txt 2>&1
import glob, json, os, sys
from pathlib import Path
sys.path.insert(0, "engine")
from fenix_engine.fuentes import fuente_de_extraido, paginas_de_fuente
from fenix_engine.parse import parsear, verificar_cobertura

proyectos = sorted(Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")).glob("proyectos/*/work/extracted.json"))
if not proyectos:
    print("sin proyectos"); raise SystemExit(0)
total = 0
for archivo in proyectos:
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    meta_ruta = archivo.parent.parent / "proyecto.json"
    meta = json.loads(meta_ruta.read_text(encoding="utf-8")) if meta_ruta.is_file() else {}
    fuente = fuente_de_extraido(datos, meta=meta)
    if not fuente:
        continue
    paginas = paginas_de_fuente(fuente)
    resultado = parsear(paginas, fuente.get("id", "F01"))
    faltan = verificar_cobertura(paginas, resultado)
    total += len(faltan)
    if faltan:
        print(f"FALTAN {archivo.parent.parent.name}: {len(faltan)}")
        for item in faltan[:3]:
            print(f"  p{item.get('pagina')}: {str(item.get('texto'))[:90]}")
print(f"proyectos: {len(proyectos)} | lineas faltantes: {total}")
raise SystemExit(0 if total == 0 else 1)
PY
  then ok "$(tail -1 /tmp/fenix_verificar_cobertura.txt)"; else mal "cobertura"; cat /tmp/fenix_verificar_cobertura.txt; fi
fi

printf '\n'
if [ "$fallos" -eq 0 ]; then echo "PASS: listo para auditar"; exit 0; fi
echo "FALLO: $fallos paso(s) con problemas"; exit 1
