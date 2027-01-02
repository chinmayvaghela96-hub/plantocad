"""Sections of concrete against the worked examples of SP 16, the handbook to IS 456."""

import math

import numpy as np
import pytest

from plan2cad.structure import concrete as c


def test_limits_of_the_code():
    assert [round(c.deepest(f), 2) for f in (250, 415, 500)] == [0.53, 0.48, 0.46]  # 38.1
    # SP 16 table C: 0.149, 0.138 and 0.133 fck b d2.
    assert [c.limit(1, 1, 1, f) for f in (250, 415, 500)] == pytest.approx([.149, .138, .133],
                                                                            abs=6e-4)


def test_example_1_beam_with_steel_on_one_side():
    ast, asc = c.flexure(170e6, 300, 562.5, 15, 415)
    assert 100 * ast / (300 * 562.5) == pytest.approx(0.594, abs=0.006)  # table 1, and 0.6 by chart
    assert asc == 0
    assert c.holds(ast, 0, 300, 562.5, 15, 415) == pytest.approx(170e6, rel=5e-3)


def test_example_2_slab():
    ast, _ = c.flexure(9.6e6, 1000, 80, 15, 415)
    assert 100 * ast / 80000 == pytest.approx(0.475, abs=0.006)


def test_example_3_beam_with_steel_on_both_sides():
    ast, asc = c.flexure(320e6, 300, 562.5, 15, 415, 56.25)  # d'/d = 0.1, table 49
    assert 100 * ast / 168750 == pytest.approx(1.117, abs=0.006)
    assert 100 * asc / 168750 == pytest.approx(0.418, abs=0.006)
    assert c.holds(ast, asc, 300, 562.5, 15, 415, 56.25) == pytest.approx(320e6, rel=0.01)


def test_example_10_shear():
    """M15 is not offered here, so the figure of the concrete is put in by hand."""
    left = 180e3 - 0.55 * 300 * 562.5
    assert left == pytest.approx(87.2e3, abs=100)
    got = c.stirrups(left, 300, 562.5, 0.8, 20, 250, 8, alone=False)
    assert 140 <= got < 145  # 8 mm at 140
    assert c.stirrups(500e3, 300, 562.5, 0.8, 20, 250) is None  # 2.96 is over 2.8 N/sq mm


def test_shear_of_the_concrete_follows_its_formula():
    """SP 16, 4.1: table 19 was made from 0.85 sqrt(0.8 fck) (sqrt(1 + 5 b) - 1) / 6 b."""
    for fck in c.GRADES:
        for pt in (0.25, 0.5, 1.0, 1.6, 2.0):
            b = max(1.0, 0.8 * fck / (6.89 * pt))
            want = 0.85 * math.sqrt(0.8 * fck) * (math.sqrt(1 + 5 * b) - 1) / (6 * b)
            assert c.bare_shear(pt, fck) == pytest.approx(want, abs=0.012), (fck, pt)


def test_example_6_column():
    """45 x 45 cm, 2500 kN and 200 kN m, M25: 2.5% on four sides by chart 45 (d'/D = 0.15)."""
    def four_sides(percent, edge=0.15 * 450):
        a = percent / 100 * 450 * 450 / 20  # twenty bars, as the charts do
        at = np.linspace(edge, 450 - edge, 6)
        return tuple((float(y), (6 if n in (0, 5) else 2) * a) for n, y in enumerate(at))

    got = c.bends(2500e3, 450, 450, four_sides(2.5), 25, 415)
    assert got == pytest.approx(200e6, rel=0.05)
    two = ((0.15 * 450, 2278.0), (0.85 * 450, 2278.0))  # 2.25% on two sides, chart 33
    assert c.bends(2500e3, 450, 450, two, 25, 415) == pytest.approx(200e6, rel=0.05)


def test_column_without_moment():
    """0.45 fck Ac + 0.75 fy As is its top, and 39.3 with its small eccentricity lies below."""
    cage = c.Cage(300, 450, 3, 3, 16)
    p = c.curve(300, 450, cage.over_h, 25, 415)[0]
    assert p.max() == pytest.approx(c.squash(300, 450, cage.area, 25, 415), rel=0.02)
    short = 0.4 * 25 * (300 * 450 - cage.area) + 0.67 * 415 * cage.area
    e = 0.05 * 450
    assert c.bends(short, 300, 450, cage.over_h, 25, 415) == pytest.approx(short * e, rel=0.25)
    assert c.bends(1.2 * p.max(), 300, 450, cage.over_h, 25, 415) == 0


def test_column_without_load_is_a_beam():
    rows = ((50.0, 400.0), (450.0, 1200.0))
    got = float(c.bends(0.0, 300, 500, rows, 25, 500))
    assert got == pytest.approx(c.holds(1200, 400, 300, 450, 25, 500, 50), rel=0.02)


def test_moments_about_two_axes():
    cage = c.Cage(400, 400, 3, 3, 20)
    one = float(c.bends(800e3, 400, 400, cage.over_h, 25, 500))
    assert c.used(800e3, one, 0, 400, 400, cage, 25, 500) == pytest.approx(1)
    both = c.used(800e3, 0.5 * one, 0.5 * one, 400, 400, cage, 25, 500)
    n = 800e3 / c.squash(400, 400, cage.area, 25, 500)
    assert both == pytest.approx(2 * 0.5 ** (1 + (n - 0.2) / 0.6))


def test_cages():
    for b, h in ((300, 300), (300, 450), (400, 600), (600, 600)):
        found = c.cages(b, h)
        assert found and all(0.008 <= x.area / (b * h) <= 0.04 for x in found)
        assert [x.area for x in found] == sorted(x.area for x in found)
        for x in found:
            assert sum(a for _, a in x.over_h) == pytest.approx(x.area)
            assert sum(a for _, a in x.over_b) == pytest.approx(x.area)


def test_slab_figures():
    assert c.panel(1.0, 2, 2) == (0.032, 0.024, 0.032, 0.024)
    assert c.panel(1.25, 1, 1)[0] == pytest.approx(0.0625)
    assert c.panel(3.0, 0, 0)[1] == 0.107
    # More edges that go on never make the middle worse.
    for r in c.RATIO:
        assert c.panel(r, 2, 2)[1] < c.panel(r, 1, 1)[1] < c.panel(r, 0, 0)[1]


def test_deflection_factor():
    """Fig. 4: about 1.0 at 1.4% and fs 240, and never above 2."""
    assert c.slender(1.4, 240) == pytest.approx(0.91, abs=0.1)
    assert c.slender(0.5, 240) == pytest.approx(1.2, abs=0.05)
    assert c.slender(0.1, 120) == 2


def test_footing_by_hand():
    d, ast = c.footing(1500e3, 2500, 400, 400, 25, 500)
    q = 1500e3 / 2500**2
    punch = 1500e3 - q * (400 + d) ** 2
    assert punch <= 1.25 * 4 * (400 + d) * d * 1.0001
    m = q * 1050**2 / 2 * 1000
    assert c.holds(ast, 0, 1000, d, 25, 500) >= 0.995 * m
    smaller = d - 10
    short = (1500e3 - q * (400 + smaller) ** 2 > 1.25 * 4 * (400 + smaller) * smaller
             or q * (1050 - smaller) > c.bare_shear(
                 100 * max(c.flexure(m / 1000, 1, smaller, 25, 500)[0],
                           0.0012 * (smaller + 60)) / smaller, 25) * smaller)
    assert short
