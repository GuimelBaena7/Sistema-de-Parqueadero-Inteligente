import cv2
import os
from detección_yolo.main import detectar_frame, FPS_DEFAULT

def solicitar_ruta_video():
    while True:
        ruta = input("\n📥 Ingresa la ruta o URL del video a procesar:\n> ").strip()

        if ruta.startswith("http://") or ruta.startswith("https://"):
            print("🌐 Se detectó URL. Intentando abrir el stream...")
            return ruta
        
        if os.path.exists(ruta):
            return ruta
        
        print("❌ ERROR: La ruta NO existe. Intenta de nuevo...\n")


def generar_video(input_path, output_path="output_detectado.mp4", fps=None, resize_factor=1.0):

    print(f"\n🎬 Cargando video: {input_path}")
    cap = cv2.VideoCapture(input_path)

    if not cap.isOpened():
        raise Exception("❌ No se pudo abrir el video.")

    if fps is None:
        fps = FPS_DEFAULT

    width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) * resize_factor)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) * resize_factor)

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    out = cv2.VideoWriter(output_path, fourcc, fps, (width, height))

    frame_nmr = 0
    print("🔥 Procesando frames...\n")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("\n📌 FIN DEL VIDEO")
            break

        if resize_factor != 1.0:
            frame = cv2.resize(frame, (width, height))

        frame_detectado = detectar_frame(frame, frame_nmr)
        out.write(frame_detectado)

        frame_nmr += 1

    cap.release()
    out.release()
    cv2.destroyAllWindows()

    print(f"\n✅ VIDEO GENERADO: {output_path}\n")


if __name__ == "__main__":
    ruta_video = solicitar_ruta_video()
    generar_video(ruta_video)
