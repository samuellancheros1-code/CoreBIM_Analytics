"""Análisis 3D de pórticos y cerchas de acero (PyNite, MIT) + revisión NSR-10 F.2 / AISC 360-10 por pieza.

Primer motor de la app local de análisis estructural. Arma el modelo de barras desde un JSON (que puede venir
del IFC, del DXF 3D o de un .e2k/.s2k), lo resuelve con PyNite (lineal o P-Delta) para los casos D, L, Lr, W, E
y las combinaciones NSR-10 B.2.4 de `revision_acero.py`, y pasa las fuerzas de cada barra y cada combinación a
`revision_acero.revisar_miembro` en modo directo. Resultado: ratio demanda/capacidad por pieza y un JSON con
desplazamientos y diagramas para el visor.

Convención del modelo (igual que IFC): mm, kN, kN/m; eje Z vertical hacia arriba. Fuerzas en barras con la
convención de `revision_acero.py`: P + compresión, - tensión. Todo resultado es PRELIMINAR: lo revisa y firma un
ingeniero civil con matrícula. No incluye sismo dinámico (espectro), placas base ni conexiones a momento.

Uso (desde la raíz del repo):
    py tools/estructural/analisis_portico.py ejemplo <carpeta>                    # modelo.json de ejemplo (nave)
    py tools/estructural/analisis_portico.py analizar modelo.json --out <carpeta> [--pdelta] [--proyecto p.json]

Formato de modelo.json:
    nudos:   {"N1": [x, y, z], ...}                                  (mm)
    barras:  [{"id", "ni", "nj", "perfil", "grado", "tipo_elemento", "rot_deg"?, "Kx"?, "Ky"?, "Lb_mm"?, "Cb"?,
               "articulada_i"?, "articulada_j"?, "solo_tension"?}]   (articulada = libera giros en ese extremo)
    apoyos:  {"N1": "empotrado" | "articulado" | "rodillo_x" | [DX, DY, DZ, RX, RY, RZ] (true = restringido)}
    cargas_barra: [{"caso": "D|L|Lr|W|E", "barra", "dir": "X|Y|Z" (global), "w_kNm"}]  (+ = sentido del eje)
    cargas_nudo:  [{"caso", "nudo", "dir": "X|Y|Z", "P_kN"}]
    peso_propio: true (por defecto) -> se suma al caso D

Orientación de perfiles con rot_deg = 0: vigas con el alma vertical; columnas con el alma en el plano X-Z (el eje
fuerte resiste cargas en X). rot_deg = 90 gira el perfil sobre su eje. Las varillas solo-tensión no se revisan a
flexión por peso propio.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import revision_acero as ra  # noqa: E402

try:
    from Pynite import FEModel3D
except ImportError:  # pragma: no cover
    sys.exit("Falta PyNite: py -m pip install PyNiteFEA==3.3.0")

N_PUNTOS = 11  # puntos por barra en los diagramas del visor


# El modelo usa Z vertical (IFC); PyNite orienta los ejes locales con Y vertical. Rotación propia (det = +1):
# PyNite (X, Y, Z) = modelo (x, z, -y)
def _a_pynite(x, y, z):
    return x, z, -y


def _de_pynite(X, Y, Z):
    return X, -Z, Y


_DIR_PYNITE = {"X": ("FX", 1.0), "Y": ("FZ", -1.0), "Z": ("FY", 1.0)}
_APOYOS = {
    "empotrado": [True] * 6,
    "articulado": [True, True, True, False, False, False],
    "rodillo_x": [False, True, True, False, False, False],  # libre en X del modelo
}


def _restricciones(valor):
    if isinstance(valor, str):
        r = _APOYOS.get(valor.lower())
        if r is None:
            raise ValueError(f"apoyo '{valor}' no reconocido ({', '.join(_APOYOS)} o lista de 6 booleanos)")
    else:
        r = [bool(v) for v in valor]
        if len(r) != 6:
            raise ValueError("un apoyo como lista necesita 6 valores: DX, DY, DZ, RX, RY, RZ")
    dx, dy, dz, rx, ry, rz = r
    # mismo cambio de ejes que las coordenadas: (X, Y, Z)_pynite = (x, z, -y)
    return dict(support_DX=dx, support_DY=dz, support_DZ=dy, support_RX=rx, support_RY=rz, support_RZ=ry)


def construir(modelo: dict, catalogo: dict):
    """Devuelve (FEModel3D, propiedades por barra, casos usados)."""
    m = FEModel3D()
    for nid, (x, y, z) in modelo["nudos"].items():
        m.add_node(nid, *_a_pynite(float(x), float(y), float(z)))
    for nid, valor in modelo.get("apoyos", {}).items():
        m.def_support(nid, **_restricciones(valor))
    props = {}
    for b in modelo["barras"]:
        forma, dims = ra.dims_perfil(b["perfil"].strip(), catalogo)
        p = ra.propiedades(forma, dims)
        mat = f"acero_{b.get('grado', 'A36')}"
        if mat not in m.materials:
            fy, _, _ = ra.material(b.get("grado", ""))
            m.add_material(mat, ra.E, ra.G, 0.3, ra.GAMMA_ACERO, fy)
        sec = f"sec_{b['perfil']}"
        if sec not in m.sections:
            # PyNite: Iz = eje fuerte (flexión en el plano vertical local x-y), Iy = eje débil
            m.add_section(sec, p["A"], p["Iy"], p["Ix"], p["J"])
        m.add_member(b["id"], b["ni"], b["nj"], mat, sec, rotation=float(b.get("rot_deg", 0)),
                     tension_only=bool(b.get("solo_tension", False)))
        ai, aj = bool(b.get("articulada_i")), bool(b.get("articulada_j"))
        if ai or aj:
            m.def_releases(b["id"], Ryi=ai, Rzi=ai, Ryj=aj, Rzj=aj)
        props[b["id"]] = (forma, p)

    casos = set()
    if modelo.get("peso_propio", True):
        m.add_member_self_weight("FY", -1.0, case="D")
        casos.add("D")
    for c in modelo.get("cargas_barra", []):
        d, s = _DIR_PYNITE[c["dir"].upper()]
        w = s * float(c["w_kNm"])  # kN/m = N/mm
        m.add_member_dist_load(c["barra"], d, w, w, case=c["caso"])
        casos.add(c["caso"])
    for c in modelo.get("cargas_nudo", []):
        d, s = _DIR_PYNITE[c["dir"].upper()]
        m.add_node_load(c["nudo"], d, s * float(c["P_kN"]) * 1e3, case=c["caso"])
        casos.add(c["caso"])
    desconocidos = casos - set(ra.CASOS)
    if desconocidos:
        raise ValueError(f"casos de carga no reconocidos: {sorted(desconocidos)} (use {', '.join(ra.CASOS)})")
    return m, props, casos


def combinaciones(casos: set) -> dict:
    """Combinaciones NSR-10 B.2.4 que tienen al menos un caso presente (sin repetir las que quedan iguales)."""
    out, vistas = {}, set()
    for nombre, fac in ra.COMBOS.items():
        f = {c: v for c, v in fac.items() if c in casos}
        clave = tuple(sorted(f.items()))
        if f and clave not in vistas:
            vistas.add(clave)
            # nombre con los factores que de verdad quedan (p. ej. "B.2.4-5 1.2D" si no hay E ni L)
            out[nombre.split()[0] + " " + "+".join(f"{v:g}{c}" for c, v in f.items()).replace("+-", "-")] = f
    return out


def _fuerzas(miembro, combo):
    """Envolvente de la barra en un combo (N, N*mm): compresión máx., tensión máx., |Mz|, |My|, |Vy|, |Vz|."""
    return (max(miembro.max_axial(combo), 0.0), min(miembro.min_axial(combo), 0.0),
            max(abs(miembro.max_moment("Mz", combo)), abs(miembro.min_moment("Mz", combo))),
            max(abs(miembro.max_moment("My", combo)), abs(miembro.min_moment("My", combo))),
            max(abs(miembro.max_shear("Fy", combo)), abs(miembro.min_shear("Fy", combo))),
            max(abs(miembro.max_shear("Fz", combo)), abs(miembro.min_shear("Fz", combo))))


def analizar(modelo: dict, proyecto: dict | None = None, pdelta: bool = False) -> dict:
    proyecto = proyecto or {}
    catalogo = json.loads(ra.CATALOGO.read_text(encoding="utf-8"))
    m, props, casos = construir(modelo, catalogo)
    combos = combinaciones(casos)
    for nombre, f in combos.items():
        m.add_load_combo(nombre, f)
    servicio = {c: 1.0 for c in ("D", "L", "Lr") if c in casos}
    m.add_load_combo("servicio D+L+Lr", servicio)
    if pdelta:
        m.analyze_PDelta(check_stability=True)
    else:
        # analyze() es lineal pero itera los miembros solo-tensión (varillas de arriostramiento)
        m.analyze(check_stability=True)

    barras_in = {b["id"]: b for b in modelo["barras"]}
    res_barras, diagramas = [], {}
    for bid, b in barras_in.items():
        mb = m.members[bid]
        L = mb.L()
        peor = None
        for combo in combos:
            Pc, Pt, Mz, My, Vy, _ = _fuerzas(mb, combo)
            if b.get("solo_tension"):
                # varilla/tensor: la flexión por peso propio no se revisa (trabaja a tensión pura)
                Pc, Mz, My, Vy = 0.0, 0.0, 0.0, 0.0
            for P in {Pc, Pt} if (Pc or Pt) else {0.0}:
                fila = {"id": bid, "tipo_elemento": b.get("tipo_elemento", ""), "perfil": b["perfil"],
                        "grado": b.get("grado", ""), "L_mm": f"{L:.1f}",
                        **{k: str(b[k]) for k in ("Kx", "Ky", "Lx_mm", "Ly_mm", "Lb_mm", "Cb", "An_mm2", "U")
                           if k in b},
                        "Pu_kN": f"{P / 1e3:.4f}", "Mux_kNm": f"{Mz / 1e6:.4f}", "Muy_kNm": f"{My / 1e6:.4f}",
                        "Vu_kN": f"{Vy / 1e3:.4f}"}
                r = ra.revisar_miembro(fila, catalogo, proyecto)
                r["combo"] = combo
                if peor is None or r["ratio_max"] > peor["ratio_max"]:
                    peor = r
        # deflexión de servicio relativa a la cuerda (vigas, correas, cerchas)
        if (b.get("tipo_elemento") or "").lower() not in ("columna", "riostra"):
            d = max(abs(mb.max_deflection("dy", "servicio D+L+Lr")), abs(mb.min_deflection("dy", "servicio D+L+Lr")))
            d_rel = max(abs(v) for v in mb.rel_deflection_array("dy", N_PUNTOS, "servicio D+L+Lr")[1])
            lim = float(b.get("lim_def", proyecto.get("lim_def_cubierta", 240)))
            r_def = d_rel / (L / lim) if d_rel > 0 else 0.0
            peor["delta_servicio_mm"] = round(float(d_rel), 2)
            peor["ratio_def"] = round(float(r_def), 3)
            peor["delta_abs_mm"] = round(float(d), 2)
            if r_def > peor["ratio_max"]:
                peor["ratio_max"], peor["modo"] = float(r_def), f"deflexión servicio (L/{lim:g})"
                if r_def > 1.0:
                    peor["estado"] = "NO CUMPLE"
        peor["fuente"] = "PyNite " + ("P-Delta" if pdelta else "lineal")
        res_barras.append(peor)
        gov = peor["combo"] if peor["combo"] in combos else next(iter(combos))
        diagramas[bid] = {
            "combo": gov,
            "Mz_kNm": [round(v / 1e6, 3) for v in mb.moment_array("Mz", N_PUNTOS, gov)[1]],
            "My_kNm": [round(v / 1e6, 3) for v in mb.moment_array("My", N_PUNTOS, gov)[1]],
            "P_kN": [round(v / 1e3, 3) for v in mb.axial_array(N_PUNTOS, gov)[1]],
        }

    desplaz = {}
    for combo in list(combos) + ["servicio D+L+Lr"]:
        desplaz[combo] = {nid: [round(v, 3) for v in _de_pynite(n.DX[combo], n.DY[combo], n.DZ[combo])]
                          for nid, n in m.nodes.items()}
    reacciones = {}
    for nid, valor in modelo.get("apoyos", {}).items():
        n = m.nodes[nid]
        reacciones[nid] = {c: [round(v / 1e3, 3) for v in _de_pynite(n.RxnFX[c], n.RxnFY[c], n.RxnFZ[c])]
                           for c in combos}
    return {"aviso": "PRELIMINAR: para revisión y firma del ingeniero responsable",
            "analisis": "P-Delta" if pdelta else "lineal", "combinaciones": combos,
            "barras": res_barras, "diagramas": diagramas, "desplazamientos_mm": desplaz,
            "reacciones_kN": reacciones}


def ejemplo(carpeta):
    """Nave a dos aguas de 12 m de luz, 2 pórticos a 6 m, columnas empotradas, correas como carga."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    nudos, barras, apoyos, cargas = {}, [], {}, []
    for k, y in enumerate((0, 6000)):
        nudos.update({f"B1-{k}": [0, y, 0], f"B2-{k}": [12000, y, 0], f"A1-{k}": [0, y, 6000],
                      f"A2-{k}": [12000, y, 6000], f"CU-{k}": [6000, y, 7200]})
        apoyos[f"B1-{k}"] = apoyos[f"B2-{k}"] = "empotrado"
        barras += [
            {"id": f"C1-{k}", "ni": f"B1-{k}", "nj": f"A1-{k}", "perfil": "HEA200", "grado": "A572",
             "tipo_elemento": "columna", "Kx": 1.0, "Ky": 1.0, "Ly_mm": 3000},
            {"id": f"C2-{k}", "ni": f"B2-{k}", "nj": f"A2-{k}", "perfil": "HEA200", "grado": "A572",
             "tipo_elemento": "columna", "Kx": 1.0, "Ky": 1.0, "Ly_mm": 3000},
            {"id": f"V1-{k}", "ni": f"A1-{k}", "nj": f"CU-{k}", "perfil": "IPE300", "grado": "A572",
             "tipo_elemento": "viga", "Lb_mm": 1500},
            {"id": f"V2-{k}", "ni": f"CU-{k}", "nj": f"A2-{k}", "perfil": "IPE300", "grado": "A572",
             "tipo_elemento": "viga", "Lb_mm": 1500},
        ]
        for v in (f"V1-{k}", f"V2-{k}"):
            # cubierta 0.25 kPa D y 0.50 kPa Lr x 6 m de ancho aferente (valores de EJEMPLO)
            cargas += [{"caso": "D", "barra": v, "dir": "Z", "w_kNm": -1.5},
                       {"caso": "Lr", "barra": v, "dir": "Z", "w_kNm": -3.0}]
        cargas.append({"caso": "W", "barra": f"C1-{k}", "dir": "X", "w_kNm": 2.4})
    for n in ("A1", "A2", "CU"):  # vigas de amarre articuladas en la dirección longitudinal
        barras.append({"id": f"AM-{n}", "ni": f"{n}-0", "nj": f"{n}-1", "perfil": "HSS100X100X4", "grado": "A500",
                       "tipo_elemento": "riostra", "articulada_i": True, "articulada_j": True})
    for lado in ("1", "2"):  # arriostramiento longitudinal: cruz de varilla solo a tensión en cada fachada
        for bid, ni, nj in ((f"XA-{lado}", f"B{lado}-0", f"A{lado}-1"), (f"XB-{lado}", f"B{lado}-1", f"A{lado}-0")):
            barras.append({"id": bid, "ni": ni, "nj": nj, "perfil": "RD16", "grado": "A36", "tipo_elemento": "riostra",
                           "articulada_i": True, "articulada_j": True, "solo_tension": True})
    modelo = {"_nota": "Modelo de EJEMPLO. Cargas y apoyos los fija el ingeniero con NSR-10 Título B.",
              "nudos": nudos, "barras": barras, "apoyos": apoyos, "cargas_barra": cargas, "peso_propio": True}
    (carpeta / "modelo.json").write_text(json.dumps(modelo, indent=2, ensure_ascii=False), encoding="utf-8")
    return carpeta / "modelo.json"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("ejemplo")
    e.add_argument("carpeta")
    a = sub.add_parser("analizar")
    a.add_argument("modelo")
    a.add_argument("--out", required=True)
    a.add_argument("--proyecto")
    a.add_argument("--pdelta", action="store_true")
    args = ap.parse_args()
    if args.cmd == "ejemplo":
        print(f"Escrito {ejemplo(args.carpeta)}")
        return
    modelo = json.loads(Path(args.modelo).read_text(encoding="utf-8"))
    proyecto = json.loads(Path(args.proyecto).read_text(encoding="utf-8")) if args.proyecto else {}
    res = analizar(modelo, proyecto, args.pdelta)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "resultados.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
    cols = list(dict.fromkeys(k for r in res["barras"] for k in r))
    ra.escribir_csv(out / "ratios_barras.csv", res["barras"], cols)
    print(res["aviso"])
    for r in sorted(res["barras"], key=lambda r: -r["ratio_max"]):
        print(f"  {r['id']:<8} {r['perfil']:<14} ratio {r['ratio_max']:.2f}  {r['estado']:<10} {r['modo']}"
              f"  ({r['combo']})")
    print(f"Resultados en {out}")


if __name__ == "__main__":
    main()
