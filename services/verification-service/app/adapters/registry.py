"""Which adapter serves which connection and mode. The simulator is never returned for live mode."""

from app.adapters.base import AdapterConnection, ConfirmationAdapter
from app.adapters.simulator import CONNECTION_PREFIX, SimulatorAdapter, connection_id_for
from app.domain.rules import SIM_ADAPTER
from directupi_common.ids import is_valid_id


class AdapterRegistry:
    def __init__(self, simulator: SimulatorAdapter) -> None:
        self._simulator = simulator

    def get(self, kind: str, livemode: bool) -> ConfirmationAdapter | None:
        """None when there is no adapter for this kind in this mode (fail closed). PhonePe, ICICI
        and the companion join in M6+."""
        if kind == SIM_ADAPTER and not livemode:
            return self._simulator
        return None

    def simulator_connection(self, merchant_id: str) -> AdapterConnection:
        return AdapterConnection(connection_id_for(merchant_id), merchant_id, False, SIM_ADAPTER)

    def parse_connection(self, kind: str, connection_id: str) -> AdapterConnection | None:
        """The connection a callback URL names, or None if it names nothing we serve."""
        if kind != SIM_ADAPTER or not connection_id.startswith(CONNECTION_PREFIX):
            return None
        merchant_id = connection_id.removeprefix(CONNECTION_PREFIX)
        if not is_valid_id(merchant_id, "mer"):
            return None
        return self.simulator_connection(merchant_id)
