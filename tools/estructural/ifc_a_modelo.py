"""IFC de acero -> modelo analítico de barras (modelo.json de analisis_portico.py).

Lee IfcColumn, IfcBeam e IfcMember de cualquier IFC (Tekla, Advance Steel, Revit o el de dxf_a_ifc.py), toma el
eje de cada pieza de su geometría 3D (eje principal de la nube de vértices), lleva los extremos al eje de la pieza
a la que llegan (una viga que topa en la cara de una columna se extiende hasta el eje de la columna), parte las
barras donde otra llega a media luz (correas sobre vigas, vigas sobre columnas) y fusiona nudos cercanos.

Supuestos que el ingeniero revisa en la app antes de analizar:
  * Apoyos en los nudos más bajos (articulados por defecto; --apoyos empotrado para bases rígidas).
  * Uniones rígidas salvo riostras (IfcMember BRACE), correas (PURLIN) y varillas, que quedan articuladas.
  * Orientación del perfil (rot_deg 0/90) deducida de la geometría; perfiles sin catálogo quedan en "avisos".
  * Sin cargas: se ponen en la app (o en el JSON) por caso D, L, Lr, W, E.

Uso:
    py tools/estructural/ifc_a_modelo.py modelo.ifc modelo.json [--tol 400] [--apoyos articulado|empotrado]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import revision_acero as ra  # noqa: E402

CLASES = ("IfcColumn", "IfcBeam", "IfcMember")


def _perfil_y_grado(el):
    import ifcopenshell.util.element as ue
    ps = ue.get_psets(el)
    fab = ps.get("INVALE_Fabricacion", {})
    perfil, grado = fab.get("Perfil"), fab.get("Grado")
    mat = ue.get_material(el)
    if mat is not None:
        if mat.is_a("IfcMaterialProfileSetUsage"):
            mat = mat.ForProfileSet
        if mat.is_a("IfcMaterialProfileSet") and mat.MaterialProfiles:
            mp = mat.MaterialProfiles[0]
            perfil = perfil or (mp.Profile.ProfileName if mp.Profile else None)
            grado = grado or (mp.Material.Name if mp.Material else None)
        elif mat.is_a("IfcMaterial"):
            grado = grado or mat.Name
    perfil = (perfil or el.ObjectType or el.Name or "").strip().upper().replace(" ", "")
    return perfil, (grado or "").strip().upper().replace("ASTM", "").strip(" -_")


def _tipo(el):
    import ifcopenshell.util.element as ue
    if el.is_a("IfcColumn"):
        return "columna"
    if el.is_a("IfcBeam"):
        return "viga"
    return {"BRACE": "riostra", "PURLIN": "correa", "STRINGER": "viga", "CHORD": "cordon",
            "MEMBER": "miembro"}.get(str(ue.get_predefined_type(el) or "").upper(), "miembro")


def _eje_local_y(d):
    """Dirección del eje local y de PyNite expresada en el modelo (Z arriba), para rot_deg = 0."""
    if abs(d[2]) > 0.999:  # vertical: alma en el plano X-Z
        return np.array([1.0, 0.0, 0.0])
    z = np.array([0.0, 0.0, 1.0])
    y = z - d * (z @ d)
    return y / np.linalg.norm(y)


def extraer_piezas(ifc_path):
    import ifcopenshell
    import ifcopenshell.geom
    f = ifcopenshell.open(str(ifc_path))
    escala = 1000.0  # la geometría de ifcopenshell sale en metros
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)
    catalogo = json.loads(ra.CATALOGO.read_text(encoding="utf-8"))
    piezas, avisos = [], []
    for cls in CLASES:
        for el in f.by_type(cls):
            try:
                g = ifcopenshell.geom.create_shape(s, el).geometry
            except Exception:  # noqa: BLE001  (pieza sin geometría)
                avisos.append(f"{el.GlobalId}: sin geometría, se omite")
                continue
            v = np.array(g.verts, dtype=float).reshape(-1, 3) * escala
            if len(v) < 4:
                continue
            c = v.mean(axis=0)
            _, sv, vt = np.linalg.svd(v - c, full_matrices=False)
            d = vt[0] / np.linalg.norm(vt[0])
            if d[2] < -1e-9 or (abs(d[2]) <= 1e-9 and (d[0] < -1e-9 or (abs(d[0]) <= 1e-9 and d[1] < 0))):
                d = -d  # sentido estable: hacia arriba, luego +X, luego +Y
            t = (v - c) @ d
            p1, p2 = c + d * t.min(), c + d * t.max()
            perfil, grado = _perfil_y_grado(el)
            marca = el.Tag or el.Name or el.GlobalId
            rot, h_b = 0.0, None
            try:
                forma, dims = ra.dims_perfil(perfil, catalogo)
                h = dims.get("h") or dims.get("D")
                b = dims.get("b") or h
                if forma in ("I", "C", "RHS", "L") and abs(h - b) > 5:
                    yl = _eje_local_y(d)
                    zl = np.cross(d, yl)
                    ey, ez = np.ptp((v - c) @ yl), np.ptp((v - c) @ zl)
                    rot = 0.0 if abs(ey - h) <= abs(ez - h) else 90.0
                h_b = (h, b)
            except ValueError:
                avisos.append(f"{marca}: perfil '{perfil}' no está en el catálogo; edítelo antes de analizar")
            piezas.append({"marca": str(marca), "guid": el.GlobalId, "tipo": _tipo(el), "perfil": perfil,
                           "grado": grado or "A36", "p1": p1, "p2": p2, "rot_deg": rot, "h_b": h_b})
    return piezas, avisos


def _proyeccion(p, a, b):
    ab = b - a
    L2 = ab @ ab
    t = float((p - a) @ ab / L2) if L2 else 0.0
    return t, a + ab * t


def construir_modelo(piezas, tol=400.0, apoyos="articulado", tol_fusion=20.0):
    """Une las piezas en un modelo de barras con nudos compartidos."""
    # 1. Llevar cada extremo al eje de la pieza más cercana que lo recibe (dentro de tol)
    for i, pz in enumerate(piezas):
        for k in ("p1", "p2"):
            p = pz[k]
            mejor = None
            for j, otra in enumerate(piezas):
                if j == i:
                    continue
                t, q = _proyeccion(p, otra["p1"], otra["p2"])
                L = np.linalg.norm(otra["p2"] - otra["p1"])
                if -tol / L <= t <= 1 + tol / L:
                    t = min(max(t, 0.0), 1.0)
                    q = otra["p1"] + (otra["p2"] - otra["p1"]) * t
                    dist = np.linalg.norm(p - q)
                    if dist <= tol and (mejor is None or dist < mejor[0]):
                        mejor = (dist, q)
            if mejor is not None:
                # mover el extremo sobre su propio eje hasta el punto más cercano al eje receptor
                pz[k] = mejor[1] if mejor[0] > tol_fusion else pz[k]

    # 2. Nudos únicos (fusión a tol_fusion)
    nudos: list[np.ndarray] = []

    def nudo(p):
        for n_i, q in enumerate(nudos):
            if np.linalg.norm(p - q) <= tol_fusion:
                return n_i
        nudos.append(np.asarray(p, dtype=float))
        return len(nudos) - 1

    extremos = [(nudo(pz["p1"]), nudo(pz["p2"])) for pz in piezas]

    # 3. Partir cada pieza en los nudos que caen sobre su eje
    barras = []
    for pz, (a, b) in zip(piezas, extremos):
        pa, pb = nudos[a], nudos[b]
        L = np.linalg.norm(pb - pa)
        internos = []
        for n_i, q in enumerate(nudos):
            if n_i in (a, b):
                continue
            t, proy = _proyeccion(q, pa, pb)
            if tol_fusion / L < t < 1 - tol_fusion / L and np.linalg.norm(q - proy) <= tol_fusion:
                internos.append((t, n_i))
        cadena = [a] + [n for _, n in sorted(internos)] + [b]
        articulada = pz["tipo"] in ("riostra", "correa") or pz["perfil"].startswith("RD")
        for s_i, (ni, nj) in enumerate(zip(cadena[:-1], cadena[1:])):
            bid = pz["marca"] if len(cadena) == 2 else f"{pz['marca']}.{s_i + 1}"
            barras.append({"id": bid, "ni": f"N{ni + 1}", "nj": f"N{nj + 1}", "perfil": pz["perfil"],
                           "grado": pz["grado"], "tipo_elemento": pz["tipo"], "rot_deg": pz["rot_deg"],
                           "articulada_i": articulada, "articulada_j": articulada,
                           **({"solo_tension": True} if pz["perfil"].startswith("RD") else {}),
                           "guid": pz["guid"], "Lb_mm": round(float(np.linalg.norm(nudos[nj] - nudos[ni])), 1)})
    # ids únicos aunque dos piezas tengan la misma marca
    vistos: dict[str, int] = {}
    for b in barras:
        n = vistos.get(b["id"], 0)
        vistos[b["id"]] = n + 1
        if n:
            b["id"] = f"{b['id']}#{n + 1}"

    # 4. Apoyos en los nudos más bajos
    zmin = min(float(q[2]) for q in nudos)
    usados = {b["ni"] for b in barras} | {b["nj"] for b in barras}
    sop = {f"N{i + 1}": apoyos for i, q in enumerate(nudos) if q[2] - zmin <= tol_fusion and f"N{i + 1}" in usados}
    return {"nudos": {f"N{i + 1}": [round(float(x), 1) for x in q] for i, q in enumerate(nudos)
                      if f"N{i + 1}" in usados},
            "barras": barras, "apoyos": sop, "cargas_barra": [], "cargas_nudo": [], "peso_propio": True}


def ifc_a_modelo(ifc_path, tol=400.0, apoyos="articulado"):
    piezas, avisos = extraer_piezas(ifc_path)
    if not piezas:
        raise ValueError("el IFC no tiene IfcColumn, IfcBeam ni IfcMember con geometría")
    modelo = construir_modelo(piezas, tol=tol, apoyos=apoyos)
    modelo["avisos"] = avisos + [
        "Modelo analítico generado automáticamente: revise apoyos, uniones articuladas, orientación y cargas."]
    modelo["_fuente"] = Path(ifc_path).name
    return modelo


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ifc")
    ap.add_argument("salida")
    ap.add_argument("--tol", type=float, default=400.0, help="distancia máx. (mm) de un extremo al eje que lo recibe")
    ap.add_argument("--apoyos", default="articulado", choices=["articulado", "empotrado"])
    a = ap.parse_args()
    m = ifc_a_modelo(a.ifc, a.tol, a.apoyos)
    Path(a.salida).write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(m['nudos'])} nudos, {len(m['barras'])} barras, {len(m['apoyos'])} apoyos -> {a.salida}")
    for x in m["avisos"]:
        print("  aviso:", x)


if __name__ == "__main__":
    main()
