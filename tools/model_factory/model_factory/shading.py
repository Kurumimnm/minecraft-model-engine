"""Colour lookup on the prototype."""
import numpy as np

from .mathx import linear_to_srgb, srgb_to_linear


def _tex(t, uv):
    h, w = t.shape[:2]
    x = np.floor((uv[:, 0] % 1.0) * w).astype(int).clip(0, w - 1)
    y = np.floor((uv[:, 1] % 1.0) * h).astype(int).clip(0, h - 1)
    return t[y, x] / 255.0


def _tint(a, b):
    """Product of two sRGB colours, multiplied as light. White leaves the other one untouched, bit for bit."""
    out = linear_to_srgb(srgb_to_linear(a) * srgb_to_linear(b))
    return np.where((b > 1 - 1e-6).all(-1, keepdims=True), a, np.where((a > 1 - 1e-6).all(-1, keepdims=True), b, out))


def sample(mesh, face, bary):
    """(rgba, emissive rgb) in sRGB 0..1 at barycentric points of the given faces. Nearest texel."""
    uv = np.einsum("ij,ijk->ik", bary, mesh.uvs[face])
    rgba = np.einsum("ij,ijk->ik", bary, mesh.colors[face])
    glow = np.zeros((len(face), 3))
    mats = mesh.face_material[face]
    for m in np.unique(mats):
        s = mats == m
        mat = mesh.materials[m]
        c = rgba[s]
        layers = [np.broadcast_to(mat.color, c.shape)]
        if mat.texture is not None:
            layers.append(_tex(mat.texture, uv[s]))
        for l in layers:
            c = np.c_[_tint(l[:, :3], c[:, :3]), c[:, 3] * l[:, 3]]
        rgba[s] = c
        if mat.alpha_mode == "opaque":
            rgba[s, 3] = 1
        elif mat.alpha_mode == "cutout":
            rgba[s, 3] = rgba[s, 3] >= mat.cutoff
        if mat.emissive is not None:
            glow[s] = mat.emissive if mat.emissive_texture is None else \
                _tint(_tex(mat.emissive_texture, uv[s])[:, :3], np.broadcast_to(mat.emissive, (int(s.sum()), 3)))
    return np.clip(rgba, 0, 1), np.clip(glow, 0, 1)
