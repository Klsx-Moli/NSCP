# REPO_REPORT — NSCP (2026-12-10)

**Rama base:** `main`, último commit `2026-11-15`. CI en `main`: **rojo** (run `43741943593`, workflow `CI`); `Deploy web demo to GitHub Pages` también rojo (run `43741943634`).

## Línea base medida

| Comprobación | Comando | Resultado |
|---|---|---|
| Suite completa | `QT_QPA_PLATFORM=offscreen pytest tests/` | 471 pasan, **1 falla** |
| La misma con `PYTHONPATH=src` | `PYTHONPATH=src QT_QPA_PLATFORM=offscreen pytest tests/` | 808 pasan |
| Ruff | `ruff check .` | 17 hallazgos |

## Causas raíz

1. **La suite no arranca igual según el `PYTHONPATH`.** Con el paquete instalado se recogen 472 casos; con `PYTHONPATH=src` se recogen 809. El paso de CI instalaba una cosa y ejecutaba otra, así que la mitad de la suite nunca corría en el pipeline. Ese es el motivo real de que `main` esté rojo: no un fallo de producto, sino una invocación incompleta.
2. **Fuente de Windows incrustada en una prueba.** Un caso de renderizado dependía de `Segoe UI`; sin esa fuente instalada, falla en Linux.
3. **Lint con 17 hallazgos** en `main`, incluidos imports sin usar y errores de orden de importación que rompen `E402`.

## Cambio propuesto (PR #2, borrador)

Rama `agent/Klsx-Moli/NSCP/20261210/fase0-baseline`, 1 commit, 12 ficheros, +105/-35:

- Tipografía portable en las pruebas de renderizado: la prueba pasa con la fuente que exista, y falla con un mensaje que dice qué falta.
- CI unificado en Linux 3.10–3.12 y Windows, con el `PYTHONPATH` correcto para que la suite completa se ejecute.
- Lint a cero en el alcance del PR.

## Estado de ramas

Ver `BRANCH_MAP.md`. `feature/context-compactor` (53 adelante) es trabajo humano con PR #1 abierto; `research/multiengine` (34 adelante, 2026-11-28) no tiene PR.

## Resumen ejecutivo

`main` está rojo por una invocación de pruebas incompleta, no por un defecto de producto: la mitad de la suite no se ejecutaba en CI. El PR #2 corrige la invocación, hace portable la prueba dependiente de fuente y deja el lint a cero en su alcance. Riesgo GREEN: toca pruebas y CI, no código de producto. Siguiente acción: revisar el PR #2 y, después, decidir sobre `research/multiengine`, que lleva dos semanas sin PR.

## Verificación en CI de esta rama

| Workflow | Run | Resultado |
|---|---|---|
| CI | `48436655617` | **success** |

Medido el 2026-12-10 sobre `agent/Klsx-Moli/NSCP/20261210/fase0-baseline`. No es una promesa: es el resultado del pipeline del repositorio sobre estos commits.
