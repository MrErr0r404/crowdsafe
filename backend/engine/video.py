"""Counts people in a recorded video and turns the counts into CrowdState. No frame is ever stored."""
from __future__ import annotations

from collections import deque
from typing import Callable, Iterator

import cv2
import numpy as np

from .config import CONFIG, PERSON_MODEL
from .models import CrowdState, Thresholds, Venue, VideoArea, ZoneState
from .predict.forecast import Predictor
from .risk.risk import RiskEngine

CFG = CONFIG["video"]
SIZE = 640  # the model's fixed input


class Detector:
    """YOLOX-S, people only. Looks at the whole frame and at four overlapping enlarged parts, so small people count too."""

    def __init__(self):
        self.net = cv2.dnn.readNetFromONNX(str(PERSON_MODEL))
        cells, strides = [], []
        for s in (8, 16, 32):
            y, x = np.mgrid[:SIZE // s, :SIZE // s]
            cells.append(np.stack([x, y], -1).reshape(-1, 2))
            strides.append(np.full((x.size, 1), s))
        self.cells, self.strides = np.concatenate(cells), np.concatenate(strides)

    def _part(self, img, x0=0, y0=0):
        h, w = img.shape[:2]
        r = min(SIZE / h, SIZE / w)
        small = cv2.resize(img, (max(round(w * r), 1), max(round(h * r), 1)))
        pad = np.full((SIZE, SIZE, 3), 114, np.uint8)
        pad[:small.shape[0], :small.shape[1]] = small
        self.net.setInput(cv2.dnn.blobFromImage(pad))
        o = self.net.forward().reshape(-1, 85)
        score = o[:, 4] * o[:, 5]  # class 0 is "person"
        keep = score > CFG["minScore"]
        wh = np.exp(o[keep, 2:4]) * self.strides[keep] / r
        return np.hstack([(o[keep, :2] + self.cells[keep]) * self.strides[keep] / r - wh / 2 + (x0, y0), wh]), score[keep]

    def boxes(self, img) -> np.ndarray:
        """Left, top, width and height of each person, in pixels: float[n, 4]."""
        h, w = img.shape[:2]
        tw, th = int(w * 0.625), int(h * 0.625)
        parts = [self._part(img)]
        for x in (0, w - tw):
            for y in (0, h - th):
                b, s = self._part(img[y:y + th, x:x + tw], x, y)
                # Someone cut in half by an inner edge is whole in another part. Keeping both would count them twice.
                whole = (b[:, 0] >= x + 4) if x else (b[:, 0] + b[:, 2] <= tw - 4)
                whole &= (b[:, 1] >= y + 4) if y else (b[:, 1] + b[:, 3] <= th - 4)
                parts.append((b[whole], s[whole]))
        box, score = (np.concatenate(p) for p in zip(*parts, strict=True))
        keep = np.array(cv2.dnn.NMSBoxes(box.tolist(), score.astype(float).tolist(), CFG["minScore"], CFG["overlap"]), int)
        return box[keep.reshape(-1)]

    def __call__(self, img) -> np.ndarray:
        """Where each person's feet are, in pixels: float[n, 2]."""
        b = self.boxes(img)
        return np.stack([b[:, 0] + b[:, 2] / 2, b[:, 1] + b[:, 3]], 1)


def floor_map(area: VideoArea) -> np.ndarray:
    """Perspective transform from the picture (0 to 1 on both axes) to metres on the marked floor."""
    w, d = area.sideAM, area.sideBM
    return cv2.getPerspectiveTransform(np.float32(area.corners), np.float32([(0, 0), (w, 0), (w, d), (0, d)]))


def to_floor(m: np.ndarray, pts: np.ndarray, ref) -> np.ndarray:
    """Points above the horizon have no place on the floor and become infinite. ref: any corner of the area."""
    p = np.c_[pts, np.ones(len(pts))] @ m.T
    front = p[:, 2] * (m[2] @ (*ref, 1.0)) > 0
    out = np.full((len(pts), 2), np.inf)
    out[front] = p[front, :2] / p[front, 2:]
    return out


def measure(floor: np.ndarray, area: VideoArea) -> tuple[int, float, float]:
    """People in the area, P95 of the density each one feels, and the density at least 10 of them feel."""
    inside = (floor >= 0).all(1) & (floor <= (area.sideAM, area.sideBM)).all(1)
    if not inside.any():
        return 0, 0.0, 0.0
    # People just outside the lines still crowd the ones inside.
    near = floor[np.isfinite(floor).all(1)]
    rho = (np.linalg.norm(floor[inside][:, None] - near[None], axis=2) <= 1).sum(1) / np.pi
    p95, least = float(np.percentile(rho, 95)), CONFIG["risk"]["hotspotMinPeople"]
    return len(rho), p95, max(p95, float(np.sort(rho)[-least])) if len(rho) >= least else p95


def usable(img) -> bool:
    """False when the picture is black, white or one flat colour, for example a covered lens."""
    return float(img.std()) >= CFG["minContrast"]


def sample(path: str) -> Iterator[tuple[float, float, np.ndarray]]:
    """One frame per second as (seconds, share of the video done, image)."""
    cap = cv2.VideoCapture(path)
    try:
        fps, total = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        n, due = 0, 0.0
        while cap.grab():
            ms = cap.get(cv2.CAP_PROP_POS_MSEC)  # right even when a phone varies its frame rate
            t = ms / 1000 if ms > 0 or not n else n / (fps if fps > 0 else 30)
            n += 1
            if t < due:
                continue
            if t > CFG["maxSec"]:
                return
            ok, img = cap.retrieve()
            if ok:
                yield t, min(n / total, 1.0) if total > 0 else 0.0, img
                due = max(due + 1, t)
    finally:
        cap.release()


def count(path: str, venue: Venue, areas: list[VideoArea], thresholds: Thresholds,
          detect: Callable[[np.ndarray], np.ndarray] | None = None) -> Iterator[dict]:
    """Yields one result per second of video."""
    detect = detect or Detector()
    maps = [floor_map(a) for a in areas]
    recent = [deque(maxlen=CFG["smoothSamples"]) for _ in areas]
    risk, predict = RiskEngine(venue, thresholds, {}), Predictor({}, {})
    for t, done, img in sample(path):
        ok = usable(img)
        size = (img.shape[1], img.shape[0])
        pts = detect(img) / size if ok else np.empty((0, 2))
        zones = []
        for a, m, last in zip(areas, maps, recent, strict=True):
            if not ok:
                last.clear()
            else:
                last.append(measure(to_floor(m, pts, a.corners[0]), a))
            # The median of a few seconds: one missed or doubled person cannot raise an alert.
            n, p95, local = np.median(last, axis=0) if last else (0, 0, 0)
            # Speed and flow in and out are not measured. They stay 0, so they add nothing to the risk score.
            zones.append(ZoneState(zoneId=a.zoneId, count=round(n), densityAvg=round(n / (a.sideAM * a.sideBM), 3),
                                   densityP95=round(p95, 3), densityLocal=round(local, 3), avgSpeed=0, inflowPerMin=0,
                                   outflowPerMin=0, confidence=CFG["confidence"] if ok else 0,
                                   notMeasured=["speed", "flow", "queue"]))
        state = CrowdState(runId="video", simTimeMs=round(t * 1000), source="video", zones=zones,
                           remaining=sum(z.count for z in zones))
        bands = risk.bands(state)
        fc = predict.update(state, bands)
        yield dict(t=round(t, 1), done=done, people=np.round(pts, 4).tolist(), zones=[
            dict(zoneId=z.zoneId, count=last[-1][0] if ok else None, density=z.densityLocal if ok else None, level=r.level, reasons=[x.text for x in r.reasons],
                 timeToRedSec=r.timeToRedSec if r.level != "unknown" else None)
            for z, r, last in zip(zones, risk.update(state, bands, fc), recent, strict=True)])
