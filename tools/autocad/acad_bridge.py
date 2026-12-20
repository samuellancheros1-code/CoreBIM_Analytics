"""Puente AutoCAD para el agente de analisis y dibujo de planos.

Tres caminos, todos con librerias ya instaladas (ezdxf, pywin32, PyMuPDF, matplotlib):
  1. ezdxf lee y escribe DXF (sin AutoCAD abierto): analizar, medir, dibujar.
  2. AutoCAD Core Console (accoreconsole.exe, sin ventana) convierte DWG <-> DXF y corre scripts .scr.
  3. COM (win32com) manda un .scr o comandos al AutoCAD que Samuel tiene abierto (dibujo en vivo).

Uso (desde la raiz del repo):
  py tools/autocad/acad_bridge.py analizar  plano.dwg|plano.dxf  --out carpeta_salida
  py tools/autocad/acad_bridge.py render    plano.dwg|plano.dxf  salida.png|salida.pdf
  py tools/autocad/acad_bridge.py convertir entrada.dwg salida.dxf   (o .dxf -> .dwg)
  py tools/autocad/acad_bridge.py dibujar   spec.json salida.dxf|salida.dwg
  py tools/autocad/acad_bridge.py script    archivo.dwg comandos.scr [--salida resultado.dwg]
  py tools/autocad/acad_bridge.py vivo      comandos.scr          (AutoCAD abierto, via COM)
  py tools/autocad/acad_bridge.py pdf       plano.pdf --out carpeta_salida
"""
import argparse
import csv
import glob
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

import ezdxf
from ezdxf import bbox

# $INSUNITS -> (nombre, factor a mm)
UNITS = {0: ("sin unidad", None), 1: ("pulgada", 25.4), 2: ("pie", 304.8), 4: ("mm", 1.0),
         5: ("cm", 10.0), 6: ("m", 1000.0)}
# Textos que suelen ser llamadas de material/perfil en planos de estructura metalica y concreto
MATERIAL_RE = re.compile(
    r"\b(W\d+\s*[xX]\s*\d+|HE[ABM]\s*\d+|IPE\s*\d+|UPN?\s*\d+|PHR|C\s*\d+\s*[xX]|L\s*\d+(\.\d+)?\s*[xX]|"
    r"HSS|PERFIL|TUBO|PLATINA|PL\s*\d|L[AÁ]MINA|ANGULO|ÁNGULO|VARILLA|#\s*\d|Ø\s*\d|%%[cC]\s*\d|"
    r"A\s?36|A\s?572|A\s?500|A\s?53|A\s?325|A\s?490|A\s?706|F'?C|CONCRETO|ACERO|GR\.?\s*\d+|E70)", re.I)


def find_accoreconsole():
    hits = sorted(glob.glob(r"C:\Program Files\Autodesk\AutoCAD 20*\accoreconsole.exe"))
    if not hits:
        sys.exit("No se encontro accoreconsole.exe (requiere AutoCAD completo, no LT).")
    return hits[-1]  # la version mas nueva


def run_script(dwg_in, scr_text, timeout=300):
    """Corre comandos .scr sobre un dibujo con AutoCAD Core Console (sin ventana)."""
    with tempfile.NamedTemporaryFile("w", suffix=".scr", delete=False, encoding="utf-8") as f:
        f.write("_.FILEDIA 0\n_.CMDDIA 0\n" + scr_text.rstrip("\n") + "\n_.QUIT _Y\n")
        scr = f.name
    try:
        r = subprocess.run([find_accoreconsole(), "/i", os.path.abspath(dwg_in), "/s", scr, "/l", "en-US"],
                           capture_output=True, timeout=timeout)
        # la consola escribe UTF-16 con nulos; se limpia para el log
        return r.stdout.decode("utf-16-le", "ignore") if b"\x00" in r.stdout else r.stdout.decode("utf-8", "ignore")
    finally:
        os.remove(scr)


def convertir(src, dst):
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    a, b = src.lower()[-4:], dst.lower()[-4:]
    if os.path.exists(dst):
        os.remove(dst)
    if a == ".dwg" and b == ".dxf":
        log = run_script(src, f'_.DXFOUT "{dst}" _V _2018 16\n')
    elif a == ".dxf" and b == ".dwg":
        log = run_script(src, f'_.SAVEAS _2018 "{dst}"\n')
    else:
        sys.exit("Conversion soportada: .dwg -> .dxf o .dxf -> .dwg")
    if not os.path.exists(dst):
        sys.exit(f"AutoCAD no genero {dst}. Log de la consola:\n{log[-2000:]}")
    return dst


def abrir(path):
    """Devuelve un documento ezdxf; un DWG se convierte primero a DXF temporal con AutoCAD."""
    if path.lower().endswith(".dwg"):
        tmp = os.path.join(tempfile.mkdtemp(), os.path.basename(path)[:-4] + ".dxf")
        path = convertir(path, tmp)
    return ezdxf.readfile(path)


def _len(e):
    t = e.dxftype()
    if t == "LINE":
        return (e.dxf.end - e.dxf.start).magnitude
    if t == "ARC":
        ang = (e.dxf.end_angle - e.dxf.start_angle) % 360
        return math.radians(ang) * e.dxf.radius
    if t == "CIRCLE":
        return 2 * math.pi * e.dxf.radius
    if t in ("LWPOLYLINE", "POLYLINE"):
        pts = [v[:2] for v in e.get_points("xy")] if t == "LWPOLYLINE" else [v.dxf.location[:2] for v in e.vertices]
        if e.is_closed and pts:
            pts = pts + [pts[0]]
        return sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))  # shortcut: ignora bulges (arcos en polilineas)
    return 0.0


def _area(e):
    if e.dxftype() == "CIRCLE":
        return math.pi * e.dxf.radius ** 2
    if e.dxftype() == "LWPOLYLINE" and e.closed:
        p = [v[:2] for v in e.get_points("xy")]
        return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(p, p[1:] + p[:1]))) / 2
    return 0.0


def analizar(path, out):
    doc = abrir(path)
    msp = doc.modelspace()
    os.makedirs(out, exist_ok=True)
    u_code = doc.header.get("$INSUNITS", 0)
    unidad, a_mm = UNITS.get(u_code, (f"codigo {u_code}", None))

    capas = defaultdict(lambda: {"entidades": 0, "longitud": 0.0, "area_cerrada": 0.0})
    tipos = defaultdict(int)
    textos, cotas, bloques, circulos = [], [], defaultdict(lambda: {"cantidad": 0, "atributos": []}), []
    for e in msp:
        t, capa = e.dxftype(), e.dxf.layer
        tipos[t] += 1
        c = capas[capa]
        c["entidades"] += 1
        c["longitud"] += _len(e)
        c["area_cerrada"] += _area(e)
        if t in ("TEXT", "MTEXT"):
            txt = e.plain_text() if t == "MTEXT" else e.dxf.text
            p = e.dxf.insert
            textos.append({"capa": capa, "texto": txt.strip(), "x": round(p.x, 3), "y": round(p.y, 3),
                           "posible_material": bool(MATERIAL_RE.search(txt))})
        elif t == "DIMENSION":
            try:
                med = e.get_measurement()
                med = med if isinstance(med, (int, float)) else med.magnitude
            except Exception:
                med = None
            cotas.append({"capa": capa, "medida": None if med is None else round(med, 3),
                          "texto": e.dxf.get("text", "") or "<>", "tipo": e.dimtype})
        elif t == "INSERT":
            b = bloques[e.dxf.name]
            b["cantidad"] += 1
            if e.attribs:
                b["atributos"].append({a.dxf.tag: a.dxf.text for a in e.attribs})
        elif t == "CIRCLE":
            circulos.append(round(2 * e.dxf.radius, 3))

    ext = bbox.extents(msp, fast=True)
    resumen = {
        "archivo": os.path.basename(path),
        "unidades": unidad, "factor_a_mm": a_mm,
        "extension": None if not ext.has_data else {
            "min": [round(ext.extmin.x, 3), round(ext.extmin.y, 3)],
            "max": [round(ext.extmax.x, 3), round(ext.extmax.y, 3)],
            "ancho": round(ext.size.x, 3), "alto": round(ext.size.y, 3)},
        "entidades_por_tipo": dict(sorted(tipos.items())),
        "capas": {k: {kk: round(vv, 3) if isinstance(vv, float) else vv for kk, vv in v.items()}
                  for k, v in sorted(capas.items())},
        "bloques": dict(bloques),
        "diametros_circulos": {str(d): circulos.count(d) for d in sorted(set(circulos))},
        "n_cotas": len(cotas), "n_textos": len(textos),
        "textos_material": [x["texto"] for x in textos if x["posible_material"]],
    }
    with open(os.path.join(out, "resumen.json"), "w", encoding="utf-8") as f:
        json.dump(resumen, f, ensure_ascii=False, indent=2)
    for name, rows in (("cotas.csv", cotas), ("textos.csv", textos)):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8-sig") as f:
            if rows:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
    with open(os.path.join(out, "capas.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["capa", "entidades", f"longitud ({unidad})", f"area_cerrada ({unidad}2)"])
        for k, v in sorted(capas.items()):
            w.writerow([k, v["entidades"], round(v["longitud"], 3), round(v["area_cerrada"], 3)])
    return resumen


def render(path, dst):
    from ezdxf.addons.drawing import matplotlib as dm
    doc = abrir(path)
    dm.qsave(doc.modelspace(), dst, dpi=200, bg="#FFFFFF")
    return dst


def dibujar(spec_path, dst):
    """Dibuja desde un JSON: {"unidades":"mm","capas":{"EJE":1},"entidades":[{"tipo":"linea",...}]}.

    Tipos: linea(p1,p2) | polilinea(puntos,cerrada) | circulo(centro,radio) | arco(centro,radio,ini,fin)
           texto(p,texto,altura) | cota(p1,p2,base,altura) | rectangulo(p1,p2).  Todos con "capa" opcional.
    """
    spec = json.load(open(spec_path, encoding="utf-8-sig"))
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = {v[0]: k for k, v in UNITS.items()}.get(spec.get("unidades", "mm"), 4)
    for nombre, color in spec.get("capas", {}).items():
        doc.layers.add(nombre, color=color)
    msp = doc.modelspace()
    for e in spec["entidades"]:
        a = {"layer": e.get("capa", "0")}
        t = e["tipo"]
        if t == "linea":
            msp.add_line(e["p1"], e["p2"], dxfattribs=a)
        elif t == "polilinea":
            msp.add_lwpolyline(e["puntos"], close=e.get("cerrada", False), dxfattribs=a)
        elif t == "rectangulo":
            (x1, y1), (x2, y2) = e["p1"], e["p2"]
            msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs=a)
        elif t == "circulo":
            msp.add_circle(e["centro"], e["radio"], dxfattribs=a)
        elif t == "arco":
            msp.add_arc(e["centro"], e["radio"], e["ini"], e["fin"], dxfattribs=a)
        elif t == "texto":
            msp.add_text(e["texto"], height=e.get("altura", 2.5), dxfattribs=a).set_placement(e["p"])
        elif t == "cota":
            msp.add_aligned_dim(p1=e["p1"], p2=e["p2"], distance=e.get("base", 300), dxfattribs=a,
                               override={"dimtxt": e.get("altura", 2.5), "dimasz": e.get("altura", 2.5), "dimdec": e.get("decimales", 0), "dimlfac": 1}).render()
        else:
            sys.exit(f"Tipo de entidad desconocido: {t}")
    if dst.lower().endswith(".dwg"):
        tmp = os.path.join(tempfile.mkdtemp(), "dibujo.dxf")
        doc.saveas(tmp)
        return convertir(tmp, dst)
    doc.saveas(dst)
    return dst


def vivo(scr_path):
    """Corre un .scr en el dibujo activo del AutoCAD abierto (COM). AutoCAD debe estar abierto."""
    import win32com.client
    acad = win32com.client.GetActiveObject("AutoCAD.Application")
    doc = acad.ActiveDocument
    doc.SendCommand(f'_.SCRIPT "{os.path.abspath(scr_path)}"\n')
    return doc.Name


def pdf(path, out):
    """Plano PDF: textos con posicion (cotas, llamadas de material) y una imagen por hoja para revisar."""
    import fitz
    os.makedirs(out, exist_ok=True)
    rows = []
    with fitz.open(path) as d:
        for i, page in enumerate(d, 1):
            page.get_pixmap(dpi=130).save(os.path.join(out, f"hoja_{i:02d}.png"))
            for x0, y0, x1, y1, w, *_ in page.get_text("words"):
                rows.append({"hoja": i, "texto": w, "x_pt": round(x0, 1), "y_pt": round(y0, 1),
                             "posible_material": bool(MATERIAL_RE.search(w))})
    with open(os.path.join(out, "textos_pdf.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["hoja", "texto", "x_pt", "y_pt", "posible_material"])
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for n in ("analizar", "pdf"):
        p = sp.add_parser(n); p.add_argument("archivo"); p.add_argument("--out", default="salida_analisis")
    p = sp.add_parser("render"); p.add_argument("archivo"); p.add_argument("salida")
    p = sp.add_parser("convertir"); p.add_argument("entrada"); p.add_argument("salida")
    p = sp.add_parser("dibujar"); p.add_argument("spec"); p.add_argument("salida")
    p = sp.add_parser("script"); p.add_argument("archivo"); p.add_argument("scr"); p.add_argument("--salida")
    p = sp.add_parser("vivo"); p.add_argument("scr")
    a = ap.parse_args()
    if getattr(a, "salida", None):
        os.makedirs(os.path.dirname(os.path.abspath(a.salida)), exist_ok=True)

    if a.cmd == "analizar":
        r = analizar(a.archivo, a.out)
        print(json.dumps({k: r[k] for k in ("unidades", "extension", "entidades_por_tipo", "n_cotas")}, ensure_ascii=False))
        print(f"Salida en {os.path.abspath(a.out)}")
    elif a.cmd == "render":
        print(render(a.archivo, a.salida))
    elif a.cmd == "convertir":
        print(convertir(a.entrada, a.salida))
    elif a.cmd == "dibujar":
        print(dibujar(a.spec, a.salida))
    elif a.cmd == "script":
        extra = f'_.SAVEAS _2018 "{os.path.abspath(a.salida)}"\n' if a.salida else ""
        print(run_script(a.archivo, open(a.scr, encoding="utf-8").read() + "\n" + extra)[-3000:])
    elif a.cmd == "vivo":
        print("Script enviado a:", vivo(a.scr))
    elif a.cmd == "pdf":
        print(f"{pdf(a.archivo, a.out)} palabras extraidas en {os.path.abspath(a.out)}")


if __name__ == "__main__":
    main()

