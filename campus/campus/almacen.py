"""Descarga, hash, idempotencia y fuente.json.

`fuente.json` va al lado de cada archivo, con el nombre
`<archivo>.fuente.json`, y nunca guarda tokens: la URL se redacta.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errores import CampusError, DescargaFallida
from .moodle import Curso, Seccion
from .seguridad import nombre_seguro, url_publica

MULTIMEDIA = {".mp4", ".avi", ".mkv", ".mov", ".mp3", ".m4a", ".wav", ".webm"}
PALABRAS_PROGRAMA = {"programa", "programas", "syllabus"}
SUFIJO_FUENTE = ".fuente.json"


@dataclass(frozen=True)
class ArchivoRemoto:
    curso: Curso
    seccion: str
    modulo: str
    nombre: str
    filename: str
    url: str
    tamano: int = 0


@dataclass
class Planificacion:
    archivos: list[ArchivoRemoto] = field(default_factory=list)
    multimedia: list[ArchivoRemoto] = field(default_factory=list)
    duplicados: list[ArchivoRemoto] = field(default_factory=list)
    omitidos_programa: int = 0


@dataclass
class Resumen:
    carpeta: Path
    plan: list[ArchivoRemoto] = field(default_factory=list)
    resultados: list[tuple[str, str]] = field(default_factory=list)
    omitidos_multimedia: int = 0
    duplicados_plan: int = 0
    bytes_descargados: int = 0

    def contar(self, estado: str) -> int:
        return sum(1 for nombre, _ in self.resultados if nombre == estado)

    @property
    def nuevos(self) -> int:
        return self.contar("nuevo")

    @property
    def actualizados(self) -> int:
        return self.contar("actualizado")

    @property
    def descargados(self) -> int:
        return self.nuevos + self.actualizados

    @property
    def sin_cambios(self) -> int:
        return self.contar("sin_cambios")

    @property
    def duplicados(self) -> int:
        return self.duplicados_plan + self.contar("duplicado")

    @property
    def omitidos(self) -> int:
        return self.contar("omitido")

    @property
    def fallos(self) -> int:
        return self.contar("error")

    @property
    def total_mb(self) -> float:
        return self.bytes_descargados / (1024 * 1024)


def _normalizar(texto: str) -> str:
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", sin_acentos.lower()).strip()


def es_programa(nombre: str, filename: str) -> bool:
    """Heurística sin nombres de materias: palabra programa/syllabus.

    La extensión sola no alcanza: un `apunte.pdf` no es un programa. El módulo
    real "Programa de la asignatura 2026" con `...docx` sí coincide por nombre.
    Un video nunca cuenta como programa.
    """
    if es_multimedia(filename):
        return False
    palabras = set(_normalizar(f"{nombre} {filename}").split())
    return bool(palabras & PALABRAS_PROGRAMA)


def es_multimedia(filename: str, url: str = "") -> bool:
    sufijo = Path(filename).suffix.lower()
    if not sufijo:
        sufijo = Path(urlsplit(url).path).suffix.lower()
    return sufijo in MULTIMEDIA


def _clave_dedupe(filename: str, tamano: int, url: str) -> tuple[str, int | str]:
    normalizado = _normalizar(Path(filename).name)
    if tamano > 0:
        return normalizado, tamano
    return normalizado, url


def _sha256(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as archivo:
        for trozo in iter(lambda: archivo.read(1024 * 1024), b""):
            digest.update(trozo)
    return digest.hexdigest()


def _leer_json(ruta: Path) -> dict:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _escribir_json(ruta: Path, datos: dict) -> None:
    descriptor, temporal = tempfile.mkstemp(prefix=".fuente-", dir=str(ruta.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            json.dump(datos, archivo, ensure_ascii=False, indent=2)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
    except OSError:
        Path(temporal).unlink(missing_ok=True)
        raise


class Almacen:
    def __init__(
        self,
        cliente,
        *,
        raiz: Path | None = None,
        pausa: float = 0.5,
        dormir: Callable[[float], None] = time.sleep,
        reloj: Callable[[], datetime] | None = None,
        token: Callable[[], str] | None = None,
    ) -> None:
        self.cliente = cliente
        self.raiz = Path(raiz).expanduser() if raiz else self._raiz_por_defecto()
        self.pausa = max(0.0, float(pausa))
        self.dormir = dormir
        self.reloj = reloj or (lambda: datetime.now(UTC))
        self._token_proveedor = token
        self._token_cache: str | None = None

    def _token(self) -> str:
        if self._token_cache is None:
            self._token_cache = self._token_proveedor() if self._token_proveedor else ""
        return self._token_cache or ""

    def _url_descarga(self, url: str) -> str:
        """Agrega el token de sesión a pluginfile si falta; nunca a otro host."""
        partes = urlsplit(url)
        if partes.hostname != (urlsplit(self.cliente.base_url).hostname or ""):
            return url
        if "pluginfile.php" not in partes.path:
            return url
        pares = parse_qsl(partes.query, keep_blank_values=True)
        if any(clave.lower() == "token" and valor for clave, valor in pares):
            return url
        token = self._token()
        if not token:
            return url
        pares.append(("token", token))
        return urlunsplit(
            (partes.scheme, partes.netloc, partes.path, urlencode(pares), partes.fragment)
        )

    @staticmethod
    def _raiz_por_defecto() -> Path:
        por_defecto = Path.home() / "Desktop" / "campus"
        return Path(os.environ.get("CAMPUS_DESTINO", por_defecto)).expanduser()

    # -------------------------------------------------------------- plan
    def carpeta(self, curso: Curso, facultad: str = "", carrera: str = "") -> Path:
        """`<raíz>/<facultad>/<carrera>/<cátedra>`. La raíz no se duplica."""
        return (
            self.raiz
            / nombre_seguro(facultad or "Sin facultad")
            / nombre_seguro(carrera or "Sin carrera")
            / nombre_seguro(curso.nombre)
        )

    def preparar(
        self,
        curso: Curso,
        secciones: list[Seccion],
        *,
        solo_programas: bool = False,
        con_videos: bool = False,
    ) -> Planificacion:
        host_campus = (urlsplit(self.cliente.base_url).hostname or "").lower()
        planificacion = Planificacion()
        vistos: set[tuple[str, int | str]] = set()
        for seccion in secciones:
            for modulo in seccion.modulos:
                if modulo.tipo == "url":
                    # Un módulo URL es un enlace, no material descargable.
                    continue
                for archivo in modulo.archivos:
                    if not archivo.url:
                        continue
                    if urlsplit(archivo.url).hostname != host_campus:
                        # Nunca se manda un token a otro host.
                        continue
                    if (
                        urlsplit(self.cliente.base_url).scheme == "https"
                        and urlsplit(archivo.url).scheme != "https"
                    ):
                        # No se degradea a HTTP una URL con token.
                        continue
                    remoto = ArchivoRemoto(
                        curso=curso,
                        seccion=seccion.nombre,
                        modulo=modulo.tipo,
                        nombre=archivo.nombre,
                        filename=archivo.filename,
                        url=self._url_descarga(archivo.url),
                        tamano=archivo.tamano,
                    )
                    if es_multimedia(archivo.filename, archivo.url) and not con_videos:
                        planificacion.multimedia.append(remoto)
                        continue
                    if solo_programas and not es_programa(archivo.nombre, archivo.filename):
                        planificacion.omitidos_programa += 1
                        continue
                    clave = _clave_dedupe(archivo.filename, archivo.tamano, archivo.url)
                    if clave in vistos:
                        planificacion.duplicados.append(remoto)
                        continue
                    vistos.add(clave)
                    planificacion.archivos.append(remoto)
        return planificacion

    def planificar(
        self,
        curso: Curso,
        secciones: list[Seccion],
        *,
        solo_programas: bool = False,
        con_videos: bool = False,
    ) -> list[ArchivoRemoto]:
        return self.preparar(
            curso,
            secciones,
            solo_programas=solo_programas,
            con_videos=con_videos,
        ).archivos

    # ----------------------------------------------------------- descarga
    def bajar(
        self,
        curso: Curso,
        secciones: list[Seccion],
        *,
        facultad: str = "",
        carrera: str = "",
        solo_programas: bool = False,
        con_videos: bool = False,
        dry_run: bool = False,
    ) -> Resumen:
        planificacion = self.preparar(
            curso,
            secciones,
            solo_programas=solo_programas,
            con_videos=con_videos,
        )
        carpeta = self.carpeta(curso, facultad, carrera)
        resumen = Resumen(
            carpeta=carpeta,
            plan=planificacion.archivos,
            omitidos_multimedia=len(planificacion.multimedia),
            duplicados_plan=len(planificacion.duplicados),
        )
        if dry_run:
            return resumen

        carpeta.mkdir(parents=True, exist_ok=True)
        indice = self._indice(carpeta)
        asignados: dict[str, str] = {}
        for posicion, remoto in enumerate(planificacion.archivos):
            if posicion:
                self.dormir(self.pausa)
            destino = self._destino(carpeta, remoto, asignados)
            asignados[destino.name] = remoto.url
            self._bajar_uno(carpeta, destino, remoto, indice, resumen)
        return resumen

    def _bajar_uno(
        self,
        carpeta: Path,
        destino: Path,
        remoto: ArchivoRemoto,
        indice: dict[str, str],
        resumen: Resumen,
    ) -> None:
        fuente = destino.with_name(destino.name + SUFIJO_FUENTE)
        previo = _leer_json(fuente)
        etag = str(previo.get("etag") or "")
        modificado = str(previo.get("ultima_modificacion") or "")
        descriptor, temporal = tempfile.mkstemp(prefix=".campus-", dir=str(carpeta))
        os.close(descriptor)
        temporal_ruta = Path(temporal)
        try:
            descarga = self.cliente.descargar(
                remoto.url, temporal_ruta, etag=etag, modificado=modificado
            )
        except DescargaFallida as exc:
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("error", f"{destino.name} ({exc.detalle})"))
            return
        except CampusError:
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("error", destino.name))
            return

        if descarga.estado == "sin_cambios":
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("sin_cambios", destino.name))
            return

        nuevo_sha = descarga.sha256
        if previo and previo.get("sha256") == nuevo_sha and destino.is_file():
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("sin_cambios", destino.name))
            return

        otro = indice.get(nuevo_sha)
        if otro and otro != destino.name:
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("duplicado", destino.name))
            return

        actualizado = destino.is_file()
        try:
            if actualizado:
                self._respaldar(destino)
                if fuente.is_file():
                    self._respaldar(fuente)
            os.replace(temporal_ruta, destino)
            _escribir_json(
                fuente,
                {
                    "curso_id": remoto.curso.id,
                    "curso_nombre": remoto.curso.nombre,
                    "modulo": remoto.modulo,
                    "seccion": remoto.seccion,
                    "nombre": remoto.nombre,
                    "archivo": destino.name,
                    "url": url_publica(remoto.url),
                    "fecha_descarga": self._ahora(),
                    "sha256": nuevo_sha,
                    "tamano": descarga.tamano,
                    "etag": descarga.etag,
                    "ultima_modificacion": descarga.modificado,
                },
            )
        except OSError:
            temporal_ruta.unlink(missing_ok=True)
            resumen.resultados.append(("error", destino.name))
            return
        indice[nuevo_sha] = destino.name
        resumen.bytes_descargados += max(0, int(descarga.tamano))
        resumen.resultados.append(
            ("actualizado" if actualizado else "nuevo", destino.name)
        )

    def _destino(
        self,
        carpeta: Path,
        remoto: ArchivoRemoto,
        asignados: dict[str, str],
    ) -> Path:
        original = nombre_seguro(remoto.filename or remoto.nombre, maximo=180)
        tallo, extension = os.path.splitext(original)
        candidato = original
        numero = 2
        while True:
            ruta = carpeta / candidato
            if asignados.get(candidato, remoto.url) != remoto.url:
                candidato = f"{tallo} ({numero}){extension}"
                numero += 1
                continue
            if ruta.exists():
                fuente = ruta.with_name(ruta.name + SUFIJO_FUENTE)
                url_previa = str(_leer_json(fuente).get("url") or "")
                if url_previa == url_publica(remoto.url):
                    return ruta
                candidato = f"{tallo} ({numero}){extension}"
                numero += 1
                continue
            return ruta

    def _respaldar(self, ruta: Path) -> None:
        marca = self.reloj().astimezone(UTC).strftime("%Y%m%d-%H%M%S")
        respaldo = ruta.with_name(f"{ruta.name}.bak_{marca}")
        contador = 2
        while respaldo.exists():
            respaldo = ruta.with_name(f"{ruta.name}.bak_{marca}_{contador}")
            contador += 1
        os.replace(ruta, respaldo)

    def _indice(self, carpeta: Path) -> dict[str, str]:
        indice: dict[str, str] = {}
        for fuente in carpeta.glob(f"*{SUFIJO_FUENTE}"):
            datos = _leer_json(fuente)
            sha = str(datos.get("sha256") or "")
            if not sha:
                continue
            archivo = carpeta / fuente.name[: -len(SUFIJO_FUENTE)]
            tamano = datos.get("tamano")
            try:
                if not archivo.is_file() or archivo.stat().st_size != int(tamano):
                    continue
            except (OSError, TypeError, ValueError):
                continue
            indice.setdefault(sha, archivo.name)
        return indice

    def _ahora(self) -> str:
        momento = self.reloj().astimezone(UTC).replace(microsecond=0)
        return momento.isoformat().replace("+00:00", "Z")
