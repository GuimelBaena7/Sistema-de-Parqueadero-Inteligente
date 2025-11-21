"""
FastAPI Backend para Sistema de Detección de Placas con Múltiples Cámaras

Funcionalidades:
- API REST para administrar cámaras dinámicamente
- WebSockets independientes por cámara (/ws/camara/{cam_id})
- Procesamiento YOLO + OCR en tiempo real
- Base de datos SQLite con SQLAlchemy
- Guardado de imágenes detectadas en /static/detecciones
"""

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from datetime import datetime
import asyncio
import logging
import json
import cv2
import numpy as np
import sys
import os
from api.core.camera_manager import CameraManager
from api.core import detection

os.makedirs("static", exist_ok=True)

# Alias para compatibilidad
conn = None  # Se inicializará después

# Nota: Se ha eliminado la dependencia de base de datos. El sistema acepta
# URLs de cámara o frames locales enviados por el frontend.

app = FastAPI(
    title="Sistema de Detección de Placas",
    description="Backend para múltiples cámaras con YOLO + OCR",
    version="1.0.0"
)

# Configurar CORS para permitir conexiones desde frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Servir archivos estáticos (imágenes detectadas)
app.mount("/static", StaticFiles(directory="static"), name="static")

# Servir imágenes de detecciones de main.py
detecciones_path = os.path.join(os.path.dirname(__file__), '..', 'detección_yolo', 'detecciones_unicas')
if os.path.exists(detecciones_path):
    app.mount("/static/detecciones", StaticFiles(directory=detecciones_path), name="detecciones")

# Instancia global del administrador de cámaras
camera_manager = CameraManager()

# Configurar logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# No hay dependencia de base de datos en esta versión simplificada

# ==================== ENDPOINTS REST ====================

# Se removieron los endpoints REST que dependían de la base de datos. 
# Este backend ahora acepta únicamente conexiones WebSocket donde el frontend
# envía la URL de la cámara o frames locales.

# ==================== WEBSOCKETS DINÁMICOS ====================

# El endpoint para cámaras registradas en BD fue eliminado. Use /ws/camara-directa
# para enviar una URL o frames locales desde el frontend.


@app.websocket("/ws/camara-directa")
async def websocket_camara_directa(websocket: WebSocket):

    await websocket.accept()
    logger.info("🔌 Cliente conectado a WebSocket cámara directa")

    cam_id = None
    frame_count = 0

    try:
        # Esperar primer mensaje de configuración
        conf_raw = await websocket.receive_text()
        config = json.loads(conf_raw)

        logger.info(f" Configuración recibida: {config}")


        # MODO 1: Cámara IP (RTSP u otra URL)        
        if config.get("type") == "camera_url":

            camera_url = config.get("url")
            if not camera_url:
                await websocket.send_text(json.dumps({"error": "URL requerida"}))
                return

            cam_id = f"url_{abs(hash(camera_url)) % 999999}"

            logger.info(f" Cámara IP iniciada → ID={cam_id} URL={camera_url}")

            # Registrar cliente WebSocket como listener
            await camera_manager.register_listener(cam_id, websocket)

            # Iniciar procesamiento de cámara si aún no existe
            await camera_manager.start_camera(cam_id, camera_url)

            # Mantener conexión viva
            while True:
                try:
                    ping = await websocket.receive_text()   # recibe keep-alives
                    logger.debug(f"Ping websocket: {ping}")
                except WebSocketDisconnect:
                    logger.warning(f"🔌 Cliente desconectado de {cam_id}")
                    break


        # MODO 2: Cámara local ─ Frames enviados por WebSocket
        elif config.get("type") == "camera_local":

            cam_id = "local_" + str(abs(hash(str(websocket))))

            logger.info(f"📱 Recibiendo frames directos → cam_id={cam_id}")

            while True:
                try:
                    data = await websocket.receive_bytes()
                    frame_count += 1

                    # Log cada 30 frames para debugging
                    if frame_count % 30 == 0:
                        logger.info(f"📸 Frame {frame_count} recibido → {len(data)} bytes")

                    # Convertir a OpenCV frame
                    np_arr = np.frombuffer(data, np.uint8)
                    frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

                    if frame is None:
                        logger.warning(f"⚠️ Frame {frame_count} no pudo decodificarse")
                        continue

                    # PROCESAR DETECCIÓN (ASYNC)
                    # Reducir resolución para streaming en tiempo real (mejor rendimiento)
                    h, w = frame.shape[:2]
                    if h > 480:  # Si es más grande que 480p, reducir
                        scale = 480 / h
                        frame_resized = cv2.resize(frame, (int(w * scale), 480), interpolation=cv2.INTER_LINEAR)
                    else:
                        frame_resized = frame
                    
                    frame_proc = await detection.procesar_frame_async(frame_resized, frame_count, cam_id)

                    # Codificar a JPG con calidad más baja para streaming rápido
                    ok, buf = cv2.imencode(".jpg", frame_proc, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                    if ok:
                        await websocket.send_bytes(buf.tobytes())

                except WebSocketDisconnect:
                    logger.warning(f"🔌 Cliente cámara local desconectado → {cam_id}")
                    break

        else:
            await websocket.send_text(json.dumps({"error": "Tipo inválido"}))
            return

    except Exception as e:
        logger.error(f" Error en WebSocket cámara directa: {e}")


    #SIEMPRE LIMPIAR (EVITA FUGAS DE MEMORIA)
    finally:
        try:
            if cam_id:

                # Desregistrar este WebSocket
                await camera_manager.unregister_listener(cam_id, websocket)

                # Si NO QUEDAN clientes mirando esta cámara → DETENER
                if len(camera_manager.listeners.get(cam_id, [])) == 0:
                    logger.info(f"🛑 No hay más viewers → apagando cámara {cam_id}")
                    await camera_manager.stop_camera(cam_id)

        except Exception as e:
            logger.error(f"Error limpiando cámara {cam_id}: {e}")

# ==================== ENDPOINTS DE FACTURACIÓN ====================

# Funcionalidades relacionadas con facturación y registros han sido removidas
# para simplificar el backend a un servicio de procesamiento de cámaras sin DB.

@app.get("/")
async def root():
    """Endpoint de prueba"""
    from api.core.detection import verificar_conexion_db, DETECTION_AVAILABLE, ParkingDetector, MODELS_LOADED
    
    db_status = verificar_conexion_db()
    
    return {
        "message": "Sistema de Detección de Placas - Backend Integrado con main.py",
        "camaras_activas": len(camera_manager.active_tasks),
        "detection_available": DETECTION_AVAILABLE,
        "models_loaded": MODELS_LOADED,
        "detection_module": "main.py (ParkingDetector)" if DETECTION_AVAILABLE and ParkingDetector else "fallback",
        "sqlite_db_conectada": db_status,
        "status": "✅ SISTEMA COMPLETAMENTE OPERATIVO" if DETECTION_AVAILABLE else "⚠️ MODELOS YOLO NO CARGADOS - verifica rutas",
        "endpoints": {
            "websocket_directo": "/ws/camara-directa",
            "registros": "/api/registros",
            "estadisticas": "/api/stats",
            "camaras": "/api/camaras",
            "diagnostico": "/api/diagnostico"
        }
    }

@app.get("/api/diagnostico")
async def diagnostico():
    """Endpoint de diagnóstico del sistema"""
    from api.core.detection import DETECTION_AVAILABLE, ParkingDetector, detection_path, MODELS_LOADED
    import os
    
    detection_path_str = str(detection_path) if detection_path else "N/A"
    
    # Buscar archivos de modelos
    model_search_results = {}
    if detection_path:
        model_files = ["yolov11n.pt", "license_plate_detector.pt"]
        for model_file in model_files:
            model_path = os.path.join(detection_path_str, model_file)
            model_search_results[model_file] = {
                "exists": os.path.exists(model_path),
                "path": model_path if os.path.exists(model_path) else None
            }
    
    diagnostico_info = {
        "detection_available": DETECTION_AVAILABLE,
        "models_loaded": MODELS_LOADED,
        "detection_path": detection_path_str,
        "detection_path_exists": os.path.exists(detection_path_str) if detection_path else False,
        "main_py_exists": os.path.exists(os.path.join(detection_path_str, 'main.py')) if detection_path else False,
        "parking_detector_class": str(ParkingDetector) if ParkingDetector else None,
        "model_files": model_search_results,
        "current_working_dir": os.getcwd(),
        "python_path": sys.path[:3]  # Primeros 3 paths
    }
    
    return diagnostico_info

@app.on_event("shutdown")
async def shutdown_event():
    """Limpieza al cerrar la aplicación"""
    await camera_manager.stop_all_cameras()
    logger.info("Backend cerrado - todas las cámaras detenidas")


# ==================== MODELOS PYDANTIC ====================

class CameraRequest(BaseModel):
    """Modelo para crear/actualizar cámara"""
    nombre: str
    url: str = "local://camera"  # URL por defecto para cámaras locales
    tipo: str = "ip"  # "ip" o "local"

class RegistroRequest(BaseModel):
    """Modelo para crear registro"""
    placa: str
    timestamp: str = None
    imagen_url: str = None
    estado: str = "activo"

# ==================== ALMACENAMIENTO EN MEMORIA ====================

# Diccionarios para almacenar datos (en producción usar base de datos)
cameras_db = {}  # {camera_id: {"nombre": str, "url": str, "tipo": str, "creado": datetime}}
registros_db = {}  # {registro_id: {"placa": str, "timestamp": str, "estado": str, ...}}
camera_counter = 0
registro_counter = 0

# ==================== ENDPOINTS REST PARA CÁMARAS ====================

@app.get("/api/camaras")
async def get_camaras():
    """Obtener lista de cámaras registradas"""
    return {
        "camaras": list(cameras_db.values()),
        "total": len(cameras_db),
        "activas": len(camera_manager.active_tasks)
    }

@app.post("/api/camaras")
async def create_camera(camera: CameraRequest):
    """Crear nueva cámara"""
    global camera_counter
    camera_counter += 1
    camera_id = camera_counter
    
    cameras_db[camera_id] = {
        "id": camera_id,
        "nombre": camera.nombre,
        "url": camera.url,
        "tipo": camera.tipo,
        "creado": datetime.now().isoformat(),
        "estado": "inactivo"
    }
    
    logger.info(f"Cámara creada: {camera.nombre} (ID: {camera_id})")
    return {
        "success": True,
        "camera_id": camera_id,
        "message": "Cámara creada exitosamente"
    }

@app.get("/api/camaras/{camera_id}")
async def get_camera(camera_id: int):
    """Obtener detalles de cámara específica"""
    if camera_id not in cameras_db:
        raise HTTPException(status_code=404, detail="Cámara no encontrada")
    
    camera = cameras_db[camera_id]
    camera["activa"] = camera_id in camera_manager.active_tasks
    camera["listeners"] = len(camera_manager.listeners.get(camera_id, set()))
    return camera

@app.put("/api/camaras/{camera_id}")
async def update_camera(camera_id: int, camera: CameraRequest):
    """Actualizar cámara"""
    if camera_id not in cameras_db:
        raise HTTPException(status_code=404, detail="Cámara no encontrada")
    
    cameras_db[camera_id].update({
        "nombre": camera.nombre,
        "url": camera.url,
        "tipo": camera.tipo
    })
    
    logger.info(f"Cámara actualizada: {camera.nombre} (ID: {camera_id})")
    return {"success": True, "message": "Cámara actualizada"}

@app.delete("/api/camaras/{camera_id}")
async def delete_camera(camera_id: int):
    """Eliminar cámara"""
    if camera_id not in cameras_db:
        raise HTTPException(status_code=404, detail="Cámara no encontrada")
    
    # Detener procesamiento si está activo
    if camera_id in camera_manager.active_tasks:
        await camera_manager.stop_camera(camera_id)
    
    del cameras_db[camera_id]
    logger.info(f"Cámara eliminada (ID: {camera_id})")
    return {"success": True, "message": "Cámara eliminada"}

# ==================== ENDPOINTS REST PARA REGISTROS ====================

from fastapi import Query
from api.core.detection import main_db_conn

@app.get("/api/registros")
async def listar_registros(
    placa: str = None,
    estado: str = None,
    cam_id: str = None,
    fecha_inicio: str = None,
    fecha_fin: str = None,
    limit: int = 200
):
    """Obtiene registros REALES desde SQLite con filtros"""
    try:
        if main_db_conn is None:
            return {"success": False, "error": "Base de datos no disponible"}
        cur = main_db_conn.cursor()

        query = "SELECT * FROM registros WHERE 1=1"
        params = []

        if placa:
            query += " AND numero_de_placa LIKE ?"
            params.append(f"%{placa}%")

        if estado == "activos":
            query += " AND hora_salida IS NULL"
        elif estado == "cerrados":
            query += " AND hora_salida IS NOT NULL"

        if cam_id:
            query += " AND cam_id = ?"
            params.append(cam_id)

        if fecha_inicio:
            query += " AND hora_entrada >= ?"
            params.append(fecha_inicio)

        if fecha_fin:
            query += " AND hora_entrada <= ?"
            params.append(fecha_fin)

        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        cur.execute(query, params)
        rows = cur.fetchall()

        columnas = [col[0] for col in cur.description]
        registros = [dict(zip(columnas, r)) for r in rows]

        return {
            "success": True,
            "total": len(registros),
            "registros": registros
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/api/registros")
async def crear_registro(
    placa: str,
    cam_id: str = "MANUAL",
    tipo: str = "car"
):
    """Crea un registro real en SQLite, útil para pruebas o eventos manuales"""
    from api.core.detection import main_db_conn
    
    if main_db_conn is None:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    
    hora_actual = datetime.now().isoformat()
    cur = main_db_conn.cursor()

    cur.execute("""
        INSERT INTO registros (tipo_vehiculo, numero_de_placa, hora_entrada, cam_id)
        VALUES (?, ?, ?, ?)
    """, (tipo, placa, hora_actual, cam_id))

    main_db_conn.commit()

    return {
        "success": True,
        "id": cur.lastrowid,
        "placa": placa,
        "hora_entrada": hora_actual
    }


@app.get("/api/registros/{registro_id}")
async def get_registro(registro_id: int):
    from api.core.detection import main_db_conn
    
    if main_db_conn is None:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    
    cur = main_db_conn.cursor()
    cur.execute("SELECT * FROM registros WHERE id = ?", (registro_id,))
    row = cur.fetchone()

    if not row:
        raise HTTPException(404, "Registro no existe")

    columnas = [c[0] for c in cur.description]
    return dict(zip(columnas, row))


@app.delete("/api/registros/{registro_id}")
async def eliminar_registro(registro_id: int):
    from api.core.detection import main_db_conn
    
    if main_db_conn is None:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    
    cur = main_db_conn.cursor()
    cur.execute("DELETE FROM registros WHERE id = ?", (registro_id,))
    main_db_conn.commit()

    return {"success": True, "deleted_id": registro_id}


@app.get("/api/detecciones/imagenes")
async def get_imagenes_detecciones():
    """Obtener lista de imágenes de detecciones guardadas por main.py"""
    try:
        detection_path = os.path.join(os.path.dirname(__file__), '..', 'detección_yolo')
        imagenes_path = os.path.join(detection_path, 'detecciones_unicas')
        
        if not os.path.exists(imagenes_path):
            return {"imagenes": [], "total": 0, "path": imagenes_path}
        
        imagenes = []
        for filename in os.listdir(imagenes_path):
            if filename.lower().endswith(('.jpg', '.jpeg', '.png')):
                filepath = os.path.join(imagenes_path, filename)
                stat = os.stat(filepath)
                imagenes.append({
                    "filename": filename,
                    "size": stat.st_size,
                    "created": datetime.fromtimestamp(stat.st_ctime).isoformat(),
                    "url": f"/static/detecciones/{filename}"
                })
        
        # Ordenar por fecha de creación (más recientes primero)
        imagenes.sort(key=lambda x: x['created'], reverse=True)
        
        return {
            "imagenes": imagenes,
            "total": len(imagenes),
            "path": imagenes_path
        }
    except Exception as e:
        logger.error(f"Error obteniendo imágenes: {e}")
        return {"imagenes": [], "total": 0, "error": str(e)}

# ==================== ENDPOINTS DE ESTADÍSTICAS ====================

@app.get("/api/stats")
async def get_stats():
    """Obtener estadísticas del sistema desde SQLite de main.py"""
    from api.core.detection import obtener_estadisticas_sqlite, verificar_conexion_db
    
    try:
        stats_sqlite = obtener_estadisticas_sqlite()
        db_conectada = verificar_conexion_db()
        
        return {
            "camaras_total": len(cameras_db),
            "camaras_activas": len(camera_manager.active_tasks),
            "registros_total": stats_sqlite['total'],
            "registros_activos": stats_sqlite['activos'],
            "registros_cerrados": stats_sqlite['cerrados'],
            "ingresos_hoy": stats_sqlite['ingresos_hoy'],
            "conexiones_simultaneas": sum(len(listeners) for listeners in camera_manager.listeners.values()),
            "db_sqlite_conectada": db_conectada,
            "timestamp": datetime.now().isoformat(),
            "fuente": "sqlite_main"
        }
    except Exception as e:
        logger.error(f"Error obteniendo estadísticas: {e}")
        return {
            "camaras_total": len(cameras_db),
            "camaras_activas": len(camera_manager.active_tasks),
            "registros_total": 0,
            "registros_activos": 0,
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }