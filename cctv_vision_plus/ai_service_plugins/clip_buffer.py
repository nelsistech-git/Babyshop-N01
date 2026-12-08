# -*- coding: utf-8 -*-
"""Pre/post-roll video clip for AI events - works without any recording server.

Keep one ClipBuffer per camera worker: call push(frame) for every frame you read (a few lines in the loop),
and when an event fires call  clip = buf.make_clip(post_seconds=8)  (blocks while collecting the post-roll, so run it in a
thread), then  OdooVision.push_event_clip(event_id, clip).

Needs ffmpeg on the AI-service host (H.264 so browsers can play it). No ffmpeg -> make_clip returns None.
"""
import base64
import collections
import shutil
import subprocess
import threading
import time


class ClipBuffer:
    def __init__(self, pre_seconds=8, fps=8, width=640, quality=70):
        self.pre, self.fps, self.width, self.quality = pre_seconds, fps, width, quality
        self.frames = collections.deque(maxlen=int(pre_seconds * fps) + int(30 * fps))   # pre-roll + room for post-roll
        self._last = 0.0
        self.lock = threading.Lock()

    def push(self, frame_bgr):
        """Cheap: throttles to `fps`, shrinks, JPEG-encodes."""
        now = time.time()
        if now - self._last < 1.0 / self.fps:
            return
        self._last = now
        import cv2
        h, w = frame_bgr.shape[:2]
        if w > self.width:
            frame_bgr = cv2.resize(frame_bgr, (self.width, int(h * self.width / w)))
        ok, buf = cv2.imencode('.jpg', frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if ok:
            with self.lock:
                self.frames.append((now, buf.tobytes()))

    def make_clip(self, post_seconds=8, event_time=None):
        """Returns base64 MP4 (pre-roll + post-roll around event_time) or None."""
        if not shutil.which('ffmpeg'):
            return None
        t0 = event_time or time.time()
        time.sleep(max(0.0, t0 + post_seconds - time.time()))
        with self.lock:
            chosen = [jpg for ts, jpg in self.frames if t0 - self.pre <= ts <= t0 + post_seconds]
        if len(chosen) < 2:
            return None
        proc = subprocess.Popen(
            ['ffmpeg', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', str(self.fps), '-vcodec', 'mjpeg', '-i', '-',
             '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
             '-movflags', 'frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', '-'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(b''.join(chosen), timeout=60)
        if proc.returncode != 0 or len(out) < 1024:
            return None
        return base64.b64encode(out).decode()
