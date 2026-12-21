from src.data_models import EMSOutputs

class OutputManager:
    def __init__(self):
        # Kumulierte Energiewerte in Wh
        self.E_batterie_gesamt = 0.0
        self.E_batterie_geladen = 0.0
        self.E_batterie_entladen = 0.0

    def prepare_outputs(self, outputs, inputs, dt=1.0):
        # 1. SOC und SOH übernehmen
        outputs.SOC = inputs.SOC
        outputs.SOH = inputs.SOH

        # 2. Tatsächliche Batterieleistung berechnen
        P_batterie = outputs.U_Bat * outputs.I_Bat

        # 3. Energieänderung für diesen Zeitschritt in Wh
        delta_E = P_batterie * dt / 3600.0

        # 4. Energie aufsummieren
        self.E_batterie_gesamt += delta_E

        if delta_E > 0:
            self.E_batterie_geladen += delta_E
        elif delta_E < 0:
            self.E_batterie_entladen += delta_E

        # 5. Energiewerte an EMSOutputs übergeben
        outputs.E_batterie_gesamt = self.E_batterie_gesamt
        outputs.E_batterie_geladen = self.E_batterie_geladen
        outputs.E_batterie_entladen = self.E_batterie_entladen

        return outputs

    def reset_energy(self):
        """Setzt die Energiezähler für eine neue Simulation zurück."""
        self.E_batterie_gesamt = 0.0
        self.E_batterie_geladen = 0.0
        self.E_batterie_entladen = 0.0