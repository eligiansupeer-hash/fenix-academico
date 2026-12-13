# Perfiles de formato

Un perfil declara *cómo está escrito* un programa: contenedores, numeración,
rótulos de bibliografía y densidad. No declara cátedra, carrera, facultad ni año.
La libertad de cátedra hace que un mismo año tenga varios formatos; por eso los
perfiles se agrupan por *fingerprint* estructural y no por procedencia.

`base.json` es el perfil vacío: reproduce el comportamiento actual del parser.
Los perfiles se validan al cargar (`engine/fenix_engine/perfiles.py`) y viajan
con el repo. Si dos declaran lo mismo, `deduplicar` fusiona su evidencia.
