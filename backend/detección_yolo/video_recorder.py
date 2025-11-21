"""
Sistema de grabación de videos por vehículo detectado.

Graba videos individuales de cada vehículo desde su detección hasta su salida,
almacenándolos en la carpeta videos_detecciones/ con nombre basado en placa y timestamp.

Características:
- Un video por cada sort_id (vehículo)
- Configuración automática de FPS y resolución
- Detección de timeouts para vehículos que no salen
- Limpieza automática de grabaciones antiguas
- Formato MP4 con codec H.264

Autor: Sistema de Parqueo Automatizado
"""

import cv2
import os
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)


class VideoRecorder:
    """
    Gestiona la grabación de videos individuales por vehículo.
    
    Mantiene un diccionario de VideoWriter por cada sort_id activo,
    permitiendo grabar múltiples vehículos simultáneamente.
    """
    
    def __init__(
        self, 
        output_dir: str = "videos_detecciones",
        fps: int = 20,
        codec: str = "mp4v",
        max_duration_seconds: int = 3600,  # 1 hora máximo
        cleanup_days: int = 7,  # Limpiar videos > 7 días
        camera_id: str = "cam"  # ID de la cámara
    ):
        """
        Inicializa el sistema de grabación.
        
        Args:
            output_dir: Carpeta donde guardar los videos
            fps: Frames por segundo de los videos
            codec: Codec de video (mp4v, avc1, h264)
            max_duration_seconds: Duración máxima de un video antes de cerrarlo
            cleanup_days: Días antes de eliminar videos antiguos
            camera_id: ID de la cámara para incluir en nombre del archivo
        """
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        self.fps = fps
        self.codec = cv2.VideoWriter_fourcc(*codec)
        self.max_duration_seconds = max_duration_seconds
        self.cleanup_days = cleanup_days
        self.camera_id = camera_id
        
        # Diccionario de grabaciones activas: {sort_id: VideoWriterInfo}
        self.active_recordings: Dict[int, dict] = {}
        
        # Hacer limpieza inicial de videos antiguos
        self._cleanup_old_videos()
        
        logger.info(
            f"VideoRecorder inicializado: {output_dir}, "
            f"{fps} FPS, codec={codec}, max_duration={max_duration_seconds}s"
        )
    
    def start_recording(
        self, 
        sort_id: int, 
        placa: str, 
        frame_shape: Tuple[int, int, int],
        tipo_vehiculo: str = "DESCONOCIDO"
    ) -> bool:
        """
        Inicia la grabación para un vehículo específico.
        
        Args:
            sort_id: ID único del tracker SORT
            placa: Texto de la placa (usado en nombre del archivo)
            frame_shape: Shape del frame (height, width, channels)
            tipo_vehiculo: Tipo de vehículo (carro, moto, bus, etc.)
            
        Returns:
            True si se inició correctamente, False si ya existe o hubo error
        """
        # Si ya está grabando, no hacer nada
        if sort_id in self.active_recordings:
            logger.warning(f"Ya existe grabación activa para sort_id={sort_id}")
            return False
        
        # Crear nombre de archivo con timestamp, cámara, tipo, placa y sort_id
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        placa_safe = placa.replace(" ", "_").replace("-", "_")
        tipo_safe = tipo_vehiculo.replace(" ", "_").upper()
        
        filename = f"{timestamp}_{self.camera_id}_{tipo_safe}_{placa_safe}_ID{sort_id}.mp4"
        filepath = self.output_dir / filename
        
        # Obtener dimensiones del frame
        height, width = frame_shape[:2]
        
        # Crear VideoWriter
        try:
            writer = cv2.VideoWriter(
                str(filepath),
                self.codec,
                self.fps,
                (width, height)
            )
            
            if not writer.isOpened():
                logger.error(f"No se pudo crear VideoWriter para {filename}")
                return False
            
            # Guardar información de la grabación
            self.active_recordings[sort_id] = {
                'writer': writer,
                'filepath': filepath,
                'start_time': datetime.now(),
                'frame_count': 0,
                'placa': placa,
                'tipo': tipo_vehiculo
            }
            
            logger.info(
                f"Iniciada grabación: sort_id={sort_id}, placa={placa}, "
                f"archivo={filename}, resolución={width}x{height}"
            )
            return True
            
        except Exception as e:
            logger.error(f"Error al iniciar grabación para sort_id={sort_id}: {e}")
            return False
    
    def write_frame(self, sort_id: int, frame) -> bool:
        """
        Escribe un frame en la grabación del vehículo especificado.
        
        Args:
            sort_id: ID del vehículo
            frame: Frame BGR de OpenCV
            
        Returns:
            True si se escribió correctamente, False si no hay grabación activa
        """
        if sort_id not in self.active_recordings:
            return False
        
        recording = self.active_recordings[sort_id]
        
        try:
            recording['writer'].write(frame)
            recording['frame_count'] += 1
            
            # Verificar si excedió duración máxima
            elapsed = (datetime.now() - recording['start_time']).total_seconds()
            if elapsed > self.max_duration_seconds:
                logger.warning(
                    f"Grabación de sort_id={sort_id} excedió {self.max_duration_seconds}s, "
                    f"cerrando automáticamente"
                )
                self.stop_recording(sort_id, reason="timeout")
            
            return True
            
        except Exception as e:
            logger.error(f"Error al escribir frame para sort_id={sort_id}: {e}")
            return False
    
    def stop_recording(self, sort_id: int, reason: str = "normal") -> Optional[Path]:
        """
        Detiene y finaliza la grabación de un vehículo.
        
        Args:
            sort_id: ID del vehículo
            reason: Razón del cierre (normal, timeout, exit, error)
            
        Returns:
            Path del archivo guardado, o None si no existía la grabación
        """
        if sort_id not in self.active_recordings:
            logger.warning(f"No existe grabación activa para sort_id={sort_id}")
            return None
        
        recording = self.active_recordings[sort_id]
        
        try:
            # Cerrar el VideoWriter
            recording['writer'].release()
            
            # Calcular estadísticas
            duration = (datetime.now() - recording['start_time']).total_seconds()
            frame_count = recording['frame_count']
            avg_fps = frame_count / duration if duration > 0 else 0
            
            filepath = recording['filepath']
            placa = recording['placa']
            tipo = recording['tipo']
            
            # Eliminar del diccionario
            del self.active_recordings[sort_id]
            
            logger.info(
                f"Grabación finalizada: sort_id={sort_id}, placa={placa}, tipo={tipo}, "
                f"razón={reason}, duración={duration:.1f}s, frames={frame_count}, "
                f"FPS_promedio={avg_fps:.1f}, archivo={filepath.name}"
            )
            
            return filepath
            
        except Exception as e:
            logger.error(f"Error al detener grabación de sort_id={sort_id}: {e}")
            # Asegurar limpieza aunque haya error
            if sort_id in self.active_recordings:
                del self.active_recordings[sort_id]
            return None
    
    def is_recording(self, sort_id: int) -> bool:
        """Verifica si un vehículo está siendo grabado actualmente."""
        return sort_id in self.active_recordings
    
    def get_recording_info(self, sort_id: int) -> Optional[dict]:
        """
        Obtiene información de una grabación activa.
        
        Returns:
            Dict con info de la grabación, o None si no existe
        """
        if sort_id not in self.active_recordings:
            return None
        
        recording = self.active_recordings[sort_id]
        duration = (datetime.now() - recording['start_time']).total_seconds()
        
        return {
            'sort_id': sort_id,
            'placa': recording['placa'],
            'tipo': recording['tipo'],
            'filepath': str(recording['filepath']),
            'frame_count': recording['frame_count'],
            'duration_seconds': duration,
            'start_time': recording['start_time'].isoformat()
        }
    
    def stop_all_recordings(self, reason: str = "shutdown") -> int:
        """
        Detiene todas las grabaciones activas.
        
        Args:
            reason: Razón del cierre masivo
            
        Returns:
            Cantidad de grabaciones cerradas
        """
        sort_ids = list(self.active_recordings.keys())
        count = 0
        
        for sort_id in sort_ids:
            if self.stop_recording(sort_id, reason=reason):
                count += 1
        
        logger.info(f"Detenidas {count} grabaciones (razón: {reason})")
        return count
    
    def get_active_count(self) -> int:
        """Retorna la cantidad de grabaciones activas."""
        return len(self.active_recordings)
    
    def _cleanup_old_videos(self):
        """Elimina videos más antiguos que cleanup_days."""
        if self.cleanup_days <= 0:
            return
        
        try:
            from datetime import timedelta
            cutoff_time = datetime.now() - timedelta(days=self.cleanup_days)
            deleted_count = 0
            
            for video_file in self.output_dir.glob("*.mp4"):
                file_time = datetime.fromtimestamp(video_file.stat().st_mtime)
                
                if file_time < cutoff_time:
                    video_file.unlink()
                    deleted_count += 1
                    logger.debug(f"Eliminado video antiguo: {video_file.name}")
            
            if deleted_count > 0:
                logger.info(
                    f"Limpieza completada: eliminados {deleted_count} videos "
                    f"antiguos (>{self.cleanup_days} días)"
                )
        
        except Exception as e:
            logger.error(f"Error en limpieza de videos antiguos: {e}")
    
    def __del__(self):
        """Asegurar que todas las grabaciones se cierren al destruir el objeto."""
        if hasattr(self, 'active_recordings') and self.active_recordings:
            logger.warning(
                f"VideoRecorder destruido con {len(self.active_recordings)} "
                f"grabaciones activas, cerrando..."
            )
            self.stop_all_recordings(reason="destructor")


# ========== EJEMPLO DE USO ==========

if __name__ == "__main__":
    # Configurar logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Crear recorder
    recorder = VideoRecorder(
        output_dir="videos_detecciones_test",
        fps=20,
        codec="mp4v"
    )
    
    # Simular grabación
    import numpy as np
    
    # Frame de prueba
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.putText(frame, "TEST VIDEO", (200, 240), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
    
    # Iniciar grabación
    sort_id = 1
    placa = "ABC123"
    tipo = "CARRO"
    
    recorder.start_recording(sort_id, placa, frame.shape, tipo)
    
    # Escribir 100 frames
    for i in range(100):
        test_frame = frame.copy()
        cv2.putText(test_frame, f"Frame {i}", (250, 300), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
        recorder.write_frame(sort_id, test_frame)
    
    # Detener
    filepath = recorder.stop_recording(sort_id)
    print(f"Video guardado en: {filepath}")
    
    # Verificar estado
    print(f"Grabaciones activas: {recorder.get_active_count()}")
