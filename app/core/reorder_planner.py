from __future__ import annotations

from collections.abc import Sequence

from .models import ReorderPlan


def compute_move_to_front_plan(
    current_ids: Sequence[str],
    target_ids: Sequence[str],
) -> ReorderPlan:
    """
    Compute the minimal sequence of `move_custom_face_to_front(emoji_id)` calls
    needed to reorder `current_ids` into `target_ids`.

    Since QQ's protocol (OIDB 0x902f_1 + 0x902e_1) only supports moving one item
    to index 0, the longest suffix of `final_order` that already appears as an
    ordered subsequence inside `current_ids` stays untouched, while every preceding
    element is moved to front in reverse order.
    """
    current_set = set(current_ids)
    seen: set[str] = set()
    normalized_target: list[str] = []

    for emoji_id in target_ids:
        if emoji_id in current_set and emoji_id not in seen:
            seen.add(emoji_id)
            normalized_target.append(emoji_id)

    remainder = [eid for eid in current_ids if eid not in seen]
    final_order = normalized_target + remainder

    if not final_order:
        return ReorderPlan(final_order=[], moves=[], preserved_suffix_count=0)

    cur_idx = len(current_ids) - 1
    target_idx = len(final_order) - 1

    while target_idx >= 0 and cur_idx >= 0:
        wanted = final_order[target_idx]
        while cur_idx >= 0 and current_ids[cur_idx] != wanted:
            cur_idx -= 1
        if cur_idx < 0:
            break
        target_idx -= 1
        cur_idx -= 1

    split_index = target_idx + 1
    moves = [final_order[i] for i in range(split_index - 1, -1, -1)]

    return ReorderPlan(
        final_order=final_order,
        moves=moves,
        preserved_suffix_count=len(final_order) - split_index,
    )


def apply_move_to_front(ids: Sequence[str], emoji_id: str) -> list[str]:
    items = list(ids)
    idx = items.index(emoji_id)
    items.pop(idx)
    items.insert(0, emoji_id)
    return items
