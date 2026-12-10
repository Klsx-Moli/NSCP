# PULL_REQUESTS — NSCP (2026-12-10)

## Abiertos

| # | Título | Rama | Base | Estado |
|---|---|---|---|---|
| 2 | fix(ci): tipografía portable, lint a cero y CI en Linux 3.10-3.12 + Windows | agent/Klsx-Moli/NSCP/20261210/fase0-baseline | main | **borrador**, 1 commit, 12 ficheros, +105/-35 |
| 1 | feat: compactor de contexto conversacional para Hermes (v1) | feature/context-compactor | main | abierto, no borrador, 102 ficheros, +11499/-49, creado 2026-11-27 |

## Observaciones

- **#2** es de esta auditoría. Cierra la causa del rojo en `main` y no toca código de producto.
- **#1** es trabajo humano. Se le dejó un comentario con el diagnóstico de lint que le afecta (dos hallazgos en `tools/`: `capture_baseline_2026.py:21 F401` y `generate_glossary_docs.py:13 E402`), sin modificarlo: la corrección corresponde a quien lo redactó.
- No hay PRs cerrados ni fusionados en el historial.
