import numpy as np

from engine.kernels import dijkstra, neighbours


def test_neighbours_match_a_plain_count_of_every_pair():
    rng = np.random.default_rng(3)
    n = 300
    x, y, turn = rng.random(n) * 12, rng.random(n) * 9, rng.random(n) * 2 * np.pi
    hx, hy = np.cos(turn), np.sin(turn)
    total, ahead, opposed, *_ = neighbours(x, y, np.full(n, .2), hx, hy, np.ones(n), 1.0, 12.0, 9.0)
    dx, dy = x[:, None] - x[None], y[:, None] - y[None]
    near = (dx ** 2 + dy ** 2 <= 1) & ~np.eye(n, dtype=bool)
    assert np.array_equal(total, 1 + near.sum(1))
    assert np.array_equal(ahead, .5 + (near & (dx * hx[:, None] + dy * hy[:, None] < 0)).sum(1))
    assert np.array_equal(opposed, (near & (np.outer(hx, hx) + np.outer(hy, hy) < -.5)).sum(1))


def test_touching_people_push_apart_and_see_who_is_in_front():
    x, y = np.array([1.0, 1.3, 5.0]), np.array([1.0, 1.0, 5.0])
    ones, none = np.ones(3), np.zeros(3)
    _, _, _, px, py, contact, pace = neighbours(x, y, np.full(3, .25), ones, none, np.array([1.0, .4, 1.0]), 1.0, 8.0, 8.0)
    assert px[0] < 0 < px[1] and px[2] == 0 and not py.any()
    assert contact.tolist() == [1, 0, 0] and pace[0] == .4  # the one behind follows at the pace of the one in front


def test_distances_go_around_walls():
    walk = np.ones((5, 5), bool)
    walk[:4, 2] = False  # a wall with a gap at the bottom
    d = dijkstra(walk, np.ones((5, 5)), np.array([0]), np.array([0]), 1.0)
    assert d[0, 0] == 0 and d[0, 1] == 1
    assert d[0, 4] > 8 and not np.isfinite(d[0, 2])
