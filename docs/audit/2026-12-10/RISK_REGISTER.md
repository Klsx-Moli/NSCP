# RISK_REGISTER — NSCP (2026-12-10)

## ORANGE

**RN-01 · La suite de pruebas se recoge de dos formas distintas (corregido en PR #2).**
`pytest tests/` con el paquete instalado recoge 472 casos; con `PYTHONPATH=src`, 809. CI ejecutaba una invocación que no cubría la mitad de la suite. Evidencia: los dos comandos y sus recuentos. Mitigación: el PR #2 fija la invocación correcta en CI.

## YELLOW

**RN-02 · CI de `main` en rojo desde el 2026-11-15.** Runs `43741943593` (CI) y `43741943634` (Pages). Mientras siga así, cualquier PR se compara contra un estado rojo y pierde la señal.

**RN-03 · `research/multiengine` sin PR desde el 2026-11-28.** 34 commits sin revisión. Decisión pendiente: PR o archivo.

**RN-04 · Lint no aplicado como gate.** En `main` había 17 hallazgos; el PR #2 los deja a cero en su alcance, pero no hay job que impida la recaída fuera de ese alcance.

## GREEN

**RN-05 · Fuente `Segoe UI` en una prueba.** Falla en cualquier Linux sin esa fuente. Corregido en el PR #2 con resolvedor portable.

**RN-06 · Sin alertas de dependencias.** `vulnerability-alerts` desactivado. Requiere autorización para cambiarlo.
