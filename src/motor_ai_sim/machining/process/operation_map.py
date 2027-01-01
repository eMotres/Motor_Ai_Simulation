"""One checker-map preparation for route scoring and process replay.

The caller supplies the coarsened checker grid and selected cutter.  This
module does not infer a feature from a part name or manufacture a new reach
verdict; it applies the replay's existing allowance, holding and roughing
rules to the exact safe-tip map.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Any

import numpy as np

from motor_ai_sim.machining.checker.kernel import cutter_envelope


@dataclass(frozen=True)
class OperationMap:
    grid: Any
    tool: Any
    tip: np.ndarray
    expected: np.ndarray
    source: dict
    step_down: float
    allowance: float
    raw_pair: tuple[np.ndarray, np.ndarray]
    facing_levels: tuple[float, ...]


def prepare_operation_map(grid, tool, stock_box_world, source, rates, *, rough,
                          tip_builder, base_top=None, is_base_setup=False,
                          first_release=False, cached_raw=None) -> OperationMap:
    """Return the same operation envelope for planner and replay.

    ``tip_builder`` is the checker's existing cutter safe-tip implementation;
    passing it explicitly avoids a dependency on the replay module.  A
    ``cached_raw`` pair is usable only for this exact grid/tool/allowance.
    """
    box = np.asarray(stock_box_world, dtype=float)
    if box.shape != (2, 3) or not np.isfinite(box).all() or np.any(box[1] <= box[0]):
        raise ValueError('finite positive stock box required')
    corners = np.array([[box[i, 0], box[j, 1], box[k, 2]]
                        for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    allowance = float((corners @ np.asarray(grid.frame[2], float)).max() - grid.top)
    if cached_raw is None:
        raw_tip = tip_builder(grid, tool, allowance)
        raw_expected = cutter_envelope(grid, tool, allowance)
    else:
        raw_tip, raw_expected = cached_raw
        if raw_tip.shape != grid.height.shape or raw_expected.shape != grid.height.shape:
            raise ValueError('cached map dimensions disagree with checker grid')
    rest_skin = float((rates.get('roughing') or {}).get('rest_skin_mm') or .15) if rough else 0.
    step_down = (float(source.get('ap_mm') or (source.get('basis') or {}).get('ap_mm') or 0.)
                 if rough else 0.)
    if rough and (not math.isfinite(step_down) or step_down <= 0):
        raise ValueError('Positive catalogue roughing step-down is required.')
    tip = raw_tip + rest_skin if rest_skin else raw_tip
    if is_base_setup and base_top is not None:
        tip = np.maximum(tip, float(base_top))
    facing = ()
    used_source = source
    used_grid = grid
    if first_release and base_top is not None and step_down > 0:
        stock_top = float((corners @ np.asarray(grid.frame[2], float)).max())
        if stock_top > grid.top + rest_skin + grid.pitch:
            facing = tuple(np.arange(stock_top, grid.top + rest_skin, -step_down)) + (grid.top + rest_skin,)
            ordinary = [grid.top - i * step_down for i in range(max(1, int(math.ceil(
                (grid.top - grid.bottom + 2.) / step_down))))]
            used_source = dict(source, replay_rough_levels_mm=list(facing) + ordinary)
            used_grid = replace(grid, top=stock_top, dilation_cache={})
    expected = raw_expected + rest_skin
    return OperationMap(used_grid, tool, tip, expected, used_source, step_down,
                        allowance, (raw_tip, raw_expected), facing)
