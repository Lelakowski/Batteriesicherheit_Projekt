from dataclasses import dataclass
from enum import Enum
from typing import Optional

# ---------------------------------
# Dynamische Eingangsdaten
# ---------------------------------

@dataclass
class EMSInputs:

    # Fahrzeugmodell
    P_antrieb: float = 0.0
    P_nebenverbraucher: float = 0.0
    geschwindigkeit: float = 0.0

    # Batteriemodell
    P_AC_laden: float = 0.0
    P_DC_laden: float = 0.0

    U_batterie: float = 0.0
    T_batterie: float = 25.0

    SOC: float = 0.0
    SOH: float = 100.0
    FEC: float = 0.0

    fehler: bool = False

# ---------------------------------
# Statische Parameter
# ---------------------------------

class ChargingMode(Enum):
    CC = "CC"
    CV = "CV"
    CC_CV = "CC_CV"

@dataclass(frozen=True)
class EMSParameters:

    T_min: float = 0.0
    T_max: float = 0.0

    P_reku_max: float = 30000.0
    P_batterie_laden_max: float = 40000.0
    P_batterie_entladen_max: float = -50000.0

    U_batterie_min: float = 250.0
    U_batterie_max: float = 420.0
    U_Nebenverbraucher: float = 12.0

    I_batterie_laden_max: float = 100.0
    I_batterie_entladen_max: float = -150.0

    # Temperaturkennlinie für Laden: (Temperatur in °C, Faktor)
    temperature_charge_curve: tuple = (
        (0.0, 0.2),
        (10.0, 0.5),
        (30.0, 1.0),
        (35.0, 0.8),
        (45.0, 0.5),
        (50.0, 0.0)
    )

    # Temperaturkennlinie für Entladen: (Temperatur in °C, Faktor)
    temperature_discharge_curve: tuple = (
        (0.0, 0.2),
        (10.0, 0.5),
        (20.0, 0.8),
        (30.0, 1.0),
        (40.0, 0.9),
        (45.0, 0.7)
    )

    # SOC-Kennlinie für Laden: (SOC in %, Ladeleistungsfaktor)
    soc_charge_curve: tuple = (
        (0.0, 1.0),
        (80.0, 1.0),
        (90.0, 0.3),
        (95.0, 0.1),
        (100.0, 0.0)
    )

    # SOC-Kennlinie für Entladen: (SOC in %, Leistungsfaktor)
    soc_discharge_curve: tuple = (
        (0.0, 0.0),
        (5.0, 0.1),
        (10.0, 0.3),
        (20.0, 0.7),
        (30.0, 1.0),
        (100.0, 1.0)
    )

    ladeverfahren: ChargingMode = ChargingMode.CC_CV
    I_laden_soll: float = 100.0
    U_laden_soll: float = 400.0
    I_laden_cv_ende: float = 5.0

    # Kennfelder werden später ergänzt
    derating_curve: Optional[object] = None
    ocv_curve: Optional[object] = None

# ---------------------------------
# Interne Zustände
# ---------------------------------

class EMSState(Enum):

    STANDBY = "Standby"
    FAHREN = "Fahren"
    BREMSEN = "Bremsen"
    LADEN = "Laden"
    FEHLER = "Fehler"

# ---------------------------------
# Ausgangsdaten
# ---------------------------------

@dataclass
class EMSOutputs:

    U_EM: float = 0.0
    I_EM: float = 0.0

    U_nebenverbraucher: float = 0.0
    I_nebenverbraucher: float = 0.0

    U_Bat: float = 0.0
    I_Bat: float = 0.0

    P_EM: float = 0.0
    P_nebenverbraucher: float = 0.0
    P_Bat: float = 0.0
    P_kuehlung: float = 0.0

    E_batterie_gesamt: float = 0.0
    E_batterie_geladen: float = 0.0
    E_batterie_entladen: float = 0.0

    reichweite: float = 0.0
    SOC: float = 0.0
    SOH: float = 0.0

    statusanzeige: str = "Initialisierung"
    obd_on_uds: Optional[dict] = None