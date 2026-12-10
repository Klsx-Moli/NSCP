# BRANCH_MAP — NSCP (2026-12-10)

`main` = `2026-11-15`. Cuatro ramas remotas.

| Rama | Adelante | Atrás | PR | Lectura |
|---|---|---|---|---|
| `feature/context-compactor` | 53 | 0 | #1 (abierto, no borrador) | Trabajo humano en revisión: compactor de contexto para Hermes. `main` es ancestro |
| `research/multiengine` | 34 | 0 | — | Investigación de motores múltiples, 2026-11-28, sin PR. Última actividad hace 12 días |
| `agent/Klsx-Moli/NSCP/20261210/fase0-baseline` | 1 | 0 | #2 (borrador) | Auditoría de esta sesión |

## Riesgo de reconciliación

`feature/context-compactor` y `research/multiengine` son **lineales sobre main** (0 atrás), así que no hay conflicto de historia: el orden de integración es libre. Lo relevante es que ninguna de las dos pasa por CI verde en su forma actual, así que integrarlas antes de que `main` esté verde propaga el rojo.

Orden recomendado: PR #2 (deja `main` verde) → PR #1 (humano) → `research/multiengine`, decidiendo antes si se convierte en PR o se archiva.

## Sin acción

- Ninguna rama es candidata a borrado.
- No hay ramas contenidas en `main` distintas de la propia `main`.
