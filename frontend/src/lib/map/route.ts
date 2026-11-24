/**
 * Shortest walking route over the corridor graph (Dijkstra's algorithm).
 *
 * Why Dijkstra rather than BFS: BFS finds the path with the FEWEST edges, which is
 * only the shortest walk if every edge is the same length. Corridor segments differ
 * in length, so we weight each edge by its straight-line length in map pixels and let
 * Dijkstra always expand the closest unvisited node next. The first time the target
 * is taken from the queue, its distance is final and its path is the shortest.
 *
 * Filters remove edges BEFORE searching, so a path that needs an unverified (or, for
 * the step-free option, a not-confirmed-step-free) edge simply does not exist.
 */

import type { FloorPlan, GraphNode, Point } from "./types";

export type RouteOptions = {
  verifiedOnly: boolean; // production: true. Staff review mode: false.
  stepFreeOnly: boolean; // only edges confirmed step-free
};

export type Route = { nodeIds: string[]; points: Point[]; length: number };

const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

export function findRoute(
  plan: FloorPlan,
  fromId: string,
  toId: string,
  options: RouteOptions,
): Route | null {
  const byId = new Map<string, GraphNode>(plan.nodes.map((n) => [n.id, n]));
  if (!byId.has(fromId) || !byId.has(toId)) return null;

  // Undirected adjacency list of the usable edges only.
  const neighbours = new Map<string, { id: string; cost: number }[]>();
  for (const edge of plan.edges) {
    if (options.verifiedOnly && !edge.verified) continue;
    if (options.stepFreeOnly && edge.stepFree !== true) continue;
    const a = byId.get(edge.from);
    const b = byId.get(edge.to);
    if (!a || !b) continue; // a typo in the data never crashes the kiosk
    const cost = distance(a, b);
    neighbours.set(a.id, [...(neighbours.get(a.id) ?? []), { id: b.id, cost }]);
    neighbours.set(b.id, [...(neighbours.get(b.id) ?? []), { id: a.id, cost }]);
  }

  const best = new Map<string, number>([[fromId, 0]]);
  const previous = new Map<string, string>();
  const done = new Set<string>();

  // The graph has ~40 nodes, so a linear scan for the closest node is simpler than a
  // heap and still instant.
  while (true) {
    let current: string | null = null;
    for (const [id, d] of best) {
      if (!done.has(id) && (current === null || d < (best.get(current) ?? Infinity))) current = id;
    }
    if (current === null) return null; // everything reachable explored: no route
    if (current === toId) break;
    done.add(current);
    for (const { id, cost } of neighbours.get(current) ?? []) {
      const candidate = (best.get(current) ?? Infinity) + cost;
      if (candidate < (best.get(id) ?? Infinity)) {
        best.set(id, candidate);
        previous.set(id, current);
      }
    }
  }

  const nodeIds = [toId];
  while (nodeIds[0] !== fromId) nodeIds.unshift(previous.get(nodeIds[0])!);
  const points = nodeIds.map((id) => {
    const node = byId.get(id)!;
    return { x: node.x, y: node.y };
  });
  return { nodeIds, points, length: best.get(toId) ?? 0 };
}
