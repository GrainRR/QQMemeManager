import { describe, expect, it } from 'vitest';
import { applyMoveToFront, computeMoveToFrontPlan } from '../src/reorder-planner.js';

function permutations<T>(arr: T[]): T[][] {
  if (arr.length <= 1) return [arr.slice()];
  const out: T[][] = [];
  for (let i = 0; i < arr.length; i++) {
    const rest = [...arr.slice(0, i), ...arr.slice(i + 1)];
    for (const sub of permutations(rest)) {
      out.push([arr[i]!, ...sub]);
    }
  }
  return out;
}

describe('computeMoveToFrontPlan', () => {
  it('produces zero moves when order already matches', () => {
    const ids = ['a', 'b', 'c', 'd'];
    const plan = computeMoveToFrontPlan(ids, ids);
    expect(plan.moves).toEqual([]);
    expect(plan.preservedSuffixCount).toBe(4);
    expect(plan.finalOrder).toEqual(ids);
  });

  it('requires only 1 move when moving an item to front', () => {
    const plan = computeMoveToFrontPlan(['a', 'b', 'c', 'd'], ['d', 'a', 'b', 'c']);
    expect(plan.moves).toEqual(['d']);
    expect(plan.preservedSuffixCount).toBe(3);
  });

  it('preserves longest valid suffix subsequence', () => {
    const current = ['a', 'b', 'c', 'd'];
    const target = ['a', 'c', 'b', 'd'];
    const plan = computeMoveToFrontPlan(current, target);
    expect(plan.moves).toEqual(['c', 'a']);
    let state = current.slice();
    for (const id of plan.moves) {
      state = applyMoveToFront(state, id);
    }
    expect(state).toEqual(target);
  });

  it('keeps omitted QQ items in relative order at the tail', () => {
    const current = ['a', 'b', 'c', 'd', 'e'];
    const plan = computeMoveToFrontPlan(current, ['d', 'b']);
    expect(plan.finalOrder).toEqual(['d', 'b', 'a', 'c', 'e']);
    let state = current.slice();
    for (const id of plan.moves) {
      state = applyMoveToFront(state, id);
    }
    expect(state).toEqual(plan.finalOrder);
  });

  it('correctly transforms every permutation of 5 elements', () => {
    const current = ['e1', 'e2', 'e3', 'e4', 'e5'];
    for (const target of permutations(current)) {
      const plan = computeMoveToFrontPlan(current, target);
      let state = current.slice();
      for (const id of plan.moves) {
        state = applyMoveToFront(state, id);
      }
      expect(state).toEqual(target);
      expect(plan.moves.length).toBeLessThanOrEqual(4);
    }
  });
});
