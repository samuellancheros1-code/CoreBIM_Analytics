"""Generic IFC structural BOM and BREP geometry extractor.

Reads any structural .ifc file, extracts steel elements (IfcBeam, IfcColumn,
IfcPlate, IfcMember), computes net BREP volume/weight, surface painting area,
principal dimensions in mm, and circular bolt holes, and writes a structured
JSON summary without mutating the source model.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import numpy as np


TARGET_CLASSES = ("IfcBeam", "IfcColumn", "IfcPlate", "IfcMember")


def mesh_volume_m3(verts_m: np.ndarray, faces: np.ndarray) -> float:
    """Compute signed mesh volume in m^3 via divergence theorem."""
    if len(verts_m) == 0 or len(faces) == 0:
        return 0.0
    tris = verts_m[faces]
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    vol = np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0
    return abs(float(vol))


def mesh_area_m2(verts_m: np.ndarray, faces: np.ndarray) -> float:
    """Compute total surface area in m^2."""
    if len(verts_m) == 0 or len(faces) == 0:
        return 0.0
    tris = verts_m[faces]
    cr = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return float(0.5 * np.linalg.norm(cr, axis=1).sum())


def detect_holes_from_mesh(verts_mm: np.ndarray, faces: np.ndarray) -> list[dict]:
    """Detect closed interior circular/slotted hole loops on planar face patches."""
    if len(verts_mm) < 8 or len(faces) < 12:
        return []
    tris = verts_mm[faces]
    cr = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    areas = 0.5 * np.linalg.norm(cr, axis=1)
    valid = areas > 1e-4
    normals = np.zeros_like(cr)
    normals[valid] = cr[valid] / (2.0 * areas[valid, None])

    patches: dict[tuple, list[int]] = defaultdict(list)
    for ti in np.where(valid)[0]:
        n = normals[ti]
        offset = float(tris[ti, 0] @ n)
        key = (
            round(float(n[0]), 2),
            round(float(n[1]), 2),
            round(float(n[2]), 2),
            round(offset / 2.0) * 2.0,
        )
        patches[key].append(int(ti))

    holes: list[dict] = []
    seen_centers: list[np.ndarray] = []

    for tlist in patches.values():
        if len(tlist) < 6:
            continue
        n = normals[tlist[0]]
        patch_verts: dict[tuple[float, float, float], np.ndarray] = {}
        edge_count: dict[tuple, int] = defaultdict(int)

        def vkey(vi: int) -> tuple[float, float, float]:
            pt = verts_mm[vi]
            return (round(float(pt[0]), 1), round(float(pt[1]), 1), round(float(pt[2]), 1))

        for ti in tlist:
            a, b, c = int(faces[ti, 0]), int(faces[ti, 1]), int(faces[ti, 2])
            for vi in (a, b, c):
                patch_verts.setdefault(vkey(vi), verts_mm[vi])
            for p, q in ((a, b), (b, c), (c, a)):
                kp, kq = vkey(p), vkey(q)
                if kp != kq:
                    ek = (kp, kq) if kp < kq else (kq, kp)
                    edge_count[ek] += 1

        adj: dict[tuple, list[tuple]] = defaultdict(list)
        for (kp, kq), cnt in edge_count.items():
            if cnt == 1:
                adj[kp].append(kq)
                adj[kq].append(kp)

        visited: set[tuple] = set()
        for start in list(adj.keys()):
            for nb in adj[start]:
                ek = (start, nb) if start < nb else (nb, start)
                if ek in visited:
                    continue
                loop = [start]
                cur = nb
                visited.add(ek)
                while cur != start:
                    loop.append(cur)
                    nxts = [
                        x
                        for x in adj[cur]
                        if ((cur, x) if cur < x else (x, cur)) not in visited
                    ]
                    if not nxts:
                        break
                    nxt = nxts[0]
                    visited.add((cur, nxt) if cur < nxt else (nxt, cur))
                    cur = nxt
                if len(loop) >= 6:
                    pts = np.array([patch_verts[k] for k in loop])
                    span = pts.max(axis=0) - pts.min(axis=0)
                    if 6.0 <= float(span.max()) <= 65.0:
                        ctr = 0.5 * (pts.min(axis=0) + pts.max(axis=0))
                        if any(np.linalg.norm(ctr - sc) < 22.0 for sc in seen_centers):
                            continue
                        seen_centers.append(ctr)
                        ref = (
                            np.array([1.0, 0.0, 0.0])
                            if abs(n[0]) < 0.85
                            else np.array([0.0, 1.0, 0.0])
                        )
                        t1 = np.cross(n, ref)
                        t1 /= np.linalg.norm(t1)
                        t2 = np.cross(n, t1)
                        d1 = float(np.ptp(pts @ t1))
                        d2 = float(np.ptp(pts @ t2))
                        holes.append(
                            {
                                "xyz_mm": [round(float(x), 1) for x in ctr],
                                "diam_mm": round(0.5 * (d1 + d2), 1),
                                "du_mm": round(d1, 1),
                                "dv_mm": round(d2, 1),
                            }
                        )
    return holes


def extract_marks(element) -> tuple[str, str, str]:
    """Extract assembly mark, position mark, and profile from element psets."""
    psets = ue.get_psets(element)
    amark, pmark, profile = "", "", getattr(element, "ObjectType", "") or ""
    for pdata in psets.values():
        if not isinstance(pdata, dict):
            continue
        for k, val in pdata.items():
            kl = k.lower()
            sval = str(val).strip() if val is not None else ""
            if not sval:
                continue
            if not amark and ("assembly" in kl or "ensambl" in kl or kl in ("mark", "marca")):
                amark = sval
            elif not pmark and ("pos" in kl or "part" in kl or "pieza" in kl):
                pmark = sval
            elif "profile" in kl or "perfil" in kl:
                profile = sval
    return amark, pmark, profile


def extract_ifc_bom(ifc_path: Path, density_kg_m3: float, detect_holes: bool) -> dict:
    model = ifcopenshell.open(str(ifc_path))
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)

    elements_out: list[dict] = []
    for cls in TARGET_CLASSES:
        for el in model.by_type(cls):
            amark, pmark, profile = extract_marks(el)
            mat = ue.get_material(el)
            mat_name = getattr(mat, "Name", "") if mat else ""
            if not mat_name:  # IfcMaterialProfileSetUsage / LayerSetUsage no tienen Name
                mat_name = " + ".join(sorted({m.Name for m in ue.get_materials(el) if getattr(m, "Name", None)}))

            kg_brep = 0.0
            area_m2 = 0.0
            dims_mm = [0.0, 0.0, 0.0]
            xyz_mm = [0.0, 0.0, 0.0]
            holes: list[dict] = []

            try:
                shape = ifcopenshell.geom.create_shape(settings, el)
                v = np.array(shape.geometry.verts, dtype=np.float64).reshape(-1, 3)
                f = np.array(shape.geometry.faces, dtype=np.int32).reshape(-1, 3)
                if len(v) > 0 and len(f) > 0:
                    vol = mesh_volume_m3(v, f)
                    kg_brep = round(vol * density_kg_m3, 3)
                    area_m2 = round(mesh_area_m2(v, f), 3)
                    v_mm = v * 1000.0
                    vc = v_mm - v_mm.mean(axis=0)
                    evals, evecs = np.linalg.eigh(np.cov(vc.T)) if len(vc) > 2 else (np.ones(3), np.eye(3))
                    vp = vc @ evecs
                    dims_mm = sorted([round(float(x), 1) for x in (vp.max(axis=0) - vp.min(axis=0))], reverse=True)
                    xyz_mm = [round(float(x), 1) for x in v_mm.mean(axis=0)]
                    if detect_holes:
                        holes = detect_holes_from_mesh(v_mm, f)
            except Exception:
                pass

            elements_out.append(
                {
                    "eid": el.id(),
                    "global_id": getattr(el, "GlobalId", ""),
                    "etype": el.is_a(),
                    "amark": amark,
                    "pmark": pmark,
                    "profile": profile,
                    "material": mat_name,
                    "kg_brep": kg_brep,
                    "area_m2": area_m2,
                    "pca_dims_mm": dims_mm,
                    "centroid_mm": xyz_mm,
                    "holes": holes,
                }
            )

    total_kg = round(sum(e["kg_brep"] for e in elements_out), 2)
    return {
        "schema": model.schema,
        "source_file": ifc_path.name,
        "density_kg_m3": density_kg_m3,
        "element_count": len(elements_out),
        "total_brep_kg": total_kg,
        "elements": elements_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extrae cantidades BREP, áreas de pintura y perforaciones desde un archivo .ifc."
    )
    parser.add_argument("--ifc", required=True, type=Path, help="Ruta al modelo .ifc de entrada")
    parser.add_argument("--out", required=True, type=Path, help="Ruta al archivo JSON de salida")
    parser.add_argument("--density", type=float, default=7850.0, help="Densidad del acero en kg/m3 (default: 7850)")
    parser.add_argument("--skip-holes", action="store_true", help="Omitir detección de perforaciones BREP (más rápido)")
    args = parser.parse_args()

    result = extract_ifc_bom(args.ifc, args.density, detect_holes=not args.skip_holes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Extracted {result['element_count']} elements | Total BREP = {result['total_brep_kg']:.2f} kg -> {args.out}")


if __name__ == "__main__":
    main()
