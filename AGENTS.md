# Reglas del Proyecto — CoreBIM Analytics & Herramientas BIM/Acero

Este repositorio contiene **únicamente herramientas genéricas, aplicación web y habilidades reutilizables** para flujos de ingeniería BIM, presupuestos 5D, planos de taller y optimización de compra de acero.

## 1. Privacidad y Seguridad (Obligatorio)

- **Nunca subir archivos ni datos de clientes o proyectos privados** al repositorio:
  - Modelos `.ifc` de proyectos reales, planos PDF de taller o montaje, listados BOM o cotizaciones `.xlsx`/`.xls`, cartas `.docx`, NITs, direcciones, precios reales de contratos o rutas locales de usuario.
- Toda carpeta de entregas o insumos de obra debe permanecer fuera del repositorio (o en carpetas ignoradas por `.gitignore` como `entregables*/` y `proyectos_privados/`).
- No incluir nombres de empresas clientes, proveedores ni contratistas dentro de skills, scripts o documentación pública del repo.

## 2. Desarrollo Local de la Aplicación Web

- **Servidor de desarrollo:** `npm run dev` (Vite en `http://localhost:3000`, `--host=0.0.0.0`)
- **Verificación de tipos:** `npm run lint` (`tsc --noEmit`)
- **Compilación de producción:** `npm run build`

## 3. Estándares Técnicos para Flujos de Estructuras Metálicas (IFC / BOM / OC)

- **Unidades:** Trabajar toda cota geométrica y dimensión de corte en **milímetros (mm)** y pesos en **kilogramos (kg)** / toneladas (**t**), con áreas de pintura en **m²**.
- **Distinción estricta de pesos:**
  - **Peso neto geométrico (BREP):** calculado directamente sobre el sólido 3D del modelo `.ifc` (descuenta destajes, chaflanes y perforaciones).
  - **Peso nominal / bruto de corte:** calculado con área envolvente `L × W × t × 7,85` para láminas y `L × peso lineal` para perfiles y varillas (base de listas de taller).
  - **Aporte de soldadura:** considerar `3%` sobre ensamblajes soldados; `0%` en varillas, pernos y láminas sueltas.
- **Optimización de compra (Nesting 1D / 2D):**
  - Tubos estructurales, ángulos y varillas en barras comerciales de **6.000 mm** (kerf de corte mínimo `5 mm`).
  - Vigas laminadas en **12.000 mm** o **6.000 mm** según longitud máxima de corte requerida.
  - Láminas completas (`2.440×1.220`, `3.000×1.500` o `6.000×1.500 mm`) con tolerancia de margen de borde (`15 mm`) y separación entre piezas (`10 mm`).
- **Control de calidad visual:** Todo plano PDF generado o resumen Excel recalculado debe convertirse e inspeccionarse visualmente (verificando cero solapes de texto, cero errores `#REF!`/`#NAME?`/`#VALUE!` y cierre exacto de cantidades contra el IFC).
