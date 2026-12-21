from src.data_models import EMSInputs, EMSParameters
from src.state_manager import StateManager
from src.state_processor import StateProcessor
from src.output_manager import OutputManager


class EnergyManagementSystem:

    def __init__(self, parameters):

        self.parameters = parameters

        self.state_manager = StateManager()
        self.state_processor = StateProcessor()
        self.output_manager = OutputManager()

    def initialize(self):

        print("EMS initialisiert")

    
    def step(self, inputs: EMSInputs, dt=1.0):
        print("1. Eingangsdaten übernommen")

        state = self.state_manager.update_state(inputs)
        print(f"2. Aktueller Zustand: {state.value}")

        outputs = self.state_processor.process(
            state, inputs, self.parameters, dt
        )
        print("3. Zustandsverarbeitung abgeschlossen")

        outputs = self.output_manager.prepare_outputs(
            outputs, inputs, dt
        )
        print("4. Ausgangsdaten aufbereitet")

        return outputs