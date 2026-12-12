import unittest

import numpy as np
from shapely.geometry import LineString

from pathfinder_pipeline import graph as G
from pathfinder_pipeline import osm as O

from .helpers import PROJ, build, way


def no_self_loops(test, edges):
    for e in edges:
        test.assertNotEqual(e.a, e.b, f"self-loop at {e.a}")


class SplitWays(unittest.TestCase):
    def test_closed_way_is_split(self):
        _, _, edges = build([way(1, [1, 2, 3, 4, 1], [(0, 0), (100, 0), (100, 100), (0, 100), (0, 0)])])
        self.assertEqual(len(edges), 2)
        no_self_loops(self, edges)

    def test_split_at_shared_node(self):
        _, _, edges = build([way(1, [1, 2, 3], [(0, 0), (50, 0), (100, 0)]),
                             way(2, [2, 4], [(50, 0), (50, 50)])])
        self.assertEqual(sorted((e.a, e.b) for e in edges), [(1, 2), (2, 3), (2, 4)])

    def test_blocked_barrier_disconnects(self):
        _, _, edges = build([way(1, [1, 2, 3], [(0, 0), (50, 0), (100, 0)])], barriers={2: "blocked"})
        self.assertEqual(len(edges), 2)
        self.assertEqual(len({edges[0].a, edges[0].b} & {edges[1].a, edges[1].b}), 0)
        comp, _ = G.components(edges)
        self.assertNotEqual(comp[1], comp[3])


class Merge(unittest.TestCase):
    def test_chain_with_reversed_edge(self):
        _, _, edges = build([way(1, [1, 2], [(0, 0), (100, 0)]),
                             way(2, [3, 2], [(200, 0), (100, 0)]),  # drawn the other way
                             way(3, [3, 4], [(200, 0), (300, 0)])])
        merged = G.merge_degree_two(edges)
        self.assertEqual(len(merged), 1)
        m = merged[0]
        self.assertEqual({m.a, m.b}, {1, 4})
        self.assertEqual(len(m.nodes), len(m.coords))
        self.assertAlmostEqual(m.length_m, sum(e.length_m for e in edges), places=6)
        xs = m.xy[:, 0] if m.a == 1 else m.xy[::-1, 0]
        self.assertTrue(np.all(np.diff(xs) > 0), "coordinates must run continuously from end to end")

    def test_loop_on_a_tail_stays_routable(self):
        # Tail 0-1, then a ring 1-2-3-1 whose inner nodes have degree 2.
        _, _, edges = build([way(1, [0, 1], [(-100, 0), (0, 0)]),
                             way(2, [1, 2, 3, 1], [(0, 0), (100, 0), (100, 100), (0, 0)])])
        merged = G.merge_degree_two(edges)
        no_self_loops(self, merged)
        ring = [e for e in merged if 0 not in (e.a, e.b)]
        self.assertGreaterEqual(len(ring), 2)

    def test_pure_ring(self):
        _, _, edges = build([way(1, [1, 2, 3], [(0, 0), (100, 0), (100, 100)]),
                             way(2, [3, 4, 1], [(100, 100), (0, 100), (0, 0)])])
        merged = G.merge_degree_two(edges)
        no_self_loops(self, merged)
        self.assertEqual(len(merged), 2)

    def test_keep_nodes_are_not_merged(self):
        _, _, edges = build([way(1, [1, 2], [(0, 0), (100, 0)]), way(2, [2, 3], [(100, 0), (200, 0)])])
        self.assertEqual(len(G.merge_degree_two(edges)), 1)
        self.assertEqual(len(G.merge_degree_two(edges, keep={2})), 2)

    def test_different_attributes_do_not_merge(self):
        _, _, edges = build([way(1, [1, 2], [(0, 0), (100, 0)]),
                             way(2, [2, 3], [(100, 0), (200, 0)], road_class=O.QUIET_ROAD)])
        self.assertEqual(len(G.merge_degree_two(edges)), 2)


class Barriers(unittest.TestCase):
    def test_inner_and_junction_barriers(self):
        # Path 1-2-3 with a stile at 2 (inner), and a road 3-4. A gate sits on junction 3.
        data, _, edges = build([way(1, [1, 2, 3], [(0, 0), (50, 0), (100, 0)]),
                                way(2, [3, 4], [(100, 0), (200, 0)], road_class=O.QUIET_ROAD),
                                way(3, [3, 5], [(100, 0), (100, 50)])],
                               barriers={2: "stile", 3: "gate"})
        G.count_barriers(edges, data.barrier_nodes)
        road = next(e for e in edges if e.road_class == O.QUIET_ROAD)
        self.assertEqual((road.stiles, road.gates), (0, 0))
        self.assertEqual(sum(e.stiles for e in edges), 1)
        self.assertEqual(sum(e.gates for e in edges), 1)


class Pin(unittest.TestCase):
    def test_pin_inserts_node_and_splits(self):
        data, ids, edges = build([way(1, [1, 2], [(0, 0), (1000, 0)])])
        mid = PROJ.xy([edges[0].coords[0]])[0] + np.array([500.0, 50.0])
        far = mid + np.array([0.0, 500.0])
        out, nodes, dist = G.pin_points(edges, np.array([mid, far]), ids, max_m=200)
        self.assertIsNotNone(nodes[0])
        self.assertLess(nodes[0], 0)
        self.assertIsNone(nodes[1])
        self.assertEqual(len(out), 2)
        self.assertAlmostEqual(sum(e.length_m for e in out), edges[0].length_m, delta=0.01)
        self.assertAlmostEqual(dist[0], 50.0, delta=0.5)

    def test_pin_reuses_close_vertex(self):
        data, ids, edges = build([way(1, [1, 2, 3], [(0, 0), (500, 0), (1000, 0)])])
        p = edges[0].xy[1] + np.array([2.0, 10.0])  # 2 m along from vertex 2, 10 m off
        _, nodes, _ = G.pin_points(edges, np.array([p]), ids)
        self.assertEqual(nodes[0], 2)


class Prune(unittest.TestCase):
    def test_iterative_and_keep(self):
        _, _, edges = build([way(1, [1, 2], [(0, 0), (500, 0)]), way(2, [2, 3], [(500, 0), (1000, 0)]),
                             way(3, [2, 4], [(500, 0), (500, 10)]),   # 10 m spur
                             way(4, [3, 5], [(1000, 0), (1000, 15)])])  # 15 m spur
        pruned = G.prune_dead_ends(edges, keep={5})
        ends = {(e.a, e.b) for e in pruned}
        self.assertNotIn((2, 4), ends)
        self.assertIn((3, 5), ends)


class MatchLines(unittest.TestCase):
    def setUp(self):
        self.council = LineString(PROJ.xy([(-0.01, 51.0), (0.01, 51.0)]))  # ~1.4 km east-west at y=0

    def test_parallel_matches(self):
        _, _, edges = build([way(1, [1, 2], [(-200, 8), (200, 8)])])
        self.assertEqual(G.match_lines(edges, [self.council], [1], tol_m=20), [1])

    def test_crossing_does_not_match(self):
        _, _, edges = build([way(1, [1, 2], [(0, -15), (0, 15)])])
        self.assertEqual(G.match_lines(edges, [self.council], [1], tol_m=20), [None])

    def test_far_does_not_match(self):
        _, _, edges = build([way(1, [1, 2], [(-200, 40), (200, 40)])])
        self.assertEqual(G.match_lines(edges, [self.council], [1], tol_m=20), [None])

    def test_mixed_footpath_and_bridleway(self):
        foot = LineString(PROJ.xy([(-0.01, 51.0), (0.0, 51.0)]))
        bridle = LineString(PROJ.xy([(0.0, 51.0), (0.01, 51.0)]))
        _, _, edges = build([way(1, [1, 2], [(-400, 0), (600, 0)])])  # 40% footpath, 60% bridleway
        self.assertEqual(G.match_lines(edges, [foot, bridle], [1, 2], tol_m=20), [2])


class Climb(unittest.TestCase):
    def test_steady_gentle_climb_is_not_lost(self):
        d = np.arange(0, 600, 15.0)
        z = 0.04 * d  # 4% grade, 0.6 m per sample
        up, down = G.climb(d, z)
        self.assertAlmostEqual(up, z[-1], places=6)
        self.assertEqual(down, 0.0)

    def test_noise_is_ignored(self):
        d = np.arange(0, 300, 15.0)
        z = 50 + 0.4 * (np.arange(len(d)) % 2)  # 0.4 m jitter
        up, down = G.climb(d, z, eps=1.0)
        self.assertAlmostEqual(up - down, z[-1] - z[0], places=6)
        self.assertLess(up, 1.0)

    def test_reversal_symmetry(self):
        rng = np.random.default_rng(1)
        for _ in range(50):
            d = np.cumsum(rng.uniform(5, 20, 60))
            z = np.cumsum(rng.normal(0, 2, 60))
            up, down = G.climb(d, z)
            rup, rdown = G.climb(d[-1] - d[::-1], z[::-1])
            self.assertAlmostEqual(up - down, z[-1] - z[0], places=6)
            self.assertAlmostEqual(up, rdown, places=6)
            self.assertAlmostEqual(down, rup, places=6)

    def test_dp_keeps_ends(self):
        k = G.dp_indices(np.arange(10.0), np.zeros(10), 0.5)
        self.assertEqual(list(k), [0, 9])


if __name__ == "__main__":
    unittest.main()
