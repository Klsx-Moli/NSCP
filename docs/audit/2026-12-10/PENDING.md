# PENDING — NSCP (2026-12-10)

| # | Pendiente | Bloqueo |
|---|---|---|
| P-01 | Revisar y fusionar PR #2 (deja `main` verde) | Revisión humana |
| P-02 | Corregir los 2 hallazgos de lint de PR #1 | Requiere editar la rama de trabajo humano |
| P-03 | Decidir sobre `research/multiengine` (34 commits, sin PR) | Decisión del propietario |
| P-04 | Añadir job de lint que impida la recaída | Depende de P-01 |
| P-05 | Activar alertas de dependencias | Cambia configuración del repositorio |

## Incógnitas

| # | Incógnita | Qué la resolvería |
|---|---|---|
| Q-01 | Por qué la recolección difiere en 337 casos entre las dos invocaciones | Comparar `pytest --collect-only -q` en ambos modos |
