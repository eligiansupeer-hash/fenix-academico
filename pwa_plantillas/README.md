# PWA móvil de plantillas Fénix

Backend y frontend de revisión humana de plantillas desde el móvil, sin depender
de la compu encendida. El Worker de Cloudflare sirve la PWA y usa un Durable
Object SQLite (`FenixDO`) para estado atómico, verdades y páginas renderizadas.

## Topología

- `worker/worker.js`: Worker + `FenixDO`. Sirve los activos embebidos y expone
  `/api/*` (admin con token; dispositivos con token propio; activación con código).
- `web/`: PWA instalable mobile-first (vanilla JS, sin build). IndexedDB para la
  verdad/registro local, Cache API para las páginas, service worker para el shell.
  La barra inferior se ajusta con `visualViewport` para no quedar tapada por la
  barra del navegador de Chrome Android.
- `../tools/nube.py`: despliegue, códigos de vinculación, publicación y retiro
  firmado con verificación de semilla y conflictos.

## Uso

```bash
python tools/nube.py desplegar             # crea/actualiza Worker y guarda config (modo 600)
python tools/nube.py estado                # salud, cupos y resumen
python tools/nube.py codigo --slot movil-1 --label "Mi móvil"
python tools/nube.py dispositivos
python tools/nube.py publicar --todas      # verdad + páginas, sin tocar el archivo local
python tools/nube.py listar
python tools/nube.py traer --validadas     # firma local y respeta conflictos
python tools/nube.py revocar --slot movil-1 --liberar
```

La configuración y el token de admin viven en
`~/.fenix/secrets/fenix_plantillas_nube.json`; las credenciales de Cloudflare se
leen de `~/.fenix/secrets/api_keys.json` (clave `cloudflare_eligianlts88` por
defecto). Nada de eso se imprime ni se incluye en el frontend.

## Flujo de revisión

1. Dos cupos como máximo: `movil-1` y `movil-2`. El código de vinculación es de
   un solo uso y no vence por tiempo: queda vigente hasta usarlo o reemplazarlo
   por otro código del mismo cupo. El teléfono guarda su token en `localStorage`.
   Ya vinculado, desde la pestaña Validar se puede usar «Cambiar código de acceso
   de este móvil», que rota el token sin perder el cupo ni los programas asignados
   (el token anterior deja de servir).
2. La lista muestra «Sin asignar» y «Asignados a este móvil», con estado por
   color (rojo IA pendiente, amarillo faltan datos, verde validado humano).
3. El primer cambio en un programa sin asignar lo bloquea para ese móvil en el
   Durable Object (atómico). Mientras tanto, el otro móvil recibe 403 y no lo ve.
4. Documento muestra la página original y las tarjetas de esa página; se puede
   ampliar la imagen, editar texto, tipo, categorías, padre, página, `nota`
   interna, `solo_anti`, `pertenece_a` múltiple de citas, anti/marcar `revisada`,
   reordenar, agregar tarjetas hijas, borrar tarjetas y ver/agregar notas.
5. Notas permite ver y editar todos los campos (`tipo`, `que_vi`, `motivo`,
   `contenido_demandado`, `respuesta_humana`, `referencia`), borrar y filtrar por
   tarjeta; Datos edita los 11 metadatos y las observaciones y muestra toda la
   información técnica de la plantilla (validación, firma, modelo, provenance y
   JSON de esperado). Todo se autoguarda local y se sincroniza con `base_version`; un
   409 ofrece recargar la nube o conservar la copia local sin pisar a ciegas.
6. «Validado por humano» requiere conexión, registra el dispositivo y libera la
   asignación; si después se edita contenido, el servidor invalida la validación y
   el programa vuelve a quedar asignado a ese móvil hasta revalidar.
7. `tools/nube.py traer` firma con el motor local las verdades validadas por
   humano. Sólo reemplaza el `verdad.json` si su hash coincide con la semilla
   publicada (deja backup); si el local cambió, guarda propuesta + conflicto en
   `verdad/propuestas/` y no toca el archivo local.

## Asistente de carga (raíz `/`; la revisión interna queda en `/revision`)

Flujo para usuarios finales: suben un PDF o DOCX y un asistente con avatar
flotante (DiceBear API gratuita, estilo Notionists) los guía con preguntas de a
una. `/`, `/asistente`, `/asistente.html`, `/usuario` y `/subir` sirven el
asistente; `/revision` y `/revision.html` sirven la PWA de revisión interna.
Todo el procesamiento pesado es local en el dispositivo:

- renderizado con PDF.js; DOCX con Mammoth; vista del documento con líneas
  clickeables para marcar ejemplos y candidatos;
- OCR local automático con Tesseract.js/WASM sólo para páginas que son imagen,
  sin exponer botones ni jerga técnica en la interfaz del usuario;
- widget del avatar: en la portada sólo se ve el círculo redondo (58 px) anclado
  al borde inferior visible con `visualViewport`; la tarjeta con las primeras
  indicaciones se despliega recién al cargar el documento, tiene scroll interno,
  se puede arrastrar, colapsar a la burbuja y redimensionar con el tirador
  diagonal superior izquierdo (conserva el tamaño al colapsar/reexpandir). La
  barra inferior de `/revision` usa el mismo anclaje `--vv-top/--vv-height` para
  no quedar bajo la barra de Chrome. En metadatos, la sugerencia se muestra
  sólo como texto; la única caja de edición aparece al tocar «Corregir»;
- parser determinista local que detecta metadatos y usa las pistas del usuario
  (tipos de contenedor, ejemplo tocado, candidatos confirmados, inicio del
  contenido, tipos de bibliografía, ejemplo y ubicación — incluida la opción
  «debajo de» sólo con los contenedores marcados);
- jerarquía y patrón documental: antes de buscar candidatos se elige debajo de
  qué contenedor va cada nivel; los candidatos se restringen a esos intervalos
  padre y deben compartir el patrón del ejemplo (tipo/profundidad de marcador,
  palabra de nivel o estilo/sangría). Si el ejemplo numera `1.1` dentro de
  «UNIDAD 1», se aprende la relación número-padre y se descartan numeraciones
  ajenas como `9.9` dentro de la Unidad 3;
- contenido por coordenadas: el usuario puede marcar inicio y fin del contenido
  de ejemplo (primera y última línea, resaltadas en el documento); ese rango se
  respeta para el contenedor de ejemplo y su patrón de inicio/límite se aplica a
  los demás contenedores confirmados. También existe la propuesta automática
  explícita;
- el original nunca se sube ni se persiste en IndexedDB/OPFS: vive en memoria
  durante la sesión y, tras el envío exitoso, se destruyen PDF.js, páginas,
  líneas y canvas (`limpiarDocumentoLocal`); la pantalla muestra el recibo y
  ofrece «Procesar otro programa».

### Bandeja de ingesta en la nube y poller de la compu

`POST /api/ingesta` (público, sólo prototipo) acepta únicamente JSON con texto
plano + pistas + borrador: rechaza campos `archivo`/`*_base64`, limita a 1,3 MB
de caracteres / 1,5 MB en bytes, y guarda hasta 100 pendientes en la tabla
SQLite del Durable Object (sin sumar credenciales ni salir del tier gratuito).
`GET /api/admin/ingesta/pendientes`, `GET /api/admin/ingesta/<id>` y
`POST /api/admin/ingesta/<id>/ack` son los endpoints admin que usa la compu.

`tools/ingesta_poller.py` retira paquetes pendientes cada 15 s, los guarda
atómicamente en `$FENIX_HOME/ingesta/<id>.json` y confirma el ack (la nube borra
el payload). Si la compu está apagada, los paquetes quedan en la bandeja hasta
que vuelva. Servicio de usuario instalado:
`~/.config/systemd/user/fenix-ingesta-poller.service`
(`systemctl --user status fenix-ingesta-poller`).

Pruebas: `pytest -q tests/test_ingesta_poller.py tests/test_nube.py`.

## Pruebas

- `pytest -q tests/test_nube.py tests/test_ingesta_poller.py`: hash canónico,
  firma al traer, conflictos, activos embebidos y retiro/ack de la bandeja.
- `pytest -q`: suite completa del proyecto.
