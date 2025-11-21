# api/core/detection.py
"""
Wrapper que crea y administra ParkingDetector por cam_id.
Ejecuta la detección en executor para no bloquear asyncio.
Expone funciones para consultas a la base de datos de main.py.
"""

import os
import sys
import logging
import asyncio
from pathlib import Path
import cv2

logger = logging.getLogger(__name__)

# Inicializar variables que se exportarán
ParkingDetector = None
main_db_conn = None
MODELS_LOADED = False
DETECTION_AVAILABLE = False
detection_path = None


#main.py debe definir: ParkingDetector (clase), conn (sqlite3.Connection), y MODELS_LOADED (bool)
from detección_yolo.main import ParkingDetector as _ParkingDetector, conn as _main_db_conn, MODELS_LOADED as _models_loaded  # type: ignore
    
# Asignar a variables de módulo
ParkingDetector = _ParkingDetector
main_db_conn = _main_db_conn
MODELS_LOADED = _models_loaded
DETECTION_AVAILABLE = MODELS_LOADED  # Solo disponible si los modelos se cargaron

# Map cam_id -> ParkingDetector instance
_detector_map = {}
_detector_lock = asyncio.Lock()

async def get_detector_for_cam(cam_id: str):
    """Retorna (o crea) el ParkingDetector para cam_id de forma segura (async)."""
    async with _detector_lock:
        det = _detector_map.get(cam_id)
        if det:
            return det
        if not DETECTION_AVAILABLE or ParkingDetector is None:
            logger.warning("Detección no disponible al crear detector para %s", cam_id)
            return None
        try:
            det = ParkingDetector(cam_id=cam_id)
            _detector_map[cam_id] = det
            logger.info("Detector creado para cam_id=%s", cam_id)
            return det
        except Exception as e:
            logger.exception("Error creando ParkingDetector para %s: %s", cam_id, e)
            return None

async def remove_detector_for_cam(cam_id: str):
    """Eliminar el detector asociado a cam_id (cleanup)."""
    async with _detector_lock:
        if cam_id in _detector_map:
            try:
                _detector_map.pop(cam_id, None)
                logger.info("Detector removido para cam_id=%s", cam_id)
            except Exception:
                logger.exception("Error removiendo detector para %s", cam_id)

async def procesar_frame_async(frame, frame_nmr=0, cam_id="unknown"):
    """
    Procesa frame en executor: busca detector por cam_id y ejecuta su método.
    Retorna frame procesado (BGR numpy array).
    """
    if not DETECTION_AVAILABLE:
        frame_cp = frame.copy()
        cv2.putText(frame_cp, "DETECCION NO DISPONIBLE", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,0,255), 2)
        return frame_cp

    detector = await get_detector_for_cam(cam_id)
    if detector is None:
        frame_cp = frame.copy()
        cv2.putText(frame_cp, "ERROR CREANDO DETECTOR", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,0,255), 2)
        return frame_cp

    loop = asyncio.get_event_loop()
    # Ejecutar la detección en thread pool (no bloquea asyncio)
    try:
        frame_proc = await loop.run_in_executor(None, detector.detectar_frame_instance, frame, frame_nmr)
        return frame_proc
    except Exception as e:
        logger.exception("Error ejecutando detectar_frame_instance en executor: %s", e)
        # fallback: devolver frame original con texto de error
        frame_cp = frame.copy()
        cv2.putText(frame_cp, "ERROR EN DETECCION", (10,30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,0,255), 2)
        return frame_cp

# -------------------------
# Funciones de DB / util
# -------------------------
def _row_to_dict(cursor, row):
    cols = [c[0] for c in cursor.description]
    return dict(zip(cols, row))

def obtener_registros_sqlite(limit: int = 500):
    """
    Retorna una lista de registros desde la base de datos compartida en main.py.
    """
    try:
        if main_db_conn is None:
            logger.warning("main_db_conn es None; no hay conexion sqlite")
            return []
        cur = main_db_conn.cursor()
        # Verificar primero si la columna cam_id existe
        cur.execute("PRAGMA table_info(registros)")
        columns = [row[1] for row in cur.fetchall()]
        
        if 'cam_id' in columns:
            cur.execute("""
                SELECT id, tipo_vehiculo, numero_de_placa, hora_entrada, hora_salida, saldo, id_sort_entrada,
                       id_sort_salida, frames_hasta_placa, url_imagen, cam_id
                FROM registros
                ORDER BY id DESC
                LIMIT ?
            """, (limit,))
        else:
            cur.execute("""
                SELECT id, tipo_vehiculo, numero_de_placa, hora_entrada, hora_salida, saldo, id_sort_entrada,
                       id_sort_salida, frames_hasta_placa, url_imagen
                FROM registros
                ORDER BY id DESC
                LIMIT ?
            """, (limit,))
        rows = cur.fetchall()
        return [dict(zip([c[0] for c in cur.description], r)) for r in rows]
    except Exception as e:
        logger.exception("Error obteniendo registros sqlite: %s", e)
        return []

def obtener_registro_por_id(registro_id: int):
    """Retorna un solo registro por id."""
    try:
        if main_db_conn is None:
            return None
        cur = main_db_conn.cursor()
        cur.execute("SELECT * FROM registros WHERE id = ?", (registro_id,))
        row = cur.fetchone()
        if not row:
            return None
        return dict(zip([c[0] for c in cur.description], row))
    except Exception as e:
        logger.exception("Error obteniendo registro por id: %s", e)
        return None

def obtener_estadisticas_sqlite():
    """Devuelve estadísticas básicas: total, activos, cerrados, ingresos_hoy."""
    try:
        if main_db_conn is None:
            return {"total": 0, "activos": 0, "cerrados": 0, "ingresos_hoy": 0}
        cur = main_db_conn.cursor()
        cur.execute("SELECT COUNT(*) FROM registros")
        total = cur.fetchone()[0] or 0
        cur.execute("SELECT COUNT(*) FROM registros WHERE hora_salida IS NULL")
        activos = cur.fetchone()[0] or 0
        cur.execute("SELECT COUNT(*) FROM registros WHERE hora_salida IS NOT NULL")
        cerrados = cur.fetchone()[0] or 0
        # ingresos hoy (asumiendo hora_entrada ISO)
        cur.execute("SELECT SUM(saldo) FROM registros WHERE DATE(hora_entrada) = DATE('now')")
        ingresos_hoy = cur.fetchone()[0] or 0
        return {"total": int(total), "activos": int(activos), "cerrados": int(cerrados), "ingresos_hoy": float(ingresos_hoy)}
    except Exception as e:
        logger.exception("Error obteniendo estadisticas sqlite: %s", e)
        return {"total": 0, "activos": 0, "cerrados": 0, "ingresos_hoy": 0}

def verificar_conexion_db():
    """Verifica que la conexión a sqlite (main_db_conn) esté activa."""
    try:
        if main_db_conn is None:
            return False
        main_db_conn.execute("SELECT 1")
        return True
    except Exception:
        return False

# Exportar explícitamente todas las variables y funciones públicas
__all__ = [
    'ParkingDetector',
    'main_db_conn',
    'MODELS_LOADED',
    'DETECTION_AVAILABLE',
    'detection_path',
    'get_detector_for_cam',
    'remove_detector_for_cam',
    'procesar_frame_async',
    'obtener_registros_sqlite',
    'obtener_estadisticas_sqlite',
    'verificar_conexion_db',
]
