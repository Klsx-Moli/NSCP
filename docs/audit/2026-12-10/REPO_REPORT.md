# REPO_REPORT — NSCP (2026-12-10)

**Rama base:** `main` en `4d74f6b`. **CI en `main`: rojo** desde el 2026-11-15 (run `43741943593`, workflow `CI`); `Deploy web demo to GitHub Pages` también rojo (run `43741943634`).

## Causa real del rojo, leída del log

El paso `Lint (ruff — errors + warnings, ignore line-length)` falla con **17 hallazgos**:

```
ruff check src/ tests/ --select E,F,W --ignore E501
Found 17 errors.
##[error]Process completed with exit code 1.
```

Como los pasos de un job son secuenciales, **las pruebas no llegan a ejecutarse**: el pipeline muere en el lint. El `ci.yml` del repositorio afirma en su cabecera "No merge without green CI"; esa frase llevaba un mes siendo falsa.

## Línea base medida (Linux, Python 3.12, PySide6 de `requirements.txt`)

| Comprobación | Antes | Después |
|---|---|---|
| `QT_QPA_PLATFORM=offscreen pytest tests/` | 471 pasan, **1 falla** | **472 pasan**, 10 subtests |
| `ruff check src/ tests/ --select E,F,W --ignore E501` | **17 errores** | **All checks passed** |
| Job de humo Windows | no existe | 119 pasan |

## Causas raíz

1. **Prueba de tipografía dependiente de una fuente de Windows.** `test_typography_family_is_declared_and_available` exigía que `Segoe UI Variable Text` estuviera instalada: en Linux nunca lo está. Ahora valida la pila declarada — en Windows la primaria debe existir de verdad; en otras plataformas basta con que resuelva uno de los fallbacks enumerados.
2. **Los tokens de diseño no declaraban fallbacks fuera de Windows.** La pila terminaba en `sans-serif` genérico, así que en Linux/macOS el render dependía del fallback implícito de Qt. Se añaden `Helvetica Neue`, `Ubuntu`, `DejaVu Sans` (texto) y `Menlo`, `DejaVu Sans Mono` (mono).
3. **Deuda de lint acumulada**, con un defecto real escondido entre el ruido: `i18n.py` declaraba **dos veces** la clave `'mode.advanced.title'`. La segunda entrada sobrescribía en silencio a la primera. No era un import sin usar: era un valor que nunca se mostraba.

## Cambio propuesto (PR #2, borrador)

Rama `agent/Klsx-Moli/NSCP/20261210/fase0-baseline`, 12 ficheros, +105/-35, un commit. No toca lógica de negocio.

## Estado de ramas

Ver `BRANCH_MAP.md`. `feature/context-compactor` (53 adelante) es trabajo humano con PR #1 abierto; `research/multiengine` (34 adelante, 2026-11-28) no tiene PR.

## Verificación en CI de esta rama

| Workflow | Run | Resultado |
|---|---|---|
| CI | `48436655617` | **success** |

Medido el 2026-12-10 sobre `agent/Klsx-Moli/NSCP/20261210/fase0-baseline`. No es una promesa: es el resultado del pipeline del repositorio sobre estos commits.

## Resumen ejecutivo

`main` está rojo desde el 2026-11-15 porque el paso de lint falla y, al ser secuencial, impide que las pruebas se ejecuten. Entre los 17 hallazgos había un defecto real: una clave de traducción declarada dos veces, cuya segunda entrada sobrescribía a la primera. El PR #2 limpia el lint, hace portable la prueba de tipografía y añade un job de humo en Windows; CI queda verde en la rama (run `48436655617`). Riesgo GREEN. Siguiente acción: revisar el PR #2 y, después, decidir sobre `research/multiengine`, que lleva doce días sin PR.
