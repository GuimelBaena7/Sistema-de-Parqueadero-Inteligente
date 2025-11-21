# main.py (final, versión definitiva - Option A, sin buscar_placa_similar_en_db)
from __future__ import annotations
import os
import sys
from datetime import datetime, timedelta
import sqlite3
from collections import defaultdict, deque
from typing import Optional, Dict, Tuple, Any, List

import cv2
import numpy as np

# RUTA DEL ARCHIVO SUBIDO (se solicita preservar el path local)
UPLOADED_PDF_PATH = "/mnt/data/detección.pdf"

# --- Ajustes configurables ---
DB_PATH = os.path.join(os.path.dirname(__file__), "estacionamiento.db")
UNIQUE_FOLDER = os.path.join(os.path.dirname(__file__), "detecciones_unicas")
os.makedirs(UNIQUE_FOLDER, exist_ok=True)

VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
MIN_PLATE_LEN = 3
FPS_DEFAULT = 20
MIN_FRAMES_BUFFER = 5
PLATE_CONFIRM_THRESHOLD = 0.50
FRAME_DIFF_THRESHOLD = 15

# Bloqueo / timeouts
MAX_FRAMES_DESBLOQUEO = FPS_DEFAULT * 3  # si no se ve el vehículo durante este nº frames, desbloquea
MAX_FRAMES_TO_CONFIRM = 60  # límite máximo de frames a acumular antes de forzar limpieza (evita lock infinito)

# Model paths (ajusta si los tienes en otra carpeta)
COCO_MODEL_PATH = os.path.join(os.path.dirname(__file__), "yolov11n.pt")
LP_MODEL_PATH = os.path.join(os.path.dirname(__file__), "license_plate_detector.pt")

# Intentar cargar modelos (si falla, el sistema avisará en pantalla)
try:
    from ultralytics import YOLO
    coco_model = YOLO(COCO_MODEL_PATH)
    lp_model = YOLO(LP_MODEL_PATH)
    MODELS_LOADED = True
except Exception as e:
    coco_model = None
    lp_model = None
    MODELS_LOADED = False
    print(f"ADVERTENCIA: modelos no cargados: {e}")

# Importar util y visualize del paquete (se asume estructura original)
from detección_yolo.util import (
    read_license_plate,
    license_complies_format,
    consolidar_buffer,
    infer_direction_from_history,
    similitud_placas,
)
from detección_yolo.visualize import draw_detections

# VideoRecorder opcional (se inicializa dentro de la clase)
try:
    from detección_yolo.video_recorder import VideoRecorder
    VIDEO_RECORDER_AVAILABLE = True
except Exception:
    VideoRecorder = None
    VIDEO_RECORDER_AVAILABLE = False

# DB init
def init_db(db_path=DB_PATH):
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS registros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo_vehiculo TEXT,
            numero_de_placa TEXT,
            hora_entrada TEXT,
            hora_salida TEXT,
            saldo REAL,
            id_sort_entrada INTEGER,
            id_sort_salida INTEGER,
            frames_hasta_placa INTEGER,
            url_imagen TEXT,
            cam_id TEXT,
            horas_cobradas REAL,
            tarifa_aplicada REAL,
            es_cobro_minimo INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    return conn

conn = init_db()

def _save_detection_image(placa: str, sort_id: int, frame_nmr: int, frame) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{placa}_{sort_id}_{frame_nmr}_{timestamp}.jpg"
    filepath = os.path.join(UNIQUE_FOLDER, filename)
    cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return filepath

# ------------------------- ParkingDetector (definitivo) -------------------------
class ParkingDetector:
    """
    ParkingDetector final:
      - Locking de 1 vehículo activo (active_vehicle_id)
      - Acumula lecturas OCR y consolida
      - Compara placas con fuzzy (similitud_placas) contra registros abiertos cargados de BD
      - No usa buscar_placa_similar_en_db()
      - Evita inserciones duplicadas manteniendo 'registered_open' en memoria
    """

    def __init__(self, cam_id: str, fps: int = FPS_DEFAULT, enable_video: bool = True):
        from sort.sort import Sort  # import local
        self.cam_id = cam_id
        self.fps = fps
        self.mot_tracker = Sort()
        self.vehiculo_estado: Dict[int, Dict[str, Any]] = {}
        self.lecturas_ocr: Dict[int, List[Tuple[str, float, int]]] = defaultdict(list)
        self.movement_history = defaultdict(lambda: deque(maxlen=30))
        self.tipo_vehiculo_detectado: Dict[int, str] = {}

        # Locking / active vehicle
        self.active_vehicle_id: Optional[int] = None
        self.frames_sin_verlo = 0
        self.frames_acumulados_para_active = 0

        # registered_open: mantiene mapping de placas abiertas (entradas registradas sin salida)
        # estructura: placa_normalizada -> { "registro_id": int, "hora_entrada": iso, "tipo": str }
        self.registered_open: Dict[str, Dict[str, Any]] = {}

        # Video recorder
        self.video_recorder = None
        self.video_recording_enabled = False
        if enable_video and VIDEO_RECORDER_AVAILABLE:
            try:
                self.video_recorder = VideoRecorder(output_dir="videos_detecciones", fps=fps, camera_id=cam_id)
                self.video_recording_enabled = True
            except Exception as e:
                print(f"ADVERTENCIA: no se pudo habilitar VideoRecorder: {e}")

        # Umbral fuzzy para considerar que es la misma placa (puedes ajustar)
        self.UMBRAL_SIMILITUD_SALIDA = 78.0

    # ------------------ Helpers ------------------
    def _select_most_close(self, tracks_np) -> Optional[Tuple[float, float, float, float, int]]:
        if tracks_np is None or len(tracks_np) == 0:
            return None
        areas = (tracks_np[:,2] - tracks_np[:,0]) * (tracks_np[:,3] - tracks_np[:,1])
        idx = int(np.argmax(areas))
        t = tracks_np[idx]
        return (float(t[0]), float(t[1]), float(t[2]), float(t[3]), int(t[4]))

    def _find_track_by_id(self, tracks_np, sort_id: int):
        if tracks_np is None or len(tracks_np) == 0:
            return None
        for t in tracks_np:
            if int(t[4]) == int(sort_id):
                return t
        return None

    def _clean_vehiculo_estado_duplicates(self, current_best_bbox, current_best_id, frame_nmr):
        to_remove = []
        bx1, by1, bx2, by2 = current_best_bbox
        for existing_id, st in list(self.vehiculo_estado.items()):
            if existing_id == current_best_id:
                continue
            ex = st["bbox"]
            x1_int = max(bx1, ex[0]); y1_int = max(by1, ex[1])
            x2_int = min(bx2, ex[2]); y2_int = min(by2, ex[3])
            if x2_int > x1_int and y2_int > y1_int:
                area_inter = (x2_int - x1_int) * (y2_int - y1_int)
                area1 = (bx2 - bx1) * (by2 - by1)
                area2 = (ex[2] - ex[0]) * (ex[3] - ex[1])
                union = area1 + area2 - area_inter
                iou = area_inter / union if union > 0 else 0.0
                if iou > 0.5 and (frame_nmr - st.get("frame_inicial", frame_nmr)) <= 2:
                    to_remove.append(existing_id)
        for rid in to_remove:
            self.vehiculo_estado.pop(rid, None)
            self.lecturas_ocr.pop(rid, None)
            self.tipo_vehiculo_detectado.pop(rid, None)

    def _load_open_records_from_db(self, limit: int = 100) -> List[Tuple[int,str,str,str]]:
        """Carga registros abiertos (hora_salida IS NULL) para comparar en memoria."""
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, numero_de_placa, tipo_vehiculo, hora_entrada FROM registros WHERE hora_salida IS NULL ORDER BY hora_entrada DESC LIMIT ?", (limit,))
            rows = cur.fetchall()
            return rows
        except Exception as e:
            print(f"❌ Error cargando registros abiertos: {e}")
            return []

    # ------------------ Main per-frame ------------------
    def detectar_frame_instance(self, frame, frame_nmr: int):
        if not MODELS_LOADED or coco_model is None:
            f = frame.copy()
            cv2.putText(f, "MODELOS NO DISPONIBLES", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,0,255), 2)
            return f

        # RUN YOLO (vehículos)
        try:
            raw = coco_model(frame)[0]
        except Exception as e:
            f = frame.copy()
            cv2.putText(f, f"ERROR YOLO: {str(e)[:50]}", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0,0,255), 2)
            return f

        dets = []
        det_tipos = {}
        if hasattr(raw, "boxes") and raw.boxes is not None:
            for x1, y1, x2, y2, score, cls in raw.boxes.data.tolist():
                cls_int = int(cls)
                if cls_int in VEHICLE_CLASSES:
                    dets.append([x1, y1, x2, y2, score])
                    det_tipos[(x1, y1, x2, y2)] = VEHICLE_CLASSES.get(cls_int, "car")

        dets_np = np.array(dets, dtype=np.float32) if dets else np.empty((0,5), dtype=np.float32)
        tracks = self.mot_tracker.update(dets_np if dets_np.size else np.empty((0,5)))

        # LOCKING: elegir/actualizar active_vehicle_id
        if self.active_vehicle_id is None:
            best = self._select_most_close(tracks)
            if best is not None:
                bx1, by1, bx2, by2, best_id = best
                self.active_vehicle_id = best_id
                self.frames_sin_verlo = 0
                self.frames_acumulados_para_active = 0
                self.vehiculo_estado[best_id] = {
                    "bbox": (bx1, by1, bx2, by2),
                    "frame_inicial": frame_nmr,
                    "last_seen_frame": frame_nmr,
                    "tipo": det_tipos.get((bx1, by1, bx2, by2), "car")
                }
                self.tipo_vehiculo_detectado[best_id] = self.vehiculo_estado[best_id]["tipo"]
                self._clean_vehiculo_estado_duplicates((bx1, by1, bx2, by2), best_id, frame_nmr)
        else:
            active_track = self._find_track_by_id(tracks, self.active_vehicle_id)
            if active_track is None:
                self.frames_sin_verlo += 1
                if self.frames_sin_verlo > MAX_FRAMES_DESBLOQUEO:
                    # si se pierda el vehículo y está registrado en DB abierto, lo dejamos en registered_open
                    # solo limpiamos estado local para permitir nuevo lock
                    self.vehiculo_estado.pop(self.active_vehicle_id, None)
                    self.tipo_vehiculo_detectado.pop(self.active_vehicle_id, None)
                    self.lecturas_ocr.pop(self.active_vehicle_id, None)
                    self.active_vehicle_id = None
                    self.frames_sin_verlo = 0
                    self.frames_acumulados_para_active = 0
            else:
                bx1, by1, bx2, by2, _ = active_track
                st = self.vehiculo_estado.get(self.active_vehicle_id, {})
                st.update({"bbox": (bx1, by1, bx2, by2), "last_seen_frame": frame_nmr})
                self.vehiculo_estado[self.active_vehicle_id] = st
                self.frames_sin_verlo = 0

        # PROCESAR SOLO vehicle activo (OCR)
        if self.active_vehicle_id is not None and self.active_vehicle_id in self.vehiculo_estado:
            sid = self.active_vehicle_id
            state = self.vehiculo_estado[sid]
            tx1, ty1, tx2, ty2 = map(int, state["bbox"])
            h, w = frame.shape[:2]
            if tx1 < 0: tx1 = 0
            if ty1 < 0: ty1 = 0
            if tx2 > w: tx2 = w
            if ty2 > h: ty2 = h
            if tx2 > tx1 and ty2 > ty1:
                self.frames_acumulados_para_active += 1
                car_crop = frame[ty1:ty2, tx1:tx2]
                try:
                    plates = lp_model(car_crop)[0]
                except Exception:
                    plates = None

                if plates is not None and hasattr(plates, "boxes") and plates.boxes is not None:
                    for p in plates.boxes.data.tolist():
                        x1, y1, x2, y2, score, _ = p
                        lx1, ly1, lx2, ly2 = max(0,int(x1)), max(0,int(y1)), min(int(x2), car_crop.shape[1]), min(int(y2), car_crop.shape[0])
                        if lx2 <= lx1 or ly2 <= ly1:
                            continue
                        license_crop = car_crop[ly1:ly2, lx1:lx2]
                        placa_read, conf_read = read_license_plate(license_crop)
                        if placa_read and len(placa_read) >= MIN_PLATE_LEN:
                            self.lecturas_ocr[sid].append((placa_read, conf_read, frame_nmr))

                # movimiento
                area = (tx2 - tx1) * (ty2 - ty1)
                cy = (ty1 + ty2) // 2
                self.movement_history[sid].append((frame_nmr, area, cy, (tx1+tx2)//2))

                # Consolidar si hay suficientes lecturas
                if len(self.lecturas_ocr[sid]) >= MIN_FRAMES_BUFFER or self.frames_acumulados_para_active >= MAX_FRAMES_TO_CONFIRM:
                    lecturas_validas = [(t, s) for t, s, _ in self.lecturas_ocr[sid]]
                    best_placa, best_conf = consolidar_buffer(lecturas_validas)
                    direction = infer_direction_from_history(self.movement_history[sid])

                    if best_placa and license_complies_format(best_placa) and best_conf >= PLATE_CONFIRM_THRESHOLD:
                        hora_actual = datetime.now()
                        tipo_vehiculo = self.tipo_vehiculo_detectado.get(sid, "car")
                        placa_norm = best_placa  # ya viene normalizada por consolidar_buffer

                        # -------------- LÓGICA DE ENTRADA / SALIDA (solo fuzzy in-memory) --------------
                        # 1) primero ver si ya tenemos la placa en self.registered_open (ya registrada por este dispositivo)
                        already_registered = None
                        for p, rec in self.registered_open.items():
                            sim = similitud_placas(placa_norm, p)["similitud"]
                            if sim >= self.UMBRAL_SIMILITUD_SALIDA:
                                already_registered = rec
                                break

                        if already_registered:
                            # Ya hay una entrada abierta para esta placa en memoria -> no reinsertar.
                            # Lo interpretamos como el mismo vehículo aún en sitio => ignorar (pero actualizar meta).
                            # Si además direction indica salida y quieres forzar salida local, podrías manejarlo aquí.
                            print(f"ℹ️ Placa {placa_norm} ya registrada en memoria (registro {already_registered['registro_id']}). Ignorando nueva INSERT.")
                            # limpiar lecturas para evitar loops pero mantener registro abierto
                            self.lecturas_ocr[sid].clear()
                            self.frames_acumulados_para_active = 0
                        else:
                            # 2) cargar registros abiertos desde BD y comparar con fuzzy en memoria
                            abiertos = self._load_open_records_from_db(limit=200)
                            mejor_match = None
                            mejor_sim = 0.0
                            for rec_id, placa_db, tipo_db, hora_entrada in abiertos:
                                res = similitud_placas(placa_norm, placa_db)
                                if res["similitud"] > mejor_sim:
                                    mejor_sim = res["similitud"]
                                    mejor_match = {"registro_id": rec_id, "placa_db": placa_db, "tipo_vehiculo": tipo_db, "hora_entrada": hora_entrada, "similitud": res["similitud"]}

                            if mejor_match and mejor_match["similitud"] >= self.UMBRAL_SIMILITUD_SALIDA:
                                # --- SALIDA: actualizar el registro existente ---
                                rec_id = mejor_match["registro_id"]
                                placa_db = mejor_match["placa_db"]
                                hora_entrada_iso = mejor_match["hora_entrada"]
                                try:
                                    hora_entrada = datetime.fromisoformat(hora_entrada_iso)
                                    segundos_transcurridos = (hora_actual - hora_entrada).total_seconds()
                                    # tarifas
                                    try:
                                        from detección_yolo.tarifas import ConfiguracionTarifas
                                        resultado_cobro = ConfiguracionTarifas.calcular_cobro(mejor_match["tipo_vehiculo"], segundos_transcurridos)
                                        saldo = resultado_cobro["monto"]
                                        horas_cobradas = resultado_cobro["horas_cobradas"]
                                        tarifa_aplicada = resultado_cobro["tarifa_por_hora"]
                                        es_cobro_minimo = 1 if resultado_cobro["es_cobro_minimo"] else 0
                                        cur = conn.cursor()
                                        cur.execute(
                                            "UPDATE registros SET hora_salida = ?, saldo = ?, id_sort_salida = ?, horas_cobradas = ?, tarifa_aplicada = ?, es_cobro_minimo = ? WHERE id = ?",
                                            (hora_actual.isoformat(), saldo, sid, horas_cobradas, tarifa_aplicada, es_cobro_minimo, rec_id)
                                        )
                                    except Exception:
                                        horas = max(segundos_transcurridos / 3600.0, 0.0)
                                        if horas < 1.0:
                                            saldo = 1000.0
                                        else:
                                            import math
                                            saldo = math.ceil(horas) * 3000.0
                                        cur = conn.cursor()
                                        cur.execute(
                                            "UPDATE registros SET hora_salida = ?, saldo = ?, id_sort_salida = ? WHERE id = ?",
                                            (hora_actual.isoformat(), saldo, sid, rec_id)
                                        )
                                    conn.commit()
                                    # Si existía en registered_open en memoria, eliminarlo
                                    to_rm = None
                                    for p, rec in list(self.registered_open.items()):
                                        if rec.get("registro_id") == rec_id:
                                            to_rm = p
                                            break
                                    if to_rm:
                                        self.registered_open.pop(to_rm, None)
                                    # detener grabación
                                    if self.video_recording_enabled and self.video_recorder and self.video_recorder.is_recording(sid):
                                        self.video_recorder.stop_recording(sid, reason="exit")
                                    print(f"💰 SALIDA registrada: {placa_db} - Cobro: ${saldo:,.0f}")
                                    # limpiar estado local del vehículo procesado
                                    self.lecturas_ocr.pop(sid, None)
                                    self.vehiculo_estado.pop(sid, None)
                                    self.tipo_vehiculo_detectado.pop(sid, None)
                                    self.active_vehicle_id = None
                                    self.frames_acumulados_para_active = 0
                                    self.frames_sin_verlo = 0
                                except Exception as e:
                                    print(f"❌ Error procesando SALIDA: {e}")
                                    conn.rollback()
                            else:
                                # --- ENTRADA: insertar nuevo registro y mantenerlo en registered_open ---
                                imgpath = _save_detection_image(placa_norm, sid, frame_nmr, frame)
                                try:
                                    cur = conn.cursor()
                                    cur.execute(
                                        "INSERT INTO registros (tipo_vehiculo, numero_de_placa, hora_entrada, id_sort_entrada, frames_hasta_placa, url_imagen, cam_id, saldo) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                        (tipo_vehiculo, placa_norm, hora_actual.isoformat(), sid, frame_nmr, imgpath, self.cam_id, 0.0)
                                    )
                                    conn.commit()
                                    new_id = cur.lastrowid
                                    # registrar en memoria para evitar re-inserciones
                                    self.registered_open[placa_norm] = {"registro_id": new_id, "hora_entrada": hora_actual.isoformat(), "tipo": tipo_vehiculo}
                                    print(f"✅ ENTRADA registrada: {placa_norm} (id={new_id}) - {hora_actual.strftime('%H:%M:%S')}")
                                    # iniciar grabación si aplica
                                    if self.video_recording_enabled and self.video_recorder:
                                        self.video_recorder.start_recording(sort_id=sid, placa=placa_norm, frame_shape=frame.shape, tipo_vehiculo=tipo_vehiculo)
                                    # limpiar lecturas pero mantener el registro en memoria (no desbloquear)
                                    self.lecturas_ocr[sid].clear()
                                    self.frames_acumulados_para_active = 0
                                    # NOTA: no eliminamos vehiculo_estado ni active_vehicle_id para mantener el lock
                                except Exception as e:
                                    print(f"❌ Error insertando ENTRADA: {e}")
                                    conn.rollback()

        # Escribir frames a video recordings (opcional)
        if self.video_recording_enabled and self.video_recorder:
            for rid in list(self.video_recorder.active_recordings.keys()):
                if rid in self.vehiculo_estado:
                    st = self.vehiculo_estado[rid]
                    frame_temp = frame.copy()
                    best_plate_text = "..."
                    best_plate_score = 0.0
                    if rid in self.lecturas_ocr and self.lecturas_ocr[rid]:
                        for texto, score, _ in reversed(self.lecturas_ocr[rid]):
                            if texto and len(texto) >= MIN_PLATE_LEN:
                                best_plate_text = texto
                                best_plate_score = score
                                break
                    detection_result = {
                        rid: {
                            "car": {"bbox": st["bbox"]},
                            "license_plate": {"bbox": (0,0,0,0), "text": best_plate_text, "text_score": best_plate_score},
                            "tipo": self.tipo_vehiculo_detectado.get(rid, "car")
                        }
                    }
                    frame_temp = draw_detections(frame_temp, detection_result)
                    self.video_recorder.write_frame(rid, frame_temp)

        # VISUALIZACIÓN: un único dibujo por frame
        frame_vis = frame.copy()
        detection_results = {}

        if self.active_vehicle_id and self.active_vehicle_id in self.vehiculo_estado:
            sid = self.active_vehicle_id
            st = self.vehiculo_estado[sid]
            best_plate_text = "..."
            best_plate_score = 0.0
            if sid in self.lecturas_ocr and self.lecturas_ocr[sid]:
                for texto, score, _ in reversed(self.lecturas_ocr[sid]):
                    if texto and len(texto) >= MIN_PLATE_LEN:
                        best_plate_text = texto
                        best_plate_score = score
                        break
            detection_results[sid] = {
                "car": {"bbox": st["bbox"]},
                "license_plate": {"bbox": (0,0,0,0), "text": best_plate_text, "text_score": best_plate_score},
                "tipo": self.tipo_vehiculo_detectado.get(sid, "car")
            }
        else:
            best = self._select_most_close(tracks)
            if best is not None:
                bx1, by1, bx2, by2, best_id = best
                detection_results[best_id] = {
                    "car": {"bbox": (bx1, by1, bx2, by2)},
                    "license_plate": {"bbox": (0,0,0,0), "text": "...", "text_score": 0.0},
                    "tipo": det_tipos.get((bx1, by1, bx2, by2), "car")
                }

        if detection_results:
            frame_vis = draw_detections(frame_vis, detection_results)

        cv2.putText(frame_vis, f"Frame: {frame_nmr}", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255,255,255), 2)
        cv2.putText(frame_vis, f"Vehiculos procesados: {1 if detection_results else 0}", (10,60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255,255,255), 2)

        # PURGA / TIMEOUTS
        to_delete = [sid for sid, s in list(self.vehiculo_estado.items()) if frame_nmr - s.get("last_seen_frame", frame_nmr) > (self.fps * 5)]
        for d in to_delete:
            if self.video_recording_enabled and self.video_recorder and self.video_recorder.is_recording(d):
                self.video_recorder.stop_recording(d, reason="timeout_no_seen")
            self.vehiculo_estado.pop(d, None)
            self.lecturas_ocr.pop(d, None)
            if d == self.active_vehicle_id:
                self.active_vehicle_id = None
                self.frames_acumulados_para_active = 0
                self.frames_sin_verlo = 0

        return frame_vis

# Compatibilidad: detector global (no recomendado en multi-cam)
_default_detector = ParkingDetector(cam_id="default")
def detectar_frame(frame, frame_nmr: int):
    return _default_detector.detectar_frame_instance(frame, frame_nmr)
