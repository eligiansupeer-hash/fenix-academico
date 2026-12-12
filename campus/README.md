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
│   ├── cli.py            # verbos, secuencias, salida redactada
│   ├── cliente.py        # urllib, cookies, lista blanca de POST, sesión 0600
│   ├── credenciales.py   # secret-tool + CAMPUS_USER/CAMPUS_PASS + clave de aula
│   ├── moodle.py         # login/token.php, REST, cursos por id/categoría
│   ├── matricula.py      # formularios enrol/*, sesskey, inscribir/desinscribir
│   ├── diario.py         # diario de matrículas (red de NO PERMANENCIA)
│   ├── aulas.py          # registro campus_aulas.json
│   ├── politica.py       # reglas, patrones de año y objetivos
│   ├── estado.py         # archivos de estado atómicos 0600
│   ├── almacen.py        # descarga, sha256, .bak, fuente.json, multimedia/dedupe
│   ├── seguridad.py      # redacción de URLs y nombres de archivo
│   └── errores.py        # errores tipados
├── tests/
│   ├── fixtures/         # JSON con la forma real de Moodle
│   ├── apoyo.py          # cliente falso, credenciales centinela, páginas web
│   └── test_*.py
├── politica.json         # DATA versionable: reglas y objetivos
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

Desde `~/proyectos/fenix-academico`:

```bash
.venv/bin/python -m campus check                 # token OK / token rechazado / sin credenciales
.venv/bin/python -m campus cursos                # aulas del usuario + registro
.venv/bin/python -m campus buscar "Teoría de la Intervención I"  # incluso no matriculadas
.venv/bin/python -m campus contenido 2041        # secciones, módulos, tipo, nombre, fileurl
.venv/bin/python -m campus bajar 2041            # material, sin videos por defecto
.venv/bin/python -m campus bajar 2041 --solo-programas
.venv/bin/python -m campus bajar 2041 --con-videos
.venv/bin/python -m campus bajar 2041 --dry-run  # muestra el plan, no escribe nada

.venv/bin/python -m campus inscribir 2041        # matriculación temporaria
.venv/bin/python -m campus desinscribir 2041     # desmatriculación explícita
.venv/bin/python -m campus pendientes            # red de seguridad: cierra lo abierto
.venv/bin/python -m campus pendientes --cerrar-todo
.venv/bin/python -m campus registrar             # campus_aulas.json
.venv/bin/python -m campus recorrer --dry-run    # solo objetivos de politica.json
```

Opciones comunes: `--url`, `--timeout`, `--politica`, `--dry-run`.
Opciones de `bajar` / `recorrer`: `--solo-programas`, `--con-videos`,
`--pausa` (default `0.5` s), `--espera-desmatricula` (default `0`),
`--facultad`, `--carrera`, `--destino`.

Variables: `CAMPUS_URL` (default `https://campusvirtual.unsj.edu.ar`),
`CAMPUS_DESTINO` (default `~/Desktop/campus`), `CAMPUS_SESSION` (default
`~/.fenix-academico/campus_session.json`), `CAMPUS_MATRICULAS`,
`CAMPUS_AULAS`, `CAMPUS_POLITICA`, `CAMPUS_USER`, `CAMPUS_PASS`.

La clave de matriculación de un aula (si la pide) se lee de
`CAMPUS_ENROL_KEY_<COURSEID>`, `CAMPUS_ENROL_KEY` o de `secret-tool` con
`servicio=campus-clave usuario=<COURSEID>`. Nunca se imprime ni se guarda.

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
  folder     Mercado 1 parte
      archivo: Mercado 1 parte.mp4 [multimedia]
      fileurl: https://campusvirtual.unsj.edu.ar/pluginfile.php/55003/mod_folder/content/0/Mercado%201%20parte.mp4?forcedownload=1
duplicados_omitidos: 0
```

`bajar --dry-run`:

```text
[dry-run] curso 2041 Economia Politica - Lic. en Trabajo Social - FACSO: regla=temporal, estado_previo=libre
[dry-run] secuencia: matricular -> descargar -> desmatricular (temporal)
[dry-run] destino: /home/eli/Desktop/campus/Facultad de Ciencias Sociales/Trabajo Social/Economia Politica - Lic. en Trabajo Social - FACSO
  Planificacion Economia Politica 2026.docx  <-  https://campusvirtual.unsj.edu.ar/pluginfile.php/...docx?forcedownload=1  (resource: Programa de la asignatura 2026)
[dry-run] descargados: 0 | sin_cambios: 0 | omitidos_multimedia: 2 | duplicados_omitidos: 1 | fallidos: 0 | total_mb: 0.00 MB
[omitidos] 2 archivo(s) multimedia excluidos por defecto; usá --con-videos para incluirlos
[duplicados] 1 archivo(s) omitidos por sha256 o nombre+tamaño
[dry-run] no se escribió nada
```

`bajar` real:

```text
[ok] Planificacion Economia Politica 2026.docx (nuevo)
[ok] apunte_01.pdf (nuevo)
[skip] apunte_02.docx (sin_cambios)
[resumen] descargados: 2 | sin_cambios: 1 | omitidos_multimedia: 2 | duplicados_omitidos: 1 | fallidos: 0 | total_mb: 3.42 MB
[omitidos] 2 archivo(s) multimedia excluidos por defecto; usá --con-videos para incluirlos
[duplicados] 1 archivo(s) omitidos por sha256 o nombre+tamaño
```

## Qué hace `bajar`

1. Resuelve el aula, su facultad y su carrera. La ruta es
   `~/Desktop/campus/<facultad>/<carrera>/<cátedra>/`, con los tres nombres
   saneados. Si no se puede determinar la carrera, usa `Sin carrera`; la raíz
   `campus` no se repite.
2. Aplica la política: `permanente` deja la matrícula; `temporal` descarga y
   desmatricula; `preexistente` no se toca.
3. Conserva el `filename` original que informa Moodle.
4. Excluye por defecto multimedia (`mp4`, `avi`, `mkv`, `mov`, `mp3`, `m4a`,
   `wav`, `webm`). `--con-videos` la incluye explícitamente.
5. Deduplica por `sha256` cuando se conoce (tras descargar o por `fuente.json`)
   y por `(nombre normalizado, tamaño)` antes de descargar. Informa
   `duplicados_omitidos`.
6. Para URLs `pluginfile.php` del campus sin `token=`, agrega el token de la
   sesión. Si el campus responde JSON de error (`missingparam`, etc.) o
   `Content-Type: application/json`, **no guarda nada** y reporta
   `DescargaFallida` con el `errorcode`.
7. Escribe al lado de cada archivo un `<archivo>.fuente.json`:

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

8. Idempotencia:
   - mismo `sha256` / `ETag` → no se reescribe (`sin_cambios`, `[skip]`);
   - contenido distinto → guarda la versión nueva y mueve la anterior a
     `<archivo>.bak_<AAAAMMDD-HHMMSS>`;
   - hash ya presente en otro archivo del curso → lo marca `duplicado` y no
     duplica bytes.
9. Límite de tasa: pausa configurable entre descargas (`--pausa`, default 0.5 s),
   con reintentos y backoff exponencial (máx. 3 intentos por pedido).
10. `--solo-programas` no conoce nombres de materias: busca la palabra
    `programa` / `syllabus` (normalizadas, sin acentos). La extensión sola no
    alcanza: un `apunte.pdf` no es un programa; el módulo real "Programa de la
    asignatura 2026" con `...docx` sí coincide.

Los módulos `url` (enlaces externos) se muestran en `contenido` pero no se
descargan. Tampoco se descarga nada de un host distinto al del campus: el token
nunca viaja fuera del Campus.

## Matrícula, no permanencia y registro

- `cursos` usa `core_enrol_get_users_courses`: por definición, **solo devuelve
  aulas ya matriculadas**. Para encontrar un aula no matriculada (por ejemplo,
  la 327) usá `buscar <texto>`; consulta `core_course_search_courses` y, como
  respaldo, el catálogo por categoría.
- `inscribir <id>`: busca la página del aula, la instancia `enrol/self` o el
  botón con `sesskey`, y envía **solo** formularios `enrol/*`. Si el aula pide
  clave, la toma de config; si no hay, falla sin inventarla.
- `desinscribir <id>`: detecta `enrol/self/unenroll.php` y
  `enrol/self/unenrollself.php`; si hay pantalla de confirmación, la sigue
  (`sesskey`, `enrolid`, `confirm`) y recién cierra el diario cuando
  `core_enrol_get_users_courses` confirma que el aula ya no está. Si no, queda
  `inscripto` y `pendientes` lo reintenta.
- Lista blanca de POST en el cliente: `login/*`, `webservice/rest/server.php` y
  `enrol/*`. Un POST a `mod/forum`, `mod/quiz` o `mod/bigbluebuttonbn` lanza
  `RutaNoPermitida` y no sale nada.
- Antes de matricular se escribe el diario
  `~/.fenix-academico/campus_matriculas.json` (`0600`):
  `inscribiendo` → `inscripto` → `cerrado`. Si el aula ya estaba matriculada
  por la usuaria, queda `preexistente` y **no se desmatricula**.
- `pendientes` es la red de seguridad: lista y reintenta desmatricular lo
  temporal que quedó abierto, incluso si el proceso se interrumpió.
  `--cerrar-todo` hace el barrido de estados abiertos.
- `registrar` (y `cursos`) actualiza `~/.fenix-academico/campus_aulas.json`
  (`0600`) con `facultad`, `carrera`, `anio_cursada`, `nombre_catedra` tal cual
  aparece en el campus, `courseid`, URL directa, `shortname` y `regla`.
- Toda la clasificación sale de `campus/politica.json`, que es DATA
  versionable: reglas (`anios_permanentes`, `resto`), patrones de año, alias de
  facultad y objetivos explícitos. Si la carrera o el año no se determinan,
  `anio_cursada` queda `null` y la regla es `temporal` (lo conservador).
- `recorrer` procesa **solo** las aulas que coinciden con los `objetivos` de la
  política. No existe un modo "todas las aulas".

## Seguridad

- Credenciales: `secret-tool` (`servicio=campus`, `usuario=<usuario>`) y, si
  faltan, `CAMPUS_USER` / `CAMPUS_PASS`. Si no hay, error claro:
  `credenciales: ocultas`.
- Los errores son tipados (`SinCredenciales`, `TokenRechazado`,
  `CursoNoEncontrado`, `DescargaFallida`, `ClaveRequerida`,
  `RutaNoPermitida`, `MatriculaFallida`) y no incluyen usuario, clave, clave de
  matriculación, `sesskey` ni token. La CLI atrapa cualquier excepción y muestra
  `fallo inesperado (detalles ocultos)`: nunca una traza.
- La sesión se guarda en `~/.fenix-academico/campus_session.json` con `0600`
  (carpeta `0700`). No contiene usuario ni contraseña. El diario y el registro
  de aulas también son `0600`.
- Las URLs de Moodle llevan `token=`; toda salida y todo `fuente.json` pasan por
  `seguridad.url_publica`, que elimina los parámetros sensibles.
- Se exige `https` (salvo `localhost`), no hay `shell=True` en subprocess y el
  cliente HTTP no loguea parámetros.
- `--dry-run` no crea carpetas, no descarga, no envía formularios de matrícula y
  no escribe diario, registro ni sesión.

## Tests

```bash
cd ~/proyectos/fenix-academico/campus
../.venv/bin/ruff check .
../.venv/bin/pytest
```

Los tests no tocan la red ni credenciales reales. Usan un cliente falso con
páginas de login/matrícula, fixtures con la forma de
`core_enrol_get_users_courses` / `core_course_get_contents` y una contraseña
centinela que se verifica ausente en `stdout`, `stderr` y en los archivos
escritos.

## Códigos de salida

| Código | Significado |
|---|---|
| 0 | OK |
| 1 | token rechazado, curso inexistente, error de red o fallo de descarga |
| 2 | sin credenciales |
| 130 | interrumpido |

## Estado

Módulo nuevo, sin commit. La corrida real se limitó a
`bajar 2041 --dry-run --solo-programas`; no se descargó, matriculó ni
desmatriculó nada.
