/**
 * StructuralModule.tsx
 * Módulo Estructural: modelo de barras (desde IFC, ejemplo o JSON), cargas por caso, análisis PyNite
 * (lineal o P-Delta) y revisión NSR-10 F.2 / AISC 360-10 hechos por el servicio Python local
 * (tools/estructural/servidor.py en 127.0.0.1:8765). Visor three.js con colores por ratio, deformada y
 * diagrama de momentos de la barra seleccionada. Todo resultado es PRELIMINAR y lo firma un ingeniero.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine } from 'recharts';
import {
  Activity, AlertTriangle, Download, FileUp, Loader2, Play, Plus, Server, Trash2, Upload, X,
} from 'lucide-react';

const API = 'http://127.0.0.1:8765';
const CASOS = ['D', 'L', 'Lr', 'W', 'E'] as const;
const DIRS = ['X', 'Y', 'Z'] as const;

// ─── Tipos (mismo formato que tools/estructural/analisis_portico.py) ─────────
type Vec3 = [number, number, number];
interface Barra {
  id: string; ni: string; nj: string; perfil: string; grado?: string; tipo_elemento?: string;
  rot_deg?: number; articulada_i?: boolean; articulada_j?: boolean; solo_tension?: boolean;
  [k: string]: unknown;
}
interface CargaBarra { caso: string; barra: string; dir: string; w_kNm: number }
export interface Modelo {
  nudos: Record<string, Vec3>;
  barras: Barra[];
  apoyos: Record<string, string | boolean[]>;
  cargas_barra?: CargaBarra[];
  cargas_nudo?: { caso: string; nudo: string; dir: string; P_kN: number }[];
  peso_propio?: boolean;
  avisos?: string[];
  _fuente?: string;
  [k: string]: unknown;
}
interface ResBarra {
  id: string; perfil: string; tipo_elemento: string; ratio_max: number; estado: string; modo: string;
  combo: string; Pu_kN: number; Mux_kNm: number; Muy_kNm: number; Vu_kN: number; notas: string;
  sugerencia: string; delta_servicio_mm?: number; L_mm: number; [k: string]: unknown;
}
interface Resultados {
  aviso: string; analisis: string; combinaciones: Record<string, Record<string, number>>;
  barras: ResBarra[];
  diagramas: Record<string, { combo: string; Mz_kNm: number[]; My_kNm: number[]; P_kN: number[] }>;
  desplazamientos_mm: Record<string, Record<string, Vec3>>;
  reacciones_kN: Record<string, Record<string, Vec3>>;
}
/** Carga repartida aplicada a todas las barras de un tipo (se expande al analizar). */
interface CargaGrupo { tipo: string; caso: string; dir: string; w_kNm: number }

const BTN = 'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors';

function cn(...c: (string | false | undefined | null)[]) { return c.filter(Boolean).join(' '); }

function colorRatio(r: number | undefined): number {
  if (r === undefined) return 0x94a3b8;
  if (r > 1.0) return 0xef4444;
  if (r >= 0.9) return 0xf59e0b;
  return 0x10b981;
}

// Modelo con Z arriba (mm) -> three.js con Y arriba (m)
const toThree = (p: Vec3) => new THREE.Vector3(p[0] / 1000, p[2] / 1000, -p[1] / 1000);

function descargar(nombre: string, contenido: string, tipo = 'application/json') {
  const url = URL.createObjectURL(new Blob([contenido], { type: tipo }));
  const a = document.createElement('a');
  a.href = url; a.download = nombre; a.click();
  URL.revokeObjectURL(url);
}

function aCSV(filas: ResBarra[]): string {
  const cols = ['id', 'tipo_elemento', 'perfil', 'grado', 'L_mm', 'ratio_max', 'estado', 'modo', 'combo', 'Pu_kN',
    'Mux_kNm', 'Muy_kNm', 'Vu_kN', 'delta_servicio_mm', 'sugerencia', 'notas'];
  const esc = (v: unknown) => {
    const s = v === undefined || v === null ? '' : typeof v === 'number' ? v.toFixed(3).replace('.', ',') : String(v);
    return /[;"\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return '\uFEFF' + [cols.join(';'), ...filas.map(f => cols.map(c => esc(f[c])).join(';'))].join('\n');
}

// ─── Visor 3D del modelo analítico ───────────────────────────────────────────
function VisorBarras({ modelo, ratios, desplaz, escalaDef, seleccion, onSeleccion }: {
  modelo: Modelo; ratios: Record<string, number>; desplaz: Record<string, Vec3> | null; escalaDef: number;
  seleccion: string | null; onSeleccion: (id: string | null) => void;
}) {
  const montaje = useRef<HTMLDivElement>(null);
  const estado = useRef<{
    renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera;
    controls: OrbitControls; grupo: THREE.Group; raf: number;
  } | null>(null);
  const encuadrado = useRef<string>('');

  useEffect(() => {
    const el = montaje.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    renderer.setClearColor(0x0f172a);
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 0.7));
    const luz = new THREE.DirectionalLight(0xffffff, 0.8);
    luz.position.set(20, 40, 30);
    scene.add(luz);
    const camera = new THREE.PerspectiveCamera(45, el.clientWidth / el.clientHeight, 0.05, 5000);
    camera.position.set(15, 12, 15);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    const grupo = new THREE.Group();
    scene.add(grupo);
    const loop = () => {
      controls.update();
      renderer.render(scene, camera);
      estado.current!.raf = requestAnimationFrame(loop);
    };
    estado.current = { renderer, scene, camera, controls, grupo, raf: 0 };
    loop();
    const ro = new ResizeObserver(() => {
      camera.aspect = el.clientWidth / Math.max(el.clientHeight, 1);
      camera.updateProjectionMatrix();
      renderer.setSize(el.clientWidth, el.clientHeight);
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      cancelAnimationFrame(estado.current?.raf ?? 0);
      controls.dispose();
      renderer.dispose();
      el.removeChild(renderer.domElement);
      estado.current = null;
      encuadrado.current = ''; // la escena nueva (StrictMode o remontaje) se vuelve a encuadrar
    };
  }, []);

  // Selección por clic
  useEffect(() => {
    const st = estado.current;
    if (!st) return;
    const ray = new THREE.Raycaster();
    let abajo = { x: 0, y: 0 };
    const down = (e: PointerEvent) => { abajo = { x: e.clientX, y: e.clientY }; };
    const up = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - abajo.x, e.clientY - abajo.y) > 4) return; // fue un arrastre de órbita
      const r = st.renderer.domElement.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1,
        -((e.clientY - r.top) / r.height) * 2 + 1), st.camera);
      const hit = ray.intersectObjects(st.grupo.children.filter(o => o.userData.barra), false)[0];
      onSeleccion(hit ? (hit.object.userData.barra as string) : null);
    };
    const c = st.renderer.domElement;
    c.addEventListener('pointerdown', down);
    c.addEventListener('pointerup', up);
    return () => { c.removeEventListener('pointerdown', down); c.removeEventListener('pointerup', up); };
  }, [onSeleccion]);

  // Dibujo del modelo
  useEffect(() => {
    const st = estado.current;
    if (!st) return;
    const g = st.grupo;
    g.children.slice().forEach(o => {
      g.remove(o);
      (o as THREE.Mesh).geometry?.dispose();
      const m = (o as THREE.Mesh).material as THREE.Material | undefined;
      m?.dispose();
    });
    const caja = new THREE.Box3();
    Object.values(modelo.nudos).forEach(p => caja.expandByPoint(toThree(p)));
    const tam = caja.getSize(new THREE.Vector3()).length() || 10;
    const radio = Math.max(tam / 400, 0.02);
    const eje = new THREE.Vector3(0, 1, 0);

    for (const b of modelo.barras) {
      const pi = modelo.nudos[b.ni], pj = modelo.nudos[b.nj];
      if (!pi || !pj) continue;
      const a = toThree(pi), c = toThree(pj);
      const L = a.distanceTo(c);
      const sel = b.id === seleccion;
      const geo = new THREE.CylinderGeometry(sel ? radio * 2 : radio, sel ? radio * 2 : radio, L, 8);
      const mat = new THREE.MeshStandardMaterial({ color: sel ? 0x38bdf8 : colorRatio(ratios[b.id]), roughness: 0.6 });
      const m = new THREE.Mesh(geo, mat);
      m.position.copy(a.clone().add(c).multiplyScalar(0.5));
      m.quaternion.setFromUnitVectors(eje, c.clone().sub(a).normalize());
      m.userData.barra = b.id;
      g.add(m);
    }
    // Apoyos: cubo = empotrado, cono = articulado/otro
    for (const [nid, tipo] of Object.entries(modelo.apoyos || {})) {
      const p = modelo.nudos[nid];
      if (!p) continue;
      const emp = tipo === 'empotrado';
      const geo = emp ? new THREE.BoxGeometry(radio * 8, radio * 3, radio * 8) : new THREE.ConeGeometry(radio * 5, radio * 8, 4);
      const m = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: 0x8b5cf6 }));
      m.position.copy(toThree(p)).add(new THREE.Vector3(0, emp ? -radio * 1.5 : -radio * 4, 0));
      g.add(m);
    }
    // Deformada (rectas entre nudos desplazados, escala ampliada)
    if (desplaz && escalaDef > 0) {
      const pts: THREE.Vector3[] = [];
      for (const b of modelo.barras) {
        for (const n of [b.ni, b.nj]) {
          const p = modelo.nudos[n], d = desplaz[n] ?? [0, 0, 0];
          pts.push(toThree([p[0] + d[0] * escalaDef, p[1] + d[1] * escalaDef, p[2] + d[2] * escalaDef]));
        }
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      g.add(new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: 0xfbbf24 })));
    }
    // Encuadre solo cuando cambia el modelo
    const clave = `${Object.keys(modelo.nudos).length}-${modelo.barras.length}-${modelo._fuente ?? ''}`;
    if (encuadrado.current !== clave && !caja.isEmpty()) {
      encuadrado.current = clave;
      const centro = caja.getCenter(new THREE.Vector3());
      st.controls.target.copy(centro);
      st.camera.position.copy(centro.clone().add(new THREE.Vector3(tam * 0.8, tam * 0.6, tam * 0.9)));
      st.camera.far = tam * 50;
      st.camera.updateProjectionMatrix();
      const grid = new THREE.GridHelper(Math.ceil(tam * 1.5), 20, 0x334155, 0x1e293b);
      grid.position.set(centro.x, caja.min.y, centro.z);
      st.scene.children.filter(o => o.userData.grid).forEach(o => st.scene.remove(o));
      grid.userData.grid = true;
      st.scene.add(grid);
    }
  }, [modelo, ratios, desplaz, escalaDef, seleccion]);

  return <div ref={montaje} className="w-full h-full" />;
}

// ─── Módulo principal ────────────────────────────────────────────────────────
export default function StructuralModule({ ifcFile }: { ifcFile: File | null }) {
  const [servidor, setServidor] = useState<'?' | 'ok' | 'off'>('?');
  const [modelo, setModelo] = useState<Modelo | null>(null);
  const [res, setRes] = useState<Resultados | null>(null);
  const [cargando, setCargando] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pdelta, setPdelta] = useState(false);
  const [apoyosIfc, setApoyosIfc] = useState<'articulado' | 'empotrado'>('articulado');
  const [grupos, setGrupos] = useState<CargaGrupo[]>([]);
  const [seleccion, setSeleccion] = useState<string | null>(null);
  const [comboDef, setComboDef] = useState<string>('');
  const [escalaDef, setEscalaDef] = useState(20);
  const inputIfc = useRef<HTMLInputElement>(null);
  const inputJson = useRef<HTMLInputElement>(null);

  const probar = useCallback(async () => {
    try {
      const r = await fetch(`${API}/salud`);
      setServidor(r.ok ? 'ok' : 'off');
    } catch { setServidor('off'); }
  }, []);
  useEffect(() => { probar(); }, [probar]);

  const nuevoModelo = (m: Modelo) => {
    setModelo(m); setRes(null); setSeleccion(null); setError(null);
    const tipos = new Set(m.barras.map(b => b.tipo_elemento || 'miembro'));
    // Cargas sugeridas vacías para vigas/correas cuando el modelo viene sin cargas
    if (!(m.cargas_barra?.length) && !(m.cargas_nudo?.length)) {
      setGrupos([...tipos].filter(t => t === 'correa' || t === 'viga').slice(0, 1)
        .map(t => ({ tipo: t, caso: 'D', dir: 'Z', w_kNm: 0 })));
    } else setGrupos([]);
  };

  const pedir = async <T,>(etiqueta: string, fn: () => Promise<Response>): Promise<T | null> => {
    setCargando(etiqueta); setError(null);
    try {
      const r = await fn();
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || `Error ${r.status}`);
      setServidor('ok');
      return j as T;
    } catch (e) {
      const msg = e instanceof TypeError ? 'No hay conexión con el servicio Python local (ver instrucciones).' : (e as Error).message;
      if (e instanceof TypeError) setServidor('off');
      setError(msg);
      return null;
    } finally { setCargando(null); }
  };

  const cargarEjemplo = async () => {
    const m = await pedir<Modelo>('Cargando ejemplo…', () => fetch(`${API}/ejemplo`));
    if (m) nuevoModelo({ ...m, _fuente: 'ejemplo: nave 12 m' });
  };

  const convertirIfc = async (f: File) => {
    const fd = new FormData();
    fd.append('archivo', f);
    fd.append('apoyos', apoyosIfc);
    const m = await pedir<Modelo>(`Convirtiendo ${f.name}…`, () => fetch(`${API}/ifc-a-modelo`, { method: 'POST', body: fd }));
    if (m) nuevoModelo(m);
  };

  const abrirJson = async (f: File) => {
    try {
      const m = JSON.parse(await f.text()) as Modelo;
      if (!m.nudos || !Array.isArray(m.barras)) throw new Error('El JSON no tiene "nudos" y "barras"');
      nuevoModelo({ ...m, _fuente: f.name });
    } catch (e) { setError(`No se pudo leer ${f.name}: ${(e as Error).message}`); }
  };

  const modeloConCargas = useMemo<Modelo | null>(() => {
    if (!modelo) return null;
    const extra: CargaBarra[] = [];
    for (const g of grupos) {
      if (!g.w_kNm) continue;
      for (const b of modelo.barras) {
        if ((b.tipo_elemento || 'miembro') === g.tipo) extra.push({ caso: g.caso, barra: b.id, dir: g.dir, w_kNm: g.w_kNm });
      }
    }
    return { ...modelo, cargas_barra: [...(modelo.cargas_barra || []), ...extra] };
  }, [modelo, grupos]);

  const analizar = async () => {
    if (!modeloConCargas) return;
    const r = await pedir<Resultados>(pdelta ? 'Analizando (P-Delta)…' : 'Analizando…', () => fetch(`${API}/analizar`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ modelo: modeloConCargas, pdelta }),
    }));
    if (r) {
      setRes(r);
      const combos = Object.keys(r.desplazamientos_mm);
      setComboDef(combos.find(c => c.startsWith('servicio')) || combos[0] || '');
    }
  };

  const ratios = useMemo(() => Object.fromEntries((res?.barras || []).map(b => [b.id, b.ratio_max])), [res]);
  const ordenadas = useMemo(() => [...(res?.barras || [])].sort((a, b) => b.ratio_max - a.ratio_max), [res]);
  const conteo = useMemo(() => {
    const c: Record<string, number> = {};
    (res?.barras || []).forEach(b => { c[b.estado] = (c[b.estado] || 0) + 1; });
    return c;
  }, [res]);
  const tipos = useMemo(() => [...new Set((modelo?.barras || []).map(b => b.tipo_elemento || 'miembro'))], [modelo]);
  const sel = res?.barras.find(b => b.id === seleccion);
  const selModelo = modelo?.barras.find(b => b.id === seleccion);
  const diag = seleccion && res ? res.diagramas[seleccion] : undefined;
  const datosDiag = useMemo(() => {
    if (!diag || !sel) return [];
    const n = diag.Mz_kNm.length;
    return diag.Mz_kNm.map((m, i) => ({ x: +(sel.L_mm * i / (n - 1) / 1000).toFixed(2), Mz: m, My: diag.My_kNm[i] }));
  }, [diag, sel]);
  const maxDesp = useMemo(() => {
    if (!res || !comboDef) return 0;
    return Math.max(0, ...Object.values(res.desplazamientos_mm[comboDef] ?? {} as Record<string, Vec3>).map((d: Vec3) => Math.hypot(...d)));
  }, [res, comboDef]);

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between flex-wrap gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-100 flex items-center gap-2">
            <Activity className="w-5 h-5 text-emerald-400" /> Análisis estructural · acero
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            PyNite (lineal o P-Delta) · combinaciones NSR-10 B.2.4 · revisión NSR-10 F.2 / AISC 360-10 LRFD
          </p>
        </div>
        <button onClick={probar} className={cn('flex items-center gap-2 text-xs px-3 py-1.5 rounded-lg border',
          servidor === 'ok' ? 'border-emerald-500/30 text-emerald-400 bg-emerald-500/10'
            : servidor === 'off' ? 'border-red-500/30 text-red-400 bg-red-500/10' : 'border-slate-700 text-slate-400')}>
          <Server className="w-3.5 h-3.5" />
          {servidor === 'ok' ? 'Servicio local conectado' : servidor === 'off' ? 'Servicio local apagado (reintentar)' : 'Comprobando…'}
        </button>
      </div>

      <div className="bg-amber-500/10 border border-amber-500/30 text-amber-300 text-xs rounded-lg px-3 py-2 flex gap-2">
        <AlertTriangle className="w-4 h-4 shrink-0" />
        Resultados PRELIMINARES de apoyo al diseño: los revisa y firma un ingeniero civil con matrícula. No incluye
        sismo dinámico (espectro), placas base ni conexiones a momento.
      </div>

      {servidor === 'off' && (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 text-sm text-slate-300 space-y-2">
          <p className="font-semibold text-slate-100">Encienda el servicio Python local</p>
          <p>En Windows, doble clic en <code className="text-emerald-400">iniciar_estructural.bat</code> (raíz del repo), o en una terminal:</p>
          <pre className="bg-slate-950 rounded-lg p-3 text-xs text-emerald-300 overflow-x-auto">{`py -m pip install -r tools/estructural/requirements.txt
py tools/estructural/servidor.py`}</pre>
          <p className="text-xs text-slate-500">Escucha solo en este equipo (127.0.0.1:8765). Los archivos no salen del PC.</p>
        </div>
      )}

      {/* Barra de acciones */}
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 flex flex-wrap items-center gap-2">
        <button onClick={cargarEjemplo} className={BTN}><Play className="w-3.5 h-3.5" />Ejemplo (nave 12 m)</button>
        {ifcFile && (
          <button onClick={() => convertirIfc(ifcFile)} className={BTN}>
            <Upload className="w-3.5 h-3.5" />Desde el IFC cargado ({ifcFile.name})
          </button>
        )}
        <button onClick={() => inputIfc.current?.click()} className={BTN}><FileUp className="w-3.5 h-3.5" />Abrir IFC…</button>
        <button onClick={() => inputJson.current?.click()} className={BTN}><FileUp className="w-3.5 h-3.5" />Abrir modelo .json…</button>
        <label className="text-xs text-slate-400 flex items-center gap-1 ml-1">
          Apoyos del IFC
          <select value={apoyosIfc} onChange={e => setApoyosIfc(e.target.value as 'articulado' | 'empotrado')}
            className="bg-slate-800 border border-slate-700 rounded px-1.5 py-1 text-slate-200">
            <option value="articulado">articulados</option><option value="empotrado">empotrados</option>
          </select>
        </label>
        {modelo && (
          <button onClick={() => descargar('modelo.json', JSON.stringify(modeloConCargas, null, 1))} className={cn(BTN, 'ml-auto')}>
            <Download className="w-3.5 h-3.5" />Guardar modelo
          </button>
        )}
        <input ref={inputIfc} type="file" accept=".ifc" hidden onChange={e => { const f = e.target.files?.[0]; if (f) convertirIfc(f); e.target.value = ''; }} />
        <input ref={inputJson} type="file" accept=".json" hidden onChange={e => { const f = e.target.files?.[0]; if (f) abrirJson(f); e.target.value = ''; }} />
      </div>

      {cargando && <div className="text-sm text-slate-300 flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" />{cargando}</div>}
      {error && (
        <div className="bg-red-500/10 border border-red-500/30 text-red-300 text-sm rounded-lg px-3 py-2 flex justify-between gap-2">
          <span>{error}</span><button onClick={() => setError(null)}><X className="w-4 h-4" /></button>
        </div>
      )}

      {modelo && (
        <div className="grid lg:grid-cols-3 gap-4">
          {/* Visor */}
          <div className="lg:col-span-2 space-y-2">
            <div className="rounded-2xl overflow-hidden border border-slate-800" style={{ height: '62vh' }}>
              <VisorBarras modelo={modelo} ratios={ratios} desplaz={res && comboDef ? res.desplazamientos_mm[comboDef] : null}
                escalaDef={escalaDef} seleccion={seleccion} onSeleccion={setSeleccion} />
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
              <span>{Object.keys(modelo.nudos).length} nudos · {modelo.barras.length} barras · {Object.keys(modelo.apoyos || {}).length} apoyos</span>
              {modelo._fuente && <span className="text-slate-500">({modelo._fuente})</span>}
              <span className="flex items-center gap-1"><i className="w-3 h-3 rounded-sm bg-emerald-500 inline-block" />&lt; 0,9</span>
              <span className="flex items-center gap-1"><i className="w-3 h-3 rounded-sm bg-amber-500 inline-block" />0,9 a 1,0</span>
              <span className="flex items-center gap-1"><i className="w-3 h-3 rounded-sm bg-red-500 inline-block" />&gt; 1,0</span>
              {res && (
                <>
                  <label className="flex items-center gap-1 ml-auto">Deformada
                    <select value={comboDef} onChange={e => setComboDef(e.target.value)}
                      className="bg-slate-800 border border-slate-700 rounded px-1.5 py-0.5 text-slate-200 max-w-[200px]">
                      {Object.keys(res.desplazamientos_mm).map(c => <option key={c}>{c}</option>)}
                    </select>
                  </label>
                  <label className="flex items-center gap-1">×{escalaDef}
                    <input type="range" min={0} max={200} value={escalaDef} onChange={e => setEscalaDef(+e.target.value)} />
                  </label>
                  <span>máx. {maxDesp.toFixed(1)} mm</span>
                </>
              )}
            </div>
            {!!modelo.avisos?.length && (
              <ul className="text-xs text-amber-300/90 list-disc pl-5 space-y-0.5">
                {modelo.avisos.map((a, i) => <li key={i}>{a}</li>)}
              </ul>
            )}
          </div>

          {/* Panel lateral: cargas, análisis, selección */}
          <div className="space-y-3">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-100">Cargas repartidas por tipo (kN/m)</h3>
                <button onClick={() => setGrupos(g => [...g, { tipo: tipos[0] || 'viga', caso: 'D', dir: 'Z', w_kNm: 0 }])}
                  className="text-emerald-400 hover:text-emerald-300"><Plus className="w-4 h-4" /></button>
              </div>
              <p className="text-[11px] text-slate-500">Z hacia arriba: gravedad negativa (ej. −1,5). Peso propio incluido en D.
                {modelo.cargas_barra?.length ? ` El modelo ya trae ${modelo.cargas_barra.length} cargas por barra.` : ''}</p>
              {grupos.map((g, i) => (
                <div key={i} className="flex items-center gap-1 text-xs">
                  {([['tipo', tipos], ['caso', CASOS], ['dir', DIRS]] as const).map(([k, ops]) => (
                    <select key={k} value={g[k]} onChange={e => setGrupos(gs => gs.map((x, j) => j === i ? { ...x, [k]: e.target.value } : x))}
                      className="bg-slate-800 border border-slate-700 rounded px-1 py-1 text-slate-200">
                      {ops.map(o => <option key={o}>{o}</option>)}
                    </select>
                  ))}
                  <input type="number" step="0.1" value={g.w_kNm}
                    onChange={e => setGrupos(gs => gs.map((x, j) => j === i ? { ...x, w_kNm: parseFloat(e.target.value) || 0 } : x))}
                    className="w-20 bg-slate-800 border border-slate-700 rounded px-1 py-1 text-slate-200" />
                  <button onClick={() => setGrupos(gs => gs.filter((_, j) => j !== i))} className="text-slate-500 hover:text-red-400">
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              ))}
              <div className="flex items-center gap-3 pt-1">
                <label className="text-xs text-slate-300 flex items-center gap-1.5">
                  <input type="checkbox" checked={pdelta} onChange={e => setPdelta(e.target.checked)} /> P-Delta
                </label>
                <button onClick={analizar} disabled={!!cargando}
                  className="ml-auto flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-sm font-semibold px-4 py-1.5 rounded-lg">
                  <Play className="w-4 h-4" />Analizar
                </button>
              </div>
            </div>

            {res && (
              <div className="grid grid-cols-3 gap-2 text-center">
                {[['CUMPLE', 'text-emerald-400'], ['REVISAR', 'text-amber-400'], ['NO CUMPLE', 'text-red-400']].map(([k, c]) => (
                  <div key={k} className="bg-slate-900 border border-slate-800 rounded-lg p-2">
                    <p className={cn('text-lg font-bold', c)}>{conteo[k] || 0}</p>
                    <p className="text-[10px] text-slate-500">{k}</p>
                  </div>
                ))}
              </div>
            )}

            {selModelo && (
              <div className="bg-slate-900 border border-sky-500/30 rounded-xl p-3 text-xs space-y-1">
                <div className="flex justify-between">
                  <h3 className="text-sm font-semibold text-sky-300">{selModelo.id} · {selModelo.perfil} {selModelo.grado}</h3>
                  <button onClick={() => setSeleccion(null)}><X className="w-4 h-4 text-slate-500" /></button>
                </div>
                <p className="text-slate-400">{selModelo.tipo_elemento} · {selModelo.ni} → {selModelo.nj} · rot {selModelo.rot_deg ?? 0}°
                  {selModelo.articulada_i || selModelo.articulada_j ? ' · articulada' : ''}</p>
                {sel && (
                  <>
                    <p>Ratio <b className={sel.ratio_max > 1 ? 'text-red-400' : sel.ratio_max >= 0.9 ? 'text-amber-400' : 'text-emerald-400'}>
                      {sel.ratio_max.toFixed(2)}</b> · {sel.estado} · {sel.modo}</p>
                    <p className="text-slate-400">{sel.combo}: Pu {sel.Pu_kN.toFixed(1)} kN · Mux {sel.Mux_kNm.toFixed(1)} · Muy {sel.Muy_kNm.toFixed(1)} kN·m · Vu {sel.Vu_kN.toFixed(1)} kN</p>
                    {sel.sugerencia && <p className="text-amber-300">Sugerencia: {sel.sugerencia}</p>}
                    {sel.notas && <p className="text-slate-500">{sel.notas}</p>}
                    {datosDiag.length > 0 && (
                      <div className="h-36 pt-1">
                        <ResponsiveContainer width="100%" height="100%">
                          <LineChart data={datosDiag} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
                            <CartesianGrid stroke="#1e293b" />
                            <XAxis dataKey="x" type="number" domain={['dataMin', 'dataMax']} tick={{ fontSize: 9, fill: '#64748b' }} unit=" m" />
                            <YAxis tick={{ fontSize: 9, fill: '#64748b' }} />
                            <Tooltip contentStyle={{ background: '#0f172a', border: '1px solid #334155', fontSize: 11 }}
                              formatter={(v: number, n: string) => [`${v.toFixed(2)} kN·m`, n]} />
                            <ReferenceLine y={0} stroke="#475569" />
                            <Line dataKey="Mz" name="M eje fuerte" stroke="#38bdf8" dot={false} strokeWidth={2} />
                            <Line dataKey="My" name="M eje débil" stroke="#a78bfa" dot={false} strokeWidth={1.5} />
                          </LineChart>
                        </ResponsiveContainer>
                        <p className="text-[10px] text-slate-500 text-center">Momentos en {diag?.combo}</p>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {res && (
        <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
          <div className="flex items-center justify-between px-4 py-2 border-b border-slate-800">
            <h3 className="text-sm font-semibold text-slate-100">Ratios por barra ({res.analisis})</h3>
            <button onClick={() => descargar('ratios_barras.csv', aCSV(ordenadas), 'text/csv')} className={BTN}>
              <Download className="w-3.5 h-3.5" />CSV
            </button>
          </div>
          <div className="max-h-80 overflow-y-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-800/60 text-slate-400 sticky top-0">
                <tr>{['Barra', 'Perfil', 'Tipo', 'Ratio', 'Estado', 'Modo', 'Combinación', 'Pu kN', 'Mux kN·m', 'Vu kN'].map(h =>
                  <th key={h} className="text-left px-3 py-1.5 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody>
                {ordenadas.map(b => (
                  <tr key={b.id} onClick={() => setSeleccion(b.id)}
                    className={cn('border-t border-slate-800 cursor-pointer hover:bg-slate-800/50', b.id === seleccion && 'bg-sky-500/10')}>
                    <td className="px-3 py-1 text-slate-200">{b.id}</td>
                    <td className="px-3 py-1">{b.perfil}</td>
                    <td className="px-3 py-1">{b.tipo_elemento}</td>
                    <td className={cn('px-3 py-1 font-semibold', b.ratio_max > 1 ? 'text-red-400' : b.ratio_max >= 0.9 ? 'text-amber-400' : 'text-emerald-400')}>
                      {b.ratio_max.toFixed(2)}</td>
                    <td className="px-3 py-1">{b.estado}</td>
                    <td className="px-3 py-1">{b.modo}</td>
                    <td className="px-3 py-1 text-slate-400">{b.combo}</td>
                    <td className="px-3 py-1">{b.Pu_kN.toFixed(1)}</td>
                    <td className="px-3 py-1">{b.Mux_kNm.toFixed(1)}</td>
                    <td className="px-3 py-1">{b.Vu_kN.toFixed(1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
