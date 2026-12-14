"""PinBridge 自研双层障碍感知 A* PCB 布线内核（与嘉立创极速引擎组成 50/50 混合布线架构）。

设计原则：
1. 严格按工程关键度切分 50/50 网络：时钟晶振（同层 0 过孔）、模拟采样、高速总线 (SPI/SWD/I2C/PWM)、
   控制关键线与大电流点对点干线优先由 PinBridge 自研障碍感知 A* 内核确定性直布并加锁 (primitiveLock=true)；
2. 其余 ~50% 网络（含全局电源树 3V3/5V、整板 GND 覆铜、紧耦合差分对等）交由嘉立创 ULTRA_FAST 引擎
   在保留并避让我方锁定铜皮（keepExisting=true）的前提下协同补齐；
3. 网格精度 5 mil (0.127 mm)，对所有非同网焊盘、已布走线和过孔施加严格安全膨胀区（>= 8.5 mil 净空），
   并在 0.5mm 细间距 IC 焊盘外侧自动生成径向扇出引出点，确保 0 短路、0 间距违规。
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PadInfo:
    pad_id: str
    ref: str
    net: str
    layer_id: int  # 1=Top, 2=Bottom, 11/0=Multi(TH)
    x: float       # mil
    y: float       # mil
    half_w: float  # mil
    half_h: float  # mil
    is_through_hole: bool
    comp_cx: float
    comp_cy: float
    comp_pad_count: int


@dataclass
class RoutedSegment:
    net: str
    layer_id: int  # 1 or 2
    x1: float
    y1: float
    x2: float
    y2: float
    width_mil: float


@dataclass
class RoutedVia:
    net: str
    x: float
    y: float
    drill_mil: float = 12.0
    diameter_mil: float = 24.0


@dataclass
class AStarHybridOutput:
    target_nets: list[str] = field(default_factory=list)
    routed_nets: list[str] = field(default_factory=list)
    fallback_nets: list[str] = field(default_factory=list)
    segments: list[RoutedSegment] = field(default_factory=list)
    vias: list[RoutedVia] = field(default_factory=list)
    net_stats: dict[str, dict[str, Any]] = field(default_factory=dict)


def select_hybrid_target_nets(
    net_classes: list[Any],
    diff_pairs: list[Any],
    pad_counts_by_net: dict[str, int],
    hybrid_ratio: float = 0.5,
) -> tuple[list[tuple[str, str, float, float, bool]], int, list[str]]:
    """
    按工程关键度排序所有可由自研内核直布的候选网络池，并给出 50/50 目标配额 target_count：
    返回 (candidate_pool, target_count, all_routable_nets)
    candidate_pool 项: (net_name, class_name, width_mil, clearance_mil, top_only_prefer)
    """
    ratio = max(0.0, min(0.85, float(hybrid_ratio)))
    diff_net_set = set()
    for dp in diff_pairs:
        diff_net_set.add(dp.p_net)
        diff_net_set.add(dp.n_net)

    candidates: list[tuple[int, int, str, str, float, float, bool]] = []
    all_routable: list[str] = []

    cls_priority_map = {
        "CLOCK_CRYSTAL": 100,
        "ANALOG_SENSE": 95,
        "POWER_HIGH": 88,
        "HIGH_SPEED_BUS": 82,
        "SIGNAL_STD": 72,
        "POWER_MAIN": 60,
        "GROUND": 10,
    }

    for nc in net_classes:
        base_prio = cls_priority_map.get(nc.name, 50)
        w_mil = float(nc.widths_mil[0])
        clr_mil = max(8.0, float(nc.clearance_mil))
        top_only = nc.name == "CLOCK_CRYSTAL"
        for net in nc.nets:
            pcnt = pad_counts_by_net.get(net, 0)
            if pcnt < 2:
                continue
            all_routable.append(net)
            if net in diff_net_set or nc.name == "GROUND":
                continue
            # 超过 6 个焊盘的全局树（如 3V3 / 5V）降权留给嘉立创引擎
            eff_prio = base_prio if pcnt <= 6 else min(base_prio, 20)
            candidates.append((eff_prio, -pcnt, net, nc.name, w_mil, clr_mil, top_only))

    for dp in diff_pairs:
        for net in (dp.p_net, dp.n_net):
            if pad_counts_by_net.get(net, 0) >= 2:
                all_routable.append(net)

    unique_routable = sorted(set(all_routable))
    if ratio <= 0.0 or not unique_routable:
        return [], 0, unique_routable

    target_count = max(1, round(len(unique_routable) * ratio))
    candidates.sort(key=lambda x: (-x[0], -x[1], x[2]))
    pool = [(net, cls_name, w_mil, clr_mil, top_only) for _p, _np, net, cls_name, w_mil, clr_mil, top_only in candidates]
    return pool, target_count, unique_routable


class DeterministicPcbAStarRouter:
    """基于 5 mil 网格的双层障碍感知 A* PCB 布线器。"""

    GRID_MIL = 5.0
    VIA_DRILL_MIL = 12.0
    VIA_OD_MIL = 24.0
    VIA_RADIUS_MIL = 12.0

    def __init__(
        self,
        pads: list[PadInfo],
        board_bounds_mil: tuple[float, float, float, float],
    ) -> None:
        self.pads = pads
        ox, oy, ox2, oy2 = board_bounds_mil
        # 距板边保留 >= 20 mil 净空
        self.min_x = math.floor((ox + 20.0) / self.GRID_MIL) * self.GRID_MIL
        self.min_y = math.floor((oy + 20.0) / self.GRID_MIL) * self.GRID_MIL
        self.max_x = math.ceil((ox2 - 20.0) / self.GRID_MIL) * self.GRID_MIL
        self.max_y = math.ceil((oy2 - 20.0) / self.GRID_MIL) * self.GRID_MIL
        self.nx = max(10, int(round((self.max_x - self.min_x) / self.GRID_MIL)) + 1)
        self.ny = max(10, int(round((self.max_y - self.min_y) / self.GRID_MIL)) + 1)

        # 按网络索引焊盘
        self.pads_by_net: dict[str, list[PadInfo]] = {}
        for p in pads:
            if p.net:
                self.pads_by_net.setdefault(p.net, []).append(p)

        # 已提交的 PinBridge 自研走线与过孔障碍列表（后续网络必须严格避让）
        self.committed_segments: list[RoutedSegment] = []
        self.committed_vias: list[RoutedVia] = []

    def _to_grid(self, x: float, y: float) -> tuple[int, int]:
        gx = int(round((x - self.min_x) / self.GRID_MIL))
        gy = int(round((y - self.min_y) / self.GRID_MIL))
        gx = max(0, min(self.nx - 1, gx))
        gy = max(0, min(self.ny - 1, gy))
        return gx, gy

    def _to_world(self, gx: int, gy: int) -> tuple[float, float]:
        return (
            round(self.min_x + gx * self.GRID_MIL, 2),
            round(self.min_y + gy * self.GRID_MIL, 2),
        )

    def _build_blocked_grids(
        self,
        active_net: str,
        trace_width_mil: float,
        clearance_mil: float,
    ) -> tuple[bytearray, bytearray]:
        """构建当前网络布线时的 Top (0) / Bottom (1) 双层障碍位图。"""
        size = self.nx * self.ny
        occ_top = bytearray(size)
        occ_bot = bytearray(size)
        half_w = trace_width_mil / 2.0
        # 多留 1.5 mil 网格离散安全裕量，杜绝边界贴近 DRC
        safe_clr = clearance_mil + 1.5
        inv_g = 1.0 / self.GRID_MIL

        def mark_rect(grid: bytearray, x1: float, y1: float, x2: float, y2: float) -> None:
            ix1 = max(0, int(math.floor((x1 - self.min_x) * inv_g)))
            ix2 = min(self.nx - 1, int(math.ceil((x2 - self.min_x) * inv_g)))
            iy1 = max(0, int(math.floor((y1 - self.min_y) * inv_g)))
            iy2 = min(self.ny - 1, int(math.ceil((y2 - self.min_y) * inv_g)))
            nx = self.nx
            for gy in range(iy1, iy2 + 1):
                row = gy * nx
                for gx in range(ix1, ix2 + 1):
                    grid[row + gx] = 1

        # 1. 屏蔽所有非当前网络的焊盘（含通孔焊盘双层屏蔽）
        # 同时为多引脚 IC 未布线焊盘在顶层预留 +35 mil 门前扇出走廊，防止自研顶层走线封死其他网络引脚出口！
        pad_inflate = half_w + safe_clr
        for p in self.pads:
            if p.net == active_net:
                continue
            rx = p.half_w + pad_inflate
            ry = p.half_h + pad_inflate
            if p.is_through_hole or p.layer_id not in (1, 2):
                mark_rect(occ_top, p.x - rx, p.y - ry, p.x + rx, p.y + ry)
                mark_rect(occ_bot, p.x - rx, p.y - ry, p.x + rx, p.y + ry)
            elif p.layer_id == 1:
                x1, y1, x2, y2 = p.x - rx, p.y - ry, p.x + rx, p.y + ry
                if p.comp_pad_count >= 8 and p.net:
                    dx = p.x - p.comp_cx
                    dy = p.y - p.comp_cy
                    if abs(dx) >= abs(dy) and abs(dx) > 1e-3:
                        if dx > 0:
                            x2 += 18.0
                        else:
                            x1 -= 18.0
                    elif abs(dy) > 1e-3:
                        if dy > 0:
                            y2 += 18.0
                        else:
                            y1 -= 18.0
                mark_rect(occ_top, x1, y1, x2, y2)
            else:
                mark_rect(occ_bot, p.x - rx, p.y - ry, p.x + rx, p.y + ry)

        # 2. 屏蔽已提交的非当前网络走线（支持 45° 斜线精确包络标记，避免用外接矩形浪费相邻通道）
        for seg in self.committed_segments:
            if seg.net == active_net:
                continue
            inflate = (seg.width_mil / 2.0) + half_w + safe_clr
            target_grid = occ_top if seg.layer_id == 1 else occ_bot
            dx_s = seg.x2 - seg.x1
            dy_s = seg.y2 - seg.y1
            if abs(dx_s) < 0.1 or abs(dy_s) < 0.1:
                sx1, sx2 = (seg.x1, seg.x2) if seg.x1 <= seg.x2 else (seg.x2, seg.x1)
                sy1, sy2 = (seg.y1, seg.y2) if seg.y1 <= seg.y2 else (seg.y2, seg.y1)
                mark_rect(target_grid, sx1 - inflate, sy1 - inflate, sx2 + inflate, sy2 + inflate)
            else:
                seg_len = math.hypot(dx_s, dy_s)
                steps = max(2, int(math.ceil(seg_len / 4.0)))
                for st in range(steps + 1):
                    t = st / steps
                    px = seg.x1 + dx_s * t
                    py = seg.y1 + dy_s * t
                    mark_rect(target_grid, px - inflate, py - inflate, px + inflate, py + inflate)

        # 3. 屏蔽已提交的非当前网络过孔（双层屏蔽）
        for v in self.committed_vias:
            if v.net == active_net:
                continue
            vr = (v.diameter_mil / 2.0) + half_w + safe_clr
            mark_rect(occ_top, v.x - vr, v.y - vr, v.x + vr, v.y + vr)
            mark_rect(occ_bot, v.x - vr, v.y - vr, v.x + vr, v.y + vr)

        return occ_top, occ_bot

    def _ray_hits_committed_track(
        self,
        layer_id: int,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        active_net: str,
        min_clr_mil: float = 12.0,
    ) -> bool:
        """检查焊盘径向逃逸线段 (x1,y1)->(x2,y2) 是否与已提交异网同层走线冲突。"""
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(2, int(math.ceil(dist / 5.0)))
        for seg in self.committed_segments:
            if seg.layer_id != layer_id or seg.net == active_net:
                continue
            sx1, sy1, sx2, sy2 = seg.x1, seg.y1, seg.x2, seg.y2
            thr = (seg.width_mil / 2.0) + min_clr_mil
            if max(x1, x2) + thr < min(sx1, sx2) or max(sx1, sx2) + thr < min(x1, x2):
                continue
            if max(y1, y2) + thr < min(sy1, sy2) or max(sy1, sy2) + thr < min(y1, y2):
                continue
            sdx, sdy = sx2 - sx1, sy2 - sy1
            sl2 = sdx * sdx + sdy * sdy
            for i in range(1, steps + 1):
                t = i / steps
                px = x1 + (x2 - x1) * t
                py = y1 + (y2 - y1) * t
                u = 0.0 if sl2 < 1e-6 else max(0.0, min(1.0, ((px - sx1) * sdx + (py - sy1) * sdy) / sl2))
                qx, qy = sx1 + sdx * u, sy1 + sdy * u
                if math.hypot(px - qx, py - qy) < thr:
                    return True
        return False

    def _compute_pad_escape(
        self,
        pad: PadInfo,
        occ_top: bytearray,
        occ_bot: bytearray,
    ) -> tuple[int, int, int] | None:
        """为焊盘寻找干净的起始/终止网格点 (gx, gy, layer_idx)，细间距 IC 自动沿外法线越过焊盘全长径向扇出。"""
        pref_layers = [0, 1] if pad.is_through_hole else ([0] if pad.layer_id == 1 else [1])
        occ = (occ_top, occ_bot)

        # 计算从器件中心指向该焊盘的外伸方向
        dx = pad.x - pad.comp_cx
        dy = pad.y - pad.comp_cy
        if abs(dx) >= abs(dy) and abs(dx) > 1e-3:
            ux, uy = (1.0 if dx > 0 else -1.0), 0.0
            pad_extent = pad.half_w
        elif abs(dy) > 1e-3:
            ux, uy = 0.0, (1.0 if dy > 0 else -1.0)
            pad_extent = pad.half_h
        else:
            ux, uy = 0.0, 0.0
            pad_extent = max(pad.half_w, pad.half_h)

        # 细间距多引脚 IC 焊盘（如 LQFP 59 mil 长焊盘）必须沿外法线伸出 pad_extent + 15..75 mil 越过邻焊盘膨胀区
        candidate_offsets: list[tuple[float, float]] = []
        if pad.comp_pad_count >= 6 and (ux != 0.0 or uy != 0.0):
            start_d = max(15, int(math.ceil((pad_extent + 12.0) / 5.0) * 5))
            for dist in range(start_d, start_d + 65, 5):
                candidate_offsets.append((ux * dist, uy * dist))
            # 备选：轻微侧移 ±5 mil 适配偶发邻线占用
            for dist in range(start_d, start_d + 40, 10):
                px_off, py_off = -uy * 5.0, ux * 5.0
                candidate_offsets.append((ux * dist + px_off, uy * dist + py_off))
                candidate_offsets.append((ux * dist - px_off, uy * dist - py_off))
            candidate_offsets.append((0.0, 0.0))
        else:
            candidate_offsets.append((0.0, 0.0))
            if ux != 0.0 or uy != 0.0:
                start_d = max(10, int(math.ceil((pad_extent + 8.0) / 5.0) * 5))
                for dist in range(start_d, start_d + 45, 5):
                    candidate_offsets.append((ux * dist, uy * dist))
            # 四方向兜底
            for dist in (15.0, 25.0, 35.0):
                for bx, by in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
                    candidate_offsets.append((bx * dist, by * dist))

        nx = self.nx
        for layer_idx in pref_layers:
            grid = occ[layer_idx]
            layer_id = 1 if layer_idx == 0 else 2
            for ox, oy in candidate_offsets:
                tx, ty = pad.x + ox, pad.y + oy
                gx, gy = self._to_grid(tx, ty)
                if grid[gy * nx + gx] != 0:
                    continue
                # 仅检查径向逃逸线段是否穿越已提交异网同层走线，避免被相邻未布焊盘软走廊误拦截
                if math.hypot(ox, oy) > 2.0 and self._ray_hits_committed_track(
                    layer_id, pad.x, pad.y, tx, ty, pad.net, min_clr_mil=11.0
                ):
                    continue
                return (gx, gy, layer_idx)
        return None

    def _can_place_via(
        self,
        gx: int,
        gy: int,
        occ_top: bytearray,
        occ_bot: bytearray,
    ) -> bool:
        """检查在 (gx, gy) 打 24/12 mil 过孔时，顶/底两层周边 15 mil 半径内是否均无障碍。"""
        r_cells = 3  # 3 * 5 mil = 15 mil 额外过孔包络核验
        if gx < r_cells or gx >= self.nx - r_cells or gy < r_cells or gy >= self.ny - r_cells:
            return False
        nx = self.nx
        for dy in range(-r_cells, r_cells + 1):
            row = (gy + dy) * nx
            for dx in range(-r_cells, r_cells + 1):
                if dx * dx + dy * dy <= r_cells * r_cells + 1:
                    idx = row + gx + dx
                    if occ_top[idx] or occ_bot[idx]:
                        return False
        return True

    def _astar_path(
        self,
        start: tuple[int, int, int],
        goal: tuple[int, int, int],
        occ_top: bytearray,
        occ_bot: bytearray,
        allow_via: bool,
        max_expansions: int = 85000,
    ) -> list[tuple[int, int, int]] | None:
        """双层带拐弯惩罚与过孔安全净空检查的 A* 寻路。"""
        occ = (occ_top, occ_bot)
        nx, ny = self.nx, self.ny
        sx, sy, sl = start
        gx_t, gy_t, gl_t = goal

        if occ[sl][sy * nx + sx] or occ[gl_t][gy_t * nx + gx_t]:
            return None

        # 状态编码: (x, y, layer, dir_idx) dir_idx: 0=E,1=W,2=N,3=S,4=START/VIA
        # 为保持极速，g_score 按 (x, y, layer) 索引
        g_score: dict[tuple[int, int, int], float] = {start: 0.0}
        came_from: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        start_h = abs(gx_t - sx) + abs(gy_t - sy) + (0 if sl == gl_t else 22)
        pq: list[tuple[float, float, int, int, int, int]] = [(start_h, 0.0, sx, sy, sl, 4)]

        dirs = ((1, 0, 0), (-1, 0, 1), (0, 1, 2), (0, -1, 3))
        expansions = 0

        while pq and expansions < max_expansions:
            _f, g, x, y, layer, last_dir = heapq.heappop(pq)
            state = (x, y, layer)
            if g > g_score.get(state, 1e18) + 1e-6:
                continue
            if state == goal:
                # 回溯路径
                path = [state]
                cur = state
                while cur in came_from:
                    cur = came_from[cur]
                    path.append(cur)
                path.reverse()
                return path

            expansions += 1
            cur_grid = occ[layer]

            # 1. 同层四方向移动（应用专业 EDA 顶层横向 / 底层纵向 H-V 分层纪律，避免封锁正交通道）
            for dx, dy, d_idx in dirs:
                nx_p = x + dx
                ny_p = y + dy
                if 0 <= nx_p < nx and 0 <= ny_p < ny:
                    if cur_grid[ny_p * nx + nx_p] == 0:
                        turn_pen = 0.0 if (last_dir == 4 or last_dir == d_idx) else 2.0
                        is_horiz = d_idx in (0, 1)
                        if not allow_via:
                            step_cost = 1.0
                        elif layer == 0:
                            step_cost = 1.0 if is_horiz else 2.6
                        else:
                            step_cost = 2.6 if is_horiz else 1.0
                        ng = g + step_cost + turn_pen
                        ns = (nx_p, ny_p, layer)
                        if ng < g_score.get(ns, 1e18):
                            g_score[ns] = ng
                            came_from[ns] = state
                            h = abs(gx_t - nx_p) + abs(gy_t - ny_p) + (0 if layer == gl_t else 14)
                            heapq.heappush(pq, (ng + h * 1.15, ng, nx_p, ny_p, layer, d_idx))

            # 2. 换层打过孔（必须通过双层过孔净空校验）
            if allow_via:
                other_layer = 1 - layer
                if occ[other_layer][y * nx + x] == 0 and self._can_place_via(x, y, occ_top, occ_bot):
                    ng = g + 14.0
                    ns = (x, y, other_layer)
                    if ng < g_score.get(ns, 1e18):
                        g_score[ns] = ng
                        came_from[ns] = state
                        h = abs(gx_t - x) + abs(gy_t - y) + (0 if other_layer == gl_t else 14)
                        heapq.heappush(pq, (ng + h * 1.15, ng, x, y, other_layer, 4))

        return None

    def _segment_grid_clear(
        self,
        grid: bytearray,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> bool:
        """检查 (x1,y1)->(x2,y2) 沿线采样网格点是否全部空闲（栅格本身已含线宽+安全间距膨胀）。"""
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(3, int(math.ceil(dist / 2.0)))
        nx, ny = self.nx, self.ny
        for i in range(steps + 1):
            t = i / steps
            gx, gy = self._to_grid(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            if not (0 <= gx < nx and 0 <= gy < ny) or grid[gy * nx + gx]:
                return False
        return True

    @staticmethod
    def _dogleg_45(
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        prefer_exit_first: bool = True,
    ) -> list[tuple[float, float]]:
        """将任意两点起终点连接拆为无直角的 45° 八向折线（返回中间与终点序列）。"""
        dx = x2 - x1
        dy = y2 - y1
        adx, ady = abs(dx), abs(dy)
        if adx < 0.2 or ady < 0.2 or abs(adx - ady) < 0.2:
            return [(round(x2, 2), round(y2, 2))]
        diag = min(adx, ady)
        sx = 1.0 if dx > 0 else -1.0
        sy = 1.0 if dy > 0 else -1.0
        if prefer_exit_first:
            # 先沿较长轴直出焊盘，再 45° 斜切到目标点（避免焊盘出口 90° 拐角）
            if adx > ady:
                mid = (round(x1 + sx * (adx - diag), 2), round(y1, 2))
            else:
                mid = (round(x1, 2), round(y1 + sy * (ady - diag), 2))
        else:
            # 先 45° 斜切，再沿较长轴直入焊盘中心
            if adx > ady:
                mid = (round(x1 + sx * diag, 2), round(y2, 2))
            else:
                mid = (round(x2, 2), round(y1 + sy * diag, 2))
        return [mid, (round(x2, 2), round(y2, 2))]

    def _chamfer_same_layer_corners(
        self,
        segs: list[RoutedSegment],
        occ_top: bytearray | None,
        occ_bot: bytearray | None,
    ) -> list[RoutedSegment]:
        """对同层连续走线的所有 90° 直角拐点执行安全碰撞校验的 45° 倒角（消除直角与酸阱）。"""
        if len(segs) < 2:
            return segs

        # 1. 先拆分为同层连通子链，每条子链表示为 [(x, y), ...] 与对应段宽
        out: list[RoutedSegment] = []
        i = 0
        n = len(segs)
        while i < n:
            layer_id = segs[i].layer_id
            net = segs[i].net
            pts: list[tuple[float, float]] = [(segs[i].x1, segs[i].y1), (segs[i].x2, segs[i].y2)]
            widths: list[float] = [segs[i].width_mil]
            j = i + 1
            while j < n and segs[j].layer_id == layer_id and segs[j].net == net:
                if math.hypot(segs[j].x1 - pts[-1][0], segs[j].y1 - pts[-1][1]) <= 0.35:
                    pts.append((segs[j].x2, segs[j].y2))
                    widths.append(segs[j].width_mil)
                    j += 1
                else:
                    break

            # 2. 合并链内共线同向冗余点
            merged_pts: list[tuple[float, float]] = [pts[0]]
            merged_w: list[float] = []
            for k in range(1, len(pts)):
                w_cur = widths[k - 1]
                if len(merged_pts) >= 2:
                    ax, ay = merged_pts[-2]
                    bx, by = merged_pts[-1]
                    cx, cy = pts[k]
                    v1x, v1y = bx - ax, by - ay
                    v2x, v2y = cx - bx, cy - by
                    l1 = math.hypot(v1x, v1y)
                    l2 = math.hypot(v2x, v2y)
                    if l1 > 1e-3 and l2 > 1e-3:
                        cos_a = (v1x * v2x + v1y * v2y) / (l1 * l2)
                        if cos_a > 0.998 and abs(merged_w[-1] - w_cur) < 0.1:
                            merged_pts[-1] = pts[k]
                            continue
                merged_pts.append(pts[k])
                merged_w.append(w_cur)

            # 3. 对链内所有夹角接近 90°（cos < 0.25）的拐点施加 45° 倒角
            grid = occ_top if layer_id == 1 else occ_bot
            chamfered_pts: list[tuple[float, float]] = [merged_pts[0]]
            chamfered_w: list[float] = []
            m = len(merged_pts)
            for k in range(1, m - 1):
                ax, ay = chamfered_pts[-1]
                bx, by = merged_pts[k]
                cx, cy = merged_pts[k + 1]
                v1x, v1y = bx - ax, by - ay
                v2x, v2y = cx - bx, cy - by
                l1 = math.hypot(v1x, v1y)
                l2 = math.hypot(v2x, v2y)
                w_in = merged_w[k - 1]
                w_out = merged_w[k]
                if l1 < 0.4 or l2 < 0.4:
                    chamfered_pts.append((bx, by))
                    chamfered_w.append(w_in)
                    continue
                u1x, u1y = v1x / l1, v1y / l1
                u2x, u2y = v2x / l2, v2y / l2
                cos_turn = u1x * u2x + u1y * u2y
                # 仅当转角接近直角或锐角（转弯角度 >= 75° -> cos_turn <= 0.26）时倒角
                if cos_turn <= 0.26:
                    max_d = min(25.0, l1 * 0.42, l2 * 0.42)
                    placed = False
                    for ratio in (1.0, 0.72, 0.48, 0.30, 0.18):
                        d = round(max_d * ratio, 2)
                        if d < 1.5:
                            continue
                        b1 = (round(bx - u1x * d, 2), round(by - u1y * d, 2))
                        b2 = (round(bx + u2x * d, 2), round(by + u2y * d, 2))
                        # 严格通过障碍栅格校验时才应用 45° 斜切，杜绝引发任何间距 DRC 违规
                        if grid is None or self._segment_grid_clear(grid, b1[0], b1[1], b2[0], b2[1]):
                            chamfered_pts.append(b1)
                            chamfered_w.append(w_in)
                            chamfered_pts.append(b2)
                            chamfered_w.append(min(w_in, w_out))
                            placed = True
                            break
                    if not placed:
                        chamfered_pts.append((bx, by))
                        chamfered_w.append(w_in)
                else:
                    chamfered_pts.append((bx, by))
                    chamfered_w.append(w_in)

            chamfered_pts.append(merged_pts[-1])
            chamfered_w.append(merged_w[-1])

            for k in range(len(chamfered_pts) - 1):
                p_a = chamfered_pts[k]
                p_b = chamfered_pts[k + 1]
                if math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1]) > 0.15:
                    out.append(RoutedSegment(net, layer_id, p_a[0], p_a[1], p_b[0], p_b[1], chamfered_w[k]))

            i = j

        return out

    def _path_to_primitives(
        self,
        net: str,
        width_mil: float,
        p_start: PadInfo,
        p_goal: PadInfo,
        path: list[tuple[int, int, int]],
        occ_top: bytearray | None = None,
        occ_bot: bytearray | None = None,
    ) -> tuple[list[RoutedSegment], list[RoutedVia]]:
        """将网格路径合并为无直角的 45° 倒角走线段与过孔，并自动补齐两端焊盘中心精确接驳线。"""
        segs: list[RoutedSegment] = []
        vias: list[RoutedVia] = []
        if not path:
            return segs, vias

        # 1. 起点焊盘中心 -> 首个扇出网格点（使用 45° 八向狗腿线，绝不产生直角）
        sx0, sy0 = self._to_world(path[0][0], path[0][1])
        first_layer = 1 if path[0][2] == 0 else 2
        if math.hypot(sx0 - p_start.x, sy0 - p_start.y) > 0.2:
            cur_x, cur_y = round(p_start.x, 2), round(p_start.y, 2)
            pts_lead = self._dogleg_45(cur_x, cur_y, sx0, sy0, prefer_exit_first=True)
            for idx_p, (nx_p, ny_p) in enumerate(pts_lead):
                w_use = min(width_mil, 8.0) if (idx_p == 0 and len(pts_lead) > 1 and p_start.comp_pad_count >= 8) else width_mil
                if math.hypot(nx_p - cur_x, ny_p - cur_y) > 0.15:
                    segs.append(RoutedSegment(net, first_layer, cur_x, cur_y, nx_p, ny_p, w_use))
                cur_x, cur_y = nx_p, ny_p

        run_start_x, run_start_y, run_layer = path[0]
        prev_x, prev_y, prev_layer = path[0]
        cur_dx, cur_dy = 0, 0

        for gx, gy, gl in path[1:]:
            if gl != prev_layer:
                # 结束当前同层段并放置过孔
                if (prev_x, prev_y) != (run_start_x, run_start_y):
                    wx1, wy1 = self._to_world(run_start_x, run_start_y)
                    wx2, wy2 = self._to_world(prev_x, prev_y)
                    segs.append(RoutedSegment(net, 1 if run_layer == 0 else 2, wx1, wy1, wx2, wy2, width_mil))
                vx, vy = self._to_world(gx, gy)
                vias.append(RoutedVia(net=net, x=vx, y=vy, drill_mil=self.VIA_DRILL_MIL, diameter_mil=self.VIA_OD_MIL))
                run_start_x, run_start_y, run_layer = gx, gy, gl
                prev_x, prev_y, prev_layer = gx, gy, gl
                cur_dx, cur_dy = 0, 0
                continue

            dx, dy = gx - prev_x, gy - prev_y
            if cur_dx == 0 and cur_dy == 0:
                cur_dx, cur_dy = dx, dy
            elif (dx, dy) != (cur_dx, cur_dy):
                wx1, wy1 = self._to_world(run_start_x, run_start_y)
                wx2, wy2 = self._to_world(prev_x, prev_y)
                segs.append(RoutedSegment(net, 1 if run_layer == 0 else 2, wx1, wy1, wx2, wy2, width_mil))
                run_start_x, run_start_y = prev_x, prev_y
                cur_dx, cur_dy = dx, dy
            prev_x, prev_y, prev_layer = gx, gy, gl

        if (prev_x, prev_y) != (run_start_x, run_start_y):
            wx1, wy1 = self._to_world(run_start_x, run_start_y)
            wx2, wy2 = self._to_world(prev_x, prev_y)
            segs.append(RoutedSegment(net, 1 if run_layer == 0 else 2, wx1, wy1, wx2, wy2, width_mil))

        # 2. 终点网格点 -> 目标焊盘中心（同样采用 45° 八向狗腿线）
        gx_end, gy_end = self._to_world(path[-1][0], path[-1][1])
        last_layer = 1 if path[-1][2] == 0 else 2
        if math.hypot(gx_end - p_goal.x, gy_end - p_goal.y) > 0.2:
            cur_x, cur_y = round(gx_end, 2), round(gy_end, 2)
            pts_tail = self._dogleg_45(cur_x, cur_y, p_goal.x, p_goal.y, prefer_exit_first=False)
            for idx_p, (nx_p, ny_p) in enumerate(pts_tail):
                w_use = min(width_mil, 8.0) if (idx_p == len(pts_tail) - 1 and len(pts_tail) > 1 and p_goal.comp_pad_count >= 8) else width_mil
                if math.hypot(nx_p - cur_x, ny_p - cur_y) > 0.15:
                    segs.append(RoutedSegment(net, last_layer, cur_x, cur_y, nx_p, ny_p, w_use))
                cur_x, cur_y = nx_p, ny_p

        # 3. 对所有同层连续走线执行 45° 倒角后处理，彻底消除直角走线
        segs = self._chamfer_same_layer_corners(segs, occ_top, occ_bot)
        return segs, vias

    @staticmethod
    def _prim_mst_edges(net_pads: list[PadInfo]) -> list[tuple[PadInfo, PadInfo]]:
        """用 Prim 算法构造多焊盘网络的最小生成树边集。"""
        n = len(net_pads)
        if n < 2:
            return []
        visited = {0}
        edges: list[tuple[PadInfo, PadInfo]] = []
        while len(visited) < n:
            best_d = 1e18
            best_pair = (0, 1)
            for i in visited:
                pi = net_pads[i]
                for j in range(n):
                    if j in visited:
                        continue
                    pj = net_pads[j]
                    d = math.hypot(pi.x - pj.x, pi.y - pj.y)
                    if d < best_d:
                        best_d = d
                        best_pair = (i, j)
            visited.add(best_pair[1])
            edges.append((net_pads[best_pair[0]], net_pads[best_pair[1]]))
        return edges

    def route_selected_nets(
        self,
        targets: list[tuple[str, str, float, float, bool]],
        target_routed_count: int | None = None,
    ) -> AStarHybridOutput:
        """依次对候选池中关键网络执行障碍感知 A* 布线，达到 target_routed_count（默认 50%）即收手留给嘉立创协同补齐。"""
        quota = target_routed_count if target_routed_count is not None else len(targets)
        out = AStarHybridOutput(target_nets=[t[0] for t in targets[:quota]])

        for net, cls_name, width_mil, clearance_mil, top_only_prefer in targets:
            if len(out.routed_nets) >= quota:
                break
            net_pads = self.pads_by_net.get(net, [])
            if len(net_pads) < 2:
                continue

            occ_top, occ_bot = self._build_blocked_grids(net, width_mil, clearance_mil)
            edges = self._prim_mst_edges(net_pads)
            net_segs: list[RoutedSegment] = []
            net_vias: list[RoutedVia] = []
            all_edges_ok = True

            for p1, p2 in edges:
                esc1 = self._compute_pad_escape(p1, occ_top, occ_bot)
                esc2 = self._compute_pad_escape(p2, occ_top, occ_bot)
                if esc1 is None or esc2 is None:
                    all_edges_ok = False
                    break

                path = None
                if top_only_prefer and esc1[2] == esc2[2]:
                    path = self._astar_path(esc1, esc2, occ_top, occ_bot, allow_via=False)
                if path is None:
                    path = self._astar_path(esc1, esc2, occ_top, occ_bot, allow_via=True)
                if path is None:
                    all_edges_ok = False
                    break

                segs, vias = self._path_to_primitives(net, width_mil, p1, p2, path, occ_top=occ_top, occ_bot=occ_bot)
                net_segs.extend(segs)
                net_vias.extend(vias)

            if all_edges_ok and net_segs:
                self.committed_segments.extend(net_segs)
                self.committed_vias.extend(net_vias)
                out.routed_nets.append(net)
                out.segments.extend(net_segs)
                out.vias.extend(net_vias)
                out.net_stats[net] = {
                    "net_class": cls_name,
                    "width_mil": width_mil,
                    "segments": len(net_segs),
                    "vias": len(net_vias),
                    "top_only": all(s.layer_id == 1 for s in net_segs),
                }
            else:
                out.fallback_nets.append(net)

        return out


def count_right_angle_bends(segments: list[RoutedSegment], tol_mil: float = 0.4) -> int:
    """统计同层相邻走线中存在的 90° 直角/锐角拐点数（工程规范应为 0，所有拐点须 45° 倒角）。"""
    bad = 0
    for i in range(len(segments) - 1):
        s1 = segments[i]
        s2 = segments[i + 1]
        if s1.net != s2.net or s1.layer_id != s2.layer_id:
            continue
        if math.hypot(s2.x1 - s1.x2, s2.y1 - s1.y2) > tol_mil:
            continue
        v1x, v1y = s1.x2 - s1.x1, s1.y2 - s1.y1
        v2x, v2y = s2.x2 - s2.x1, s2.y2 - s2.y1
        l1 = math.hypot(v1x, v1y)
        l2 = math.hypot(v2x, v2y)
        if l1 < 0.5 or l2 < 0.5:
            continue
        cos_turn = (v1x * v2x + v1y * v2y) / (l1 * l2)
        if cos_turn <= 0.26:
            bad += 1
    return bad
