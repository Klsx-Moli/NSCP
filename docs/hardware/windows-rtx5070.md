# Perfil de referencia para ejecución local en Windows 11

14 de diciembre de 2026 · Inventario documental para planificación y pruebas.

| Componente | Referencia |
| --- | --- |
| Procesador | Intel Core i5-14400F, 2,50 GHz de base en núcleos P, 10 núcleos y 16 hilos |
| Memoria | 32 GB DDR4 |
| Gráfica | NVIDIA GeForce RTX 5070 de 12 GB GDDR7 |
| Placa | MSI PRO H610M-E DDR4 |

El perfil procede de capturas de Windows y confirmación del equipo. Las especificaciones nominales no son mediciones. Este perfil no establece requisitos mínimos ni cambia la configuración.

## Validación antes de usar aceleración local

1. Comprobar controlador y VRAM libre con `nvidia-smi`. Verificar que el backend instalado detecta y usa la GPU mediante una tarea real.
2. Para modelos locales, presupuestar pesos, caché de contexto y buffers dentro de la VRAM disponible. Registrar modelo, cuantización, contexto, latencia y memoria máxima.
3. Identificar por separado cualquier ejecución en CPU. No extrapolar tiempos de otras máquinas ni dar por probado CUDA.

Quedan sin medir el almacenamiento, la configuración de los módulos RAM, las temperaturas y el rendimiento sostenido.

[CPU](https://www.intel.com/content/www/us/en/products/sku/236777/intel-core-i5-processor-14400f-20m-cache-up-to-4-70-ghz/specifications.html) · [GPU](https://www.nvidia.com/es-es/geforce/graphics-cards/50-series/rtx-5070-family/) · [Placa](https://www.msi.com/Motherboard/PRO-H610M-E-DDR4/Specification)
