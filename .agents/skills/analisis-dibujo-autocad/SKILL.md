---
name: analisis-dibujo-autocad
description: >-
  Agente de análisis de planos y dibujo con AutoCAD. Lee planos DWG/DXF/PDF de una estructura existente,
  extrae materiales, perfiles, medidas, cotas, longitudes y áreas por capa, y dibuja o corrige planos
  (DXF/DWG o en vivo en el AutoCAD abierto). Úsalo para levantar información de una estructura antes de
  revisar cálculos (diseño mecánico, NSR-10 Título F/J, AWS D1.1) o para producir dibujos de apoyo.
---

# Análisis y dibujo de planos con AutoCAD

Herramienta única: `tools/autocad/acad_bridge.py` (correr desde la raíz del repo con `py`).
Requisitos: AutoCAD completo (no LT; se usa `accoreconsole.exe`), Python con `ezdxf`, `matplotlib`,
`pywin32` y `PyMuPDF`. Autoverificación: `py tools/autocad/test_acad_bridge.py` debe imprimir `OK`.

## Puente elegido y por qué
| Camino | Para qué | Por qué |
|---|---|---|
| `ezdxf` sobre DXF | leer, medir, extraer, dibujar | determinista, sin GUI, no depende de que AutoCAD esté abierto |
| AutoCAD Core Console | DWG ↔ DXF, correr `.scr` sobre un DWG | es el propio AutoCAD sin ventana: conversión fiel del DWG |
| COM (`win32com`) | mandar un `.scr` al dibujo abierto (`vivo`) | dibujo en vivo cuando Samuel quiere verlo en su pantalla |
No se usan servidores MCP de AutoCAD de terceros: no están verificados en AutoCAD 2027 y ejecutan
código externo sobre los planos.

## Comandos
```
py tools/autocad/acad_bridge.py analizar  plano.dwg --out <carpeta>   # resumen.json, capas.csv, cotas.csv, textos.csv
py tools/autocad/acad_bridge.py render    plano.dwg salida.png         # o .pdf, para revisar visualmente
py tools/autocad/acad_bridge.py pdf       plano.pdf --out <carpeta>   # textos con posición + PNG por hoja
py tools/autocad/acad_bridge.py convertir plano.dwg plano.dxf          # o .dxf -> .dwg
py tools/autocad/acad_bridge.py dibujar   spec.json salida.dwg         # ver ejemplo_portico.json
py tools/autocad/acad_bridge.py script    plano.dwg cmds.scr --salida out.dwg
py tools/autocad/acad_bridge.py vivo      cmds.scr                     # AutoCAD abierto
```

## Flujo para revisar una estructura existente
1. **Copiar, no tocar:** trabajar sobre una copia del plano del cliente, en la carpeta del proyecto
   (fuera del repo). Nunca guardar sobre el original.
2. **Analizar:** `analizar` cada DWG. Leer primero `resumen.json`: unidades (`$INSUNITS` y `factor_a_mm`),
   extensión, capas. Si las unidades salen "sin unidad", confirmarlas con una cota conocida antes de medir.
3. **Materiales:** `textos.csv` con `posible_material = True` (perfiles W/HEA/IPE/UPN/HSS/L, platinas,
   varillas, grados A36/A572/A500/A325, f'c, Ø). Confirmar cada llamada en el render; el filtro es una
   ayuda, no la verdad.
4. **Medidas y dimensiones:** `cotas.csv` (valor medido por AutoCAD vs texto forzado: si el texto no es `<>`
   y difiere de la medida, reportarlo como cota sobrescrita). `capas.csv` da longitudes totales y áreas
   cerradas por capa; `diametros_circulos` da agujeros/pernos.
5. **PDF:** si solo hay PDF, `pdf` extrae los textos. Si sale 0 palabras (texto SHX convertido en
   geometría), importar el PDF en AutoCAD (`_PDFIMPORT` con reconocimiento SHX, vía `script` o `vivo`),
   guardar DWG y volver al paso 2.
6. **Tabla para el cálculo:** armar un Excel por elemento: `Elemento | Perfil/material | Grado | Longitud
   (mm) | Cota fuente | Capa/hoja | Observación`. Cada dato con su fuente (archivo, capa, coordenada o cota).
   Ese Excel es la entrada de la revisión de cálculos con el libro de diseño mecánico.
7. **Revisión visual:** `render` a PNG y mirarlo antes de reportar.

## Dibujar
- Desde datos: escribir un JSON como `tools/autocad/ejemplo_portico.json` (capas, línea, polilínea,
  rectángulo, círculo, arco, texto, cota) y `dibujar` a `.dwg`. Unidades mm.
- En vivo: escribir un `.scr` (un comando por línea, prefijo `_.`) y `vivo`. Avisar a Samuel antes,
  porque dibuja en el plano que tiene abierto; guardar con otro nombre.
- Planos de taller desde IFC: usar la skill `planos-taller-vectoriales`; auditoría IFC vs planos/BOM:
  `ifc-bom-auditoria`; compra y corte: `orden-compra-nesting-acero`.

## Pasar el dibujo a 3D / IFC (sin Revit)
`tools/autocad/dxf_a_ifc.py` convierte un DXF 3D alámbrico en un IFC4 con perfiles paramétricos,
materiales (IfcMaterialProfileSet), marcas y placas con agujeros. El IFC entra directo a
`ifc-bom-auditoria`, `planos-taller-vectoriales` y `orden-compra-nesting-acero`.
- Dibujar en mm, en 3D real: cada **LINE** es el eje (centroide) de un perfil en la capa
  `S-<TIPO>-<PERFIL>-<GRADO>` (TIPO = COL, VIGA, RIO, COR, MIE). Ej.: `S-VIGA-IPE300-A572`,
  `S-RIO-L76X76X6-A36`, `S-COR-C150X50X3X3-A1011`, `S-RIO-TR60X3-A500`. Sufijo `-R90` gira el perfil.
- Placas: **LWPOLYLINE cerrada** en `S-PL-<espesor>-<GRADO>`; los CIRCLE de esa capa dentro de la placa
  son agujeros. La placa se extruye hacia el lado de su normal (`elevation` = cara inferior).
- Perfiles con nombre comercial: `tools/autocad/perfiles_acero.json` (ampliarlo con la tabla del
  proveedor); los paramétricos (`I…`, `HSS…`, `L…`, `C…`, `TR…`, `RD…`) no necesitan catálogo.
- `py tools/autocad/dxf_a_ifc.py modelo.dxf modelo.ifc --proyecto "<nombre>"`; revisar la lista de capas
  ignoradas que imprime y abrir el IFC en un visor (Bonsai/BIM Vision) antes de usarlo.
- Autoverificación: `py tools/autocad/test_dxf_a_ifc.py` imprime `OK` (pesos HEA200/IPE300 y placa).
- Límites: no hace cortes/destajes ni uniones; las vigas quedan centradas en el eje dibujado (sin
  recorte contra columnas), así que el peso BREP de nudos se sobrestima un poco.

## Límites conocidos
- Longitud de polilíneas ignora arcos (bulges); entidades dentro de bloques no se suman por capa
  (se cuentan los bloques y sus atributos). Si un plano usa mucho bloque, explotar una copia con `script`.
- Solo espacio modelo; presentaciones (layouts) no se analizan.

## Reglas
- Planos, PDF, Excel y resultados de clientes nunca entran al repo (ver `AGENTS.md`).
- Una persona revisa todo lo que produce el agente antes de usarlo en un cálculo.
