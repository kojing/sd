"""build_sd.py と同じ考え方を numpy で近似したプレビュー（SDなしで見た目を確認する用）
  python preview_numpy.py [seed]  → preview.png を出力
"""
import sys, random
import numpy as np
from scipy import ndimage as ndi
from PIL import Image

N = 1024
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 3
random.seed(SEED)
rng = np.random.default_rng(SEED)
yy, xx = np.mgrid[0:N, 0:N] / N - 0.5


def noise(scale, seed):
    r = np.random.default_rng(seed).random((N, N))
    f = ndi.gaussian_filter(r, N / scale / 2.5, mode="wrap")
    return (f - f.min()) / (f.max() - f.min())


def sample(img, dx, dy):
    ys, xs = np.mgrid[0:N, 0:N].astype(float)
    return ndi.map_coordinates(img, [ys + dy, xs + dx], order=1, mode="nearest")


def fold_layer(cx, cy, ang, length, width, amp):
    u = (xx - cx) * np.cos(ang) + (yy - cy) * np.sin(ang)   # 線に沿う方向
    v = -(xx - cx) * np.sin(ang) + (yy - cy) * np.cos(ang)  # 線を横切る方向
    tent = np.exp(-np.abs(v) / width)                         # 中心が鋭く、外へなめらかに消える
    env = np.exp(-(u / length) ** 2 * 2)                    # 端に向かって消える
    return amp * tent * env


def make_height(n_main=4, n_sub=14, n_micro=70):
    h = np.zeros((N, N))
    # 主役の折れ：長い・幅広・強い
    for i in range(n_main):
        h += fold_layer(random.uniform(-0.3, 0.3), random.uniform(-0.25, 0.25),
                        random.uniform(0, np.pi), random.uniform(0.35, 0.7),
                        random.uniform(0.02, 0.045),
                        random.choice([1, 1, -1]) * random.uniform(0.5, 1.0))
    # 枝分かれ的な短い折れ：主役より細く短く弱い
    for i in range(n_sub):
        h += fold_layer(random.uniform(-0.45, 0.45), random.uniform(-0.35, 0.35),
                        random.uniform(0, np.pi), random.uniform(0.08, 0.2),
                        random.uniform(0.008, 0.02),
                        random.choice([1, -1]) * random.uniform(0.2, 0.45))
    # 細かいシワ（全体に散らす）
    for i in range(n_micro):
        h += fold_layer(random.uniform(-0.5, 0.5), random.uniform(-0.5, 0.5),
                        random.uniform(0, np.pi), random.uniform(0.02, 0.07),
                        random.uniform(0.003, 0.007),
                        random.choice([1, -1]) * random.uniform(0.06, 0.18))
    # 高周波の揺らぎでギザギザに
    j1 = noise(18, SEED + 50) - 0.5
    j2 = noise(18, SEED + 60) - 0.5
    h = sample(h, j1 * N * 0.012, j2 * N * 0.012)
    # 線を自然に曲げる
    w1 = noise(2.5, SEED + 10) - 0.5
    w2 = noise(2.5, SEED + 20) - 0.5
    h = sample(h, w1 * N * 0.08, w2 * N * 0.08)
    # 柔らかい膨らみ
    h += (noise(2, SEED + 30) - 0.5) * 0.5
    h += (noise(6, SEED + 40) - 0.5) * 0.12
    return h


def shade(h, strength=1.6, grain=0.004):
    hh = h + rng.normal(0, 1, h.shape) * grain            # 紙の微細なザラつき
    hh = ndi.gaussian_filter(hh, 0.6)
    gy, gx = np.gradient(hh * N / 100 * strength)
    n = np.dstack([-gx, gy, np.ones_like(h)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    L = np.array([-0.5, 0.55, 0.67]); L /= np.linalg.norm(L)
    d = np.clip(n @ L, 0, 1) / L[2]
    spec = np.clip(n @ (L + [0, 0, 1]) / np.linalg.norm(L + [0, 0, 1]), 0, 1) ** 40
    return d, spec, n


h = make_height()
d, spec, n = shade(h)
base = np.array([0.91, 0.83, 0.24])
col = base[None, None] * (0.45 + 0.55 * d[..., None]) + spec[..., None] * 0.12
col = np.clip(col, 0, 1)

sq = ((np.abs(xx) < 0.46) & (np.abs(yy) < 0.31)).astype(float)
mask = np.clip((ndi.gaussian_filter(sq, 6) - 0.5) * 12 + 0.5, 0, 1)
comp = np.ones((N, N, 3)) * (1 - mask[..., None]) + col * mask[..., None]

hn=(h-h.min())/(h.max()-h.min())
panels = [comp, np.dstack([hn] * 3), n * 0.5 + 0.5]
out = np.concatenate([(p * 255).astype(np.uint8) for p in panels], axis=1)
import os
here = os.path.dirname(os.path.abspath(__file__))
Image.fromarray(out).resize((N * 3 // 2, N // 2), Image.LANCZOS).save(os.path.join(here, "preview.png"))
