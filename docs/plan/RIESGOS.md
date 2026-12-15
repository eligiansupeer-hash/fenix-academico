# Riesgos y mitigaciones

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Verdades humanas obsoletas en `~/Desktop/verificacion-*` | Aceptación roja legítima | Propuestas separadas y re-firma humana; nunca editar en automático |
| Pocas verdades (10) para expertos | Sobreajuste/varianza alta | Regularización L2, features simples, LODO/LOFO, holdout congelado, abstención |
| Alineación título↔línea imperfecta | Ejemplos falsos | Reportar no alineados/conflictos; no inventar spans |
| Anti-ejemplos escasos | Sesgo hacia errores vistos | Métrica específica de rechazo, exclusión de conflictos, peso controlado |
| Cambios de cobertura exponen líneas cortas | Ruido en cuerpo si se inyecta | Categorizar y descartar con motivo; no inyectar a ciegas |
| Gate de fidelidad bloquea parseo de documentos legítimos | Fricción operativa | Reglas explícitas ok/dudosa/rota, motivos visibles, sin borrar datos |
| Expertos/fusión cambian default demasiado pronto | Regresión silenciosa | Sidecar y flag experimental hasta F12; default simbólico |
| Datos personales en docs/plan | Privacidad | Solo métricas, hashes y nombres de documentos; sin textos íntimos ni claves |
