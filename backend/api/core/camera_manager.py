# api/core/camera_manager.py
"""
CameraManager:
- Mantiene tareas por cam_id que leen frames desde URL (RTSP) y los procesan.
- Broadcast de frames a todos los listeners WebSocket registrados.
- Evita fugas: unregister listeners, stop_camera si no hay listeners.
"""

import asyncio
import logging
from collections import defaultdict
import cv2
import traceback

from .detection import procesar_frame_async, remove_detector_for_cam  # type: ignore

logger = logging.getLogger(__name__)

MAX_LISTENERS_PER_CAMERA = 50
MAX_ACTIVE_CAMERAS = 20

class CameraManager:
    def __init__(self):
        self.active_tasks = {}       # cam_id -> asyncio.Task
        self.listeners = defaultdict(set)  # cam_id -> set(websocket)
        self._stopping = set()
        self._lock = asyncio.Lock()

    async def start_camera(self, cam_id: str, url: str):
        """Inicia loop de lectura/procesamiento si no existe ya."""
        async with self._lock:
            if cam_id in self.active_tasks:
                logger.debug("start_camera: cam_id %s ya estaba activa", cam_id)
                return
            if len(self.active_tasks) >= MAX_ACTIVE_CAMERAS:
                raise RuntimeError(f"Máximo de cámaras activas alcanzado: {MAX_ACTIVE_CAMERAS}")

            loop = asyncio.get_event_loop()
            task = loop.create_task(self._process_loop(cam_id, url))
            self.active_tasks[cam_id] = task
            logger.info("Cámara iniciada: %s -> %s", cam_id, url)

    async def stop_camera(self, cam_id: str):
        """Solicita parada y elimina la tarea y detector asociado."""
        async with self._lock:
            if cam_id not in self.active_tasks:
                logger.debug("stop_camera: cam_id %s no estaba activa", cam_id)
                # todavía remover detector por si acaso
                try:
                    await remove_detector_for_cam(cam_id)
                except Exception:
                    pass
                return
            self._stopping.add(cam_id)
            try:
                await asyncio.wait_for(self.active_tasks[cam_id], timeout=8.0)
            except asyncio.TimeoutError:
                logger.warning("Timeout esperando stop_camera para %s", cam_id)
            except Exception:
                logger.exception("Error esperando stop_camera para %s", cam_id)
            finally:
                self.active_tasks.pop(cam_id, None)
                self._stopping.discard(cam_id)
                try:
                    await remove_detector_for_cam(cam_id)
                except Exception:
                    logger.exception("Error removiendo detector despues de stop_camera")
                self.listeners.pop(cam_id, None)
                logger.info("Cámara detenida y cleaned: %s", cam_id)

    async def stop_all_cameras(self):
        keys = list(self.active_tasks.keys())
        for cam_id in keys:
            try:
                await self.stop_camera(cam_id)
            except Exception:
                logger.exception("Error deteniendo cam %s", cam_id)
        logger.info("Todas las cámaras detenidas")

    async def register_listener(self, cam_id: str, websocket):
        """Registra un websocket como listener de una cam_id."""
        listeners = self.listeners.get(cam_id, set())
        if len(listeners) >= MAX_LISTENERS_PER_CAMERA:
            raise RuntimeError(f"Máximo de listeners alcanzado para {cam_id}")
        self.listeners[cam_id].add(websocket)
        logger.debug("Listener registrado para %s (total %d)", cam_id, len(self.listeners[cam_id]))

    async def unregister_listener(self, cam_id: str, websocket):
        s = self.listeners.get(cam_id)
        if s and websocket in s:
            s.remove(websocket)
            logger.debug("Listener removido para %s (restantes %d)", cam_id, len(s))

    async def _process_loop(self, cam_id: str, url: str):
        """Loop que abre la fuente y va leyendo frames, procesando y haciendo broadcast."""
        logger.info("[_process_loop] Iniciando cámara %s -> %s", cam_id, url)
        cap = cv2.VideoCapture(url)
        if not cap.isOpened():
            logger.error("[_process_loop] No se pudo abrir la cámara: %s", url)
            return

        frame_n = 0
        frame_sent = 0

        try:
            while True:
                if cam_id in self._stopping:
                    logger.info("[_process_loop] Stop solicitado para %s", cam_id)
                    break

                ret, frame = cap.read()
                if not ret:
                    logger.warning("[_process_loop] Error leyendo frame de %s, intentado reconectar...", cam_id)
                    await asyncio.sleep(1.0)
                    try:
                        cap.release()
                    except Exception:
                        pass
                    cap = cv2.VideoCapture(url)
                    if not cap.isOpened():
                        logger.error("[_process_loop] No se pudo reconectar a %s", url)
                        break
                    continue

                frame_n += 1

                # Procesar frame en background (async-safe)
                try:
                    frame_proc = await procesar_frame_async(frame, frame_n, cam_id)
                except Exception as e:
                    logger.exception("Error en procesar_frame_async: %s", e)
                    frame_proc = frame

                # Codificar a jpeg
                try:
                    ok, buf = cv2.imencode('.jpg', frame_proc, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                    if not ok:
                        logger.debug("Error codificando frame %d de %s", frame_n, cam_id)
                        continue
                    data = buf.tobytes()
                except Exception:
                    logger.exception("Error codificando frame a jpeg")
                    continue

                listeners = list(self.listeners.get(cam_id, []))
                if listeners:
                    frame_sent += 1
                    # Enviar a cada websocket
                    dead = []
                    for ws in listeners:
                        try:
                            await ws.send_bytes(data)
                        except Exception as e:
                            logger.debug("No se pudo enviar a un listener: %s", e)
                            dead.append(ws)
                    # limpiar listeners muertos
                    for ws in dead:
                        try:
                            await self.unregister_listener(cam_id, ws)
                        except Exception:
                            pass
                else:
                    if frame_n % 100 == 0:
                        logger.warning("[_process_loop] Cámara %s sin listeners (frame %d)", cam_id, frame_n)

                await asyncio.sleep(0)  # cede control
        except Exception:
            logger.exception("Error inesperado en _process_loop para %s: %s", cam_id, traceback.format_exc())
        finally:
            try:
                cap.release()
            except Exception:
                pass
            logger.info("[_process_loop] Loop finalizado para %s (frames:%d, enviados:%d)", cam_id, frame_n, frame_sent)
            # Remover tarea activa si quedó
            if cam_id in self.active_tasks:
                self.active_tasks.pop(cam_id, None)
            # limpiar detector en caso de que no sea removido por stop_camera
            try:
                await remove_detector_for_cam(cam_id)
            except Exception:
                pass
