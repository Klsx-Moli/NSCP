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
| Q-01 | Por qué el workflow `Deploy web demo to GitHub Pages` (run `43741943634`) también está rojo: no se ha diagnosticado, solo se ha visto el estado | `gh run view 43741943634 -R Klxs-Moli/NSCP --log-failed` |
| Q-02 | Qué queda fuera del perfil de lint actual (`--select E,F,W --ignore E501`): bugbear, bandit, imports y demás familias no se aplican | Añadir perfiles al `pyproject.toml` y medir cuántos hallazgos aparecen |
