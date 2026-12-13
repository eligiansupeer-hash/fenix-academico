"""Portabilidad: el motor corre completo con el estado bajo ``FENIX_HOME``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fenix_engine.cli import main
from fenix_engine.paths import home

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import tools.aceptacion as aceptacion  # noqa: E402

CORPUS_LOCAL = Path.home() / "Desktop" / "corpus-programas"
PDF_LOCAL = CORPUS_LOCAL / "17-intro-ingenieria-civil-unlp.pdf"


def test_aceptacion_resuelve_sus_datos_bajo_fenix_home(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path))
    monkeypatch.delenv("FENIX_CORPUS", raising=False)
    monkeypatch.delenv("FENIX_REVISIONES", raising=False)
    (tmp_path / "corpus-programas").mkdir()
    (tmp_path / "revisiones").mkdir()

    assert aceptacion._carpeta_local(
        "FENIX_CORPUS", "corpus-programas", aceptacion.DEFAULT_CORPUS
    ) == (tmp_path / "corpus-programas")
    assert aceptacion._carpeta_local(
        "FENIX_REVISIONES", "revisiones", aceptacion.DEFAULT_REVISIONES
    ) == (tmp_path / "revisiones")

    monkeypatch.setenv("FENIX_CORPUS", str(tmp_path / "otro-corpus"))
    assert aceptacion._carpeta_local(
        "FENIX_CORPUS", "corpus-programas", aceptacion.DEFAULT_CORPUS
    ) == (tmp_path / "otro-corpus")


def test_import_de_la_cli_sin_display():
    entorno = dict(os.environ)
    entorno.pop("DISPLAY", None)
    proc = subprocess.run(
        [sys.executable, "-c", "import sys, fenix_engine.cli; print('tkinter' in sys.modules)"],
        capture_output=True,
        text=True,
        env=entorno,
        cwd=REPO,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"


def test_raiz_respeta_fenix_home(tmp_path, monkeypatch):
    monkeypatch.setenv("FENIX_HOME", str(tmp_path / "estado"))
    assert home() == tmp_path / "estado" / "proyectos"


@pytest.mark.skipif(not PDF_LOCAL.is_file(), reason="corpus local de la netbook no disponible")
def test_ingesta_y_parse_bajo_home_temporal(tmp_path, monkeypatch):
    estado = tmp_path / "home-fenix"
    monkeypatch.setenv("FENIX_HOME", str(estado))

    proyecto = f"portabilidad-{uuid.uuid4().hex[:8]}"
    entrada = tmp_path / "entrada"
    entrada.mkdir()
    shutil.copy2(PDF_LOCAL, entrada / PDF_LOCAL.name)

    assert main(["ingest", str(entrada), "--proyecto", proyecto]) == 0
    assert main(["parse", proyecto]) == 0

    base = estado / "proyectos" / proyecto
    for sub in ("raw", "work", "out"):
        assert (base / sub).is_dir()
    assert (base / "raw" / PDF_LOCAL.name).is_file()

    extracted = json.loads((base / "work" / "extracted.json").read_text(encoding="utf-8"))
    assert extracted["fuentes"][0]["archivo"] == PDF_LOCAL.name
    assert (base / "work" / "parsed.json").is_file()

    # Nada se escribió en el estado por defecto de la máquina.
    assert not (Path.home() / ".fenix-academico" / "proyectos" / proyecto).exists()
