# Laboratorio neuro-simbólico (`lab/neuro`)

Prototipo aislado para **proponer varios parseos, auditarlos y aprender** sin tocar el parser monolítico ni las plantillas humanas.

## Piezas

- **`features.py`**: convierte un documento (páginas extraídas) en neuronas de rasgos: cuentas y orden de rótulos estructurales, marcadores (romanos, decimales, ordinales, viñetas), forma de líneas, membrete repetido, años, comillas y vocabulario desconocido. Cada término puede convertirse en una neurona aprendida (`neuronas_aprendidas.json`).
- **`neuronas.json` + `red.py`**: red de neuronas con pesos legibles y sesgo; activa por clase (contenedor, punto, bibliografía, cronograma, estructura desconocida, membrete) y devuelve un **plan de parseo**.
- **`planes.py` + `candidatos.py`**: generan varios candidatos de parseo: transformaciones del texto (sin membrete, marcadores unidos), el parser actual como candidato base, un parser guiado por el plan de la red (independiente del monolito) y, si se pide, una propuesta de IA. Cada candidato es una hipótesis, no una verdad.
- **`auditoria.py`**: validadores/contadores que puntúan cobertura de líneas, estructura, plausibilidad de citas, calidad y, si hay plantilla humana, coincidencia exacta. Elige el mejor y guarda el margen.
- **`perfiles.py`**: si el ganador alcanza ≥90 % contra la plantilla (o ≥85 % sin plantilla), guarda un perfil por huella de neuronas. Un documento parecido reutiliza el perfil; uno casi parecido con otro plan crea una variante; las palabras de encabezados desconocidas se agregan como neuronas nuevas.
- **`proveedores.py` + `ia.py`**: pool de APIs gratuitas (Numes/DeepSeek, Gemini, Inferway, Groq, OpenRouter, Crowllm, Experiential, etc.) que solo acepta HTTP 200 con JSON; rota ante error y cachea. La IA solo **propone** un plan candidato; los auditores deterministas deciden.
- Temporales: los candidatos viven en memoria y el directorio temporal se borra al final de la corrida.

## Uso

```bash
python tools/neuro_lab.py <proyecto> --ia --aprender
python tools/neuro_lab.py --todos --json
python tools/neuro_lab.py --probar-api
```

No modifica `engine/fenix_engine/parse.py`, las plantillas humanas ni los tests. Los perfiles/caché generados están en `.gitignore`.
