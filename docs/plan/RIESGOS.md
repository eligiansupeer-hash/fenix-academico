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
| OOD conservador (umbral 0.15 alerta casi todo en LOO/holdout) | Ruido de revisión | No bloquea parseo; medido en F11 y documentado como límite; recalibrar solo con más familias fuera de holdout |
| Híbrido/expertos sin mejora en holdout | Regresión si se promueven | Default simbólico confirmado por F12; modo híbrido queda sidecar/flag y experimentales |
| Tablas/cronogramas solo en camino híbrido | Puntos de fecha en default simbólico | Documentado en CIERRE; requiere parche medido del parser con aceptación antes de tocar default |
