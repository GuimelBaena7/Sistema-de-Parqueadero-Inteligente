"""
Versión simplificada de main.py para pruebas
Solo hace detección básica sin dependencias complejas
"""
import cv2
import numpy as np
import os
import sqlite3
from datetime import datetime

# Configuración básica
DB_PATH = os.path.join(os.path.dirname(__file__), "estacionamiento.db")
UNIQUE_FOLDER = os.path.join(os.path.dirname(__file__), "detecciones_unicas")
os.makedirs(UNIQUE_FOLDER, exist_ok=True)

def init_db(db_path=DB_PATH):
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute(
        """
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
            url_imagen TEXT
        )
        """
    )
    conn.commit()
    return conn

# Inicializar DB
conn = init_db()

def detectar_frame(frame, frame_nmr):
    """
    Versión simplificada que solo agrega información al frame
    """
    if frame is None:
        return np.zeros((480, 640, 3), dtype=np.uint8)
    
    frame_copy = frame.copy()
    
    # Agregar información de detección simulada
    cv2.putText(frame_copy, f"SISTEMA ACTIVO - Frame: {frame_nmr}", 
               (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    cv2.putText(frame_copy, "Deteccion: MODO SIMPLE ACTIVO", 
               (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 0), 2)
    cv2.putText(frame_copy, f"Timestamp: {datetime.now().strftime('%H:%M:%S')}", 
               (10, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1)
    
    # Simular detección cada 100 frames
    if frame_nmr % 100 == 0:
        # Insertar registro de prueba
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO registros (tipo_vehiculo, numero_de_placa, hora_entrada, id_sort_entrada, frames_hasta_placa)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("car", f"TEST{frame_nmr}", datetime.now().isoformat(), 1, frame_nmr),
            )
            conn.commit()
            print(f"[PRUEBA] Registro insertado en frame {frame_nmr}")
            
            cv2.putText(frame_copy, "REGISTRO GUARDADO EN DB!", 
                       (10, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 2)
        except Exception as e:
            print(f"Error guardando registro: {e}")
    
    return frame_copy

print("✅ main_simple.py cargado correctamente")