"""多模型推理审计 Agent（联合全板拓扑、多源芯片手册规格与定量裕量核算）。"""

from pinbridge.agent.auditor import AuditReport, run_full_audit

__all__ = [
    "AuditReport",
    "run_full_audit",
]
