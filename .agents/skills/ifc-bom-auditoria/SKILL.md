---
name: ifc-bom-auditoria
description: >-
  Cruce técnico 1 a 1 entre modelos estructurales .ifc (extración geométrica BREP y marcas) y planos de taller PDF o listas BOM Excel, con conciliación de tonelaje y renderizado visual 3D codificado por color.
---

# Auditoría Técnica y Cruce BOM desde Modelo IFC

Usa esta habilidad cuando necesites comparar un modelo estructural `.ifc` contra un paquete de planos de taller PDF o un presupuesto/Excel para detectar faltantes, elementos sin marca o diferencias de peso.

## Requisitos de Entorno

- Python 3.10+ con `ifcopenshell`, `numpy`, `matplotlib`, `openpyxl`, `PyMuPDF` (`fitz`).
- Herramienta CLI disponible en el repo: `tools/bim_fabrication/ifc_extract_bom.py`.

## Flujo de Trabajo

1. **Extracción desde el `.ifc` (geometría + metadatos):**
   - Ejecuta `python tools/bim_fabrication/ifc_extract_bom.py --ifc <ruta_modelo.ifc> --out bom_ifc.json`.
   - Extrae por elemento: `expressId`, `etype` (`IfcBeam`, `IfcColumn`, `IfcPlate`, `IfcMember`), marca de ensamblaje (`amark`), marca de posición (`pmark`), perfil, grado de material, volumen/peso BREP neto (`kg`), área superficial (`m²`) y dimensiones envolventes (`mm`).
   - Excluye sólidos no metálicos (hormigón, barandas vidriadas o elementos ajenos al alcance metálico) verificando clase IFC y densidad/material.

2. **Extracción de tablas BOM de los planos PDF recibidos:**
   - Lee cada plano de taller PDF con `fitz` (texto estructurado) o inspección visual cuando haya tablas escaneadas.
   - Registra para cada marca: cantidad (`Son:`), posiciones, perfiles, largo/ancho de corte (`mm`), peso unitario/total (`kg`), soldadura (`3%` en ensamblajes) y área de pintura (`m²`).
   - Cruza `PESO PLANO` impreso contra la geometría dibujada para detectar errores de copiado (por ejemplo, una viga larga rotulada con tabla de vigueta corta) o diferencias de cantidad (`Can.` en vista vs. `Son:` en tabla).

3. **Cruce 1 a 1 y Conciliación de Tonelaje:**
   - Clasifica los elementos del `.ifc` en:
     - **Cubiertos por planos recibidos**
     - **Con marca explícita sin plano de taller**
     - **Elementos estructurales sin código/marca asignada** (agrupar espacialmente por coordenadas y proximidad).
   - Compara pesos netos BREP contra pesos brutos de corte (`L × W × t × 7,85` o `L × kg/m`) teniendo presente que los destajes, chaflanes y perforaciones explican normalmente entre un `3%` y `8%` de diferencia entre peso bruto de compra y peso neto BREP.

4. **Renderizado Visual 3D Directo desde el `.ifc`:**
   - Proyecta las mallas BREP con `matplotlib` (`PolyCollection` con iluminación direccional y ordenamiento por profundidad Z), destacando en color sólido los conjuntos faltantes y atenuando en gris la estructura ya cubierta.
   - Apunta cada flecha de etiqueta exactamente al centroide de una pieza real del conjunto (nunca al centroide promedio de piezas dispersas en esquinas opuestas) e inspecciona visualmente las imágenes generadas para garantizar cero solapes.
