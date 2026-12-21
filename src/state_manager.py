from src.data_models import EMSState

class StateManager:

    def __init__(self):

        # Initialer Zustand
        self.current_state = EMSState.STANDBY

        # Vorheriger Zustand
        self.previous_state = None

    def get_state(self):

        return self.current_state

    def set_state(self, new_state):

        self.previous_state = self.current_state

        self.current_state = new_state

    def update_state(self, inputs):

        if inputs.fehler:
            self.set_state(EMSState.FEHLER)

        elif (inputs.P_AC_laden > 0 or inputs.P_DC_laden > 0) and abs(inputs.geschwindigkeit) < 0.01:
            self.set_state(EMSState.LADEN)

        elif inputs.P_antrieb > 0 and inputs.geschwindigkeit > 0:
            self.set_state(EMSState.BREMSEN)

        elif inputs.P_antrieb < 0:
            self.set_state(EMSState.FAHREN)

        else:
            self.set_state(EMSState.STANDBY)

        return self.current_state