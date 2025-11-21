from sqlalchemy.orm import Session
from datetime import datetime
from models import Camara, Registro, Factura
from schemas import CamaraCreate

def crear_camara(db: Session, camara: CamaraCreate):
    db_camara = Camara(
        nombre=camara.nombre,
        url=camara.url,
        activa=1,
        fecha_registro=datetime.utcnow()
    )
    db.add(db_camara)
    db.commit()
    db.refresh(db_camara)
    return db_camara

def obtener_camaras(db: Session):
    return db.query(Camara).all()

def obtener_camara_por_id(db: Session, camara_id: int):
    return db.query(Camara).filter(Camara.id == camara_id).first()

def eliminar_camara(db: Session, camara_id: int):
    camara = db.query(Camara).filter(Camara.id == camara_id).first()
    if camara:
        db.delete(camara)
        db.commit()
        return True
    return False

def crear_registro(db: Session, camara_id: int, tipo_vehiculo: str, placa_final: str, 
                  confianza: float, direccion: str, ruta_imagen: str = None, url_imagen: str = None):
    db_registro = Registro(
        camara_id=camara_id,
        tipo_vehiculo=tipo_vehiculo,
        placa_final=placa_final,
        confianza=confianza,
        hora_deteccion=datetime.utcnow(),
        direccion=direccion,
        ruta_imagen=ruta_imagen,
        url_imagen=url_imagen
    )
    db.add(db_registro)
    db.commit()
    db.refresh(db_registro)
    return db_registro

def obtener_registros(db: Session, limit: int = 100):
    """Obtener registros de SQLAlchemy (mantener compatibilidad)"""
    return db.query(Registro).order_by(Registro.hora_deteccion.desc()).limit(limit).all()

def obtener_registros_completos(db: Session, limit: int = 100):
    """Obtener registros combinando SQLAlchemy y SQLite de main.py"""
    from api.core.detection import obtener_registros_sqlite
    
    # Registros de SQLAlchemy
    registros_sqlalchemy = db.query(Registro).order_by(Registro.hora_deteccion.desc()).limit(limit).all()
    
    # Registros de SQLite (main.py)
    registros_sqlite = obtener_registros_sqlite()
    
    return {
        "sqlalchemy": registros_sqlalchemy,
        "sqlite_main": registros_sqlite,
        "total_sqlalchemy": len(registros_sqlalchemy),
        "total_sqlite": len(registros_sqlite)
    }

def obtener_registro_por_id(db: Session, registro_id: int):
    return db.query(Registro).filter(Registro.id == registro_id).first()

# ==================== FUNCIONES DE FACTURACIÓN ====================

def crear_factura(db: Session, registro_id: int):
    """Crear factura automáticamente cuando se detecta un vehículo"""
    from tarifas import ConfiguracionTarifas
    
    registro = obtener_registro_por_id(db, registro_id)
    if not registro:
        return None
    
    # Verificar si ya existe factura
    factura_existente = db.query(Factura).filter(Factura.registro_id == registro_id).first()
    if factura_existente:
        return factura_existente
    
    # Obtener tarifa según tipo de vehículo
    tipo_vehiculo = registro.tipo_vehiculo or "car"
    tarifa = ConfiguracionTarifas.obtener_tarifa_por_hora(tipo_vehiculo)
    
    db_factura = Factura(
        registro_id=registro_id,
        hora_entrada=registro.hora_deteccion,
        estado="activo",
        tarifa_por_hora=tarifa,
        tipo_vehiculo=tipo_vehiculo
    )
    db.add(db_factura)
    db.commit()
    db.refresh(db_factura)
    return db_factura

def obtener_facturas_activas(db: Session):
    """Obtener todas las facturas activas (vehículos en el parqueadero)"""
    return db.query(Factura).filter(Factura.estado == "activo").all()

def cerrar_factura(db: Session, factura_id: int, hora_salida: datetime = None):
    """Cerrar factura cuando el vehículo sale
    
    Calcula automáticamente el valor a pagar según:
    - Tipo de vehículo
    - Tiempo transcurrido
    - Reglas de cobro (mínimo $1,000 COP si < 1 hora)
    
    Args:
        db: Sesión de base de datos
        factura_id: ID de la factura a cerrar
        hora_salida: Hora de salida (None = ahora)
    
    Returns:
        Factura actualizada con el cobro calculado
    """
    factura = db.query(Factura).filter(Factura.id == factura_id).first()
    if not factura:
        return None
    
    if hora_salida is None:
        hora_salida = datetime.utcnow()
    
    # Calcular valor usando el nuevo sistema
    calculo = calcular_valor_factura(
        factura.hora_entrada,
        hora_salida,
        factura.tipo_vehiculo
    )
    
    factura.hora_salida = hora_salida
    factura.valor_pagado = calculo["valor_total"]
    factura.horas_cobradas = calculo["horas_cobradas"]
    factura.es_cobro_minimo = 1 if calculo["es_cobro_minimo"] else 0
    factura.estado = "cerrado"
    
    db.commit()
    db.refresh(factura)
    return factura

def obtener_factura_por_registro(db: Session, registro_id: int):
    """Obtener factura por ID de registro"""
    return db.query(Factura).filter(Factura.registro_id == registro_id).first()

def calcular_valor_factura(hora_entrada: datetime, hora_salida: datetime = None, 
                          tipo_vehiculo: str = "car", tarifa_por_hora: float = None):
    """Calcular valor a pagar basado en tiempo transcurrido y tipo de vehículo
    
    Args:
        hora_entrada: Hora de entrada del vehículo
        hora_salida: Hora de salida (None = ahora)
        tipo_vehiculo: Tipo de vehículo (car, motorcycle, bus, truck)
        tarifa_por_hora: Tarifa manual (opcional, si no se usa sistema de tarifas)
    
    Returns:
        dict con:
            - valor_total: Monto total a cobrar en COP
            - horas_cobradas: Horas cobradas
            - tarifa_aplicada: Tarifa por hora aplicada
            - es_cobro_minimo: Si se aplicó el cobro mínimo
            - descripcion: Descripción legible del cobro
    """
    from tarifas import ConfiguracionTarifas
    
    if hora_salida is None:
        hora_salida = datetime.utcnow()
    
    tiempo_transcurrido = hora_salida - hora_entrada
    segundos = tiempo_transcurrido.total_seconds()
    
    # Usar sistema de tarifas configurado
    resultado = ConfiguracionTarifas.calcular_cobro(tipo_vehiculo, segundos)
    
    return {
        "valor_total": resultado["monto"],
        "horas_cobradas": resultado["horas_cobradas"],
        "tarifa_aplicada": resultado["tarifa_por_hora"],
        "es_cobro_minimo": resultado["es_cobro_minimo"],
        "descripcion": ConfiguracionTarifas.obtener_descripcion_cobro(resultado)
    }

