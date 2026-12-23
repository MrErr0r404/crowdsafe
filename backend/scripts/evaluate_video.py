"""Scores the person counter on the Mall dataset (2,000 labelled frames, research use only, not included here).

Get mall_dataset.zip from https://personal.ie.cuhk.edu.hk/~ccloy/downloads_mall_dataset.html, unzip it, then run
    python backend/scripts/evaluate_video.py <folder with frames/ and mall_gt.mat>
Settings were chosen on frames 1 to 800, so only later frames are scored. Frames 1200 to 1259 are left out:
double counting was noticed on them and then fixed.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from scipy.optimize import linear_sum_assignment  # noqa: E402
from scipy.io import loadmat  # noqa: E402

from engine.video import Detector  # noqa: E402

folder, frames = Path(sys.argv[1]), np.arange(806, 2001, 10)
frames = frames[(frames < 1200) | (frames >= 1260)]
labels = loadmat(folder / "mall_gt.mat")["frame"]
heads = [labels[0, f - 1]["loc"][0, 0] for f in frames]
truth, found, right = np.array([len(h) for h in heads]), [], 0
detect = Detector()
for f, h in zip(frames, heads, strict=True):
    b = detect.boxes(cv2.imread(str(folder / f"frames/seq_{f:06d}.jpg")))
    top = np.c_[b[:, 0] + b[:, 2] / 2, b[:, 1] + b[:, 3] * .08]
    # Right if a labelled head is within 0.6 box widths of the top of the box. Each head counts once.
    d = np.minimum(np.linalg.norm(top[:, None] - h[None], axis=2) / np.maximum(b[:, 2], 8)[:, None], 5)
    right += (d[linear_sum_assignment(d)] < .6).sum()
    found.append(len(b))
found = np.array(found)
print("| People really there | Frames | Average error | Average over or under |\n|---|---|---|---|")
for lo, hi in ((0, 25), (25, 35), (35, 99), (0, 99)):
    k = (truth >= lo) & (truth < hi)
    e = found[k] - truth[k]
    print(f"| {truth[k].min()} to {truth[k].max()} | {k.sum()} | {abs(e).mean():.1f} people ({abs(e).sum() / truth[k].sum():.0%}) | {e.mean():+.1f} |")
print(f"\n{right / found.sum():.0%} of the people it marked were real and in the right place. It found {right / truth.sum():.0%} of the people there.")
