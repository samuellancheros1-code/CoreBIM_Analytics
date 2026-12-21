"""Servicio local del módulo Estructural de CoreBIM Analytics (FastAPI en 127.0.0.1).

La app web (npm run dev) le pide aquí lo que necesita Python: convertir un IFC a modelo de barras, analizar con
PyNite y revisar con NSR-10 F.2. Solo escucha en este PC (127.0.0.1) y solo acepta peticiones de la app local;
los archivos IFC se procesan en una carpeta temporal y se borran al terminar. Nada sale del equipo.

Uso (desde la raíz del repo):
    py -m pip install -r tools/estructural/requirements.txt
    py tools/estructural/servidor.py            # http://127.0.0.1:8765
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

import uvicorn  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import analisis_portico as ap  # noqa: E402
from ifc_a_modelo import ifc_a_modelo  # noqa: E402

PUERTO = 8765
MAX_IFC_MB = 300
ORIGENES = [f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in (3000, 4173, 5173)]

app = FastAPI(title="CoreBIM Estructural (local)", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=ORIGENES, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type"])


@app.middleware("http")
async def solo_app_local(request, call_next):
    # CORS no frena los POST "simples" de otras páginas abiertas en el navegador: se rechazan aquí.
    origen = request.headers.get("origin")
    if origen and origen not in ORIGENES:
        return JSONResponse({"detail": "Origen no permitido"}, status_code=403)
    return await call_next(request)


class PeticionAnalisis(BaseModel):
    modelo: dict
    proyecto: dict = {}
    pdelta: bool = False


@app.get("/salud")
def salud():
    return {"ok": True, "motor": "PyNite", "norma": "NSR-10 B.2.4 / F.2 (AISC 360-10 LRFD)"}


@app.get("/ejemplo")
def ejemplo():
    import json
    with tempfile.TemporaryDirectory() as d:
        return json.loads(ap.ejemplo(d).read_text(encoding="utf-8"))


@app.post("/ifc-a-modelo")
async def convertir_ifc(archivo: UploadFile = File(...), tol: float = Form(400.0), apoyos: str = Form("articulado")):
    if not (archivo.filename or "").lower().endswith(".ifc"):
        raise HTTPException(400, "Solo se aceptan archivos .ifc")
    if apoyos not in ("articulado", "empotrado"):
        raise HTTPException(400, "apoyos debe ser 'articulado' o 'empotrado'")
    if not 1 <= tol <= 2000:
        raise HTTPException(400, "tol debe estar entre 1 y 2000 mm")
    with tempfile.TemporaryDirectory() as d:
        ruta = Path(d) / "modelo.ifc"
        total = 0
        with ruta.open("wb") as fh:
            while trozo := await archivo.read(1 << 20):
                total += len(trozo)
                if total > MAX_IFC_MB << 20:
                    raise HTTPException(413, f"El IFC supera {MAX_IFC_MB} MB")
                fh.write(trozo)
        try:
            modelo = ifc_a_modelo(ruta, tol=tol, apoyos=apoyos)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    modelo["_fuente"] = Path(archivo.filename).name
    return modelo


@app.post("/analizar")
def analizar(p: PeticionAnalisis):
    try:
        return ap.analizar(p.modelo, p.proyecto, p.pdelta)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, f"Modelo inválido: {e}") from e
    except Exception as e:  # noqa: BLE001  (PyNite: estructura inestable, matriz singular)
        msg = str(e)
        if "singular" in msg.lower() or "unstable" in msg.lower():
            msg = ("La estructura es inestable (mecanismo): revise apoyos, uniones articuladas y que todas las "
                   "barras estén conectadas.")
        raise HTTPException(422, msg) from e


if __name__ == "__main__":
    print(f"CoreBIM Estructural escuchando en http://127.0.0.1:{PUERTO} (solo este equipo). Ctrl+C para salir.")
    uvicorn.run(app, host="127.0.0.1", port=PUERTO, log_level="warning")
