"""Autoverificación de ifc_a_modelo.py: DXF de 2 pórticos con correa y riostra -> IFC -> modelo -> análisis. OK."""
import sys
import tempfile
from pathlib import Path

import ezdxf
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "autocad"))
from dxf_a_ifc import AQUI as AUTOCAD, convertir  # noqa: E402

import analisis_portico as ap  # noqa: E402
from ifc_a_modelo import ifc_a_modelo  # noqa: E402

with tempfile.TemporaryDirectory() as d:
    dxf, ifc = Path(d) / "p.dxf", Path(d) / "p.ifc"
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for y in (0, 6000):
        msp.add_line((0, y, 0), (0, y, 5000), dxfattribs={"layer": "S-COL-HEA200-A572"})
        msp.add_line((8000, y, 0), (8000, y, 5000), dxfattribs={"layer": "S-COL-HEA200-A572"})
        msp.add_line((0, y, 5000), (8000, y, 5000), dxfattribs={"layer": "S-VIGA-IPE300-A572"})
    # correa a media luz, apoyada sobre las vigas (eje 230 mm por encima del eje de la viga)
    msp.add_line((4000, 0, 5230), (4000, 6000, 5230), dxfattribs={"layer": "S-COR-C160X60X4X4-A36"})
    msp.add_line((0, 0, 0), (0, 6000, 5000), dxfattribs={"layer": "S-RIO-HSS100X100X6-A500"})
    doc.saveas(dxf)
    convertir(dxf, ifc, "Prueba", AUTOCAD / "perfiles_acero.json")
    m = ifc_a_modelo(ifc, tol=400, apoyos="empotrado")
    assert len(m["apoyos"]) == 4, m["apoyos"]
    # 4 columnas + 2 vigas partidas en 2 (correa a media luz) + correa + riostra = 4 + 4 + 1 + 1
    assert len(m["barras"]) == 10, [b["id"] for b in m["barras"]]
    nod = {k: np.array(v) for k, v in m["nudos"].items()}
    assert len(nod) == 4 + 4 + 2, len(nod)  # bases, cabezas, 2 nudos de correa
    vigas = [b for b in m["barras"] if b["tipo_elemento"] == "viga"]
    assert all(b["rot_deg"] == 0 for b in vigas), vigas
    for b in vigas:  # extremos sobre el eje de la viga (z = 5000) y luz 4000 mm
        assert abs(np.linalg.norm(nod[b["nj"]] - nod[b["ni"]]) - 4000) < 25, b
    rio = [b for b in m["barras"] if b["tipo_elemento"] == "riostra"]
    assert rio and rio[0]["articulada_i"] and rio[0]["articulada_j"]
    # analizar con una carga muerta en la correa
    cor = [b for b in m["barras"] if b["tipo_elemento"] == "correa"][0]
    m["cargas_barra"] = [{"caso": "D", "barra": cor["id"], "dir": "Z", "w_kNm": -2.0}]
    r = ap.analizar(m)
    res = {b["id"]: b for b in r["barras"]}
    assert len(res) == 10
    # la correa (C160 formada en frío, L = 6 m) trabaja como viga simple: Mu = 1.4 (w + pp) L2 / 8
    pp = ap.ra.GAMMA_ACERO * ap.ra.propiedades("C", {"h": 160, "b": 60, "tw": 4, "tf": 4})["A"]
    assert abs(res[cor["id"]]["Mux_kNm"] / (1.4 * (2.0 + pp) * 36 / 8) - 1) < 0.01, res[cor["id"]]
    # columnas: el DXF las orienta con el alma en Y, así que el pórtico (plano X-Z) las flexiona en el eje débil
    assert all(b["rot_deg"] == 90 for b in m["barras"] if b["tipo_elemento"] == "columna")
    assert all(res[k]["ratio_max"] < 1 for k in res if k != cor["id"]), res
    import json
    json.dumps(r)  # serializable sin tipos de numpy
print("OK")
