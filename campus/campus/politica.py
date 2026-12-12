"""Política de permanencia y alcance. Todo es dato de `campus/politica.json`.

El código no conoce carreras ni años: solo aplica reglas y patrones cargados
desde el archivo versionable.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .errores import PoliticaInvalida


def normalizar(texto: str) -> str:
    sin_acentos = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-zA-Z0-9]+", " ", sin_acentos)).strip().lower()


def _entero(valor: object) -> int | None:
    try:
        numero = int(valor)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return numero if 1 <= numero <= 20 else None


@dataclass(frozen=True)
class Regla:
    facultad: str
    carrera: str
    anios_permanentes: tuple[int, ...]
    resto: str = "temporal"


@dataclass(frozen=True)
class Objetivo:
    facultad: str
    carrera: str
    anios: tuple[int, ...] | None = None


@dataclass(frozen=True)
class Clasificacion:
    facultad: str
    carrera: str | None
    anio_cursada: int | None
    regla: str

    @property
    def permanente(self) -> bool:
        return self.regla == "permanente"


def ruta_politica() -> Path:
    import os

    configurada = os.environ.get("CAMPUS_POLITICA", "")
    if configurada:
        return Path(configurada).expanduser()
    return Path(__file__).resolve().parent.parent / "politica.json"


class Politica:
    def __init__(
        self,
        reglas: list[Regla],
        objetivos: list[Objetivo],
        patrones_anio: list[str],
        romanos: dict[str, int],
        *,
        alias_facultad: dict[str, str] | None = None,
        ruta: Path | None = None,
    ) -> None:
        self.reglas = reglas
        self.objetivos = objetivos
        self.patrones_anio = patrones_anio
        self.romanos = romanos
        self.alias_facultad = {
            normalizar(alias): normalizar(canonica)
            for alias, canonica in (alias_facultad or {}).items()
        }
        self.ruta = ruta

    @classmethod
    def cargar(cls, ruta: Path | None = None, *, obligatoria: bool = True) -> Politica:
        destino = Path(ruta).expanduser() if ruta else ruta_politica()
        if not destino.is_file():
            if obligatoria:
                raise PoliticaInvalida(
                    f"falta {destino.name}; copiá la política versionable del repo"
                )
            return cls([], [], [], {}, ruta=destino)
        try:
            datos = json.loads(destino.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise PoliticaInvalida("la política no es JSON válido") from None
        return cls.desde_dict(datos, ruta=destino)

    @classmethod
    def desde_dict(cls, datos: dict, *, ruta: Path | None = None) -> Politica:
        if not isinstance(datos, dict):
            raise PoliticaInvalida("la política debe ser un objeto JSON")
        reglas: list[Regla] = []
        objetivos: list[Objetivo] = []
        for cruda in datos.get("reglas") or []:
            if not isinstance(cruda, dict) or not cruda.get("carrera"):
                continue
            anios = tuple(
                numero
                for numero in (_entero(valor) for valor in cruda.get("anios_permanentes") or [])
                if numero is not None
            )
            resto = str(cruda.get("resto") or "temporal").strip().lower()
            if resto not in {"permanente", "temporal"}:
                resto = "temporal"
            reglas.append(
                Regla(
                    facultad=str(cruda.get("facultad") or "").strip(),
                    carrera=str(cruda["carrera"]).strip(),
                    anios_permanentes=anios,
                    resto=resto,
                )
            )
        for crudo in datos.get("objetivos") or []:
            if not isinstance(crudo, dict) or not crudo.get("carrera"):
                continue
            anios_crudos = crudo.get("anios")
            anios_obj = None
            if anios_crudos is not None:
                anios_obj = tuple(
                    numero
                    for numero in (_entero(valor) for valor in anios_crudos or [])
                    if numero is not None
                )
            objetivos.append(
                Objetivo(
                    facultad=str(crudo.get("facultad") or "").strip(),
                    carrera=str(crudo["carrera"]).strip(),
                    anios=anios_obj,
                )
            )
        patrones = [str(patron) for patron in datos.get("patrones_anio") or [] if str(patron)]
        romanos = {
            str(clave).lower(): int(valor)
            for clave, valor in (datos.get("romanos") or {}).items()
            if _entero(valor) is not None
        }
        alias = {
            str(clave): str(valor)
            for clave, valor in (datos.get("alias_facultad") or {}).items()
        }
        if not reglas and datos.get("reglas"):
            raise PoliticaInvalida("ninguna regla de la política es válida")
        return cls(
            reglas, objetivos, patrones, romanos, alias_facultad=alias, ruta=ruta
        )

    def _facultad_canonica(self, facultad: str) -> str:
        normal = normalizar(facultad)
        for alias, canonica in self.alias_facultad.items():
            if alias and (alias == normal or alias in normal):
                return canonica
        return normal

    def _facultad_contexto(self, texto: str, facultad: str) -> str:
        canonica = self._facultad_canonica(facultad)
        if canonica:
            return canonica
        for alias, destino in self.alias_facultad.items():
            if alias and alias in texto:
                return destino
        return ""

    # ---------------------------------------------------------- clasificar
    def _anio(self, texto: str) -> int | None:
        for patron in self.patrones_anio:
            try:
                coincidencia = re.search(patron, texto, re.IGNORECASE)
            except re.error:
                continue
            if not coincidencia:
                continue
            valor = coincidencia.groupdict().get("anio") or (
                coincidencia.group(1) if coincidencia.groups() else None
            )
            if valor is None:
                continue
            numero = _entero(valor)
            if numero is not None:
                return numero
            romano = self.romanos.get(str(valor).lower())
            if romano is not None:
                return romano
        return None

    def _regla(self, texto: str, facultad: str) -> Regla | None:
        facultad_n = self._facultad_contexto(texto, facultad)
        candidatas: list[tuple[int, Regla]] = []
        for regla in self.reglas:
            carrera_n = normalizar(regla.carrera)
            if carrera_n and carrera_n not in texto:
                continue
            facultad_regla = self._facultad_canonica(regla.facultad)
            if facultad_regla and facultad_n:
                if facultad_regla not in facultad_n and facultad_n not in facultad_regla:
                    continue
            puntaje = len(carrera_n) + (100 if facultad_regla and facultad_n else 0)
            candidatas.append((puntaje, regla))
        if not candidatas:
            return None
        candidatas.sort(key=lambda par: par[0], reverse=True)
        return candidatas[0][1]

    def _objetivo(self, texto: str, facultad: str) -> Objetivo | None:
        """Carrera declarada como objetivo aunque no tenga regla de permanencia."""
        facultad_n = self._facultad_contexto(texto, facultad)
        candidatas: list[tuple[int, Objetivo]] = []
        for objetivo in self.objetivos:
            carrera_n = normalizar(objetivo.carrera)
            if carrera_n and carrera_n not in texto:
                continue
            facultad_obj = self._facultad_canonica(objetivo.facultad)
            if facultad_obj and facultad_n:
                if facultad_obj not in facultad_n and facultad_n not in facultad_obj:
                    continue
            candidatas.append((len(carrera_n), objetivo))
        if not candidatas:
            return None
        candidatas.sort(key=lambda par: par[0], reverse=True)
        return candidatas[0][1]

    def clasificar(
        self,
        nombre: str,
        shortname: str = "",
        facultad: str = "",
    ) -> Clasificacion:
        texto = normalizar(f"{nombre} {shortname} {facultad}")
        regla = self._regla(texto, facultad)
        anio = self._anio(f"{nombre} {shortname}")
        objetivo = self._objetivo(texto, facultad) if regla is None else None
        carrera = regla.carrera if regla else (objetivo.carrera if objetivo else None)
        if regla:
            facultad_final = regla.facultad
        else:
            facultad_final = facultad.strip() or (objetivo.facultad if objetivo else "")
        if regla is None or anio is None:
            permanencia = "temporal"
        elif anio in regla.anios_permanentes:
            permanencia = "permanente"
        elif regla.resto == "permanente":
            permanencia = "permanente"
        else:
            permanencia = "temporal"
        return Clasificacion(
            facultad=facultad_final,
            carrera=carrera,
            anio_cursada=anio,
            regla=permanencia,
        )

    # ------------------------------------------------------------ alcance
    def seleccionada(self, clasificacion: Clasificacion) -> bool:
        return any(self.coincide_objetivo(clasificacion, objetivo) for objetivo in self.objetivos)

    def coincide_objetivo(self, clasificacion: Clasificacion, objetivo: Objetivo) -> bool:
        if objetivo.facultad:
            if not clasificacion.facultad:
                return False
            objetivo_f = self._facultad_canonica(objetivo.facultad)
            clasificacion_f = self._facultad_canonica(clasificacion.facultad)
            if objetivo_f not in clasificacion_f:
                return False
        if not clasificacion.carrera:
            return False
        if normalizar(objetivo.carrera) not in normalizar(clasificacion.carrera):
            return False
        if objetivo.anios and clasificacion.anio_cursada not in objetivo.anios:
            return False
        return True
