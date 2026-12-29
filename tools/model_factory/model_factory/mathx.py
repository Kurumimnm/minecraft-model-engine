"""Rotation helpers. Matrices are column-vector (p' = R @ p), quaternions are [x, y, z, w]."""
import numpy as np


def quat_to_mat(q):
    x, y, z, w = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def mat_to_quat(m):
    m = np.asarray(m, float)
    k = np.array([
        [m[0, 0] - m[1, 1] - m[2, 2], 0, 0, 0],
        [m[1, 0] + m[0, 1], m[1, 1] - m[0, 0] - m[2, 2], 0, 0],
        [m[2, 0] + m[0, 2], m[2, 1] + m[1, 2], m[2, 2] - m[0, 0] - m[1, 1], 0],
        [m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1], m[0, 0] + m[1, 1] + m[2, 2]]]) / 3
    w, v = np.linalg.eigh(k)            # reads the lower triangle
    q = v[:, -1]
    if q[3] < 0 or (q[3] == 0 and q[np.flatnonzero(q)[0]] < 0):
        q = -q
    return q / np.linalg.norm(q)


def euler_zyx_deg(m):
    """Angles (x, y, z) in degrees with m = Rz @ Ry @ Rx, the order Blockbench uses."""
    sy = -m[2, 0]
    if abs(sy) < 1 - 1e-9:
        x, y, z = np.arctan2(m[2, 1], m[2, 2]), np.arcsin(sy), np.arctan2(m[1, 0], m[0, 0])
    else:                               # gimbal lock: put the whole turn into x
        y, z = np.copysign(np.pi / 2, sy), 0.0
        x = np.arctan2(-m[1, 2], m[1, 1])
    return np.degrees([x, y, z])


def mat_from_euler_zyx_deg(e):
    x, y, z = np.radians(e)
    cx, sx, cy, sy, cz, sz = np.cos(x), np.sin(x), np.cos(y), np.sin(y), np.cos(z), np.sin(z)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rz @ ry @ rx


def axis_angle(axis, rad):
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    s = np.sin(rad / 2)
    return quat_to_mat([*(a * s), np.cos(rad / 2)])


def near_identity(r):
    """Relabel/flip the axes of frame r (columns) so the box is the same but the rotation is smallest."""
    import itertools
    best, best_t = None, -9
    for p in itertools.permutations(range(3)):
        c = r[:, p]
        s = np.where(np.diag(c) < 0, -1.0, 1.0)
        c = c * s
        if np.linalg.det(c) < 0:        # flip the axis that costs the least
            c = c.copy()
            c[:, np.argmin(np.diag(c))] *= -1
        t = np.trace(c)
        if t > best_t + 1e-9:
            best, best_t = c, t
    return best


def srgb_to_lab(rgb):
    """rgb: (..., 3) floats 0..1 (sRGB) -> CIE Lab (D65)."""
    rgb = np.clip(np.asarray(rgb, float), 0, 1)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def srgb_to_linear(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, float), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)
