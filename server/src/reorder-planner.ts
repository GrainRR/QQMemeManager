export interface ReorderPlan {
  /** Complete desired order across all current QQ emoji IDs. */
  finalOrder: string[];
  /** Sequence of emoji IDs to pass to move_custom_face_to_front in order. */
  moves: string[];
  /** Number of items preserved untouched as a suffix subsequence. */
  preservedSuffixCount: number;
}

/**
 * Computes the shortest sequence of `move_custom_face_to_front(emoji_id)` calls
 * required to transform `currentIds` into `targetIds`.
 *
 * Because QQ's protocol (OIDB 0x902f_1 + 0x902e_1) only supports moving one item
 * to index 0, any suffix `finalOrder[k..n-1]` that already appears as an ordered
 * subsequence inside `currentIds` can remain unmoved while all preceding elements
 * `finalOrder[k-1 .. 0]` are moved to the front in reverse order.
 *
 * If `targetIds` only contains a subset of `currentIds`, the remaining QQ items
 * keep their current relative order after `targetIds`.
 */
export function computeMoveToFrontPlan(
  currentIds: readonly string[],
  targetIds: readonly string[],
): ReorderPlan {
  const currentSet = new Set(currentIds);
  const seen = new Set<string>();
  const normalizedTarget: string[] = [];

  for (const id of targetIds) {
    if (currentSet.has(id) && !seen.has(id)) {
      seen.add(id);
      normalizedTarget.push(id);
    }
  }

  const remainder = currentIds.filter((id) => !seen.has(id));
  const finalOrder = [...normalizedTarget, ...remainder];

  if (finalOrder.length === 0) {
    return { finalOrder: [], moves: [], preservedSuffixCount: 0 };
  }

  // Match the longest suffix of `finalOrder` as a subsequence of `currentIds` from right to left.
  let curIdx = currentIds.length - 1;
  let targetIdx = finalOrder.length - 1;

  while (targetIdx >= 0 && curIdx >= 0) {
    const wanted = finalOrder[targetIdx]!;
    while (curIdx >= 0 && currentIds[curIdx] !== wanted) {
      curIdx--;
    }
    if (curIdx < 0) {
      break;
    }
    targetIdx--;
    curIdx--;
  }

  const splitIndex = targetIdx + 1;
  const moves: string[] = [];
  for (let i = splitIndex - 1; i >= 0; i--) {
    moves.push(finalOrder[i]!);
  }

  return {
    finalOrder,
    moves,
    preservedSuffixCount: finalOrder.length - splitIndex,
  };
}

/** Pure simulator used for validation and tests. */
export function applyMoveToFront(ids: readonly string[], emojiId: string): string[] {
  const idx = ids.indexOf(emojiId);
  if (idx < 0) {
    throw new Error(`emojiId not found: ${emojiId}`);
  }
  const next = ids.slice();
  next.splice(idx, 1);
  next.unshift(emojiId);
  return next;
}
