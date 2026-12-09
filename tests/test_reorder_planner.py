import itertools

from app.core.reorder_planner import apply_move_to_front, compute_move_to_front_plan


def test_zero_moves_when_unchanged():
    ids = ["a", "b", "c", "d"]
    plan = compute_move_to_front_plan(ids, ids)
    assert plan.moves == []
    assert plan.preserved_suffix_count == 4
    assert plan.final_order == ids


def test_single_move_to_front():
    plan = compute_move_to_front_plan(["a", "b", "c", "d"], ["d", "a", "b", "c"])
    assert plan.moves == ["d"]
    assert plan.preserved_suffix_count == 3


def test_subset_keeps_omitted_items_in_order():
    current = ["a", "b", "c", "d", "e"]
    plan = compute_move_to_front_plan(current, ["d", "b"])
    assert plan.final_order == ["d", "b", "a", "c", "e"]
    state = list(current)
    for eid in plan.moves:
        state = apply_move_to_front(state, eid)
    assert state == plan.final_order


def test_all_five_element_permutations():
    current = ["e1", "e2", "e3", "e4", "e5"]
    for target in itertools.permutations(current):
        plan = compute_move_to_front_plan(current, list(target))
        state = list(current)
        for eid in plan.moves:
            state = apply_move_to_front(state, eid)
        assert state == list(target)
        assert len(plan.moves) <= 4
