---
name: planos-taller-vectoriales
description: >-
  Generación de planos de taller vectoriales A3 en PDF directamente desde geometría BREP de modelos .ifc, incluyendo extracción de perforaciones, vistas ortográficas, isométrico, detalles de placas acotados y tabla de materiales BOM.
---

# Generación de Planos de Taller Vectoriales A3 desde IFC

Usa esta habilidad cuando un proyecto no cuente con planos de taller para ciertos ensamblajes del `.ifc` (tubos, vigas, tensores, pasadores, platinas o estructuras de transición) y deban emitirse planchas listas para fabricación y compra.

## Principios Técnicos

1. **Clasificación determinística con cierre al 100%:**
   - Asigna un ensamblaje (`Marca`) único a cada pieza sin marca mediante proximidad espacial 3D (`distancia entre cajas envolventes <= 5 mm`) alrededor de los miembros principales (columnas, vigas, tensores, diagonales).
   - Separa variantes cuando cambie el patrón de perforaciones (por ejemplo, columna de esquina con 3 caras perforadas vs. columnas interiores con 4 caras perforadas).
   - Verifica `piezas_asignadas == piezas_objetivo` sin duplicados ni piezas huérfanas antes de dibujar.

2. **Extracción exacta desde la malla BREP:**
   - **Aristas vivas (feature edges):** suelda vértices coincidentes (`±0,1 mm`) y conserva únicamente aristas de borde o aristas entre triángulos con ángulo diedro `> 28°`. Esto dibuja contornos, alas, almas y bordes de agujeros sin líneas de teselado sobre cilindros.
   - **Detección de perforaciones:** agrupa triángulos coplanares de caras principales, extrae bucles cerrados interiores y mide centro `(u, v)` y diámetro `Ø` en milímetros.
   - **Orientación de vistas:** alinea cada ensamblaje con su eje longitudinal horizontal en la plancha. Para placas sueltas, orienta el plano de cara completa paralelo al Alzado para mostrar el contorno real (incluidos destajes) y perforaciones de frente.

3. **Composición de Plancha A3 Apaisada (`420 × 297 mm`):**
   - Marco exterior doble con cuadrícula `1–6` × `A–D` y cajetín técnico a la derecha (notas de tolerancia, soldadura AWS D1.1, revisión, escala y código de plano).
   - **Vistas ortográficas:** Planta / Vista Superior y Alzado con líneas de centro y cotas generales en mm.
   - **Vista Isométrica 3D:** sombreado limpio con etiquetas de posición (`P-xxx`) sin cruce de flechas y distintivo `MARCA | Can. N`.
   - **Detalle de placas perforadas:** escala ampliada con ejes de agujeros, diámetro `Ø` y cotas acumuladas desde borde.
   - **Tabla de Materiales (BOM):** `Posición | Can | Material/Perfil | Corte (mm) | P. Un | P. Tot | P. x Marca`, área de pintura (`m²`), peso neto, soldadura (`3%` en ensamblajes) y peso total.

4. **Control Visual Obligatorio:**
   - Convierte cada hoja del PDF compilado a PNG con `PyMuPDF` (`fitz`, ≥ 130 dpi) e inspecciona visualmente que no existan títulos cortados, solapes de cotas o etiquetas pisando el cajetín.
