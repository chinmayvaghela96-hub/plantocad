"""The frame sums against formulas of the textbooks and against what must balance."""

import numpy as np
import pytest

from plan2cad.structure import frame
from plan2cad.structure.frame import CRACKED, PARTS, Beam, Column, Floor, Frame, along

E = 25e6


def portal(high=3.0, span=5.0, apart=4.0, floors=1, col=(0.3, 0.3), beam=(0.23, 0.45), q=10.0):
    at = np.array([[0, 0], [span, 0], [0, apart], [span, apart]], float)
    out = []
    for _ in range(floors):
        beams = [Beam(a, b, *beam) for a, b in ((0, 1), (2, 3), (0, 2), (1, 3))]
        load = np.zeros((4, PARTS))
        load[:2] = q * span / PARTS
        out.append(Floor(high, beams, [Column(j, *col) for j in range(4)], at, {"D": load}))
    return Frame(out, E)


def test_stiff_columns_clamp_the_beam():
    f = portal(col=(3.0, 3.0), beam=(0.2, 0.3))
    beams, _ = f.down("D")
    v, m = beams[0][0, 0, 0], beams[0][0, 0, 1]
    assert v == pytest.approx(25)
    assert m == pytest.approx(10 * 25 / 12, rel=0.01)
    sag, _ = along(beams[0][0, 0], f.floors[0].load["D"][0], 5.0)
    assert sag.max() == pytest.approx(10 * 25 / 24, rel=0.02)
    assert sag[0] == pytest.approx(-10 * 25 / 12, rel=0.01)
    assert sag[-1] == pytest.approx(-10 * 25 / 12, rel=0.01)


def test_portal_under_load_by_hand():
    """A portal with clamped feet: corner moment q l2 / 12 x 2 / (2 + k), k = (Ib/l) / (Ic/h)."""
    f = portal(col=(0.3, 0.6))  # bends along x with 0.3
    ib, ic = CRACKED[0] * 0.23 * 0.45**3 / 12, CRACKED[1] * 0.6 * 0.3**3 / 12
    k = (ib / 5) / (ic / 3)
    beams, columns = f.down("D")
    want = 10 * 25 / 12 * 2 / (2 + k)
    assert beams[0][0, 0, 1] == pytest.approx(want, rel=0.02)  # shear softness left out by hand
    top, foot = columns[0][0, 0, 10], columns[0][0, 0, 4]
    assert abs(top) == pytest.approx(want, rel=0.03)
    assert foot == pytest.approx(top / 2, rel=0.03)


def test_push_on_a_portal_by_hand():
    """Sway of a portal with clamped feet: P h3 / 12 E Ic x (3 k + 2) / (6 k + 1) / 2,
    k = (Ib/l) / (Ic/h)."""
    f = portal(col=(0.3, 0.3))
    push = np.zeros((3, 1))
    push[0] = 100.0  # shared by two portals
    moved, beams, columns = f.sideways(push)
    ib, ic = CRACKED[0] * 0.23 * 0.45**3 / 12, CRACKED[1] * 0.3**4 / 12
    k = (ib / 5) / (ic / 3)
    want = 50 * 27 / (12 * E * ic) * (3 * k + 2) / (6 * k + 1)
    assert moved[0, 0] == pytest.approx(want, rel=0.03)
    assert moved[1, 0] == pytest.approx(0, abs=1e-9)
    assert columns[0][0, :, 6].sum() == pytest.approx(100)
    foot = 50 * 3 / 2 * (3 * k + 1) / (6 * k + 1)
    assert abs(columns[0][0, 0, 4]) == pytest.approx(foot, rel=0.03)


def test_everything_balances():
    """An uneven building: loads down and pushes come out at the feet, moments about z too."""
    rng = np.random.default_rng(3)
    at = np.array([[0, 0], [4, 0], [9, 0], [0, 5], [4, 5], [9, 5], [0, 8], [4, 8]], float)
    pairs = ((0, 1), (1, 2), (3, 4), (4, 5), (6, 7), (0, 3), (3, 6), (1, 4), (4, 7), (2, 5))
    floors, total = [], 0
    for n in range(4):
        load = rng.uniform(0, 3, (len(pairs), PARTS))
        point = rng.uniform(0, 20, len(at))
        total += load.sum() + point.sum()
        floors.append(Floor(3 + 0.2 * n, [Beam(a, b, 0.23, 0.4) for a, b in pairs],
                            [Column(j, 0.3, 0.3 + 0.05 * j) for j in range(len(at))], at,
                            {"D": load}, {"D": point}))
    f = Frame(floors, E)
    _, columns = f.down("D")
    assert columns[0][0, :, 2].sum() == pytest.approx(total)
    assert np.abs(columns[0][0, :, :2].sum(axis=0)).max() < 1e-6 * total
    push = rng.uniform(-50, 50, (12, 2))
    _, _, columns = f.sideways(push)
    feet = -columns[0][:, :, :6]
    assert feet[:, :, 0].sum(axis=1) == pytest.approx(push[0::3].sum(axis=0))
    assert feet[:, :, 1].sum(axis=1) == pytest.approx(push[1::3].sum(axis=0))
    off = at - f.at[0]
    turn = (feet[:, :, 1] * off[:, 0] - feet[:, :, 0] * off[:, 1] + feet[:, :, 5]).sum(axis=1)
    assert turn == pytest.approx(push[2::3].sum(axis=0))
    # Moves are mutual: what a push on one floor does to another, it gets back.
    soft = f.soft()
    assert np.abs(soft - soft.T).max() < 1e-9 * np.abs(soft).max()


def test_same_building_turned_round_has_the_same_forces():
    def build(turn):
        c, s = np.cos(turn), np.sin(turn)
        at = np.array([[0, 0], [4, 0], [0, 5], [4, 5]], float) @ np.array([[c, s], [-s, c]])
        load = np.linspace(1, 3, 4 * PARTS).reshape(4, PARTS)
        return Frame([Floor(3, [Beam(a, b, 0.23, 0.4) for a, b in ((0, 1), (2, 3), (0, 2), (1, 3))],
                            [Column(j, 0.4, 0.4) for j in range(4)], at, {"D": load})
                      for _ in range(2)], E).down("D")[0][1][0]

    assert build(0.0) == pytest.approx(build(0.6), abs=1e-6)


def test_a_beam_may_rest_on_beams(monkeypatch):
    """A joint without a column: the middle beam sits on two others. Without twist in those two
    its ends turn freely."""
    monkeypatch.setattr(frame, "twist", lambda b, d: 1e-9)
    at = np.array([[0, 0], [3, 0], [6, 0], [0, 4], [3, 4], [6, 4]], float)
    pairs = ((0, 1), (1, 2), (3, 4), (4, 5), (0, 3), (2, 5), (1, 4))
    load = np.zeros((7, PARTS))
    load[6] = 12 * 4 / PARTS
    f = Frame([Floor(3, [Beam(a, b, 0.23, 0.45) for a, b in pairs],
                     [Column(j, 0.3, 0.3) for j in (0, 2, 3, 5)], at, {"D": load})], E)
    beams, columns = f.down("D")
    assert columns[0][0, :, 2] == pytest.approx([12] * 4)
    sag, _ = along(beams[0][0, 6], load[6], 4.0)
    assert sag.max() == pytest.approx(12 * 16 / 8, rel=1e-3)


def test_a_floor_without_support_is_refused():
    at = np.array([[0, 0], [3, 0], [6, 0]], float)
    with pytest.raises(ValueError, match="no support"):
        Frame([Floor(3, [Beam(0, 1, 0.2, 0.4)], [Column(0, 0.3, 0.3)], at)], E)
