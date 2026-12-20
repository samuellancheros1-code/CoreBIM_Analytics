"""Autoverificación de dxf_a_ifc.py: arma un pórtico DXF, lo convierte y revisa pesos. Imprime OK."""
import tempfile
from pathlib import Path

import ezdxf
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import numpy as np

from dxf_a_ifc import AQUI, convertir


def volumen_kg(m, el):
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)
    g = ifcopenshell.geom.create_shape(s, el).geometry
    v = np.array(g.verts).reshape(-1, 3)
    f = np.array(g.faces).reshape(-1, 3)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6) * 7850


with tempfile.TemporaryDirectory() as d:
    dxf, ifc = Path(d) / "p.dxf", Path(d) / "p.ifc"
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_line((0, 0, 0), (0, 0, 5000), dxfattribs={"layer": "S-COL-HEA200-A572"})
    msp.add_line((0, 0, 5000), (8000, 0, 5000), dxfattribs={"layer": "S-VIGA-IPE300-A572"})
    msp.add_line((0, 0, 0), (8000, 0, 5000), dxfattribs={"layer": "S-RIO-HSS100X100X6-A500"})
    msp.add_lwpolyline([(-200, -200), (200, -200), (200, 200), (-200, 200)], close=True,
                       dxfattribs={"layer": "S-PL-25-A36", "elevation": -25})
    msp.add_circle((150, 150, -25), 11, dxfattribs={"layer": "S-PL-25-A36"})
    doc.saveas(dxf)
    r = convertir(dxf, ifc, "Prueba", AQUI / "perfiles_acero.json")
    assert len(r["elementos"]) == 4, r
    m = ifcopenshell.open(str(ifc))
    kg = {e.Tag: volumen_kg(m, e) for e in m.by_type("IfcElement")}
    assert abs(kg["C-1"] / 5.0 - 42.3) < 1.5, kg      # HEA200 ~42,3 kg/m
    assert abs(kg["V-1"] / 8.0 - 42.2) < 1.5, kg      # IPE300 ~42,2 kg/m
    placa = 0.4 * 0.4 * 0.025 * 7850 - np.pi * 0.011 ** 2 * 0.025 * 7850
    assert abs(kg["PL-1"] - placa) < 0.2, kg          # placa con 1 agujero
    viga = m.by_type("IfcBeam")[0]
    assert ifcopenshell.util.element.get_material(viga).is_a("IfcMaterialProfileSetUsage")
print("OK")
