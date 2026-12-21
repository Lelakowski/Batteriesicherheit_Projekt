import pathlib
import pandas as pd
import auswertung
import modell_1b as fahrzeug
import schnittstelle


ORDNER = pathlib.Path(__file__).resolve().parent
ERGEBNISDATEI = ORDNER / "Ergebnisse.xlsx"
ZEITSCHRITT = 1
MESSFAHRTEN = {"016": "000", "136": "017"}


def simulation(szenario, bezeichnung, geschwindigkeiten, start_soc, batterietemperatur, fehlerschritte=()):
    profil = schnittstelle.fahrprofil(geschwindigkeiten, start_soc, batterietemperatur, ZEITSCHRITT)
    adapter = schnittstelle.ReglerAdapter(fehlerschritte)
    ohne_ems = fahrzeug.simuliere_fahrt(profil, fahrzeug.params)
    mit_ems = fahrzeug.simuliere_fahrt(profil, fahrzeug.params, strategie=adapter.fahrschritt)
    return auswertung.vergleich(szenario, bezeichnung, ohne_ems, mit_ems, adapter.reglersignale, fehlerschritte)


def fahrten_berechnen(wltc):
    starttempo = 140.0
    rampe = [starttempo] * 101
    rampe += [starttempo + 0.7 * i for i in range(1, 16)]
    rampe += [rampe[-1]] * 3

    fehlerfahrt = [0, 0, 5, 10, 15, 20, 25, 30, 30, 25, 20, 15, 10, 5, 0, 0]

    szenarien = {
        "I": ("WLTC 3b · Normalfall", wltc, 80, 20),
        "II": ("WLTC 3b · hoher Start-SoC", wltc, 98, 20),
        "III": ("WLTC 3b · kalte Batterie", wltc, 80, 0),
        "IV": ("Rampe · Prüfung der Stromgrenze", rampe, 32, 30),
        "V": ("Anfahren · fast leere Batterie", [0, 5, 10, 15], 0.1, 30),
        "VI": ("Fahrt mit Fehlersignal", fehlerfahrt, 80, 30, range(3, 5)),
    }

    laeufe = {}
    pruefungen = []
    bewertungen = []
    for szenario, vorgaben in szenarien.items():
        lauf = simulation(szenario, *vorgaben)
        laeufe[szenario] = lauf
        startspannung = fahrzeug.calc_ocv(lauf.SOC_Start.iloc[0])
        pruefungen.extend(auswertung.verifikation(lauf, startspannung, schnittstelle.EMS_PARAMETER))
        kennzahlen = auswertung.bewertung(lauf)
        kennzahlen["Wiederholbar"] = lauf.equals(simulation(szenario, *vorgaben))
        bewertungen.append(kennzahlen)

    return laeufe, pd.DataFrame(pruefungen), pd.DataFrame(bewertungen)


def ladetest():
    spannung = 380
    nebenlast = fahrzeug.params["P_basis"]
    angebot_ac, angebot_dc = 11_000, 50_000
    parameter = schnittstelle.EMS_PARAMETER
    ladegrenze = min(
        parameter.P_batterie_laden_max,
        spannung * parameter.I_laden_soll,
        spannung * parameter.I_batterie_laden_max,
    )

    standby = (0, 0, False, "Standby", -nebenlast)
    ac_laden = (angebot_ac, 0, False, "Laden", min(angebot_ac - nebenlast, ladegrenze))
    fehler = (angebot_ac, 0, True, "Fehler", -nebenlast)
    dc_laden = (0, angebot_dc, False, "Laden", min(angebot_dc - nebenlast, ladegrenze))
    ladefolge = [standby, ac_laden, fehler, ac_laden, standby, dc_laden, standby]

    adapter = schnittstelle.ReglerAdapter()
    ergebnisse = []
    for i, (p_ac, p_dc, fehlersignal, sollzustand, sollleistung) in enumerate(ladefolge):
        signale = adapter.ladeschritt(
            p_ac, p_dc, fehlersignal, spannung, nebenlast, soc=50, batterietemperatur=30, dt=ZEITSCHRITT
        )
        ergebnisse.append({
            "Szenario": "VII", "Versuch": "Laden und Fehler · nur 2B",
            "Startzeit": i * ZEITSCHRITT, "dt": ZEITSCHRITT,
            "Sollzustand": sollzustand, "P_Bat_Soll": sollleistung, **signale,
        })
    return auswertung.ladetest_pruefen(pd.DataFrame(ergebnisse))


def messfahrten_validieren():
    fehlerkennzahlen = []
    validierungskurven = {}
    for fahrtnummer, ladenummer in MESSFAHRTEN.items():
        profil, messung = schnittstelle.messfahrt_lesen(ORDNER, fahrtnummer, ladenummer)
        modellfahrt = fahrzeug.simuliere_fahrt(profil, fahrzeug.params)
        kennzahlen, validierungskurven[fahrtnummer] = auswertung.validierung(fahrtnummer, modellfahrt, messung)
        fehlerkennzahlen.extend(kennzahlen)

    return pd.DataFrame(fehlerkennzahlen), validierungskurven


def main():
    wltc = schnittstelle.wltc_lesen(ORDNER / "V_class3b.txt")
    laeufe, pruefungen, bewertungen = fahrten_berechnen(wltc)
    fahrten = pd.concat(laeufe.values(), ignore_index=True)
    laden = ladetest()
    laden["Wiederholbar"] = laden.equals(ladetest())
    validierung, validierungskurven = messfahrten_validieren()

    tabellen = {
        "Prüfergebnisse": pruefungen,
        "Simulationsergebnisse": fahrten,
        "Bewertung": bewertungen,
        "Ladetests": laden,
        **auswertung.zustaende_auswerten(fahrten, laden, schnittstelle.BETRIEBSZUSTAENDE),
        "Validierung": validierung,
    }

    entladestromgrenze = schnittstelle.EMS_PARAMETER.I_batterie_entladen_max
    diagramme = auswertung.visualisierung(laeufe, bewertungen, laden, validierungskurven, entladestromgrenze)
    auswertung.speichern(tabellen, diagramme, ERGEBNISDATEI)


if __name__ == "__main__":
    main()
