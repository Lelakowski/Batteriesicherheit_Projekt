import contextlib
import math
import pandas as pd
from src import data_models as ems_daten
from src import ems


EMS_PARAMETER = ems_daten.EMSParameters(ladeverfahren=ems_daten.ChargingMode.CC)
BETRIEBSZUSTAENDE = [zustand.value for zustand in ems_daten.EMSState]


def wltc_lesen(datei):
    werte = datei.read_text(encoding="utf-8-sig").split()
    geschwindigkeiten = [float(wert) for wert in werte]
    if len(geschwindigkeiten) != 1801 or not all(math.isfinite(v) and v >= 0 for v in geschwindigkeiten):
        raise ValueError("Für WLTC 3b werden 1801 gültige Geschwindigkeitswerte erwartet.")
    return geschwindigkeiten


def fahrprofil(geschwindigkeiten, start_soc, batterietemperatur, dt, aussentemperatur=20):
    profil = pd.DataFrame({
        "UDS_CURRENT_SPEED": geschwindigkeiten,
        "dt": dt,
        "UDS_HV_BATTERY_STATE_OF_CHARGE_SOC": start_soc,
        "UDS_HV_BATTERY_TEMPERATURE": batterietemperatur,
        "UDS_AMBIENT_AIR_TEMPERATURE": aussentemperatur,
        "UDS_HV_BATTERY_VOLTAGE": float("nan"),
        "UDS_HV_BATTERY_CURRENT": float("nan"),
    })
    profil.loc[profil.index[0], "dt"] = 0
    return profil


def messfahrt_lesen(ordner, fahrtnummer, ladenummer):
    basisname = f"fahrt_{fahrtnummer}_ladung_{ladenummer}"
    messspalten = {
        "zeit_s": "zeit",
        "v_kmh": "geschwindigkeit",
        "u_batt_V": "spannung",
        "i_batt_A": "strom",
        "soc_pct": "soc",
        "soh_pct": "soh",
        "t_batt_C": "batterietemperatur",
        "t_umgebung_C": "aussentemperatur",
    }
    qualitaetsspalten = {
        "q_v_kmh": "q_geschwindigkeit",
        "q_u_batt_V": "q_spannung",
        "q_i_batt_A": "q_strom",
        "q_soc_pct": "q_soc",
        "q_soh_pct": "q_soh",
    }

    daten = pd.read_csv(ordner / f"{basisname}.csv", usecols=["phase", *messspalten])
    qualitaet = pd.read_csv(
        ordner / f"{basisname}_zusatz.csv",
        usecols=["zeit_s", *qualitaetsspalten],
        index_col="zeit_s",
    )
    fahrt = daten.loc[daten.phase == "fahrt", list(messspalten)]
    messfahrt = fahrt.join(qualitaet, on="zeit_s", validate="one_to_one")
    messfahrt = messfahrt.rename(columns={**messspalten, **qualitaetsspalten})

    startpunkte = messfahrt.index[(messfahrt.q_soc == 0) & (messfahrt.q_soh == 0)]
    if startpunkte.empty:
        raise ValueError(f"{basisname} enthält keinen gemeinsamen Messpunkt für SoC und SoH.")
    messfahrt = messfahrt.loc[startpunkte[0]:].reset_index(drop=True)
    zeitabstaende = messfahrt.zeit.diff()
    if len(messfahrt) < 2 or not zeitabstaende.iloc[1:].eq(1).all():
        raise ValueError(f"{basisname} benötigt ein lückenloses Sekundenraster.")
    if messfahrt.isna().any(axis=None):
        raise ValueError(f"{basisname} enthält fehlende Fahrdaten oder Qualitätsangaben.")

    profil = fahrprofil(
        messfahrt.geschwindigkeit, messfahrt.soc.iloc[0], messfahrt.batterietemperatur,
        dt=zeitabstaende, aussentemperatur=messfahrt.aussentemperatur
    )
    profil["UDS_HV_BATTERY_SOH_MESS"] = messfahrt.soh.iloc[0]
    return profil, messfahrt


class ReglerAdapter:
    def __init__(self, fehlerschritte=()):
        self.regler = ems.EnergyManagementSystem(EMS_PARAMETER)
        self.fehlerschritte = fehlerschritte
        self.reglersignale = []

    def reglerschritt(self, eingang, dt):
        with contextlib.redirect_stdout(None):
            ausgang = self.regler.step(eingang, dt=dt)
        return {
            "U_Eingang_2B": eingang.U_batterie,
            "v_Eingang_2B": eingang.geschwindigkeit,
            "P_Eingang_2B": eingang.P_antrieb,
            "P_AC": eingang.P_AC_laden,
            "P_DC": eingang.P_DC_laden,
            "Fehler_aktiv": eingang.fehler,
            "Zustand": self.regler.state_manager.get_state().value,
            "Status": ausgang.statusanzeige,
            "P_EM_2B": ausgang.P_EM,
            "P_Nebenverbraucher_2B": ausgang.P_nebenverbraucher,
            "P_Bat_2B": ausgang.P_Bat,
            "U_Bat_2B": ausgang.U_Bat,
            "I_Bat_2B": ausgang.I_Bat,
            "E_Netto_2B": ausgang.E_batterie_gesamt,
        }

    def fahrschritt(self, fahrzeugdaten):
        grundlast = fahrzeugdaten["p_basis_roh"]
        klimaleistung = fahrzeugdaten["p_klima_roh"]
        tms_leistung = fahrzeugdaten["p_tms_roh"]
        antriebsbedarf = fahrzeugdaten["p_antrieb_roh"]
        nebenlast = grundlast + klimaleistung + tms_leistung

        schritt = len(self.reglersignale)
        eingang = ems_daten.EMSInputs(
            P_antrieb=-antriebsbedarf,
            P_nebenverbraucher=-nebenlast,
            geschwindigkeit=fahrzeugdaten["v_kmh"] / 3.6,
            U_batterie=fahrzeugdaten["u_letzte"],
            T_batterie=fahrzeugdaten["t_bat"],
            SOC=fahrzeugdaten["soc"],
            SOH=fahrzeugdaten["soh"],
            FEC=fahrzeugdaten["fec"],
            fehler=schritt in self.fehlerschritte,
        )

        signale = self.reglerschritt(eingang, fahrzeugdaten["dt"])
        signale["P_Antrieb_Bedarf_1B"] = antriebsbedarf
        signale["P_Nebenbedarf_1B"] = nebenlast
        self.reglersignale.append(signale)
        return grundlast, klimaleistung, tms_leistung, -signale["P_EM_2B"]

    def ladeschritt(self, p_ac, p_dc, fehlersignal, spannung, nebenlast, soc, batterietemperatur, dt):
        eingang = ems_daten.EMSInputs(
            P_AC_laden=p_ac, P_DC_laden=p_dc, P_nebenverbraucher=-nebenlast,
            U_batterie=spannung, T_batterie=batterietemperatur, SOC=soc, fehler=fehlersignal,
        )
        return {
            "P_Nebenlast": eingang.P_nebenverbraucher,
            "SOC_Start": soc, "T_Batterie": eingang.T_batterie,
            **self.reglerschritt(eingang, dt),
        }
