---
name: revision-calculos-estructura
description: >-
  Agente de revisión de cálculos de estructuras de acero existentes o reutilizadas (p. ej. una bodega
  desmontada que se rearma con otro uso). Define cargas con NSR-10 Título B, verifica miembros con NSR-10
  Título F.2 / AISC 360-10 LRFD (tensión, compresión, flexión, cortante, interacción, deflexión) y
  conexiones (soldaduras de filete y penetración, pernos), da ratio demanda/capacidad por pieza y señala
  dónde hace falta refuerzo. Lee la tabla del levantamiento o el IFC que sale del dibujo. Úsalo después de
  `analisis-dibujo-autocad`. Los resultados los revisa y firma un ingeniero civil con matrícula.
---

# Revisión de cálculos de estructura de acero

Herramienta: `tools/estructural/revision_acero.py` (correr con `py` desde la raíz del repo).
Autoverificación: `py tools/estructural/test_revision_acero.py` imprime `OK` (compara con ejemplos AISC
E.1A, F.1-1A, tabla 3-2, tabla 7-1 y cálculos a mano de soldadura y combinaciones).

**Regla de oro:** el agente prepara y verifica; no aprueba. Todo reporte dice "preliminar, para revisión y
firma del ingeniero responsable". Nunca presentar un ratio como definitivo sin esa revisión.

## Qué hace y qué no
| Hace | No hace (se marca o va por fuera) |
|---|---|
| Combinaciones NSR-10 B.2.4-1 a 7 con L sin reducir (reunión pública, B.2.4.2.2) | Sismo dinámico (espectro NSR-10): viene de SAP2000/ETABS/RFEM en modo directo. Pórticos con cargas estáticas y P-Delta: `analisis_portico.py` (paso 5) |
| Propiedades de sección desde dimensiones (I, C, RHS, CHS, L, barra) | Radios de acuerdo (da A, I, Z 1–2 % menores: conservador) |
| Tensión D2, compresión E3, flexión F2/F3/F6/F7/F8/F11, cortante G2/G4/G5, interacción H1-1 | Secciones esbeltas E7, flexo-torsión E4 (C), ángulos E5/F10, almas no compactas F4/F5: queda `REVISAR` |
| Deflexión de servicio en vigas simples (L/240 cubierta, L/360 graderías, configurable) | Perfiles formados en frío (F.4 / AISI S100): se detectan y quedan `REVISAR` |
| Filete J2.4 (tamaño mínimo/máximo, metal base J4.2), CJP, pernos J3 (cortante, tensión combinada, aplastamiento) | Bloque de cortante, placas base, anclajes, cimentación |

## Flujo
1. **Levantamiento → dibujo.** Con la skill `analisis-dibujo-autocad` se dibuja la estructura reorganizada
   en DXF 3D con capas `S-<TIPO>-<PERFIL>-<GRADO>` y se pasa a IFC con `tools/autocad/dxf_a_ifc.py`.
   Si solo hay tabla de levantamiento (Excel de planta), se salta el IFC y se llena `miembros.csv` directo.
2. **Tabla de miembros.** `py tools/estructural/revision_acero.py desde-ifc modelo.ifc miembros.csv` (sale con
   id, tipo, perfil, grado, longitud y la fuente del IFC) o `plantilla <carpeta>` para ver el formato.
   Completar por pieza: `Kx, Ky, Lx_mm, Ly_mm` (longitudes no arriostradas), `Lb_mm, Cb` (pandeo lateral),
   `An_mm2, U` (área neta en uniones apernadas). Perfiles: catálogo `tools/autocad/perfiles_acero.json` o
   nombre paramétrico (`I300X150X7.1X10.7`, `HSS100X100X4`, `C160X60X4X4`, `L76X76X6`, `TR114X4`, `RD16`).
3. **Grado del acero existente.** Si el levantamiento no lo trae, la herramienta supone A36 (Fy 250 MPa) y lo
   marca. Para acero reutilizado sin certificado, pedir ensayos de tracción de cupones y soldabilidad
   (carbono equivalente) antes de firmar; anotar el Fy real en `grado` o en `materiales` de `proyecto.json`.
4. **Cargas (`proyecto.json`, kPa por zona y caso D, L, Lr, W, E).** Valores de NSR-10 Título B verificados:
   - Coliseos y estadios (tabla B.4.2.1-1): graderías 5.0 kN/m², escaleras 5.0; reunión con silletería fija
     3.0, móvil 5.0; escenarios 7.5; gimnasios 5.0.
   - Cubiertas (tabla B.4.2.1-2), estructura metálica sin acceso: pendiente > 15° 0.35 kN/m²; ≤ 15° 0.50.
   - Barandas en coliseos: 2.5 kN/m horizontal en la parte superior, con prueba de carga (B.4.2.2).
   - Muertas (B.3): peso de teja, correas, instalaciones, cielo; el peso propio de vigas y correas lo suma la
     herramienta. Viento (B.6) y sismo (Título A) los calcula el ingeniero; un coliseo es grupo de uso de
     ocupación especial (más de 200 personas reunidas): confirmar grupo y coeficiente de importancia en A.2.5.
   Fuente: NSR-10 Título B, PDF oficial publicado por el IDRD
   (https://www.idrd.gov.co/sites/default/files/documentos/Construcciones/2titulo-b-nsr-100.pdf).
5. **Sin programa de análisis externo:** el pórtico se puede resolver aquí mismo. `py tools/estructural/
   ifc_a_modelo.py modelo.ifc modelo.json` arma el modelo de barras desde el IFC (ejes, nudos compartidos,
   apoyos abajo, riostras y correas articuladas; revisar todo eso), se le ponen cargas por caso y
   `py tools/estructural/analisis_portico.py analizar modelo.json --out <carpeta> [--pdelta]` lo analiza con
   PyNite y pasa cada barra por esta misma revisión. Lo mismo, con visor, en la pestaña **Estructural** de la
   app (`iniciar_estructural.bat`). No cubre sismo dinámico (espectro): para eso, fuerzas de SAP2000/ETABS en
   modo directo.
6. **Fuerzas por pieza (una de dos, por fila):**
   - *Modo directo* (pórticos, columnas, riostras): `Pu_kN` (+compresión, −tensión), `Mux_kNm`, `Muy_kNm`,
     `Vu_kN` = envolvente mayorada del programa de análisis, con efectos de 2.º orden incluidos.
   - *Modo simple* (correas, vigas secundarias simplemente apoyadas): `zona` + `ancho_trib_m`, o `w<caso>_kNm`
     y `P<caso>_kN`. W con su signo (succión negativa); si hay presión y succión, una fila por cada una.
7. **Conexiones (`conexiones.csv`).** Una fila por unión crítica: `filete` (w_mm, L_mm, t_mm del metal base más
   delgado, FEXX por defecto E70 = 482 MPa, Ru_kN), `cjp` (t_mm, L_mm, Ru_kN) o `pernos` (grado A307/A325N/
   A325X/A490N/A490X, d_mm, n, planos, t_mm, lc_mm, Vu_kN, Tu_kN). En la estructura desmontada, revisar
   sobre todo las uniones nuevas del rearmado y las soldaduras cortadas/rehechas; medir tamaño real de filetes.
8. **Revisar.** `py tools/estructural/revision_acero.py revisar miembros.csv --conexiones conexiones.csv
   --proyecto proyecto.json --out <carpeta del proyecto>/revision`. Sale `ratios_miembros.csv`,
   `ratios_conexiones.csv` y `resumen.txt` (10 peores). Estados: `CUMPLE` (ratio ≤ 1.0 sin alertas),
   `REVISAR` (alerta de alcance: revisar a mano), `NO CUMPLE` (ratio > 1.0, con sugerencia de refuerzo),
   `SIN CARGAS`. Las filas con error se listan aparte; no se pierden.
9. **Refuerzos.** Para cada `NO CUMPLE`, proponer la opción más simple según el modo que gobierna: arriostrar
   (reduce KL/r o Lb), platinas en alas o alma, apoyo intermedio, o cambio de sección; recalcular la pieza con
   la propuesta (perfil equivalente o Lb nuevo) y dejar ambas filas, antes y después.
10. **Informe a Samuel.** En el chat, corto y en español: cuántas piezas cumplen, las que no y por qué, refuerzos
   propuestos y supuestos (grado, cargas, longitudes efectivas). Cada dato con su fuente (fila, archivo, cota).
   Informe final en PDF en la carpeta del proyecto, marcado como preliminar para firma del ingeniero.

## Referencias
- NSR-10 Título B (cargas, combinaciones), Título A (sismo, grupo de uso), Título F.2 (acero, = AISC 360-10)
  y F.4 (formados en frío). AWS D1.1 para inspección y reparación de soldaduras existentes.
- Libro de diseño mecánico que use Samuel: pendiente de que diga cuál es; cuando lo comparta, anotar aquí
  título/edición y qué capítulos se usan (p. ej. uniones soldadas y apernadas, fatiga), sin copiar su texto.

## Reglas
- Levantamientos, IFC, planos, Excel y reportes de clientes viven en la carpeta del proyecto, nunca en el repo.
- No cambiar factores de NSR-10 en el código sin fuente; si el ingeniero decide otro criterio, va en
  `proyecto.json` del proyecto y se cita en el informe.
- Una persona (ingeniero responsable) revisa y firma todo resultado antes de usarlo.
