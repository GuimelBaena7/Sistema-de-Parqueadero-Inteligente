"""
Script para ejecutar el servidor FastAPI

Uso:
    python run_server.py

Para Colab con ngrok:
    python run_server.py --ngrok
"""

import uvicorn
import argparse
import os
import sys
from pathlib import Path

# Agregar el directorio raíz al path de Python para que pueda importar 'api' y 'detección_yolo'
root_dir = Path(__file__).parent.resolve()
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

# También agregar detección_yolo explícitamente para que pueda hacer imports internos
deteccion_dir = root_dir / 'detección_yolo'
if str(deteccion_dir) not in sys.path:
    sys.path.insert(0, str(deteccion_dir))

def main():
    parser = argparse.ArgumentParser(description='Ejecutar servidor FastAPI')
    parser.add_argument('--host', default='0.0.0.0', help='Host del servidor')
    parser.add_argument('--port', type=int, default=8000, help='Puerto del servidor')
    parser.add_argument('--ngrok', action='store_true', help='Usar ngrok para túnel público')
    parser.add_argument('--reload', action='store_true', help='Recarga automática en desarrollo')
    parser.add_argument('--skip-init', action='store_true', help='Saltar verificación inicial')
    
    args = parser.parse_args()
    
    # Configurar ngrok si se solicita
    if args.ngrok:
        try:
            from pyngrok import ngrok
            # Crear túnel público
            public_url = ngrok.connect(args.port)
            print(f"Túnel ngrok activo: {public_url}")
            print(f"Conecta tu frontend a: {public_url}")
        except ImportError:
            print("Para usar ngrok instala: pip install pyngrok")
        except Exception as e:
            print(f"Error configurando ngrok: {e}")
    
    # Configurar logging
    log_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            },
        },
        "handlers": {
            "default": {
                "formatter": "default",
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
            },
        },
        "root": {
            "level": "INFO",
            "handlers": ["default"],
        },
    }
    
    print("\nINICIANDO SERVIDOR FASTAPI INTEGRADO CON MAIN.PY")
    print("=" * 60)
    print(f"Dirección local: http://{args.host}:{args.port}")
    print("Documentación: http://localhost:8000/docs")
    print("WebSocket directo: ws://localhost:8000/ws/camara-directa")
    print("Registros: http://localhost:8000/api/registros")
    print("Imágenes: http://localhost:8000/api/detecciones/imagenes")
    print("=" * 60)
    
    # Ejecutar servidor
    uvicorn.run(
        "api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_config=log_config
    )

if __name__ == "__main__":
    main()