"""Autoverificacion del puente: dibuja el portico de ejemplo, lo pasa a DWG con AutoCAD,
lo vuelve a leer y comprueba medidas, cotas y llamadas de material.
Uso: py tools/autocad/test_acad_bridge.py   (requiere AutoCAD completo instalado)"""
import os
import tempfile

import acad_bridge as ab

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp()
dwg = ab.dibujar(os.path.join(here, "ejemplo_portico.json"), os.path.join(tmp, "portico.dwg"))
r = ab.analizar(dwg, os.path.join(tmp, "analisis"))

assert r["unidades"] == "mm", r["unidades"]
assert r["n_cotas"] == 2
capas = r["capas"]
# 2 columnas 200x6000 + viga 8200x300 (perimetros)
assert abs(capas["PERFILES"]["longitud"] - (2 * 12400 + 17000)) < 1, capas["PERFILES"]
assert abs(capas["PERFILES"]["area_cerrada"] - (2 * 200 * 6000 + 8200 * 300)) < 1
assert r["diametros_circulos"] == {"22.0": 4}
assert len(r["textos_material"]) == 3, r["textos_material"]
med = sorted(float(l.split(",")[1]) for l in open(os.path.join(tmp, "analisis", "cotas.csv"), encoding="utf-8-sig").readlines()[1:])
assert med == [6000.0, 8000.0], med
ab.render(dwg, os.path.join(tmp, "portico.png"))
print("OK puente AutoCAD:", tmp)
