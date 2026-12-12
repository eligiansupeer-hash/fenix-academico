# Fénix Académico · Campus Virtual

Descarga material de aulas Moodle (Campus Virtual UNSJ) con una regla dura:
**las credenciales nunca se imprimen, loguean, guardan en texto plano ni viajan
en un mensaje**. La sesión se guarda como token en un archivo `0600`.

No usa `requests`: solo `urllib` y la stdlib. No hay dependencias de ejecución.

## Estructura

```
campus/
├── campus/
│   ├── __main__.py       # python -m campus
│   ├── cli.py            # argparse, salida redactada, códigos de salida
│   ├── cliente.py        # HTTP (urllib), reintentos y sesión 0600
│   ├── credenciales.py   # secret-tool + CAMPUS_USER/CAMPUS_PASS
│   ├── moodle.py         # login/token.php, REST y parseo
│   ├── almacen.py        # descarga, sha256, .bak, fuente.json, --solo-programas
│   ├── seguridad.py      # redacción de URLs y nombres de archivo
│   └── errores.py        # SinCredenciales, TokenRechazado, ...
├── tests/
│   ├── fixtures/         # JSON con la forma real de Moodle
│   ├── apoyo.py          # cliente falso, credenciales centinela
│   └── test_*.py
├── __main__.py           # permite `python -m campus` desde la raíz del repo
├── pyproject.toml
└── README.md
```

## Guardar la credencial (una sola vez)

El comando exacto que hay que correr (pide la contraseña por stdin, no la
expone en el historial):

```bash
secret-tool store --label="Campus UNSJ" servicio campus usuario <USUARIO>
```

Reemplazá `<USUARIO>` por el usuario del Campus. La contraseña se escribe en el
prompt de `secret-tool`; no va en el comando ni en una variable.

Verificación **sin** mostrar el secreto:

```bash
cd ~/proyectos/fenix-academico
.venv/bin/python -m campus check
```

> No uses `secret-tool lookup` para "probar": imprime la contraseña en la
> terminal. `check` es la forma segura de verificar.

Si hay más de una entrada en el keyring, elegí el usuario sin exponerlo:

```bash
CAMPUS_USER=<USUARIO> .venv/bin/python -m campus check
```

Respaldo por entorno, solo si no está en el keyring:

```bash
export CAMPUS_USER='...'
export CAMPUS_PASS='...'   # evitar dejar esto en archivos o historial
```

## Comandos

Desde `~/proyectos/fenix-academico` (o desde `campus/`, ambos funcionan):

```bash
.venv/bin/python -m campus check                 # token OK / token rechazado / sin credenciales
.venv/bin/python -m campus cursos                # aulas del usuario
.venv/bin/python -m campus contenido 101         # secciones, módulos, tipo, nombre, fileurl
.venv/bin/python -m campus bajar 101             # descarga material
.venv/bin/python -m campus bajar 101 --solo-programas
.venv/bin/python -m campus bajar 101 --dry-run   # muestra el plan, no escribe nada
```

Opciones comunes: `--url`, `--timeout`, `--dry-run`.
Opciones de `bajar`: `--pausa` (default `0.5` s), `--facultad`, `--destino`,
`--solo-programas`.

Variables: `CAMPUS_URL` (default `https://campusvirtual.unsj.edu.ar`),
`CAMPUS_DESTINO` (default `~/Desktop/campus`), `CAMPUS_SESSION` (default
`~/.fenix-academico/campus_session.json`), `CAMPUS_USER`, `CAMPUS_PASS`.

### Ejemplos (salida redactada)

`check` sin credenciales:

```text
$ python -m campus check
sin credenciales
```

`cursos`:

```text
ID   SHORTNAME    FULLNAME  VISIBLE
101  prog1-2026   Programación I  sí
102  taller-2026  Taller de Escritura  no
```

`contenido` (el `fileurl` sale sin `token=`):

```text
curso 101
[Sección 1]
  resource   Programa analítico
      archivo: programa_analitico.pdf
      fileurl: https://campusvirtual.unsj.edu.ar/pluginfile.php/55001/mod_resource/content/2/programa_analitico.pdf?forcedownload=1
[Unidad 1]
  folder     Bibliografía de la unidad
      archivo: apunte_01.pdf
      fileurl: https://campusvirtual.unsj.edu.ar/pluginfile.php/55002/mod_folder/content/0/apunte_01.pdf?forcedownload=1
  url        Video de la clase
      archivo: watch
      fileurl: https://www.youtube.com/watch?v=ejemplo
```

`bajar --dry-run`:

```text
[dry-run] destino: /home/eli/Desktop/campus/Facultad de Ciencias Sociales/Programación I
  programa_analitico.pdf  <-  https://campusvirtual.unsj.edu.ar/pluginfile.php/55001/...?forcedownload=1  (resource: Programa analítico)
  apunte_01.pdf  <-  https://campusvirtual.unsj.edu.ar/pluginfile.php/55002/...?forcedownload=1  (folder: Bibliografía de la unidad)
[dry-run] no se escribió nada
```

`bajar` real:

```text
[ok] programa_analitico.pdf (nuevo)
[ok] apunte_01.pdf (nuevo)
[skip] apunte_02.docx (sin_cambios)
[bak] apunte_01.pdf (actualizado)
[resumen] 2 nuevo(s), 1 actualizado(s), 1 sin cambios, 0 duplicado(s), 0 fallo(s) -> /home/eli/Desktop/campus/Facultad de Ciencias Sociales/Programación I
```

## Qué hace `bajar`

1. Resuelve el curso y la categoría (facultad) del aula. Si la categoría no se
   puede leer, usa `--facultad` o la carpeta `campus`.
2. Descarga a `~/Desktop/campus/<facultad-o-catedra>/<curso>/`.
3. Conserva el `filename` original que informa Moodle.
4. Escribe al lado de cada archivo un `<archivo>.fuente.json`:

```json
{
  "curso_id": 101,
  "curso_nombre": "Programación I",
  "modulo": "resource",
  "seccion": "Unidad 1",
  "nombre": "Programa analítico",
  "archivo": "programa_analitico.pdf",
  "url": "https://campusvirtual.unsj.edu.ar/pluginfile.php/55001/mod_resource/content/2/programa_analitico.pdf?forcedownload=1",
  "fecha_descarga": "2026-12-12T15:00:00Z",
  "sha256": "…",
  "tamano": 245760,
  "etag": "\"…\"",
  "ultima_modificacion": "…"
}
```

La URL guardada **no incluye** `token`, `wstoken`, `password` ni usuario.

5. Idempotencia:
   - mismo `sha256` / `ETag` → no se reescribe (`sin_cambios`, `[skip]`);
   - contenido distinto → guarda la versión nueva y mueve la anterior a
     `<archivo>.bak_<AAAAMMDD-HHMMSS>`;
   - hash ya presente en otro archivo del curso → lo marca `duplicado` y no
     duplica bytes.
6. Límite de tasa: pausa configurable entre descargas (`--pausa`, default 0.5 s),
   con reintentos y backoff exponencial (máx. 3 intentos por pedido).
7. `--solo-programas` no conoce nombres de materias: busca las palabras
   `programa` / `syllabus` (normalizadas, sin acentos) o extensiones
   `.pdf`, `.docx`, `.odt`.

Los módulos `url` (enlaces externos) se muestran en `contenido` pero no se
descargan. Tampoco se descarga nada de un host distinto al del campus: el token
nunca viaja fuera del Campus.

## Seguridad

- Credenciales: `secret-tool` (`servicio=campus`, `usuario=<usuario>`) y, si
  faltan, `CAMPUS_USER` / `CAMPUS_PASS`. Si no hay, error claro:
  `credenciales: ocultas`.
- Los errores son tipados (`SinCredenciales`, `TokenRechazado`,
  `CursoNoEncontrado`, `DescargaFallida`) y no incluyen usuario, clave ni token.
  La CLI atrapa cualquier excepción y muestra `fallo inesperado (detalles
  ocultos)`: nunca una traza.
- La sesión se guarda en `~/.fenix-academico/campus_session.json` con `0600`
  (carpeta `0700`). No contiene usuario ni contraseña.
- Las URLs de Moodle llevan `token=`; toda salida y todo `fuente.json` pasan por
  `seguridad.url_publica`, que elimina los parámetros sensibles.
- Se exige `https` (salvo `localhost`), no hay `shell=True` en subprocess y el
  cliente HTTP no loguea parámetros.
- `--dry-run` no crea carpetas, no descarga y no guarda sesión.

## Tests

```bash
cd ~/proyectos/fenix-academico/campus
../.venv/bin/ruff check .
../.venv/bin/pytest
```

Los tests no tocan la red ni credenciales reales. Usan un cliente falso, fixtures
con la forma de `core_enrol_get_users_courses` / `core_course_get_contents` y
una contraseña centinela que se verifica ausente en `stdout`, `stderr` y en los
archivos escritos.

## Códigos de salida

| Código | Significado |
|---|---|
| 0 | OK |
| 1 | token rechazado, curso inexistente, error de red o fallo de descarga |
| 2 | sin credenciales |
| 130 | interrumpido |

## Estado

Módulo nuevo, sin commit. No se ejecutaron descargas reales: todavía no hay
credenciales cargadas.
