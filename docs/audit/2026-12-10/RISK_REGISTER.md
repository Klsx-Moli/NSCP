# RISK_REGISTER — NSCP (2026-12-10)

## ORANGE

**RN-01 · CI rojo desde el 2026-11-15, y el rojo oculta el verde.** El paso de lint falla con 17 hallazgos (run `43741943593`) y, al ser secuencial, las pruebas nunca se ejecutan. Un `main` rojo no distingue entre "el producto se rompió" y "el instrumento se rompió": aquí era lo segundo, pero nadie podía saberlo desde el badge.

## YELLOW

**RN-02 · Clave de traducción duplicada.** `i18n.py` declaraba `'mode.advanced.title'` dos veces; la segunda sobrescribía a la primera en silencio. Un diccionario con claves repetidas no avisa: el valor anterior simplemente desaparece. Corregido en PR #2.

**RN-03 · La pila tipográfica solo era válida en Windows.** Terminaba en `sans-serif` genérico, de modo que Linux y macOS dependían del fallback implícito de Qt. Corregido con fallbacks explícitos.

**RN-04 · `research/multiengine` sin PR desde el 2026-11-28.** 34 commits sin revisión. Decisión pendiente: PR o archivo.

**RN-05 · Un solo sistema operativo en CI.** Hasta este PR, `main` se probaba solo en `ubuntu-latest` con Python 3.11. El PR añade 3.10–3.12 y un job de humo en Windows (subconjunto determinista, no la suite completa).

## GREEN

**RN-06 · Prueba de tipografía dependiente de `Segoe UI Variable Text`.** Falla en cualquier Linux. Corregido con validación por plataforma.

**RN-07 · Alertas de dependencias desactivadas.** `vulnerability-alerts` respondió desactivado. Requiere autorización para cambiarlo.
