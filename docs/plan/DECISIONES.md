# Decisiones arquitectónicas (ADR)

## ADR-01 — Verdad v2 sigue en esquema 2 y es aditiva
- `orden_corpus` acepta strings legados y objetos
  `{texto, pertenencia, pagina, nota?, anti?}`. Canónico: objetos.
- `anti_ejemplos` acepta `{tipo, texto, nota?}`; `nota` explica por qué no es
  (p. ej. «cita que aparece en portada; no es bibliografía de estudio»).
- Plantillas viejas sin campos nuevos cargan con listas vacías; el selector las
  muestra como **DATOS INCOMPLETOS** hasta completarlas. No se migra a v3.

## ADR-02 — `orden_corpus` y `anti_ejemplos` no mutan nodos ni citas
Son datos de enseñanza/evidencia. La UI puede copiar una fila de
`orden_corpus` a `anti_ejemplos` con casilla `anti`, manteniendo texto y nota
sincronizados, pero `construir_verdad` no altera el árbol.

## ADR-03 — Fuente rectora única
La elección se centraliza en un helper (`elegir_fuente_rectora`): rol explícito
→ calidad del parseo → nombre solo como desempate. Parser, fiscal, consola,
herramientas y `verificar.sh` deben usarlo; prohibido `fuentes[0]` o priorizar
porque el nombre contenga «programa».

## ADR-04 — Fidelidad es gate, no efecto lateral
`ingest --fidelidad` no debe reescribir `extracted.json` si ya existe; medir es
solo lectura. El parseo lee `work/fidelidad.json`: rota bloquea/marca
`extraccion_rota`; dudosa marca `extraccion_dudosa` y nunca sale `ok`; ausente
deja nota `sin_fidelidad` sin impedir el parseo legado.

## ADR-05 — Contabilidad sin umbral mágico de 20 caracteres
Una línea con contenido se define por categoría (texto, rótulo, mobiliario,
separador) y no por largo. `parse`, `reparar` y el reporte comparten una única
función. Ninguna línea con contenido desaparece sin categoría o motivo; no se
inyecta texto al cuerpo a ciegas.

## ADR-06 — Expertos por elemento como asesores medidos
Se entrenan scorecards lineales L2 (Python/numpy) con calibración Platt interna
y abstención por risk-coverage/OOD. Split por documento/familia con test de no
leakage. Salida aditiva en sidecar `work/expertos.json` o CLI experimental; el
parser por defecto sigue simbólico. Si LODO/LOFO no supera baseline, queda
`experimental: true` y es un resultado válido.

## ADR-07 — Medición honesta
`evaluar_parser` conserva campos históricos y agrega literales + normalizados
diagnósticos, P/R/F1 por tipo, jerarquía y tiempo. La aceptación humana no se
edita ni se le bajan umbrales; los fallos bloqueados se documentan.

## ADR-08 — Calibración sin escribir por fe
`pesos.json`/`bosque.json` solo cambian con mejora LODO/LOFO demostrada y
provenance completo; si no mejora, se conserva `calibrado: false`.

## ADR-09 — No escribir pesos ni bosque sin mejora LODO
`calibrar_senales` mostró mejora solo en citas y caída en contenedor/punto/peor caso. Se conservan los pesos manuales con `calibrado:false`. El bosque queda pospuesto hasta contar con más gold de línea y un split por familia estable; su calibración no debe presentarse como pendiente de un simple script.

## ADR-10 — Tarjetas unificadas y plantilla v3
Una sola lista de tarjetas es la fuente de captura humana. Al guardar se derivan `nodos`/`citas`, `orden_corpus` (solo tarjetas con categoría estructural), `anti_ejemplos` (marcas anti) y `notas` globales. `plantilla_version=3` es aditiva; los archivos viejos se leen y migran en memoria, se marcan como VERSIÓN ANTERIOR para rehacerlos y al guardar se respalda el archivo previo. `tarjetas_ui` se guarda como proyección de la UI, sin reemplazar los campos consumidos por el motor.

## ADR-11 — Categorías libres globales y doble categoría
El catálogo global vive en `$FENIX_HOME/categorias.json` y distingue contenido/estructura; una categoría nueva queda disponible en otros documentos. Las tarjetas de contenido tienen categoría de contenido y categoría estructural; las citas conservan su selector. Las categorías estructurales alimentan el experto de macroestructura y una feature `utilidad_contexto` aprendida solo con train (LODO/LOFO), sin hardcodear cátedras.

## ADR-12 — Notas humanas separadas de features
Las notas humanas viven en `verdad.notas` con qué vi/motivo/contenido demandado/referencia. No entran como features ni como texto de entrenamiento de expertos; un proceso aparte las convierte en incidencias/insumos para revisar y generar tests/reglas. La nota cruda se preserva.


## ADR-13 — Fusión híbrida como sidecar reversible
`fenix parse --modo simbolico` (default) no cambia. El modo `hibrido` conserva `parsed.json` simbólico y escribe `work/parsed_hibrido.json` con traza por línea, votos simbólicos, votos `senales+ensemble`, decisiones, revisiones y hallazgos de `reparar.verificar`. Las clases `cuerpo` se mapean a `prosa`; `revision_humana`/`formato_desconocido` nunca se descartan y quedan listadas. `--aplicar-seguras` solo aplica reparaciones `segura=True`; el default sigue simbólico tras F12.

## ADR-14 — Inducción publica solo con holdout separado
`evaluar_induccion` sigue siendo la métrica in-sample para diagnóstico, pero `tools/inducir.py --escribir` exige `--holdout` de otro proyecto/familia y decide la publicación solo con esa evaluación (`evaluar_holdout`). Sin holdout no se publica perfil.

## ADR-15 — OOD conservador y no bloqueante
El catálogo OOD se arma solo con fingerprints de train; el umbral documentado queda en 0.15. En LOO/holdout el umbral alerta de más (0/8 y 0/2 conocidos); se documenta como limitación y no bloquea el parseo ni se ajusta mirando holdout.

## ADR-16 — Default simbólico tras validación ciega F12
`tools/validacion_ciega.py` midió holdout congelado una sola vez: híbrido y expertos no igualan/superan al simbólico en nodos normalizados/jerarquía/cobertura. El default recomendado y vigente es `simbolico`; cualquier promoción futura requiere nueva evidencia fuera del holdout consumido.


## ADR-17 — Banda de abstención neutra para expertos
La optimización interna de umbrales de abstención elegía bandas muy anchas (p. ej. 0.10–0.88) para minimizar el error sobre los pocos aceptados, aunque eso abstuviera la clase positiva completa en documentos nuevos (fold 09 del experto de citas: recall 0 y F1 macro 0.5). Se reemplaza por la banda neutra fija 0.42–0.58, que ya era el fallback documentado; el OOD por rangos de entrenamiento sigue absteniendo cuando corresponde. Con la misma evidencia de train (LODO/LOFO, sin holdout): el experto de citas pasa a `aceptado` como asesor sidecar (LODO F1 0.8756 vs baseline 0.836, peor delta -0.0104, LOFO +0.0297); contenidos y macroestructura siguen `experimental` porque no superan baseline. El parser por defecto sigue simbólico.


## ADR-18 — Triage de los 18 fallos contra PDF reales
Cada fallo de aceptación se revisó con evidencia textual y de página extraída del PDF real antes de tocar código o verdad. Se corrigieron 10 bugs de parser (portada, títulos, viñetas de contenido, citas partidas, sección administrativa) con tests de regresión en `tests/test_parser_casos_reales.py`; se corrigieron 8 verdades humanas erróneas (folios, prefijos, duplicación, viñetas fusionadas) con backups `.bak_arreglo_20261215`. La aceptación humana pasó a 334/334 sin bajar umbrales ni tocar el holdout estructural.


## ADR-19 — Enseñar estructura en vez de restringir por página o forma
Se retiró la prohibición de macro-contenedores en la primera página: un programa de dos páginas puede abrir con `NÚCLEO I`. La señal para no confundir el campo `NÚCLEO` de una ficha de portada es estructural (está entre etiquetas de metadatos con valor, como `PLAN DE ESTUDIOS:` y `CRÉDITO HORARIO:`), no por número de página. Se agregó soporte para una marca de contenedor sola (`UNIDAD`, `NÚCLEO`, `BOLILLA`...) con el título en la línea siguiente, y un test explícito de que dos citas iguales en el mismo documento/unidad se conservan (el parser solo desambigua IDs; no deduplica). El experto de macroestructura suma `utilidad_secuencia` (FEATURES v3): aprende del train conteos `previa>actual`, su utilidad y la consecuencia (`sube_utilidad`/`baja_utilidad`), guardados en `secuencias_utilidad`; no son reglas hardcodeadas ni usan holdout.

## ADR-20 — Origen IA, validación humana firmada y puerta de producción
Cada plantilla lleva un bloque aditivo `validacion` con `origen` (`legado`/`humano`/`ia`), `validado_por_humano`, fechas, modelo generador y firma SHA-256 del contenido canónico (excluye `validacion` y `provenance`). La automatización crea siempre `origen="ia"` sin validar (la UI lo inicializa con `FENIX_ORIGEN_PLANTILLA=ia`); el selector pinta rojo (IA pendiente/revalidar), amarillo (faltan datos/versión anterior/borrador/sin validar), verde (validación humana con firma íntegra) y blanco (sin plantilla). Solo la acción humana «Validado por humano» firma; si el contenido cambia y se guarda, la firma se invalida y vuelve a pedir revalidación (rojo si es IA). La humana puede validar aunque falte algún dato: es responsable de la aprobación. Las 10 plantillas legadas creadas por la humana se toman como están para el corpus/producción; si se validan y luego se editan, también requieren revalidación. La puerta única `plantilla_apta_para_produccion` se aplica al construir evidencia/entrenamiento y excluye plantillas IA o humanas sin firma vigente. El protocolo de llenado para agentes está en `docs/PROTOCOLO_LLENADO_PLANTILLAS.md`, con auditoría propia obligatoria y notas de razonamiento (`tipo_nota` conservado por `tools/notas.py`).

## ADR-21 — UI de revisión: flotantes, check por tarjeta, respuesta humana y texto narrativo
En modo Plantilla, Metadatos, Notas y Observaciones dejan de desplegarse dentro del panel (donde tapaban tarjetas y se cortaban): sus cabeceras abren ventanas hijas no modales, movibles y redimensionables, para poder ver a la vez documento, tarjetas y notas. Cada tarjeta suma el check `revisada` (persistido en `tarjetas_ui`; excluido de la firma de validación para que marcar revisada no invalide una plantilla ya firmada). Las notas suman `respuesta_humana` como canal de comunicación asincrónica humana→IA y conservan `tipo`; `tools/notas.py` exporta ambos. El selector estructural ofrece todos los niveles y suma `BLOQUE DE TEXTO NARRATIVO` (`bloque_texto_narrativo`), para representar puntos redactados como cuerpo narrativo sin falsos `SUBTÍTULO`; los puntos nuevos ya no nacen con SUBTÍTULO por defecto. El protocolo v2 agrega reproducción fiel de viñetas/numeraciones/guiones/puntuación con nota `formato_vinetas` y contraste final obligatorio de tarjetas contra el texto que lee el parser (`work/lineas.json`, `extracted.json`, `parsed.json`) con notas `texto_parser` ante anomalías.

## ADR-22 — Selector, anti de sección sin material, legado auditado y protocolo v3
El selector superior relee la carpeta al abrirse y muestra todos los documentos con su color; el caso «solo un programa» respondió a que la ventana aislada de prueba tenía un único PDF y la ventana real seguía corriendo un proceso anterior a los cambios. Se agrega el anti_tipo `"no contiene material útil"` para secciones sin cita/unidad/punto: alimenta al experto como evidencia negativa para calibrar pesos, sin prohibiciones absolutas ni probabilidad 0. Por instrucción explícita de la humana, una plantilla legada creada por ella y auditada correcta puede marcarse verde con `validado_por="auditoria_ia_legado_humano"` (trazable); las legadas completadas con datos faltantes no se marcan verdes y las que tienen errores humanos se reemplazan por una nueva IA roja. El protocolo v3 suma orden estructural exacto, evaluación del Resultado de Aprendizaje (contenido vs relleno) y destrucción inmediata de capturas temporales.

## ADR-23 — PWA móvil y backend en nube con dos móviles y asignación exclusiva
La revisión móvil corre como PWA instalable servida por un Worker de Cloudflare con un Durable Object SQLite (`FenixDO`) que guarda índice, verdades, páginas JPEG y dispositivos; no depende de que la compu esté encendida. El backend admite exactamente dos cupos (`movil-1`, `movil-2`), activados con códigos de un solo uso de 24 h; sólo se guardan hashes de tokens y el token de admin nunca viaja al frontend. Publicar desde la compu (`tools/nube.py publicar`) sube una copia remota de la verdad y de las páginas renderizadas en memoria, sin escribir ni el `verdad.json` local ni `raw/`, y guarda `seed_hash` (hash canónico del contenido editable). Cualquier cambio mínimo hecho desde un móvil (texto, categoría, tipo, página, check `revisada`, respuesta de nota, metadatos, observaciones o validación) asigna el programa a ese móvil de forma atómica en el Durable Object; el otro móvil lo ve desaparecer de «Sin asignar» y recibe 403 hasta que se complete la validación humana. Al validar, el servidor registra `validado_por="humano_ui:<slot>:<label>"`, libera la asignación y deja `firma=null` (el Worker no tiene el motor canónico). El bloque `validacion` enviado por el cliente se ignora en el PUT: el servidor sólo conserva la validación vigente si el hash de contenido no cambió, o la invalida con `requiere_revalidacion=true`. Al traer con `tools/nube.py traer`, el motor firma localmente con `marcar_validacion_humana` conservando dispositivo y fecha; sólo reemplaza el `verdad.json` local si su hash actual coincide con `seed_hash` de la publicación (respaldo `.bak_nube_<fecha>.json` mediante). Si el local cambió, no lo pisa: guarda la propuesta firmada y el conflicto en `verdad/propuestas/` y avisa. La PWA es local-first: IndexedDB guarda la verdad y el registro, Cache API guarda las páginas para uso sin señal, el autoguardado sincroniza con `base_version` y ante 409 ofrece recargar la nube o conservar la copia local. El feed muestra la página original y debajo las tarjetas de esa página (con `orden_corpus` como página efectiva cuando la tarjeta vieja no trae `pagina`), con navegación inferior Documento · Notas · Datos · Validar.

## ADR-24 — PWA «ver todo»: campos completos, notas editables y barra inferior segura
La PWA deja de ocultar campos que existían en la verdad y en la UI de escritorio: cada tarjeta muestra y permite editar su `nota` interna (con vista previa en el resumen, para explicar los anti «otro»), `solo_anti`, `pertenece_a` múltiple en citas mediante selector de nodos con orden y padre sincronizado, categorías de contenido/estructura como texto editable con sugerencias, `anti_tipo` editable con sugerencias y reordenamiento/subida/bajada y creación de tarjeta hija. Las notas se editan completas (`tipo`, `que_vi`, `motivo`, `contenido_demandado`, `respuesta_humana`, `referencia` y borrado), se pueden crear con referencia libre y filtrar desde una tarjeta («Ver notas»), sin que el chip de conteo cree una nota nueva. La pestaña Datos suma la información técnica completa de la plantilla (documento, proyecto, esquema, versión, formato, conteos, validación, firma, modelo, provenance y JSON de validación/provenance/esperado). En Chrome Android, donde la barra inferior del navegador puede superponerse a `position: fixed; bottom: 0`, la app calcula el área visible real con `visualViewport` y publica `--browser-bottom`; la barra de navegación, el padding del contenido y los avisos se levantan por encima de esa barra, y el service worker pasa a shell v3. La asignación exclusiva, el hash de contenido y la firma no cambian: los campos nuevos viajan dentro de la misma verdad y cualquier edición sigue invalidando la validación vigente.

## ADR-25 — Vinculación sin vencimiento y cambio de código desde el móvil
Los códigos de vinculación de móviles dejan de vencer a las 24 h: son de un solo uso y quedan vigentes hasta que se usan o hasta que se genera otro código para el mismo cupo (lo que invalida el anterior). El dispositivo activado guarda su token de acceso sin vencimiento y conserva su cupo (`movil-1`/`movil-2`) y su etiqueta. Se agrega `POST /api/me/rotate`, autenticado con el token actual del móvil, que genera un token nuevo, invalida inmediatamente el anterior y conserva cupo, etiqueta, asignaciones y validaciones; en la PWA se expone como «Cambiar código de acceso de este móvil» en la pestaña Validar. El admin sigue pudiendo revocar un cupo (y opcionalmente liberar sus programas) si se pierde el teléfono.

## ADR-26 — Asistente local de carga, pistas del usuario y bandeja de texto plano
La PWA suma `/asistente.html` (y alias `/asistente`, `/usuario`, `/subir`): el usuario sube un PDF/DOCX, se renderiza y extrae en su dispositivo con PDF.js/Mammoth y OCR local opcional con Tesseract.js/WASM, ve el documento con líneas clicables y un avatar flotante movible (DiceBear API gratuita) le pregunta de a una: metadatos con valor detectado preconfirmable, tipos de contenedor con un ejemplo tocado en el documento y candidatos propagados que se confirman/ajustan, inicio de contenido por clic o propuesta automática, tipos de bibliografía con ejemplo, ocurrencias confirmadas y ubicación limitada a los contenedores marcados («debajo de», final, mixta, no sé). Las respuestas se guardan como `pistas` separadas; el borrador local incluye contenedores, rangos de contenido que excluyen bibliografía y bloques de citas. El original nunca se sube: al enviar viaja sólo JSON de texto plano + pistas + borrador a `POST /api/ingesta`; la bandeja vive en SQLite del Durable Object (límite 1,3 MB de caracteres / 1,5 MB, hasta 100 pendientes, rechaza campos de archivo/binario) y se borra con el ack del poller local (`tools/ingesta_poller.py`, servicio de usuario `fenix-ingesta-poller.service`) que guarda en `$FENIX_HOME/ingesta/<id>.json`. Tras el envío exitoso la PWA destruye PDF.js, canvas, líneas y material en memoria; el archivo original sólo queda en el teléfono del usuario. Se evita depender de endpoints de IA abiertos sin API key (inestables y con riesgo de privacidad); la etapa semántica de bibliografía↔unidad seguirá en el motor v3 de la compu con embeddings/rerank livianos.

## ADR-27 — Jerarquía y rango de ejemplo marcados por el usuario (sin puntos inventados)
El asistente deja de propagar un estilo laxo a cualquier línea corta del documento. Antes de buscar candidatos de un tipo, si ya hay contenedores confirmados se pregunta debajo de cuál va y la búsqueda se restringe a los intervalos de ese padre (un punto nunca aparece bajo cualquier sección). Los candidatos deben compartir el patrón del ejemplo tocado: tipo y profundidad de marcador (numérico con profundidad, romano, letra, viñeta o sin marcador) y delimitador, palabra de nivel (unidad/módulo/parte/bloque/punto/subpunto…), o estilo/sangría/tamaño/mayúsculas cuando no hay marcador. Si el ejemplo numera `1.1` bajo un padre `UNIDAD 1` y todos los intervalos padre tienen candidatos que respetan número-padre, se filtra la numeración incoherente (p. ej. `9.9` bajo `UNIDAD 3`); si el documento numera de forma continua no se fuerza. En contenido el usuario puede marcar inicio y fin del ejemplo (dos toques, rango resaltado): el rango exacto se conserva para ese contenedor y para el resto se usa el desplazamiento inicial y el límite antes del próximo contenedor del mismo nivel o superior, excluyendo bibliografía; la propuesta automática queda como acción explícita. Las líneas agregadas a mano en confirmación también deben estar dentro del padre elegido.
