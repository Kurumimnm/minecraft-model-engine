"""Geometry, colour and format building blocks."""
import itertools

import numpy as np
import pytest
import shapes
from model_factory import config, fit, geometry as geo, mathx
from model_factory.bake import FACES, Atlas, face_quad, make_palette
from model_factory.errors import ConfigError
from scipy.spatial.transform import Rotation


def rotations(n=20):
    return Rotation.random(n, random_state=1).as_matrix()


def test_rotation_conversions_agree_with_scipy():
    for m in rotations():
        q = Rotation.from_matrix(m).as_quat()
        assert np.allclose(mathx.mat_to_quat(m), q * np.sign(q[3]))
        assert np.allclose(mathx.quat_to_mat(mathx.mat_to_quat(m)), m)
        e = mathx.euler_zyx_deg(m)
        assert np.allclose(e, Rotation.from_matrix(m).as_euler("ZYX", degrees=True)[::-1])
        assert np.allclose(mathx.mat_from_euler_zyx_deg(e), m)


@pytest.mark.parametrize("y", [90, -90])
def test_euler_gimbal_lock(y):
    m = mathx.mat_from_euler_zyx_deg([25, y, 40])
    assert np.allclose(mathx.mat_from_euler_zyx_deg(mathx.euler_zyx_deg(m)), m, atol=1e-7)


def test_near_identity_keeps_the_box():
    for r in rotations():
        n = mathx.near_identity(r)
        assert np.isclose(np.linalg.det(n), 1)
        assert np.allclose(np.sort(np.abs(r.T @ n).max(0)), 1)      # same axes, only renamed


def test_faces_point_outwards_and_uv_reads_upright():
    b = geo.Box(np.array([1.0, 2, 3]), np.array([1.0, 2, 3]), rotations(1)[0])
    for name, (n, _, u, v) in FACES.items():
        q = face_quad(b, name)
        normal = np.cross(q[1] - q[0], q[2] - q[0])
        assert np.allclose(normal / np.linalg.norm(normal), b.rot @ n)
        assert ((q.mean(0) - b.center) @ normal) > 0
        assert np.allclose(np.cross(u, v), -np.array(n))            # not mirrored


def test_atlas_does_not_overlap_and_extrudes_edges():
    rng = np.random.default_rng(0)
    a = Atlas(1, 512)
    for i in range(60):
        h, w = rng.integers(1, 24, 2)
        a.add(np.full((h, w, 4), (i + 1) / 100), np.zeros((h, w, 3)))
    img, _, rects = a.pack()
    for i, (x0, y0, x1, y1) in enumerate(rects):
        assert np.allclose(img[y0 - 1:y1 + 1, x0 - 1:x1 + 1], (i + 1) / 100)
    for p, q in itertools.combinations(rects, 2):
        assert p[2] < q[0] or q[2] < p[0] or p[3] < q[1] or q[3] < p[1]


def test_palette_keeps_rare_accent():
    rgb = np.vstack([np.tile([0.2, 0.2, 0.2], (5000, 1)), np.random.default_rng(0).uniform(0.15, 0.25, (500, 3)),
                     [[1, 0, 0]]])
    p = make_palette(rgb, 4, 0)
    assert len(p) <= 4 and (np.abs(p - [1, 0, 0]).sum(1) < 1e-6).any()


@pytest.mark.parametrize("make,volume", [
    (lambda: shapes.box((1, 2, 3)), 6.0),
    (lambda: shapes.sphere(0.5), None),
    (lambda: shapes.torus(), None),
    (lambda: shapes.plate_with_hole(), (2 * 1.5 - 0.75 * 0.5) * 0.125)])
def test_inside_grid_matches_volume(make, volume):
    v, f = make()
    comp, closed = geo.components(v, f)
    assert closed.all() and comp.max() == 0
    t = v[f]
    assert geo.signed_volume(t) > 0
    lo, hi = t.min((0, 1)), t.max((0, 1))
    dims = np.array([48, 48, 48])
    g = geo.solid_grid(t, lo, (hi - lo) / dims, dims)
    assert g.mean() * np.prod(hi - lo) == pytest.approx(volume or geo.signed_volume(t), rel=0.02)


def test_overlapping_shells_stay_solid():
    a, b = shapes.box((2, 2, 2)), shapes.box((1, 1, 1))
    t = np.vstack([a[0][a[1]], b[0][b[1]]])
    assert geo.solid_grid(t, np.array([-1.0] * 3), np.array([0.25] * 3), np.array([8] * 3)).all()


def test_open_and_flat_double_sided_meshes_are_not_solids():
    v, f, _ = shapes.sheet()
    assert not geo.components(v, f)[1].any()
    assert not geo.components(v, np.vstack([f, f[:, ::-1]]))[1].any()


def test_closest_point_on_triangle():
    rng = np.random.default_rng(3)
    tri, p = rng.normal(size=(200, 3, 3)), rng.normal(size=(200, 3)) * 2
    q, b = geo.closest_on_triangles(p, tri)
    assert np.allclose(np.einsum("ij,ijk->ik", b, tri), q) and (b > -1e-9).all()
    s = rng.dirichlet([1, 1, 1], 4000)
    d = np.linalg.norm(np.einsum("sb,nbk->nsk", s, tri) - p[:, None], axis=2).min(1)
    assert (np.linalg.norm(p - q, axis=1) <= d + 1e-9).all()


def test_volume_merge_covers_exactly_and_never_overlaps():
    rng = np.random.default_rng(5)
    occ = rng.random((9, 8, 7)) > 0.35
    for order in itertools.permutations(range(3)):
        count = np.zeros(occ.shape, int)
        for a, b in fit._merge(occ, None, None, order):
            count[tuple(slice(x, y) for x, y in zip(a, b))] += 1
        assert (count == occ).all()


def test_merge_respects_colour_tolerance():
    occ = np.ones((4, 2, 2), bool)
    lab = np.zeros((4, 2, 2, 3))
    lab[2:, ..., 0] = 60
    assert len(fit._merge(occ, lab, 40, (0, 1, 2))) == 2
    assert len(fit._merge(occ, lab, 80, (0, 1, 2))) == 1


@pytest.mark.parametrize("bad", [
    {"nope": 1}, {"defaults": {"resolution": 0}}, {"defaults": {"resolution": "x"}}, {"id": "Bad Id"},
    {"id": "a:../b"}, {"schemaVersion": 2}, {"mode": "magic"}, {"parts": [{"id": "a"}]},
    {"parts": [{"id": "a", "match": {"nodes": ["x"]}}] * 2}, {"parts": [{"id": "a", "match": {"what": 1}}]},
    {"texture": {"palette": ["red"]}}, {"input": {"up": "up"}}, []])
def test_config_rejects(bad):
    if bad == []:
        bad = ["a list"]
    with pytest.raises(ConfigError):
        config.parse(bad)


def test_meshes_are_only_kept_where_named():
    part = {"id": "a", "match": {"nodes": ["a"]}, "mesh": True}
    assert config.parse({"mode": "hybrid", "parts": [part]})["parts"][0]["mesh"]
    with pytest.raises(ConfigError, match="hybrid"):
        config.parse({"mode": "detailed_cuboid", "parts": [part]})
    with pytest.raises(ConfigError, match="name every part"):
        config.parse({"mode": "hybrid", "defaults": {"mesh": True}})
