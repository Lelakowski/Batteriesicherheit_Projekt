import io
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xlsxwriter


BLAU = "#17678B"
ROT = "#C64F27"
WLTC_SZENARIEN = ["I", "II", "III"]
TOLERANZ = 1e-6


def vergleich(szenario, bezeichnung, ohne_ems, mit_ems, reglersignale, fehlerschritte):
    if len(ohne_ems) != len(mit_ems) or len(reglersignale) != len(mit_ems) - 1:
        raise ValueError(f"Szenario {szenario} enthält unterschiedlich lange Signalreihen.")

    startzeilen = mit_ems.iloc[:-1]
    endzeilen = mit_ems.iloc[1:].reset_index(drop=True)
    referenzzeilen = ohne_ems.iloc[:-1]
    endzeit = endzeilen.dt.cumsum()

    lauf = pd.DataFrame({
        "Szenario": szenario,
        "Versuch": bezeichnung,
        "Startzeit": endzeit - endzeilen.dt,
        "Endzeit": endzeit,
        "dt": endzeilen.dt,
        "v_Soll_Start": startzeilen.UDS_CURRENT_SPEED,
        "v_Soll_Ende": endzeilen.UDS_CURRENT_SPEED,
        "SOC_Initial": startzeilen.SOC_sim.iloc[0],
        "SOC_Start": startzeilen.SOC_sim,
        "SOC_Ende": endzeilen.SOC_sim,
        "SOH_Start": startzeilen.SOH_sim,
        "T_Batterie": startzeilen.UDS_HV_BATTERY_TEMPERATURE,
        "T_Aussen": startzeilen.UDS_AMBIENT_AIR_TEMPERATURE,
        "P_Antrieb_1B": startzeilen.P_antrieb_kW * 1000,
        "P_Antrieb_Referenz_1B": referenzzeilen.P_antrieb_kW * 1000,
        "P_Bat_1B": startzeilen.P_bat_sim_kW * 1000,
        "U_Bat_1B": startzeilen.U_bat_sim,
        "I_Bat_1B": startzeilen.I_bat_sim,
        "P_Bat_Referenz_1B": referenzzeilen.P_bat_sim_kW * 1000,
        "I_Bat_Referenz_1B": referenzzeilen.I_bat_sim,
        "U_Bat_Referenz_1B": referenzzeilen.U_bat_sim,
        "SOC_Referenz_Ende": ohne_ems.SOC_sim.to_numpy()[1:],
    }).join(pd.DataFrame(reglersignale))

    antriebsbedarf = lauf.P_Antrieb_Bedarf_1B
    antriebsleistung = lauf.P_Antrieb_1B
    lauf["Fehler_geplant"] = lauf.index.isin(fehlerschritte)
    lauf["Sollzustand"] = np.select(
        [lauf.Fehler_geplant, antriebsbedarf > 0, (antriebsbedarf < 0) & (lauf.v_Soll_Ende > 0)],
        ["Fehler", "Fahren", "Bremsen"], default="Standby"
    )
    fehlende_zugleistung = antriebsbedarf.clip(lower=0) - antriebsleistung.clip(lower=0)
    ungenutzte_rekuleistung = antriebsleistung.clip(upper=0) - antriebsbedarf.clip(upper=0)
    lauf["Zugleistung_fehlt"] = fehlende_zugleistung.where(fehlende_zugleistung > TOLERANZ, 0)
    lauf["Rekuperation_unbenutzt"] = ungenutzte_rekuleistung.where(
        ungenutzte_rekuleistung > TOLERANZ, 0
    )
    return lauf


def leistungsgrenzen(lauf, parameter):
    def faktor(werte, kennlinie, faktor_oberhalb=0):
        x, y = zip(*kennlinie)
        return np.interp(werte, x, y, right=faktor_oberhalb)

    entladen = np.minimum(
        faktor(lauf.T_Batterie, parameter.temperature_discharge_curve),
        faktor(lauf.SOC_Start, parameter.soc_discharge_curve, faktor_oberhalb=1),
    )
    laden = np.minimum(
        faktor(lauf.T_Batterie, parameter.temperature_charge_curve),
        faktor(lauf.SOC_Start, parameter.soc_charge_curve),
    )
    return parameter.P_batterie_entladen_max * entladen, parameter.P_batterie_laden_max * laden


def verifikation(lauf, startspannung, ems_parameter):
    start = lauf.iloc[0]
    pruefergebnisse = []

    def pruefen(name, einheit, werte, untergrenze=-TOLERANZ, obergrenze=TOLERANZ):
        ausserhalb = ~werte.between(untergrenze, obergrenze)
        grenzverletzung = (werte - werte.clip(untergrenze, obergrenze)).abs()
        dauer = lauf.dt.where(ausserhalb, 0)
        dauer_je_folge = dauer.groupby(dauer.eq(0).cumsum()).sum()
        abweichungszeiten = lauf.Startzeit[dauer > 0]
        pruefergebnisse.append({
            "Szenario": start.Szenario,
            "Versuch": start.Versuch,
            "Prüfgröße": name,
            "Ergebnis": "Erfüllt" if abweichungszeiten.empty else "Abweichung",
            "Einheit der Prüfgröße": einheit,
            "Zulässige Untergrenze": untergrenze,
            "Zulässige Obergrenze": obergrenze,
            "Minimum der Prüfgröße": werte.min(),
            "Maximum der Prüfgröße": werte.max(),
            "Größte Grenzverletzung": grenzverletzung.max(),
            "Geprüfte Schritte [Anzahl]": len(werte),
            "Schritte außerhalb der Grenzen [Anzahl]": ausserhalb.sum(),
            "Erste Abweichung ab [s]": "entfällt" if abweichungszeiten.empty else abweichungszeiten.iloc[0],
            "Dauer aller Abweichungen [s]": dauer.sum(),
            "Längste Abweichung am Stück [s]": dauer_je_folge.max(),
            "Letzter_Schritt_ok": not ausserhalb.iloc[-1],
        })

    spannung_vorher = lauf.U_Bat_1B.shift(fill_value=startspannung)
    antriebsbedarf = lauf.P_Antrieb_Bedarf_1B
    stromgrenzen = (ems_parameter.I_batterie_entladen_max, ems_parameter.I_batterie_laden_max)
    spannungsgrenzen = (ems_parameter.U_batterie_min, ems_parameter.U_batterie_max)

    pruefen("Rückführung · Eingang 2B − vorherige Spannung 1B", "V", lauf.U_Eingang_2B - spannung_vorher)
    pruefen("Tempo · Eingang 2B umgerechnet − Soll am Schrittende", "km/h",
            3.6 * lauf.v_Eingang_2B - lauf.v_Soll_Ende)
    pruefen("Vorzeichen · Antriebsbedarf 1B + Eingang 2B", "W", antriebsbedarf + lauf.P_Eingang_2B)
    pruefen("Antrieb · Leistung 1B + Motorleistung 2B", "W", lauf.P_Antrieb_1B + lauf.P_EM_2B)
    pruefen("Nebenlast · feste Vorgabe 1B + Meldung 2B", "W", lauf.P_Nebenbedarf_1B + lauf.P_Nebenverbraucher_2B)
    pruefen("Batterie · Leistung 1B + Leistung 2B", "W", lauf.P_Bat_1B + lauf.P_Bat_2B)
    pruefen("Leistungsbilanz 1B · P + U × I", "W", lauf.P_Bat_1B + lauf.U_Bat_1B * lauf.I_Bat_1B)
    pruefen("Zustand 2B · 0 = wie erwartet, 1 = abweichend", "0 oder 1",
            lauf.Zustand.ne(lauf.Sollzustand).astype(int), 0, 0)
    pruefen("Leistungsbilanz 2B · P − U × I", "W", lauf.P_Bat_2B - lauf.U_Bat_2B * lauf.I_Bat_2B)
    pruefen("Fehlersignal · 0 = wie geplant, 1 = abweichend", "0 oder 1",
            lauf.Fehler_aktiv.ne(lauf.Fehler_geplant).astype(int), 0, 0)
    if lauf.Fehler_geplant.any():
        pruefen("Motorleistung 2B im geplanten Fehlerzeitraum", "W", lauf.P_EM_2B[lauf.Fehler_geplant])
    untergrenze, obergrenze = leistungsgrenzen(lauf, ems_parameter)
    pruefen("Batterieleistung 2B · Abweichung vom Bereich für SoC und Temperatur", "W",
            lauf.P_Bat_2B - lauf.P_Bat_2B.clip(untergrenze, obergrenze))
    pruefen("SoC 1B am Schrittende", "%", lauf.SOC_Ende, 0, 100)
    pruefen("Batteriestrom 2B · Entladen negativ", "A", lauf.I_Bat_2B, *stromgrenzen)
    pruefen("Batteriestrom 1B · Entladen negativ", "A", lauf.I_Bat_1B, *stromgrenzen)
    pruefen("Klemmenspannung 1B", "V", lauf.U_Bat_1B, *spannungsgrenzen)

    erlaubte_leistung = lauf.P_Antrieb_1B.clip(
        lower=antriebsbedarf.clip(upper=0), upper=antriebsbedarf.clip(lower=0)
    )
    pruefen("Antriebsleistung 1B · Abweichung vom Bereich zwischen 0 und Bedarf", "W",
            lauf.P_Antrieb_1B - erlaubte_leistung)
    pruefen("Rekuperationsleistung 2B", "W", lauf.P_EM_2B.clip(lower=0), 0, ems_parameter.P_reku_max)
    return pruefergebnisse


LADEPRUEFUNGEN = ["Zustand_ok", "Strom_ok", "Leistung_ok", "Bilanz_ok", "Antrieb_aus"]


def ladetest_pruefen(laden):
    laden["P_aus_UI"] = laden.U_Bat_2B * laden.I_Bat_2B
    laden["Zustand_ok"] = laden.Zustand == laden.Sollzustand
    laden["Strom_Soll"] = laden.P_Bat_Soll / laden.U_Eingang_2B
    laden["Strom_ok"] = (laden.I_Bat_2B - laden.Strom_Soll).abs() <= TOLERANZ
    laden["Leistung_ok"] = (laden.P_Bat_2B - laden.P_Bat_Soll).abs() <= TOLERANZ
    laden["Bilanz_ok"] = (laden.P_Bat_2B - laden.P_aus_UI).abs() <= TOLERANZ
    laden["Antrieb_aus"] = laden.P_EM_2B.abs() <= TOLERANZ
    anzahl_erfuellt = laden[LADEPRUEFUNGEN].sum(axis=1)
    laden.insert(4, "Schritturteil", anzahl_erfuellt.astype(str) + f" von {len(LADEPRUEFUNGEN)} erfüllt")
    return laden


def zustaende_auswerten(fahrten, laden, zustaende):
    spalten = [
        "Szenario", "Versuch", "Startzeit", "dt", "v_Eingang_2B", "P_Eingang_2B", "P_AC", "P_DC",
        "Fehler_aktiv", "Sollzustand", "Zustand"
    ]
    schritte = pd.concat([
        fahrten[spalten].assign(Pruefumfang="1B + 2B"),
        laden[spalten].assign(Pruefumfang="Nur 2B"),
    ], ignore_index=True)
    gruppen = ["Pruefumfang", "Szenario", "Versuch"]
    schritte["Zustand_ok"] = schritte.Zustand == schritte.Sollzustand

    verteilung = schritte.groupby(gruppen + ["Zustand"], sort=False, as_index=False).agg(
        Schritte=("dt", "size"), Dauer=("dt", "sum")
    )
    gesamtdauer = verteilung.groupby(gruppen).Dauer.transform("sum")
    verteilung["Zeitanteil im Szenario [%]"] = 100 * verteilung.Dauer / gesamtdauer

    vorheriger_zustand = schritte.groupby(gruppen, sort=False).Zustand.shift()
    wechsel = vorheriger_zustand.notna() & vorheriger_zustand.ne(schritte.Zustand)
    uebergaenge = schritte.assign(Von=vorheriger_zustand, Nach=schritte.Zustand)
    wechselzeiten = uebergaenge.loc[wechsel, gruppen + ["Startzeit", "Von", "Nach"]]
    wechselzeiten = wechselzeiten.rename(columns={"Startzeit": "Wechsel zwischen zwei Ausgaben ab [s]"})

    je_szenario = verteilung.pivot(index=gruppen, columns="Zustand", values="Schritte").fillna(0).astype(int)
    je_szenario = je_szenario.reindex(columns=zustaende, fill_value=0)
    summen = je_szenario.groupby(level="Pruefumfang").sum()
    summen.loc["Gesamt"] = summen.sum()
    summen["Szenario"] = "Alle"
    summen["Versuch"] = "Summe im jeweiligen Prüfumfang"
    abdeckung = pd.concat([je_szenario.reset_index(), summen.reset_index()])
    abdeckung["Erreicht"] = abdeckung[zustaende].gt(0).sum(axis=1)
    abdeckung["Moeglich"] = len(zustaende)
    abdeckung["Zustandsabdeckung [%]"] = 100 * abdeckung.Erreicht / len(zustaende)
    abdeckung = abdeckung.rename(columns={name: f"{name} [Schritte]" for name in zustaende})

    return {
        "Zustandsplausibilität": schritte,
        "Zustandsverteilung": verteilung,
        "Zustandsübergänge": wechselzeiten,
        "Zustandsabdeckung": abdeckung,
    }


def bewertung(lauf):
    start = lauf.iloc[0]
    dt = lauf.dt

    def energie(leistung):
        return (leistung * dt).sum() / 3600

    def effektivstrom(strom):
        return np.sqrt((strom ** 2 * dt).sum() / dt.sum())

    nettoenergie_ohne_ems = energie(lauf.P_Bat_Referenz_1B)
    nettoenergie_mit_ems = energie(lauf.P_Bat_1B)
    fehlende_zugleistung = lauf.Zugleistung_fehlt
    ungenutzte_rekuleistung = lauf.Rekuperation_unbenutzt

    return {
        "Szenario": start.Szenario,
        "Versuch": start.Versuch,
        "SOC_Initial": start.SOC_Initial,
        "T_Batterie": start.T_Batterie,
        "Schritte": len(lauf),
        "Simulationsdauer [s]": dt.sum(),
        "Nettoenergie_Referenz": nettoenergie_ohne_ems,
        "Nettoenergie_EMS": nettoenergie_mit_ems,
        "Energiedifferenz": nettoenergie_mit_ems - nettoenergie_ohne_ems,
        "Fehlende_Zugenergie": energie(fehlende_zugleistung),
        "Ungenutzte_Rekuperationsenergie": energie(ungenutzte_rekuleistung),
        "Erzeugung_ohne_Bremsbedarf": energie(
            (-lauf.P_Antrieb_1B).clip(lower=0).where(lauf.P_Antrieb_Bedarf_1B >= 0, 0)
        ),
        "Rekuperationsenergie_Batterie": energie((-lauf.P_Bat_1B).clip(lower=0)),
        "Dauer_Zugbegrenzung": dt[fehlende_zugleistung > 0].sum(),
        "Dauer_Rekubegrenzung": dt[ungenutzte_rekuleistung > 0].sum(),
        "Max_Zugleistungsdefizit": fehlende_zugleistung.max() / 1000,
        "Entladespitze_Referenz": max(0, -lauf.I_Bat_Referenz_1B.min()),
        "Entladespitze_EMS": max(0, -lauf.I_Bat_1B.min()),
        "Ladespitze": max(0, lauf.I_Bat_1B.max()),
        "Effektivstrom_Referenz": effektivstrom(lauf.I_Bat_Referenz_1B),
        "Effektivstrom_EMS": effektivstrom(lauf.I_Bat_1B),
    }


def validierung(fahrtnummer, modellfahrt, messfahrt):
    qualitaet = messfahrt[["q_geschwindigkeit", "q_spannung", "q_strom"]]
    fahrdaten_gemessen = qualitaet.eq(0).all(axis=1)
    signale = {
        "Spannung": ("V", modellfahrt.U_bat_sim.shift(), messfahrt.spannung, fahrdaten_gemessen),
        "Strom": ("A", modellfahrt.I_bat_sim.shift(), messfahrt.strom, fahrdaten_gemessen),
        "SoC": ("Prozentpunkte", modellfahrt.SOC_sim, messfahrt.soc, messfahrt.q_soc == 0),
    }
    fehlerkennzahlen = []
    kurven = {}
    for signal, (einheit, modellwerte, messwerte, direkt_gemessen) in signale.items():
        messpunkte = messwerte.where(direkt_gemessen & (messfahrt.index > 0))
        kurven[signal] = (modellwerte, messpunkte, "%" if signal == "SoC" else einheit)
        abweichungen = (modellwerte - messpunkte).dropna()
        if abweichungen.empty:
            raise ValueError(f"Fahrt {fahrtnummer} enthält keine Vergleichspunkte für {signal}.")
        fehlerkennzahlen.append({
            "Fahrt": fahrtnummer,
            "Signal": signal,
            "Einheit der Fehler": einheit,
            "Punkte": len(abweichungen),
            "MAE": abweichungen.abs().mean(),
            "RMSE": np.sqrt((abweichungen ** 2).mean()),
            "Bias": abweichungen.mean(),
        })
    return fehlerkennzahlen, (messfahrt.zeit, kurven)


SPALTENTITEL = {
    "Versuch": "Versuchsbezeichnung",
    "Schritturteil": "Erfüllte Prüfungen im Ladeschritt",
    "Letzter_Schritt_ok": "Grenzlage im letzten geprüften Schritt",
    "Schritte": "Zeitschritte [Anzahl]",
    "Nettoenergie_Referenz": "Nettoentnahme ohne 2B [Wh]",
    "Nettoenergie_EMS": "Nettoentnahme mit 2B [Wh]",
    "Energiedifferenz": "Differenz der Nettoentnahme (mit − ohne 2B) [Wh]",
    "Fehlende_Zugenergie": "Nicht gelieferte Antriebsenergie mit 2B [Wh]",
    "Ungenutzte_Rekuperationsenergie": "Ungenutzte Rekuperationsenergie mit 2B [Wh]",
    "Erzeugung_ohne_Bremsbedarf": "Generatorische Energie ohne Bremsbedarf [Wh]",
    "Rekuperationsenergie_Batterie": "Aufgenommene Ladeenergie mit 2B [Wh]",
    "Dauer_Zugbegrenzung": "Dauer der Antriebsbegrenzung [s]",
    "Dauer_Rekubegrenzung": "Dauer der Rekuperationsbegrenzung [s]",
    "Max_Zugleistungsdefizit": "Größte fehlende Antriebsleistung [kW]",
    "Entladespitze_Referenz": "Max. Entladestrom ohne 2B (Betrag) [A]",
    "Entladespitze_EMS": "Max. Entladestrom mit 2B (Betrag) [A]",
    "Ladespitze": "Max. Ladestrom mit 2B [A]",
    "Effektivstrom_Referenz": "Effektivstrom ohne 2B [A]",
    "Effektivstrom_EMS": "Effektivstrom mit 2B [A]",
    "Startzeit": "Schrittbeginn [s]",
    "Endzeit": "Schrittende [s]",
    "dt": "Schrittdauer [s]",
    "v_Soll_Start": "Sollgeschwindigkeit zu Schrittbeginn [km/h]",
    "v_Soll_Ende": "Sollgeschwindigkeit am Schrittende [km/h]",
    "SOC_Initial": "SoC bei Versuchsbeginn [%]",
    "SOC_Start": "SoC zu Schrittbeginn [%]",
    "SOC_Ende": "SoC am Schrittende mit 2B [%]",
    "SOH_Start": "SoH zu Schrittbeginn [%]",
    "T_Batterie": "Batterietemperatur [°C]",
    "T_Aussen": "Außentemperatur [°C]",
    "P_Antrieb_1B": "Antriebsleistung 1B mit 2B (+ Zug) [W]",
    "P_Antrieb_Referenz_1B": "Antriebsleistung 1B ohne 2B (+ Zug) [W]",
    "Wiederholbar": "Wiederholung des gesamten Versuchs",
    "P_Bat_1B": "Batterieleistung 1B mit 2B (+ Entladen) [W]",
    "U_Bat_1B": "Klemmenspannung 1B mit 2B [V]",
    "I_Bat_1B": "Batteriestrom 1B mit 2B (− Entladen) [A]",
    "P_Bat_Referenz_1B": "Batterieleistung 1B ohne 2B (+ Entladen) [W]",
    "I_Bat_Referenz_1B": "Batteriestrom 1B ohne 2B (− Entladen) [A]",
    "U_Bat_Referenz_1B": "Klemmenspannung 1B ohne 2B [V]",
    "SOC_Referenz_Ende": "SoC am Schrittende ohne 2B [%]",
    "U_Eingang_2B": "An 2B übergebene Spannung [V]",
    "v_Eingang_2B": "Solltempo am Schrittende für 2B [m/s]",
    "P_Eingang_2B": "Antriebsbedarf am Eingang 2B (− Zug) [W]",
    "P_AC": "AC-Ladeangebot [W]",
    "P_DC": "DC-Ladeangebot [W]",
    "Fehler_aktiv": "Fehlersignal am Eingang 2B",
    "Fehler_geplant": "Fehlersignal laut Versuchsplan",
    "Zustand": "Gemeldeter Zustand 2B",
    "Status": "Statusmeldung von 2B",
    "P_EM_2B": "Motorleistung 2B (− Zug) [W]",
    "P_Nebenverbraucher_2B": "Gemeldete Nebenlast 2B (− Verbrauch) [W]",
    "P_Bat_2B": "Batterieleistung 2B (+ Laden) [W]",
    "U_Bat_2B": "Von 2B zurückgegebene Spannung [V]",
    "I_Bat_2B": "Batteriestrom 2B (− Entladen) [A]",
    "E_Netto_2B": "Energiezähler 2B aus U × I (+ Laden) [Wh]",
    "P_Antrieb_Bedarf_1B": "Antriebsbedarf 1B (+ Zug) [W]",
    "P_Nebenbedarf_1B": "Nebenlastbedarf 1B (+ Verbrauch) [W]",
    "Sollzustand": "Erwarteter Zustand laut 2C",
    "Zugleistung_fehlt": "Fehlende Zugleistung mit 2B [W]",
    "Rekuperation_unbenutzt": "Ungenutzte Rekuperationsleistung mit 2B [W]",
    "P_Bat_Soll": "Erwartete Batterieleistung (+ Laden) [W]",
    "P_Nebenlast": "Vorgegebene Nebenlast (− Verbrauch) [W]",
    "P_aus_UI": "Leistung aus U × I von 2B [W]",
    "Strom_Soll": "Erwarteter Batteriestrom [A]",
    "Strom_ok": "Vergleich von Soll- und Iststrom",
    "Leistung_ok": "Vergleich von Soll- und Istleistung",
    "Bilanz_ok": "Leistungsbilanz 2B (P gegenüber U × I)",
    "Antrieb_aus": "Prüfung der Motorleistung auf 0 W",
    "Pruefumfang": "Prüfumfang",
    "Zustand_ok": "Vergleich von Soll- und Istzustand",
    "Dauer": "Zeit im Zustand [s]",
    "Von": "Zustand 2B vor dem Wechsel",
    "Nach": "Zustand 2B nach dem Wechsel",
    "Erreicht": "Besuchte Zustände [Anzahl]",
    "Moeglich": "Definierte Zustände [Anzahl]",
    "Fahrt": "Messfahrt 2A (ID)",
    "Signal": "Verglichenes Signal",
    "Punkte": "Verglichene Messpunkte [Anzahl]",
    "MAE": "MAE · mittlerer absoluter Fehler",
    "RMSE": "RMSE · Wurzel des mittleren quadratischen Fehlers",
    "Bias": "Bias · mittlere Differenz (1B − Messung 2A)",
}


STATUSWERTE = {
    "Fehler_aktiv": ("Signal inaktiv", "Signal aktiv"),
    "Fehler_geplant": ("Kein Fehler geplant", "Fehler geplant"),
    "Letzter_Schritt_ok": ("Außerhalb der Grenzen", "Innerhalb der Grenzen"),
    "Wiederholbar": ("Wiederholung abweichend", "Wiederholung identisch"),
    "Zustand_ok": ("Zustand weicht ab", "Zustand stimmt"),
    "Strom_ok": ("Strom weicht ab", "Strom stimmt"),
    "Leistung_ok": ("Leistung weicht ab", "Leistung stimmt"),
    "Bilanz_ok": ("Bilanz weicht ab", "Bilanz stimmt"),
    "Antrieb_aus": ("Motorleistung ungleich null", "Motorleistung null"),
}


def tabellenblatt(mappe, name, tabelle):
    titel = [SPALTENTITEL.get(spalte, spalte) for spalte in tabelle]
    namen = [text.strip().casefold() if isinstance(text, str) else "" for text in titel]
    ohne_titel = any(not text or text.startswith("unnamed:") for text in namen)
    if ohne_titel or len(namen) != len(set(namen)):
        raise ValueError(f"{name} benötigt für jede Spalte eine eindeutige Überschrift.")

    blatt = mappe.add_worksheet(name)
    kopf = mappe.add_format({
        "bold": True, "font_color": "white", "bg_color": "#16415B",
        "text_wrap": True, "valign": "vcenter", "align": "center",
    })
    dezimal = mappe.add_format({"num_format": "#,##0.000;-#,##0.000;0"})
    klein = mappe.add_format({"num_format": "0.00E+00;-0.00E+00;0"})
    warnung = mappe.add_format({"bg_color": "#FCE4D6", "font_color": "#903B10", "bold": True})

    anzahl = len(LADEPRUEFUNGEN)
    sollwerte = {"Ergebnis": "Erfüllt", "Schritturteil": f"{anzahl} von {anzahl} erfüllt"}
    blatt.freeze_panes(1, 3 if "Startzeit" in tabelle else 2)
    blatt.set_row(0, 60)
    blatt.write_row(0, 0, titel, kopf)
    blatt.autofilter(0, 0, len(tabelle), len(titel) - 1)
    blatt.repeat_rows(0)

    for i, (spalte, werte) in enumerate(tabelle.items()):
        if spalte in STATUSWERTE:
            text_falsch, text_wahr = STATUSWERTE[spalte]
            werte = werte.map({False: text_falsch, True: text_wahr})
            if spalte not in ("Fehler_aktiv", "Fehler_geplant"):
                sollwerte[spalte] = text_wahr

        laengstes_wort = max(len(wort) for wort in titel[i].split())
        breite = max(16, min(29, len(titel[i]) + 6), laengstes_wort + 6)
        formatierung = None
        if pd.api.types.is_numeric_dtype(werte):
            if (werte % 1 != 0).any():
                formatierung = dezimal
        else:
            breite = max(breite, max(werte.astype(str).str.len(), default=0) + 4)
        blatt.set_column(i, i, breite)
        blatt.write_column(1, i, werte.tolist(), formatierung)

        if formatierung is dezimal:
            for zeile in np.flatnonzero((werte != 0) & (werte.abs() < 0.001)):
                blatt.write_number(int(zeile) + 1, i, werte.iloc[zeile], klein)

        if spalte in sollwerte:
            blatt.conditional_format(1, i, len(tabelle), i, {
                "type": "cell", "criteria": "!=", "value": f'"{sollwerte[spalte]}"', "format": warnung,
            })


def speichern(tabellen, diagramme, datei):
    entwurf = datei.with_suffix(".tmp.xlsx")
    try:
        with xlsxwriter.Workbook(entwurf) as mappe:
            diagrammblatt(mappe, diagramme)
            for name, tabelle in tabellen.items():
                tabellenblatt(mappe, name, tabelle)
        entwurf.replace(datei)
    finally:
        entwurf.unlink(missing_ok=True)


def diagrammblatt(mappe, diagramme):
    blatt = mappe.add_worksheet("Diagramme")
    blatt.hide_gridlines(2)
    blatt.set_default_row(15)
    blatt.set_zoom(90)
    zeile = 0
    umbrueche = []

    for name, fig in diagramme.items():
        for achse in fig.axes:
            achse.grid(axis="y", alpha=0.25)
            achse.set_axisbelow(True)
            achse.spines[["top", "right"]].set_visible(False)

        bild = io.BytesIO()
        fig.savefig(bild, format="png", dpi=150)
        faktor = 10 / fig.get_figwidth()
        blatt.insert_image(zeile + 1, 0, name + ".png", {
            "image_data": bild, "description": name, "x_scale": faktor, "y_scale": faktor,
        })
        bildhoehe = fig.get_figheight() * 96 * faktor
        plt.close(fig)
        zeile += 2 + int(np.ceil(bildhoehe / 20))
        umbrueche.append(zeile)

    blatt.set_landscape()
    blatt.set_paper(9)
    blatt.set_margins(0.35, 0.35, 0.35, 0.35)
    blatt.center_horizontally()
    blatt.set_print_scale(92)
    blatt.print_area(0, 0, zeile - 1, 14)
    blatt.set_h_pagebreaks(umbrueche[:-1])


def versuchstitel(lauf):
    start = lauf.iloc[0]
    return f"{start.Szenario} · {start.Versuch}"


def betriebszustaende_plotten(lauf, zusatz):
    fig, achsen = plt.subplots(4, 1, figsize=(11, 6.8), sharex=True, layout="constrained")
    tempo, leistung, zustand, strom = achsen
    zeit = np.append(lauf.Startzeit, lauf.Endzeit.iloc[-1])
    geschwindigkeit = np.append(lauf.v_Soll_Start, lauf.v_Soll_Ende.iloc[-1])
    tempo.plot(zeit, geschwindigkeit, color=BLAU, linewidth=1.6)
    tempo.set(ylabel="Sollgeschwindigkeit\n[km/h]", xlim=(zeit[0], zeit[-1]))

    leistung.stairs(lauf.P_Antrieb_Bedarf_1B / 1000, zeit, baseline=None, color=BLAU,
                    label="Angefordert")
    if lauf.Fehler_aktiv.any():
        leistung.stairs(lauf.P_Antrieb_1B / 1000, zeit, baseline=None, color=ROT,
                        linestyle="--", label="Umgesetzt")
        leistung.legend(frameon=False, loc="upper right")
        leistung.set_ylabel("Antriebsleistung\n[kW]")
        tempo.set_xticks(zeit)
    else:
        leistung.set_ylabel("Antriebsbedarf\n[kW]")

    stufen, namen = pd.factorize(lauf.Zustand)
    zustand.stairs(stufen, zeit, baseline=None, color="#187366", linewidth=1.7)
    zustand.set(yticks=range(len(namen)), yticklabels=namen, ylim=(-0.4, len(namen) - 0.6))
    zustand.set_ylabel("Zustand 2B")

    strom.stairs(lauf.I_Bat_1B, zeit, baseline=None, color=ROT)
    strom.set(xlabel="Zeit [s]", ylabel="Batteriestrom 1B\n[A]")
    for ax in [leistung, strom]:
        ax.axhline(0, color="0.35", linewidth=0.7, zorder=0)
    fehlerzeiten = lauf.loc[lauf.Fehler_aktiv, ["Startzeit", "Endzeit"]]
    for ax in achsen:
        for beginn, ende in fehlerzeiten.itertuples(index=False):
            ax.axvspan(beginn, ende, color=ROT, alpha=0.12, linewidth=0)
        ax.grid(axis="x", alpha=0.18)
    fig.suptitle(f"{versuchstitel(lauf)} · {zusatz}", fontsize=14, fontweight="bold")
    return fig


def leistung_und_strom_plotten(laeufe, groesse):
    fig, achsen = plt.subplots(1, len(WLTC_SZENARIEN), figsize=(13, 3.6), sharey=True, layout="constrained")
    for ax, szenario in zip(achsen, WLTC_SZENARIEN):
        lauf = laeufe[szenario]
        if groesse == "Leistung":
            ohne_ems = lauf.P_Antrieb_Referenz_1B / 1000
            mit_ems = lauf.P_Antrieb_1B / 1000
            titel, einheit = "Antriebsleistung", "kW"
        else:
            ohne_ems = lauf.I_Bat_Referenz_1B
            mit_ems = lauf.I_Bat_1B
            titel, einheit = "Batteriestrom", "A"

        zeit = np.append(lauf.Startzeit, lauf.Endzeit.iloc[-1])
        ax.stairs(ohne_ems, zeit, baseline=None, label="Ohne 2B", color=BLAU)
        ax.stairs(mit_ems, zeit, baseline=None, label="Mit 2B", color=ROT, linestyle="--")
        ax.stairs(mit_ems, zeit, baseline=ohne_ems, fill=True, color=ROT, alpha=0.15)
        ax.use_sticky_edges = False
        differenz = (lauf.P_Antrieb_Referenz_1B - lauf.P_Antrieb_1B).abs()
        mitte = lauf.loc[differenz.idxmax(), "Startzeit"]
        soc = lauf.SOC_Initial.iloc[0]
        temperatur = lauf.T_Batterie.iloc[0]
        ax.set(xlabel="Zeit [s]", xlim=(mitte - 15, mitte + 15),
               title=f"{versuchstitel(lauf)}\n{soc:g} % SoC · {temperatur:g} °C")

    achsen[0].set_ylabel(f"{titel} [{einheit}]")
    achsen[0].legend(frameon=False)
    fig.suptitle(f"WLTC 3b · {titel} · 30 s um die größte Differenz der Antriebsleistung",
                 fontsize=14, fontweight="bold")
    return fig


def energiebilanz_plotten(bewertungen):
    legendentexte = {
        "Fehlende_Zugenergie": "Fehlende Antriebsenergie",
        "Ungenutzte_Rekuperationsenergie": "Ungenutzte Rekuperation",
        "Energiedifferenz": "Änderung der Nettoentnahme",
    }
    wltc = bewertungen.set_index("Szenario").loc[WLTC_SZENARIEN]
    bilanz = wltc[list(legendentexte)].rename(columns=legendentexte)
    bilanz.index = wltc.index + " · " + wltc.Versuch
    ax = bilanz.plot.bar(figsize=(13, 5), rot=0, width=0.76, color=[BLAU, "#C78917", ROT])
    for balken in ax.containers:
        ax.bar_label(balken, fmt="%.2f", padding=3, fontsize=8)
    ax.axhline(0, color="0.35", linewidth=0.8)
    ax.set(ylabel="Energie [Wh]", xlabel="Szenario")
    ax.figure.set_layout_engine("constrained")
    ax.set_title("WLTC 3b · Energiebilanz gegenüber der Referenz", fontsize=14, fontweight="bold")
    ax.margins(y=0.18)
    ax.legend(frameon=False)
    return ax.figure


def laden_plotten(laden):
    fig, (leistung, bilanz) = plt.subplots(2, 1, figsize=(10, 5), sharex=True, layout="constrained")
    zeit = laden.Startzeit
    leistung.bar(zeit - 0.18, laden.P_AC / 1000, width=0.36, label="AC-Angebot", color=BLAU)
    leistung.bar(zeit - 0.18, laden.P_DC / 1000, width=0.36, label="DC-Angebot", color="#C78917")
    leistung.bar(zeit + 0.18, laden.P_Bat_2B / 1000, width=0.36, label="Batterieleistung 2B", color="#11776B")
    leistung.set_ylabel("Leistung [kW]")
    leistung.axhline(0, color="0.35", linewidth=0.7, zorder=0)
    leistung.legend(frameon=False, loc="upper left")
    abweichung = laden.P_Bat_2B - laden.P_aus_UI
    balken = bilanz.bar(zeit, abweichung, color=ROT, width=0.55)
    bilanz.bar_label(balken, fmt="%.0f", padding=3)
    bilanz.margins(y=0.25)
    bilanz.set(ylabel="P − U × I [W]", xticks=zeit, xlabel="Schrittbeginn [s] und Zustand 2B",
               xticklabels=[f"{t:g}\n{zustand}" for t, zustand in zip(zeit, laden.Zustand)])
    fig.suptitle(f"{versuchstitel(laden)} bei {laden.U_Eingang_2B.iloc[0]:g} V",
                 fontsize=14, fontweight="bold")
    return fig


def stromgrenze_plotten(fahrt, entladestromgrenze):
    rampe = fahrt.loc[fahrt.v_Soll_Ende > fahrt.v_Soll_Start]
    zeit = rampe.Startzeit
    fig, (oben, unten) = plt.subplots(2, 1, figsize=(10, 5), sharex=True, layout="constrained")
    oben.plot(zeit, rampe.I_Bat_2B, "o--", color=BLAU, label="Regler 2B")
    oben.plot(zeit, rampe.I_Bat_1B, ".-", color=ROT, label="Batteriemodell 1B")
    oben.axhline(entladestromgrenze, color="0.35", linestyle=":",
                 label=f"Grenze 2B: {entladestromgrenze:g} A")
    oben.set_ylabel("Batteriestrom [A]")
    oben.legend(frameon=False, loc="upper center", ncol=3, fontsize=9)
    fig.suptitle(f"{versuchstitel(fahrt)} · {fahrt.SOC_Initial.iloc[0]:g} % Start-SoC, "
                 f"{fahrt.T_Batterie.iloc[0]:g} °C", fontsize=14, fontweight="bold")

    ueberschreitung = (entladestromgrenze - rampe.I_Bat_1B).clip(lower=0)
    balken = unten.bar(zeit, ueberschreitung, color=ROT, width=0.7)
    unten.bar_label(balken, fmt="%.3f", padding=3, fontsize=9)
    unten.set(xlabel="Beginn des Zeitschritts [s]", ylabel="Überschreitung [A]",
              title="Überschreitung der Entladestromgrenze im Modell 1B", xticks=zeit)
    unten.margins(y=0.18)
    return fig


def validierung_plotten(validierungskurven):
    fig, achsen = plt.subplots(
        3, len(validierungskurven), figsize=(11, 7), squeeze=False, layout="constrained"
    )
    fig.suptitle("1B und Messung 2A · Spannung und Strom um das Stromminimum der Messung, SoC über die Fahrt",
                 fontsize=12, fontweight="bold")
    for spalte, (fahrtnummer, (messzeit, kurven)) in enumerate(validierungskurven.items()):
        _, gemessener_strom, _ = kurven["Strom"]
        zeitpunkt_stromminimum = messzeit.loc[gemessener_strom.idxmin()]
        for ax, (signal, (modellwerte, messwerte, einheit)) in zip(achsen[:, spalte], kurven.items()):
            ist_soc = signal == "SoC"
            ax.plot(messzeit, modellwerte, label="1B ohne 2B", color=BLAU)
            ax.plot(messzeit, messwerte, ".", label="Messung 2A", color=ROT,
                    markersize=2 if ist_soc else 5)
            if not ist_soc:
                ax.set_xlim(zeitpunkt_stromminimum - 20, zeitpunkt_stromminimum + 20)
            ax.set(xlabel="Messzeit [s]", ylabel=f"{signal} [{einheit}]")
        achsen[0, spalte].set_title(f"Fahrt {fahrtnummer}")
        achsen[0, spalte].legend(frameon=False)
    return fig


def visualisierung(laeufe, bewertungen, laden, validierungskurven, entladestromgrenze):
    normalfahrt = laeufe["I"]
    start = normalfahrt.iloc[0]
    startwerte = f"{start.SOC_Initial:g} % Start-SoC, {start.T_Batterie:g} °C"
    fehlerfahrt = laeufe["VI"]
    dauer = fehlerfahrt.dt[fehlerfahrt.Fehler_aktiv].sum()

    return {
        "Zustände": betriebszustaende_plotten(normalfahrt, startwerte),
        "Leistung": leistung_und_strom_plotten(laeufe, "Leistung"),
        "Strom": leistung_und_strom_plotten(laeufe, "Strom"),
        "Energie": energiebilanz_plotten(bewertungen),
        "Stromgrenze": stromgrenze_plotten(laeufe["IV"], entladestromgrenze),
        "Fehlerfahrt": betriebszustaende_plotten(fehlerfahrt, f"Fehlerdauer {dauer:g} s"),
        "Laden": laden_plotten(laden),
        "Validierung": validierung_plotten(validierungskurven),
    }
