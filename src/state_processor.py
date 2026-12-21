from src.data_models import EMSState, EMSOutputs, ChargingMode

#Betriebszustand        Leistungsanforderung P_antrieb  Stromrichtung Batterie  Stromrichtung EM    Stromrichtung Nebenverbraucher
#Fahren / Entladen	    negativ	                        negativ                 negativ             negativ
#Rekuperieren / Laden	positiv	                        positiv                 positiv             negativ
#AC-Laden	            -	                            positiv                 -                   negativ
#DC-Laden	            -	                            positiv                 -                   negativ
#Standby	            -	                            negativ                 -                   negativ

class StateProcessor:

    def __init__(self):
        # Interne Phase des CC-CV-Ladeverfahrens
        self.charging_phase = "CC"

    def process(self, state, inputs, parameters, dt=1.0):

        if state == EMSState.STANDBY:
            return self.process_standby(inputs, parameters)

        elif state == EMSState.FAHREN:
            return self.process_fahren(inputs, parameters)

        elif state == EMSState.BREMSEN:
            return self.process_bremsen(inputs, parameters)

        elif state == EMSState.LADEN:
            return self.process_laden(inputs, parameters, dt)

        elif state == EMSState.FEHLER:
            return self.process_fehler(inputs, parameters)

        else:
            raise ValueError("Unbekannter EMS-Zustand")

    # -----------------------------
    # Einzelne Zustandsfunktionen
    # -----------------------------

    def process_standby(self, inputs, parameters):

        outputs = EMSOutputs()

        # 2. Nebenverbraucher
        P_nebenverbraucher = min(inputs.P_nebenverbraucher, 0.0)

        # 3. Zulässige Entladeleistung bestimmen
        P_entladen_max = self.calculate_battery_discharge_limit(
            inputs, parameters
        )

        # 4. Entladeleistung begrenzen
        if P_nebenverbraucher < P_entladen_max:
            P_nebenverbraucher = P_entladen_max

        # 5. Batteriestrom berechnen
        if inputs.U_batterie > 0:
            I_batterie = P_nebenverbraucher / inputs.U_batterie
        else:
            I_batterie = 0.0

        # 6. Ausgänge
        outputs.U_nebenverbraucher = parameters.U_Nebenverbraucher
        outputs.I_nebenverbraucher = I_batterie * inputs.U_batterie / parameters.U_Nebenverbraucher
        outputs.U_Bat = inputs.U_batterie
        outputs.I_Bat = I_batterie
        outputs.P_nebenverbraucher = P_nebenverbraucher
        outputs.P_Bat = P_nebenverbraucher
        outputs.statusanzeige = "Standby"

        return outputs


    # -----------------------------
    # Interpolationsfunktion und Begrenzungslogik
    # -----------------------------

    def interpolate_curve(self, value, curve, above_max=0.0):
            if value <= curve[0][0]:
                return curve[0][1]

            if value > curve[-1][0]:
                return above_max

            for i in range(len(curve) - 1):
                x1, y1 = curve[i]
                x2, y2 = curve[i + 1]

                if x1 <= value <= x2:
                    return y1 + (y2 - y1) * (
                        (value - x1) / (x2 - x1)
                    )

            return above_max

    def calculate_temperature_factor(self, temperature, parameters):
        return self.interpolate_curve(
            temperature,
            parameters.temperature_charge_curve,
            above_max=0.0
        )
    
    def calculate_soc_factor(self, soc, parameters):
        return self.interpolate_curve(
            soc,
            parameters.soc_charge_curve,
            above_max=0.0
        )

    
    
    def limit_battery_power(self, P_batterie, inputs, parameters):
        """
        Begrenzt die Batterieleistung anhand von Spannungs- und Stromlimits.

        Positive Leistung = Laden
        Negative Leistung = Entladen
        """

        U = inputs.U_batterie

        # 1. Batteriespannung prüfen
        if U <= 0:
            return 0.0

        if U <= parameters.U_batterie_min and P_batterie < 0:
            return 0.0

        if U >= parameters.U_batterie_max and P_batterie > 0:
            return 0.0

        # 2. Zulässige Leistung anhand des Stromlimits
        if P_batterie > 0:
            P_max = U * parameters.I_batterie_laden_max

            P_batterie = min(P_batterie, P_max)

        elif P_batterie < 0:
            P_min = U * parameters.I_batterie_entladen_max

            P_batterie = max(P_batterie, P_min)

        return P_batterie
    
    
    # -----------------------------
    # Fahren / Entladen
    # -----------------------------

    def calculate_battery_discharge_limit(self, inputs, parameters):

        P_max = parameters.P_batterie_entladen_max

        # Temperaturabhängiger Entladefaktor
        temp_factor = self.interpolate_curve(
            inputs.T_batterie,
            parameters.temperature_discharge_curve,
            above_max=0.0
        )

        # SOC-abhängiger Entladefaktor
        soc_factor = self.interpolate_curve(
            inputs.SOC,
            parameters.soc_discharge_curve,
            above_max=1.0
        )

        # Strengere Begrenzung verwenden
        limiting_factor = min(temp_factor, soc_factor)

        P_entladen_zulaessig = P_max * limiting_factor

        return P_entladen_zulaessig
  
    def process_fahren(self, inputs, parameters):

        outputs = EMSOutputs()

        # 1. Leistungsanforderungen
        P_antrieb = min(inputs.P_antrieb, 0.0)
        P_nebenverbraucher = min(inputs.P_nebenverbraucher, 0.0)

        # 2. Gesamtleistungsbedarf der Batterie
        P_batterie = P_antrieb + P_nebenverbraucher

        # 3. Zulässige Entladeleistung bestimmen und anwenden
        P_entladen_max = self.calculate_battery_discharge_limit(inputs, parameters)

        if P_batterie < P_entladen_max:
            P_batterie = P_entladen_max

        # 4. Spannungs- und Strombegrenzung anwenden
        P_batterie = self.limit_battery_power(P_batterie, inputs, parameters)

        # 5. Batteriestrom berechnen
        if inputs.U_batterie > 0:
            I_batterie = P_batterie / inputs.U_batterie
        else:
            I_batterie = 0.0

        if P_batterie < 0:
            P_antrieb = P_batterie - P_nebenverbraucher
            outputs.statusanzeige = "Fahren"
        else:
            P_antrieb = 0.0
            P_nebenverbraucher = 0.0
            outputs.statusanzeige = "Fehler, Batteriespannung unter Schwellwert"

        # 6. Ausgänge
        outputs.U_EM = (inputs.U_batterie if P_batterie < 0 else 0.0)
        outputs.I_EM = (P_antrieb / inputs.U_batterie 
            if inputs.U_batterie > 0 else 0.0
            )
        outputs.U_nebenverbraucher = (parameters.U_Nebenverbraucher if P_batterie < 0 else 0.0)
        outputs.I_nebenverbraucher = (P_nebenverbraucher / parameters.U_Nebenverbraucher
            if inputs.U_batterie > 0 else 0.0
        )
        outputs.U_Bat = inputs.U_batterie
        outputs.I_Bat = I_batterie
        outputs.P_EM = P_antrieb
        outputs.P_nebenverbraucher = P_nebenverbraucher
        outputs.P_Bat = P_batterie

        return outputs


    # -----------------------------
    # Bremsen / Rekuperation
    # -----------------------------
    
    def calculate_battery_charge_limit(self, inputs, parameters):

        P_max = parameters.P_batterie_laden_max

        # Temperaturabhängiger Faktor
        temp_factor = self.calculate_temperature_factor(
            inputs.T_batterie, parameters
        )

        # SOC-abhängiger Faktor
        soc_factor = self.calculate_soc_factor(
            inputs.SOC, parameters
        )

        # Der strengere Faktor begrenzt die Ladeleistung
        limiting_factor = min(temp_factor, soc_factor)

        P_laden_zulaessig = P_max * limiting_factor

        return P_laden_zulaessig
    
    def process_bremsen(self, inputs, parameters):

        outputs = EMSOutputs()

        # 1. Verfügbare Rekuperationsleistung
        P_reku_verfuegbar = max(inputs.P_antrieb, 0.0)

        # 2. Nebenverbraucher berücksichtigen
        P_nebenverbraucher = min(inputs.P_nebenverbraucher, 0.0)

        # 3. Rekuperation durch den Antrieb begrenzen
        P_reku = min(P_reku_verfuegbar,parameters.P_reku_max)

        # 4. Resultierende Batterieleistung
        P_batterie = P_reku + P_nebenverbraucher

        # 5. Zulässige Ladeleistung der Batterie
        P_laden_max = self.calculate_battery_charge_limit(inputs, parameters)

        if P_batterie > P_laden_max:
            P_batterie = P_laden_max

        # 6. Spannungs- und Strombegrenzung anwenden
        P_batterie = self.limit_battery_power(P_batterie, inputs, parameters)

        # 7. Rekuperation entsprechend reduzieren
        P_reku = P_batterie - P_nebenverbraucher

        # 8. Batteriestrom berechnen
        if inputs.U_batterie > 0:
            I_batterie = P_batterie / inputs.U_batterie
        else:
            I_batterie = 0.0

        # 9. Ausgänge
        outputs.U_EM = inputs.U_batterie
        outputs.I_EM = (P_reku / inputs.U_batterie
            if inputs.U_batterie > 0 else 0.0
        )
        outputs.U_nebenverbraucher = parameters.U_Nebenverbraucher
        outputs.I_nebenverbraucher = (P_nebenverbraucher / parameters.U_Nebenverbraucher
            if inputs.U_batterie > 0 else 0.0
        )
        outputs.U_Bat = inputs.U_batterie
        outputs.I_Bat = I_batterie
        outputs.P_EM = P_reku
        outputs.P_nebenverbraucher = P_nebenverbraucher
        outputs.P_Bat = P_batterie
        outputs.statusanzeige = "Bremsen"

        return outputs

   
    # -----------------------------
    # Laden
    # -----------------------------
        
    def process_laden(self, inputs, parameters, dt=1.0):

        outputs = EMSOutputs()

        # 1. Verfügbare Ladeleistung
        P_AC = inputs.P_AC_laden
        P_DC = inputs.P_DC_laden

        # 2. Nebenverbraucher
        P_nebenverbraucher = min(inputs.P_nebenverbraucher, 0.0)

        P_verfuegbar = P_AC + P_DC + P_nebenverbraucher

        # 3. Ladeverfahren auswählen (CC oder CV)
        if parameters.ladeverfahren != ChargingMode.CC:
            raise NotImplementedError("Aktuell ist nur das CC-Ladeverfahren implementiert.")

        # 4. Soll-Ladeleistung für konstanten Ladestrom
        P_CC_soll = inputs.U_batterie * parameters.I_laden_soll

        # 5. Dynamisch zulässige Ladeleistung
        P_laden_max = self.calculate_battery_charge_limit(inputs, parameters)

        # 6. Ladeleistung begrenzen
        P_laden = min(P_verfuegbar, P_CC_soll, P_laden_max)

        # 7. Spannungs- und Strombegrenzung anwenden
        P_laden = self.limit_battery_power(P_laden, inputs, parameters)

        # 8.Ladestrom berechnen
        if inputs.U_batterie > 0:
            I_laden = P_laden / inputs.U_batterie
        else:
            I_laden = 0.0

        # 9. Ausgänge setzen
        outputs.U_Bat = inputs.U_batterie
        outputs.I_Bat = I_laden
        outputs.U_nebenverbraucher = parameters.U_Nebenverbraucher
        outputs.I_nebenverbraucher = (P_nebenverbraucher / parameters.U_Nebenverbraucher
            if inputs.U_batterie > 0 else 0.0
        )
        outputs.P_Bat = P_laden
        outputs.P_nebenverbraucher = P_nebenverbraucher
        outputs.statusanzeige = "Laden"

        return outputs


    # -----------------------------
    # Fehlerzustand
    # -----------------------------

    def process_fehler(self, inputs, parameters):

        outputs = EMSOutputs()

        P_nebenverbraucher = min(inputs.P_nebenverbraucher, 0.0)
        
        # 3. Zulässige Entladeleistung bestimmen
        P_entladen_max = self.calculate_battery_discharge_limit(
            inputs, parameters
        )

        # 4. Entladeleistung begrenzen
        if P_nebenverbraucher < P_entladen_max:
            P_nebenverbraucher = P_entladen_max

        # 5. Batteriestrom berechnen
        if inputs.U_batterie > 0:
            I_batterie = P_nebenverbraucher / inputs.U_batterie
        else:
            I_batterie = 0.0

        # 6. Ausgänge
        outputs.U_nebenverbraucher = parameters.U_Nebenverbraucher
        outputs.I_nebenverbraucher = I_batterie * inputs.U_batterie / parameters.U_Nebenverbraucher
        outputs.U_Bat = inputs.U_batterie
        outputs.I_Bat = I_batterie
        outputs.statusanzeige = "Fehler"

        return outputs