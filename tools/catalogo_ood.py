#!/usr/bin/env python3
"""Construye el catálogo OOD con fingerprints reales de train y mide LOO/holdout.

No modifica extracciones, verdades ni proyectos. Escribe el catálogo y el
resumen en ``$FENIX_HOME/ood/`` (o en ``--salida``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))

from fenix_engine.fuentes import fuente_de_extraido, paginas_de_fuente  # noqa: E402
from fenix_engine.ood import catalogo_desde_fingerprints, resumen_ood  # noqa: E402
from fenix_engine.paths import leer_json  # noqa: E402
from fenix_engine.perfiles import fingerprint  # noqa: E402


def _fingerprint_proyecto(home: Path, proyecto: str) -> dict | None:
    ruta = home / "proyectos" / proyecto
    extraido_ruta = ruta / "work" / "extracted.json"
    if not extraido_ruta.is_file():
        return None
    extraido = leer_json(extraido_ruta)
    meta_ruta = ruta / "proyecto.json"
    meta = leer_json(meta_ruta) if meta_ruta.is_file() else {}
    fuente = fuente_de_extraido(extraido, meta=meta)
    if fuente is None:
        return None
    paginas = paginas_de_fuente(fuente)
    if not paginas:
        return None
    return fingerprint(paginas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("FENIX_HOME", Path.home() / ".fenix-academico")),
    )
    parser.add_argument(
        "--manifiesto",
        type=Path,
        default=REPO / "docs" / "plan" / "MANIFIESTO_PARTICION.json",
    )
    parser.add_argument("--salida", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    manifiesto = json.loads(args.manifiesto.read_text(encoding="utf-8"))
    train: dict[str, dict] = {}
    holdout: dict[str, dict] = {}
    faltan: list[str] = []
    for proyecto, split in (
        *((p, "train") for p in manifiesto.get("train") or []),
        *((p, "holdout") for p in manifiesto.get("holdout") or []),
    ):
        fp = _fingerprint_proyecto(args.home, proyecto)
        if fp is None:
            faltan.append(proyecto)
            continue
        (train if split == "train" else holdout)[proyecto] = fp
    catalogo = catalogo_desde_fingerprints(train, holdout)
    resumen = resumen_ood(catalogo)
    salida_dir = args.salida or (args.home / "ood")
    salida_dir.mkdir(parents=True, exist_ok=True)
    (salida_dir / "catalogo.json").write_text(
        json.dumps(catalogo, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (salida_dir / "resumen.json").write_text(
        json.dumps(resumen, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if args.json:
        print(json.dumps(resumen, ensure_ascii=False, indent=2))
    else:
        loo = resumen["train_loo"]["resumen"]
        hold = resumen["holdout"]["resumen"]
        print(
            f"[ood] train {len(train)} · holdout {len(holdout)} · "
            f"faltan {len(faltan)} · umbral {resumen['umbral_novedad']}"
        )
        print(
            f"  train LOO: {loo['conocidos']}/{loo['total']} conocidos · "
            f"distancia media {loo['distancia_media']}"
        )
        print(
            f"  holdout: {hold['conocidos']}/{hold['total']} conocidos · "
            f"distancia media {hold['distancia_media']}"
        )
        print(f"  -> {salida_dir / 'catalogo.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
