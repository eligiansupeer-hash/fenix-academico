#!/usr/bin/env python3
"""Poller de la bandeja de ingesta Fénix (corre en la compu).

La PWA local convierte el programa/material a TEXTO PLANO y lo envía a la
bandeja en la nube (Durable Object). Este poller, cuando la compu está
encendida, retira los paquetes pendientes, los guarda en
``$FENIX_HOME/ingesta/<id>.json`` y confirma el ack para borrarlos de la nube.

Uso:
    python tools/ingesta_poller.py --once
    python tools/ingesta_poller.py --loop --interval 15

No descarga los documentos originales: la bandeja sólo contiene JSON con
texto extraído/pistas/borrador.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "engine"))
sys.path.insert(0, str(REPO / "tools"))

import nube  # noqa: E402
from fenix_engine.paths import raiz  # noqa: E402


def _ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _escribir_atomico(ruta: Path, datos: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".{ruta.name}.{os.getpid()}.tmp")
    try:
        with temporal.open("w", encoding="utf-8") as archivo:
            json.dump(datos, archivo, ensure_ascii=False, indent=2)
            archivo.write("\n")
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
    finally:
        if temporal.exists():
            temporal.unlink()


def retirar_pendientes(
    cliente: nube.ClienteNube,
    home: Path,
    *,
    log: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Descarga y confirma los paquetes pendientes. Devuelve los retirados."""
    respuesta = cliente.get("/api/admin/ingesta/pendientes")
    pendientes = respuesta.get("pendientes") or []
    if not isinstance(pendientes, list) or not pendientes:
        return []
    salida = home / "ingesta"
    salida.mkdir(parents=True, exist_ok=True)
    retirados: list[dict[str, Any]] = []
    for meta in pendientes:
        if not isinstance(meta, dict):
            continue
        ing_id = str(meta.get("id") or "")
        if not ing_id or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in ing_id):
            log(f"[ingesta] id inválido ignorado: {ing_id!r}")
            continue
        destino = salida / f"{ing_id}.json"
        if destino.is_file():
            # Ya lo habíamos bajado antes de un ack fallido: sólo confirmamos.
            try:
                cliente.post(f"/api/admin/ingesta/{ing_id}/ack", {})
                log(f"[ingesta] {ing_id} ya estaba local; ack reintentado")
            except nube.ErrorNube as exc:
                log(f"[ingesta] {ing_id} no se pudo confirmar ack: {exc}")
            continue
        try:
            paquete = cliente.get(f"/api/admin/ingesta/{ing_id}")
        except nube.ErrorNube as exc:
            log(f"[ingesta] {ing_id} no se pudo leer: {exc}")
            continue
        payload = paquete.get("payload")
        if not isinstance(payload, dict):
            log(f"[ingesta] {ing_id} no trae payload JSON válido; queda en nube")
            continue
        registro = {
            "id": ing_id,
            "creado_en_nube": paquete.get("creado") or meta.get("creado"),
            "descargado_en": _ahora(),
            "resumen": paquete.get("resumen") or meta.get("resumen") or {},
            "payload": payload,
        }
        _escribir_atomico(destino, registro)
        try:
            cliente.post(f"/api/admin/ingesta/{ing_id}/ack", {})
        except nube.ErrorNube as exc:
            log(f"[ingesta] {ing_id} guardado local pero ack falló: {exc}")
            retirados.append({"id": ing_id, "ruta": str(destino), "ack": False})
            continue
        retirados.append({"id": ing_id, "ruta": str(destino), "ack": True})
        log(f"[ingesta] retirado {ing_id} -> {destino}")
    return retirados


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="revisar una vez y salir")
    parser.add_argument("--loop", action="store_true", help="quedar corriendo en bucle")
    parser.add_argument("--interval", type=float, default=15.0, help="segundos entre consultas")
    parser.add_argument("--json", action="store_true", help="imprimir resultado JSON (con --once)")
    args = parser.parse_args(argv)
    if not args.once and not args.loop:
        args.once = True

    cfg = nube.leer_config()
    cliente = nube.ClienteNube(cfg["base_url"], cfg["admin_token"], timeout=45.0)
    home = raiz()

    if args.once:
        try:
            retirados = retirar_pendientes(
                cliente,
                home,
                log=(lambda _m: None) if args.json else (lambda m: print(m, flush=True)),
            )
        except nube.ErrorNube as exc:
            if args.json:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            else:
                print(f"[ingesta] error: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps({"retirados": retirados}, ensure_ascii=False, indent=2))
        else:
            print(f"[ingesta] {len(retirados)} paquete(s) retirado(s)")
        return 0

    print(f"[ingesta] poller iniciado · {cfg['base_url']} · cada {args.interval:g}s", flush=True)
    while True:
        try:
            retirados = retirar_pendientes(cliente, home)
            if retirados:
                print(f"[ingesta] {len(retirados)} paquete(s) retirado(s) · {_ahora()}", flush=True)
        except KeyboardInterrupt:
            print("[ingesta] detenido", flush=True)
            return 0
        except Exception as exc:  # noqa: BLE001 - el servicio no debe morir por red
            print(f"[ingesta] error temporal: {exc}", file=sys.stderr, flush=True)
        time.sleep(max(2.0, float(args.interval)))


if __name__ == "__main__":
    raise SystemExit(main())
