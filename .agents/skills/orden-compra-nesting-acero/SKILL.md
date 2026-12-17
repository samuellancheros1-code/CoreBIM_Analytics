---
name: orden-compra-nesting-acero
description: >-
  Optimización real de corte de acero 1D (barras 6 m / 12 m) y 2D (láminas completas) a partir de listados BOM, generación de hoja de pedido comercial con autofiltro, pernería complementaria y validación de cero errores en Excel.
---

# Optimización de Corte (Nesting 1D/2D) y Orden de Compra de Acero

Usa esta habilidad cuando necesites transformar un listado de piezas por posición (`.xlsx` o `.json`) en una **Orden de Compra comercial** indicando cuántas barras completas y láminas enteras pedir, junto con pernería, tuercas y aporte de soldadura.

## Herramienta CLI Asociada

- Script reutilizable en el repo: `tools/bim_fabrication/nesting_oc_excel.py`.
- Ejecución:
  ```bash
  python tools/bim_fabrication/nesting_oc_excel.py \
    --bom-xlsx Materiales.xlsx \
    --sheet "análisis de materiales" \
    --out-xlsx Resumen_Pedido_OC.xlsx \
    --tube-len 6000 \
    --beam-len 12000
  ```

## Criterios de Ingeniería y Compras

1. **Nesting 1D (First-Fit Decreasing con kerf de sierra de `5 mm`):**
   - **Tubos estructurales (`T-R`), ángulos (`ANG`) y varillas (`VAR`):** optimizar por defecto en largo comercial de **6.000 mm**.
   - **Vigas laminadas (`IPE`, `HEA`):** optimizar en **12.000 mm** cuando existan cortes mayores a `6.000 mm` o mejor aprovechamiento; usar **6.000 mm** para vigas cortas de poca longitud total si el proveedor suministra tramos de 6 m.
   - Si algún perfil tubular corto supera la mitad de la barra de 6 m (ej. columnas de `3.100 mm`), señalar en nota el ahorro potencial de pedir barras de 12 m (2 cortes por barra).

2. **Nesting 2D de Láminas Completas (Shelf Packing):**
   - Aplicar recorte perimetral de seguridad (`15 mm` por borde) y separación entre piezas (`10 mm`).
   - Evaluar formatos comerciales estándar: `2.440 × 1.220 mm`, `3.000 × 1.500 mm` y `6.000 × 1.500 mm`.
   - Elegir automáticamente el formato mínimo sin piezas fuera de medida (`oversized == 0`) y documentar formatos alternativos cuando ayuden a optimizar retales (ej. lámina `6.000 × 1.500 mm` obligatoria para tiras de `3.300 mm`).

3. **Pernería, Tuercas y Consumibles Complementarios:**
   - Contabilizar aparte de los aceros laminados: tuercas hexagonales pesadas + arandelas endurecidas por cada anclaje o espárrago pasante, pernos estructurales ASTM A325 según pares reales de perforaciones y soldadura (`E7018 / E71T-1`) equivalente al `3%` del peso de ensamblajes soldados.

4. **Validación Obligatoria en Excel:**
   - Al generar libros con fórmulas (`SUMIFS`, `SUMPRODUCT`, `ROUND`), abrir y recalcular en Excel (o verificar valores cacheados), comprobar **0 errores** (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#N/A`) e inspeccionar una exportación PDF/PNG para verificar anchos de columna y legibilidad.
