"""嘉立创 EDA (.eprj3 & lceda-pro CLI) 全板拓扑与空间方位解析桥接层。"""

from pinbridge.eda.bridge import LcedaBridge, LcedaCliError
from pinbridge.eda.eprj3_parser import Eprj3ParseError, parse_eprj3_project
from pinbridge.eda.models import (
    ComponentInfo,
    McuPinSummary,
    PcbBoardSummary,
    PcbPlacementInfo,
    PeerPinRef,
    PinInstance,
    PullElement,
    SemanticProject,
)

__all__ = [
    "ComponentInfo",
    "Eprj3ParseError",
    "LcedaBridge",
    "LcedaCliError",
    "McuPinSummary",
    "PcbBoardSummary",
    "PcbPlacementInfo",
    "PeerPinRef",
    "PinInstance",
    "PullElement",
    "SemanticProject",
    "parse_eprj3_project",
]
