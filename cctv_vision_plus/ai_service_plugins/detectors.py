# -*- coding: utf-8 -*-
"""Detectors. A detector returns [(label, (x, y, w, h), confidence)] for one frame; label is 'human' or 'vehicle'."""


class MotionDetector:
    """Moving-object detector (OpenCV background subtraction, no model file). Good for tests and as a cheap trigger;
    it cannot tell a person from a car by itself (set `label_by_size` to guess from the box shape) and a person who
    stands still slowly fades into the background - use YoloDetector for real person / vehicle detection."""

    def __init__(self, min_area=600, history=900, learning_rate=0.002, vehicle_min_w=0, label_by_size=True):
        import cv2
        self.cv2 = cv2
        self.bg = cv2.createBackgroundSubtractorMOG2(history=history, varThreshold=30, detectShadows=False)
        self.min_area, self.lr, self.label_by_size = min_area, learning_rate, label_by_size

    def detect(self, frame):
        cv2 = self.cv2
        mask = self.bg.apply(frame, learningRate=self.lr)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
        mask = cv2.dilate(mask, None, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cnts:
            if cv2.contourArea(c) < self.min_area:
                continue
            x, y, w, h = cv2.boundingRect(c)
            label = 'human' if (not self.label_by_size or h >= 1.2 * w) else 'vehicle'
            out.append((label, (x, y, w, h), 80.0))
        return out


class YoloDetector:
    """Ultralytics YOLO (pip install ultralytics; weights such as yolov8n.pt). NOT tested here (no GPU / torch in the
    test machine): check the class ids against your model."""
    PERSON = {0}
    VEHICLE = {2, 3, 5, 7}        # COCO: car, motorcycle, bus, truck

    def __init__(self, weights='yolov8n.pt', conf=0.35):
        from ultralytics import YOLO
        self.model, self.conf = YOLO(weights), conf

    def detect(self, frame):
        out = []
        for r in self.model.predict(frame, conf=self.conf, verbose=False):
            for b in r.boxes:
                cls = int(b.cls[0])
                if cls in self.PERSON or cls in self.VEHICLE:
                    x1, y1, x2, y2 = [float(v) for v in b.xyxy[0]]
                    out.append(('human' if cls in self.PERSON else 'vehicle', (int(x1), int(y1), int(x2 - x1), int(y2 - y1)),
                                float(b.conf[0]) * 100))
        return out


def make(name, **kw):
    return {'motion': MotionDetector, 'yolo': YoloDetector}[name](**kw)
