import cv2
import numpy as np

# ============================================================
#   BORDES TIPO L (Vehículo)
# ============================================================

def draw_border(img, top_left, bottom_right, color=(0, 255, 0), 
                thickness=8, line_length=60):
    """
    Borde tipo L más delgado y adecuado para 720p o menor.
    """
    x1, y1 = top_left
    x2, y2 = bottom_right

    # Top-left
    cv2.line(img, (x1, y1), (x1 + line_length, y1), color, thickness)
    cv2.line(img, (x1, y1), (x1, y1 + line_length), color, thickness)

    # Bottom-left
    cv2.line(img, (x1, y2), (x1 + line_length, y2), color, thickness)
    cv2.line(img, (x1, y2), (x1, y2 - line_length), color, thickness)

    # Top-right
    cv2.line(img, (x2, y1), (x2 - line_length, y1), color, thickness)
    cv2.line(img, (x2, y1), (x2, y1 + line_length), color, thickness)

    # Bottom-right
    cv2.line(img, (x2, y2), (x2 - line_length, y2), color, thickness)
    cv2.line(img, (x2, y2), (x2, y2 - line_length), color, thickness)

    return img


# ============================================================
#   PANEL DE LA PLACA - SOLO TEXTO
# ============================================================

def draw_plate_panel(frame, cx1, cy1, cx2, cy2, plate_text, crop):
    """
    Dibuja un panel con solo el número de la placa.
    - cx1, cy1: esquina superior izquierda del vehículo
    - cx2, cy2: esquina inferior derecha del vehículo
    - plate_text: texto de la placa detectada
    """
    H_panel = 60
    
    # Centro del carro
    center_x = (cx1 + cx2) // 2
    
    # Ancho del panel basado en el texto
    safe_text = plate_text if plate_text not in [None, "", " "] else "-----"
    (tw, th), _ = cv2.getTextSize(safe_text, cv2.FONT_HERSHEY_SIMPLEX, 2.0, 5)
    panel_width = min(max(tw + 40, 250), frame.shape[1] - 20)

    # Intentar ponerlo ARRIBA del vehículo
    top_y = cy1 - H_panel - 20

    # Si se sale de la pantalla ARRIBA, moverlo DEBAJO del carro
    if top_y < 0:
        top_y = cy2 + 20

    # Si aun así se sale de la pantalla ABAJO, ponerlo en el centro vertical
    if top_y + H_panel > frame.shape[0]:
        top_y = max(0, frame.shape[0] - H_panel - 20)

    x1_panel = int(center_x - panel_width // 2)
    x2_panel = int(center_x + panel_width // 2)

    # Evitar salir del frame a izquierda/derecha
    if x2_panel > frame.shape[1]:
        x2_panel = frame.shape[1]
        x1_panel = max(0, x2_panel - panel_width)
    if x1_panel < 0:
        x1_panel = 0
        x2_panel = min(frame.shape[1], x1_panel + panel_width)

    # PANEL BLANCO
    try:
        cv2.rectangle(frame, (x1_panel, top_y), 
                     (x2_panel, top_y + H_panel),
                     (255, 255, 255), -1)
        
        # BORDE del panel en negro
        cv2.rectangle(frame, (x1_panel, top_y),
                     (x2_panel, top_y + H_panel),
                     (0, 0, 0), 3)
    except:
        pass

    # TEXTO DE LA PLACA
    try:
        tx = (x1_panel + x2_panel) // 2 - tw // 2
        ty = top_y + H_panel // 2 + th // 2

        cv2.putText(
            frame, safe_text, (max(x1_panel + 10, tx), max(top_y + 15, ty)),
            cv2.FONT_HERSHEY_SIMPLEX, 2.0,
            (0, 0, 0), 5
        )
    except:
        pass

    return frame


# ============================================================
#   DIBUJAR DETECCIONES COMPLETAS
# ============================================================

def draw_detections(frame, results):
    """
    Dibuja los vehículos y las placas detectadas.
    results: dict con formato {track_id: {car: {bbox: (x1,y1,x2,y2)}, license_plate: {bbox, text, text_score}}}
    """
    if results is None:
        return frame

    frame_vis = frame.copy()

    for tid, data in results.items():

        # COORDENADAS DEL VEHÍCULO
        car_bbox = None
        if "car" in data and "bbox" in data["car"]:
            car_bbox = data["car"]["bbox"]
            cx1, cy1, cx2, cy2 = map(int, car_bbox)
            
            # Dibujar borde L del vehículo
            frame_vis = draw_border(frame_vis, (cx1, cy1), (cx2, cy2),
                                    color=(0, 255, 0), thickness=18, line_length=120)

        # COORDENADAS DE LA PLACA
        if "license_plate" in data and "bbox" in data["license_plate"]:
            lp = data["license_plate"]
            px1, py1, px2, py2 = map(int, lp["bbox"])

            # Borde rojo de la placa
            cv2.rectangle(frame_vis, (px1, py1), (px2, py2), (0, 0, 255), 10)

            plate_text = lp.get("text", "")
            
            # Solo dibujar panel si hay texto en la placa
            if plate_text and plate_text not in [None, "", " "]:
                if car_bbox:
                    cx1, cy1, cx2, cy2 = map(int, car_bbox)
                    
                    # Intentar extraer crop de la placa
                    try:
                        if px2 > px1 and py2 > py1:
                            crop = frame[max(0, int(py1)):min(frame.shape[0], int(py2)), 
                                          max(0, int(px1)):min(frame.shape[1], int(px2))]
                        else:
                            crop = None
                    except:
                        crop = None
                    
                    # Si no hay crop válido, crear uno sintético de la zona inferior del vehículo
                    if crop is None or crop.size == 0:
                        plate_h = max(60, (cy2 - cy1) // 4)
                        plate_y1 = max(0, cy2 - plate_h)
                        plate_y2 = min(frame.shape[0], cy2)
                        plate_x1 = max(0, cx1)
                        plate_x2 = min(frame.shape[1], cx2)
                        
                        crop = frame[plate_y1:plate_y2, plate_x1:plate_x2]
                    
                    if crop is not None and crop.size > 0:
                        # Redimensionar crop a altura estándar
                        try:
                            h, w = crop.shape[:2]
                            if h > 0:
                                new_h = 100
                                new_w = int(w * (new_h / h))
                                crop_resized = cv2.resize(crop, (new_w, new_h))
                            else:
                                crop_resized = crop
                        except:
                            crop_resized = crop
                        
                        # Dibujar panel blanco con texto y crop
                        try:
                            frame_vis = draw_plate_panel(frame_vis, cx1, cy1, cx2, cy2, 
                                                         plate_text, crop_resized)
                        except Exception as e:
                            pass

    return frame_vis
