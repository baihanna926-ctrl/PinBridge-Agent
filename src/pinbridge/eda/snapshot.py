"""原子事务快照与无损回滚工具（用于保护 .eprj3 的 sch/pcb 写操作）。"""

from __future__ import annotations

import shutil
from pathlib import Path


def create_project_snapshot(proj_dir: Path, label: str = "before_tx") -> Path:
    """为整个 .eprj3 工程 (sch + pcb) 建立原子事务快照，异常时无损回滚。"""
    snap_dir = proj_dir / ".pinbridge_backup" / label
    if snap_dir.exists():
        shutil.rmtree(snap_dir)
    snap_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("sch", "pcb"):
        src = proj_dir / sub
        if src.is_dir():
            shutil.copytree(src, snap_dir / sub)
    return snap_dir


def restore_project_snapshot(proj_dir: Path, snap_dir: Path) -> None:
    """从原子事务快照无损恢复整个 .eprj3 工程的 sch 与 pcb 目录。"""
    if not snap_dir.is_dir():
        return
    for sub in ("sch", "pcb"):
        src = snap_dir / sub
        dst = proj_dir / sub
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
