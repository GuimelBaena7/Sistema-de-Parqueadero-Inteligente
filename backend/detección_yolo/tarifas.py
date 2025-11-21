"""
Módulo de configuración de tarifas para el sistema de parqueadero.
Todas las tarifas están en pesos colombianos (COP).
"""

from enum import Enum
from typing import Dict

class TipoVehiculo(str, Enum):
    """Tipos de vehículos soportados"""
    CARRO = "car"
    MOTO = "motorcycle"
    BUS = "bus"
    CAMION = "truck"
    DESCONOCIDO = "unknown"

class ConfiguracionTarifas:
    """
    Configuración centralizada de tarifas del parqueadero.
    Todas las tarifas están en pesos colombianos (COP).
    """
    
    # Tarifas por hora según tipo de vehículo (COP)
    TARIFAS_POR_HORA: Dict[str, float] = {
        TipoVehiculo.CARRO: 3000.0,      # $3,000 COP por hora
        TipoVehiculo.MOTO: 2000.0,       # $2,000 COP por hora
        TipoVehiculo.BUS: 5000.0,        # $5,000 COP por hora
        TipoVehiculo.CAMION: 5000.0,     # $5,000 COP por hora
        TipoVehiculo.DESCONOCIDO: 3000.0 # Por defecto como carro
    }
    
    # Cobro mínimo cuando no se completa la primera hora (COP)
    COBRO_MINIMO = 1000.0  # $1,000 COP
    
    # Tiempo mínimo para cobro por hora (en segundos)
    # Si supera este tiempo, se cobra la hora completa
    UMBRAL_HORA_COMPLETA = 3600  # 1 hora en segundos
    
    @staticmethod
    def obtener_tarifa_por_hora(tipo_vehiculo: str) -> float:
        """
        Obtiene la tarifa por hora según el tipo de vehículo.
        
        Args:
            tipo_vehiculo: Tipo de vehículo (car, motorcycle, bus, truck)
            
        Returns:
            float: Tarifa por hora en COP
        """
        return ConfiguracionTarifas.TARIFAS_POR_HORA.get(
            tipo_vehiculo, 
            ConfiguracionTarifas.TARIFAS_POR_HORA[TipoVehiculo.CARRO]
        )
    
    @staticmethod
    def calcular_cobro(tipo_vehiculo: str, segundos_transcurridos: float) -> Dict:
        """
        Calcula el cobro según el tipo de vehículo y tiempo transcurrido.
        
        Reglas:
        - Si no pasa de 1 hora: cobro mínimo de $1,000 COP
        - Si pasa de 1 hora: se cobra por hora completa según tarifa del vehículo
        - Las horas se redondean hacia arriba (fracción de hora = hora completa)
        
        Args:
            tipo_vehiculo: Tipo de vehículo
            segundos_transcurridos: Tiempo en segundos desde la entrada
            
        Returns:
            dict con:
                - monto: Monto a cobrar en COP
                - horas_cobradas: Horas cobradas
                - tarifa_por_hora: Tarifa aplicada
                - es_cobro_minimo: Si se aplicó el cobro mínimo
        """
        import math
        
        tarifa_por_hora = ConfiguracionTarifas.obtener_tarifa_por_hora(tipo_vehiculo)
        
        # Si no supera 1 hora, cobrar mínimo
        if segundos_transcurridos < ConfiguracionTarifas.UMBRAL_HORA_COMPLETA:
            return {
                "monto": ConfiguracionTarifas.COBRO_MINIMO,
                "horas_cobradas": 0,
                "tarifa_por_hora": tarifa_por_hora,
                "es_cobro_minimo": True,
                "tiempo_transcurrido_minutos": round(segundos_transcurridos / 60, 2)
            }
        
        # Si supera 1 hora, cobrar por horas completas
        horas_transcurridas = segundos_transcurridos / 3600.0
        horas_cobrar = math.ceil(horas_transcurridas)  # Redondear hacia arriba
        monto = horas_cobrar * tarifa_por_hora
        
        return {
            "monto": round(monto, 2),
            "horas_cobradas": horas_cobrar,
            "tarifa_por_hora": tarifa_por_hora,
            "es_cobro_minimo": False,
            "tiempo_transcurrido_horas": round(horas_transcurridas, 2)
        }
    
    @staticmethod
    def obtener_descripcion_cobro(resultado_cobro: Dict) -> str:
        """
        Genera una descripción legible del cobro realizado.
        
        Args:
            resultado_cobro: Resultado de calcular_cobro()
            
        Returns:
            str: Descripción del cobro
        """
        if resultado_cobro["es_cobro_minimo"]:
            minutos = resultado_cobro.get("tiempo_transcurrido_minutos", 0)
            return (f"Cobro mínimo de ${resultado_cobro['monto']:,.0f} COP "
                   f"({minutos:.0f} minutos)")
        else:
            horas = resultado_cobro["horas_cobradas"]
            tarifa = resultado_cobro["tarifa_por_hora"]
            return (f"{horas} hora(s) × ${tarifa:,.0f} COP = "
                   f"${resultado_cobro['monto']:,.0f} COP")


def formatear_precio_cop(monto: float) -> str:
    """
    Formatea un monto en pesos colombianos.
    
    Args:
        monto: Monto a formatear
        
    Returns:
        str: Monto formateado (ej: "$3,000 COP")
    """
    return f"${monto:,.0f} COP"
