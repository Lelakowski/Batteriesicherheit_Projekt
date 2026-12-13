import pathlib
import pandas as pd

ORDNER = pathlib.Path(__file__).resolve().parent
FAHRZYKLUS_DATEI = ORDNER / "V_class3b.txt"
ERGEBNIS_DATEI = ORDNER / "simulationsergebnisse.csv"
ZEITSCHRITT = 1.0


def fahrzyklus_lesen(datei):

    text = datei.read_text(encoding="utf-8-sig")
    werte = text.split()

    return [float(wert) for wert in werte]


def simulation(v, fahrzeug, regler, dt):

    messung = fahrzeug.initialisieren().copy()
    regler.initialisieren()
    ergebnisse = []

    for i in range(len(v) - 1):

        zyklusschritt = {
            "v_soll_start": v[i],
            "v_soll_ende": v[i + 1],
            "dt": dt,
        }

        bedarf = fahrzeug.fahrbedarf(zyklusschritt).copy()
        befehl, diagnose = regler.schritt(messung, bedarf, dt)
        neu = fahrzeug.schritt(zyklusschritt, bedarf, befehl).copy()

        ergebnisse.append({
            "zeit_start": i * dt,
            **zyklusschritt,
            "start": messung,
            "bedarf": bedarf,
            "befehl": befehl.copy(),
            "diagnose": diagnose.copy(),
            "ende": neu,
        })

        messung = neu  

    return ergebnisse


def auswertung(ergebnisse, datei):

    tabelle = pd.json_normalize(ergebnisse, sep="_")
    tabelle.to_csv(datei, index=False)

    return tabelle


if __name__ == "__main__":

    import modell_1b as fahrzeug
    import modell_2b as regler

    v = fahrzyklus_lesen(FAHRZYKLUS_DATEI)
    ergebnisse = simulation(v, fahrzeug, regler, dt=ZEITSCHRITT)
    auswertung(ergebnisse, ERGEBNIS_DATEI)
