"""DXF 3D (dibujado con convención de capas INVALE) -> IFC4 con perfiles, materiales y placas.

Ruta gratis y liviana para pasar un modelo alámbrico de AutoCAD a un IFC real (sin Revit):
cada LINE es el eje de un perfil y cada polilínea cerrada es una placa. Todo lo necesario va en
el nombre de la capa, así el dibujante no tiene que llenar atributos.

Convención de capas (mayúsculas o minúsculas, separador "-" o "_"):
    S-<TIPO>-<PERFIL>-<GRADO>       ejes de perfiles (LINE en 3D, unidades mm)
        TIPO:  COL (IfcColumn), VIGA (IfcBeam), RIO / RIOSTRA (IfcMember brace),
               COR / CORREA (IfcMember purlin), MIE (IfcMember)
        PERFIL: del catálogo perfiles_acero.json (IPE300, HEA200, W8X31...) o paramétrico:
               I<h>X<b>X<tw>X<tf>   HSS<h>X<b>X<t> / TUB<h>X<b>X<t>   L<h>X<b>X<t>
               C<h>X<b>X<tw>X<tf>   TR<D>X<t> (tubo redondo)   RD<D> (barra redonda)
        GRADO: A36, A572, A500, ... (texto libre; se usa como nombre del material)
    S-PL-<espesor>-<GRADO>          placas: LWPOLYLINE cerrada (en cualquier plano); los CIRCLE en
                                    la misma capa y dentro de la placa son agujeros.
    Ejemplos: S-COL-HEA200-A572, S-VIGA-IPE300-A572, S-RIO-L76X76X6-A36, S-PL-12-A36

El eje del perfil es la línea de centroide. Para vigas/riostras el alma queda vertical (eje local Y del
perfil apuntando a +Z global); para columnas el alma queda en X. Un sufijo "-R90" en la capa gira el
perfil 90° alrededor de su eje (p. ej. S-COL-HEA200-A572-R90).

Uso:
    py tools/autocad/dxf_a_ifc.py modelo.dxf modelo.ifc [--proyecto "1148 Coral"] [--catalogo otro.json]
Para DWG primero: py tools/autocad/acad_bridge.py convertir modelo.dwg modelo.dxf
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import ezdxf
import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.shape_builder as sb

AQUI = Path(__file__).resolve().parent
TIPOS = {
    "COL": ("IfcColumn", "IfcColumnType", "COLUMN", "C"),
    "VIGA": ("IfcBeam", "IfcBeamType", "BEAM", "V"),
    "RIO": ("IfcMember", "IfcMemberType", "BRACE", "R"),
    "RIOSTRA": ("IfcMember", "IfcMemberType", "BRACE", "R"),
    "COR": ("IfcMember", "IfcMemberType", "PURLIN", "CR"),
    "CORREA": ("IfcMember", "IfcMemberType", "PURLIN", "CR"),
    "MIE": ("IfcMember", "IfcMemberType", "MEMBER", "M"),
}
NUM = r"(\d+(?:[.,]\d+)?)"


def f(x: str) -> float:
    return float(x.replace(",", "."))


def parse_capa(capa: str):
    partes = [p for p in re.split(r"[-_ ]+", capa.strip().upper()) if p]
    if len(partes) < 3 or partes[0] != "S":
        return None
    rot = 0.0
    if partes[-1].startswith("R") and partes[-1][1:].isdigit() and len(partes) >= 4:
        rot = float(partes[-1][1:])
        partes = partes[:-1]
    tipo = partes[1]
    if tipo == "PL":
        return {"clase": "placa", "espesor": f(partes[2]), "grado": "-".join(partes[3:]) or "SIN-GRADO"}
    if tipo not in TIPOS:
        return None
    return {"clase": "perfil", "tipo": tipo, "perfil": partes[2], "grado": " ".join(partes[3:]) or "SIN-GRADO",
            "rot": rot}


def dims_perfil(nombre: str, catalogo: dict) -> tuple[str, dict]:
    """(forma, dimensiones en mm) de un perfil del catálogo o con nombre paramétrico."""
    n = nombre.upper()
    d = catalogo.get(n)
    if d:
        forma = d["forma"]
        dims = d
    else:
        m = None
        for patron, forma in [
            (rf"^I{NUM}X{NUM}X{NUM}X{NUM}$", "I"), (rf"^(?:HSS|TUB|RHS|SHS){NUM}X{NUM}X{NUM}$", "RHS"),
            (rf"^L{NUM}X{NUM}X{NUM}$", "L"), (rf"^C{NUM}X{NUM}X{NUM}X{NUM}$", "C"),
            (rf"^TR{NUM}X{NUM}$", "CHS"), (rf"^RD{NUM}$", "RD"),
        ]:
            m = re.match(patron, n)
            if m:
                break
        if not m:
            raise ValueError(f"Perfil '{nombre}' no está en el catálogo ni sigue un patrón paramétrico")
        v = [f(g) for g in m.groups()]
        claves = {"I": ["h", "b", "tw", "tf"], "RHS": ["h", "b", "t"], "L": ["h", "b", "t"],
                  "C": ["h", "b", "tw", "tf"], "CHS": ["D", "t"], "RD": ["D"]}[forma]
        dims = dict(zip(claves, v))
    return forma, dims


def _al_centroide(f_ifc, dx: float, dy: float):
    """IFC centra L y U en su caja envolvente; este Position los mueve para que el eje sea el centroide."""
    return f_ifc.create_entity("IfcAxis2Placement2D", f_ifc.create_entity("IfcCartesianPoint", (dx, dy)))


def crear_perfil(f_ifc, nombre: str, catalogo: dict):
    """Devuelve un IfcProfileDef paramétrico (dimensiones exactas, no geometría dibujada a mano)."""
    n = nombre.upper()
    forma, dims = dims_perfil(n, catalogo)
    if forma == "I":
        return f_ifc.create_entity("IfcIShapeProfileDef", ProfileName=n, ProfileType="AREA",
                                   OverallWidth=dims["b"], OverallDepth=dims["h"], WebThickness=dims["tw"],
                                   FlangeThickness=dims["tf"], FilletRadius=dims.get("r"))
    if forma == "RHS":
        return f_ifc.create_entity("IfcRectangleHollowProfileDef", ProfileName=n, ProfileType="AREA",
                                   XDim=dims["b"], YDim=dims["h"], WallThickness=dims["t"],
                                   OuterFilletRadius=dims.get("ro"), InnerFilletRadius=dims.get("ri"))
    if forma == "L":
        h, b, t = dims["h"], dims["b"], dims["t"]
        a = t * (h + b - t)
        cx, cy = (h * t * t / 2 + (b - t) * t * (b + t) / 2) / a, (b * t * t / 2 + (h - t) * t * (h + t) / 2) / a
        return f_ifc.create_entity("IfcLShapeProfileDef", ProfileName=n, ProfileType="AREA",
                                   Depth=h, Width=b, Thickness=t,
                                   Position=_al_centroide(f_ifc, b / 2 - cx, h / 2 - cy))
    if forma == "C":
        h, b, tw, tf = dims["h"], dims["b"], dims["tw"], dims["tf"]
        cx = (h * tw * tw / 2 + 2 * (b - tw) * tf * (b + tw) / 2) / (h * tw + 2 * (b - tw) * tf)
        return f_ifc.create_entity("IfcUShapeProfileDef", ProfileName=n, ProfileType="AREA",
                                   Depth=h, FlangeWidth=b, WebThickness=tw, FlangeThickness=tf,
                                   Position=_al_centroide(f_ifc, b / 2 - cx, 0.0))
    if forma == "CHS":
        return f_ifc.create_entity("IfcCircleHollowProfileDef", ProfileName=n, ProfileType="AREA",
                                   Radius=dims["D"] / 2, WallThickness=dims["t"])
    if forma == "RD":
        return f_ifc.create_entity("IfcCircleProfileDef", ProfileName=n, ProfileType="AREA", Radius=dims["D"] / 2)
    raise ValueError(f"Forma desconocida {forma}")


def matriz_eje(p1, p2, columna: bool, rot_deg: float):
    """Placement con Z local a lo largo del eje y el alma orientada según el tipo de elemento."""
    z = np.array(p2, float) - np.array(p1, float)
    largo = float(np.linalg.norm(z))
    z /= largo
    ref = np.array([0, 0, 1.0]) if not columna else np.array([0, 1.0, 0])
    if abs(np.dot(ref, z)) > 0.999:  # eje paralelo a la referencia
        ref = np.array([0, 1.0, 0]) if abs(z[1]) < 0.999 else np.array([1.0, 0, 0])
    y = ref - np.dot(ref, z) * z
    y /= np.linalg.norm(y)
    x = np.cross(y, z)
    if rot_deg:
        a = math.radians(rot_deg)
        x, y = x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, p1
    return m, largo


class Constructor:
    def __init__(self, nombre_proyecto: str, catalogo: dict):
        self.f = ifcopenshell.api.run("project.create_file", version="IFC4")
        run = ifcopenshell.api.run
        proj = run("root.create_entity", self.f, ifc_class="IfcProject", name=nombre_proyecto)
        mm = run("unit.add_si_unit", self.f, unit_type="LENGTHUNIT", prefix="MILLI")
        run("unit.assign_unit", self.f, units=[mm])
        model = run("context.add_context", self.f, context_type="Model")
        self.body = run("context.add_context", self.f, context_type="Model", context_identifier="Body",
                        target_view="MODEL_VIEW", parent=model)
        site = run("root.create_entity", self.f, ifc_class="IfcSite", name="Sitio")
        edif = run("root.create_entity", self.f, ifc_class="IfcBuilding", name="Estructura")
        self.piso = run("root.create_entity", self.f, ifc_class="IfcBuildingStorey", name="Nivel 0")
        run("aggregate.assign_object", self.f, relating_object=proj, products=[site])
        run("aggregate.assign_object", self.f, relating_object=site, products=[edif])
        run("aggregate.assign_object", self.f, relating_object=edif, products=[self.piso])
        self.catalogo = catalogo
        self.materiales: dict[str, object] = {}
        self.tipos: dict[tuple, tuple] = {}
        self.contador = Counter()
        self.elementos = []

    def pset_fab(self, el, marca, perfil, grado, largo):
        props = {"Marca": marca, "Perfil": perfil, "Grado": grado}
        if largo:
            props["Longitud_mm"] = round(float(largo), 1)
        ps = ifcopenshell.api.run("pset.add_pset", self.f, product=el, name="INVALE_Fabricacion")
        ifcopenshell.api.run("pset.edit_pset", self.f, pset=ps, properties=props)

    def material(self, grado: str):
        if grado not in self.materiales:
            mat = ifcopenshell.api.run("material.add_material", self.f, name=grado, category="steel")
            ifcopenshell.api.run("pset.edit_pset", self.f,
                                 pset=ifcopenshell.api.run("pset.add_pset", self.f, product=mat,
                                                           name="Pset_MaterialCommon"),
                                 properties={"MassDensity": 7850.0})
            self.materiales[grado] = mat
        return self.materiales[grado]

    def tipo(self, info):
        clave = (info["tipo"], info["perfil"], info["grado"])
        if clave not in self.tipos:
            run = ifcopenshell.api.run
            clase, clase_tipo, predef, _ = TIPOS[info["tipo"]]
            t = run("root.create_entity", self.f, ifc_class=clase_tipo, name=f"{info['perfil']} {info['grado']}",
                    predefined_type=predef)
            perfil = crear_perfil(self.f, info["perfil"], self.catalogo)
            pset = run("material.add_material_set", self.f, name=info["perfil"], set_type="IfcMaterialProfileSet")
            run("material.add_profile", self.f, profile_set=pset, material=self.material(info["grado"]), profile=perfil)
            run("material.assign_material", self.f, products=[t], type="IfcMaterialProfileSet", material=pset)
            self.tipos[clave] = (t, perfil)
        return self.tipos[clave]

    def perfil(self, info, p1, p2, capa):
        run = ifcopenshell.api.run
        clase, _, predef, pref = TIPOS[info["tipo"]]
        t, perfil = self.tipo(info)
        m, largo = matriz_eje(p1, p2, info["tipo"] == "COL", info["rot"])
        if largo < 1:
            return
        self.contador[pref] += 1
        marca = f"{pref}-{self.contador[pref]}"
        el = run("root.create_entity", self.f, ifc_class=clase, name=f"{marca} {info['perfil']}",
                 predefined_type=predef)
        el.Tag = marca
        el.ObjectType = info["perfil"]
        run("type.assign_type", self.f, related_objects=[el], relating_type=t)
        self.pset_fab(el, marca, info["perfil"], info["grado"], largo)
        rep = run("geometry.add_profile_representation", self.f, context=self.body, profile=perfil, depth=largo / 1000.0)  # la API espera SI (m)
        run("geometry.assign_representation", self.f, product=el, representation=rep)
        run("geometry.edit_object_placement", self.f, product=el, matrix=m, is_si=False)
        run("spatial.assign_container", self.f, relating_structure=self.piso, products=[el])
        self.elementos.append((marca, info["perfil"], info["grado"], round(largo, 1), capa))

    def placa(self, info, pts3d, normal, agujeros, capa):
        run = ifcopenshell.api.run
        z = np.array(normal, float)
        z /= np.linalg.norm(z)
        o = np.array(pts3d[0], float)
        x = np.array(pts3d[1], float) - o
        x -= np.dot(x, z) * z
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, o
        loc = lambda p: [float(np.dot(np.array(p) - o, x)), float(np.dot(np.array(p) - o, y))]
        b = sb.ShapeBuilder(self.f)
        externo = b.polyline([loc(p) for p in pts3d], closed=True)
        internos = [b.circle(loc(c), r) for c, r in agujeros]
        perfil = b.profile(externo, inner_curves=internos, name=f"PL{info['espesor']:g}")
        solido = b.extrude(perfil, magnitude=info["espesor"])
        rep = b.get_representation(self.body, [solido])
        self.contador["PL"] += 1
        marca = f"PL-{self.contador['PL']}"
        el = run("root.create_entity", self.f, ifc_class="IfcPlate", name=f"{marca} PL{info['espesor']:g}",
                 predefined_type="SHEET")
        el.Tag = marca
        el.ObjectType = f"PL{info['espesor']:g}"
        self.pset_fab(el, marca, el.ObjectType, info["grado"], None)
        run("geometry.assign_representation", self.f, product=el, representation=rep)
        run("geometry.edit_object_placement", self.f, product=el, matrix=m, is_si=False)
        run("material.assign_material", self.f, products=[el], type="IfcMaterial",
            material=self.material(info["grado"]))
        run("spatial.assign_container", self.f, relating_structure=self.piso, products=[el])
        self.elementos.append((marca, f"PL{info['espesor']:g}", info["grado"], 0.0, capa))


def convertir(dxf: Path, ifc: Path, proyecto: str, catalogo_path: Path) -> dict:
    catalogo = {k.upper(): v for k, v in json.loads(catalogo_path.read_text(encoding="utf-8")).items()
                if not k.startswith("_")}
    doc = ezdxf.readfile(dxf)
    factor = {0: 1.0, 4: 1.0, 5: 10.0, 6: 1000.0, 1: 25.4}.get(doc.header.get("$INSUNITS", 4), 1.0)
    msp = doc.modelspace()
    c = Constructor(proyecto, catalogo)
    ignoradas = Counter()
    circulos = defaultdict(list)
    for e in msp.query("CIRCLE"):
        ocs = e.ocs()
        circulos[e.dxf.layer].append((np.array(ocs.to_wcs(e.dxf.center)) * factor, e.dxf.radius * factor))
    for e in msp:
        info = parse_capa(e.dxf.layer)
        if info is None:
            ignoradas[e.dxf.layer] += 1
            continue
        t = e.dxftype()
        if info["clase"] == "perfil" and t == "LINE":
            c.perfil(info, np.array(e.dxf.start) * factor, np.array(e.dxf.end) * factor, e.dxf.layer)
        elif info["clase"] == "placa" and t == "LWPOLYLINE" and e.closed:
            ocs = e.ocs()
            elev = e.dxf.elevation
            pts = [np.array(ocs.to_wcs((x, y, elev))) * factor for x, y in e.get_points("xy")]
            normal = np.array(e.dxf.extrusion)
            dentro = []
            pts2 = np.array([[p[0], p[1]] for p in e.get_points("xy")]) * factor
            for cen, r in circulos.get(e.dxf.layer, []):
                cl = np.array(ocs.from_wcs(cen / factor)) * factor
                if abs(cl[2] - elev * factor) < 1 and _dentro(cl[:2], pts2):
                    dentro.append((cen, r))
            c.placa(info, pts, normal, dentro, e.dxf.layer)
        elif t != "CIRCLE":
            ignoradas[f"{e.dxf.layer} ({t})"] += 1
    c.f.write(str(ifc))
    return {"elementos": c.elementos, "ignoradas": dict(ignoradas), "tipos": len(c.tipos)}


def _dentro(p, poly) -> bool:
    x, y = p
    dentro = False
    for (x1, y1), (x2, y2) in zip(poly, np.roll(poly, -1, axis=0)):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            dentro = not dentro
    return dentro


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dxf", type=Path)
    ap.add_argument("ifc", type=Path)
    ap.add_argument("--proyecto", default="Proyecto INVALE")
    ap.add_argument("--catalogo", type=Path, default=AQUI / "perfiles_acero.json")
    a = ap.parse_args()
    r = convertir(a.dxf, a.ifc, a.proyecto, a.catalogo)
    for marca, perfil, grado, largo, capa in r["elementos"]:
        print(f"{marca:8} {perfil:16} {grado:10} {largo:>9} mm  [{capa}]")
    print(f"\n{len(r['elementos'])} elementos, {r['tipos']} tipos de perfil -> {a.ifc}")
    if r["ignoradas"]:
        print("Ignorado (capa fuera de la convención o entidad no soportada):", file=sys.stderr)
        for k, v in r["ignoradas"].items():
            print(f"  {k}: {v}", file=sys.stderr)


if __name__ == "__main__":
    main()
