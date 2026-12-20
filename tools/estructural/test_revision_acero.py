"""Autoverificación de revision_acero.py contra ejemplos de diseño AISC y cálculos a mano. Imprime OK."""
import tempfile
from pathlib import Path

import revision_acero as ra

IN, KSI, KIP = 25.4, 6.894757, 4.448222  # mm, MPa, kN


def cerca(a, b, tol, msg):
    assert abs(a / b - 1) <= tol, f"{msg}: {a:.4g} vs {b:.4g}"


# AISC Design Examples E.1A: W14x132, Fy 50 ksi, KL = 30 ft -> phiPn = 893 kips (sin radios: ~1 % menos)
w14 = ra.propiedades("I", {"h": 14.7 * IN, "b": 14.7 * IN, "tw": 0.645 * IN, "tf": 1.03 * IN})
phiPc, _ = ra.compresion(w14, 50 * KSI, 360 * IN, 360 * IN, [])
cerca(phiPc / 1e3, 893 * KIP, 0.02, "E.1A compresión")

# AISC F.1-1A: W18x50 arriostrada -> phiMn = 0.9*Fy*Zx = 379 kip-ft (Zx tabla 101 in3)
w18 = ra.propiedades("I", {"h": 18.0 * IN, "b": 7.50 * IN, "tw": 0.355 * IN, "tf": 0.570 * IN})
phiM, lim = ra.flexion_x(w18, 50 * KSI, 100.0, 1.0, [])
cerca(phiM / 1e6, 379 * KIP * 0.3048, 0.02, "F.1-1A flexión")
# continuidad de F2 en Lb = Lr (ambas ramas dan 0.7 Fy Sx) y Lp tabla 5.83 ft
cerca(lim["Lp"], 5.83 * 304.8, 0.02, "Lp W18x50")
a, _ = ra.flexion_x(w18, 50 * KSI, lim["Lr"] * 0.9999, 1.0, [])
b, _ = ra.flexion_x(w18, 50 * KSI, lim["Lr"] * 1.0001, 1.0, [])
cerca(a, b, 0.002, "continuidad LTB en Lr")
# cortante W18x50: phiVn = 1.0*0.6*Fy*d*tw = 192 kips (tabla 3-2)
cerca(ra.cortante(w18, 50 * KSI) / 1e3, 192 * KIP, 0.02, "cortante W18x50")

# Filete E70 6 mm x 100 mm: 0.75*0.6*482*0.707*6*100 = 92.0 kN
r = ra.revisar_conexion({"tipo": "filete", "w_mm": "6", "L_mm": "100", "Ru_kN": "46"}, {})
cerca(r["phiRn_kN"], 92.0, 0.005, "filete")
assert abs(r["ratio"] - 0.5) < 0.01
# Perno A325-N 3/4" cortante simple: 0.75*372*285 = 79.5 kN (tabla 7-1: 17.9 kips)
r = ra.revisar_conexion({"tipo": "pernos", "grado_perno": "A325N", "d_mm": "19.05", "n": "1", "planos": "1",
                         "t_mm": "20", "lc_mm": "40", "Vu_kN": "10"}, {})
cerca(r["phiRn_kN"], 17.9 * KIP, 0.01, "perno A325N")

# Viga simple: IPE300 A572, L 6 m, wD 5, wL 10 kN/m -> 1.2D+1.6L gobierna
fila = {"id": "V", "perfil": "IPE300", "grado": "A572", "L_mm": "6000", "Lb_mm": "1000", "wD_kNm": "5", "wL_kNm": "10"}
res = ra.revisar_miembro(fila, ra.json.loads(ra.CATALOGO.read_text(encoding="utf-8")), {})
pp = ra.GAMMA_ACERO * ra.propiedades("I", {"h": 300, "b": 150, "tw": 7.1, "tf": 10.7})["A"]  # kN/m
cerca(res["Mux_kNm"], (1.2 * (5 + pp) + 1.6 * 10) * 36 / 8, 1e-6, "momento combinación")
assert res["combo"].startswith("B.2.4-2"), res["combo"]

# Flujo completo con las plantillas
with tempfile.TemporaryDirectory() as d:
    ra.plantilla(d)
    m, c, err = ra.revisar(Path(d) / "miembros.csv", Path(d) / "conexiones.csv", Path(d) / "proyecto.json",
                           Path(d) / "out")
    assert not err and len(m) == 2 and len(c) == 2, err
    assert (Path(d) / "out" / "ratios_miembros.csv").exists()
print("OK")
