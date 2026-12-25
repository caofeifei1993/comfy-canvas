import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace

from drama_export import dub_shot
from drama_finish import RATE


class DubShot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.engine = SimpleNamespace(assets=self.root, lock=threading.Lock(), records={})
        self.key = 'a'*64
        self.path = self.root / (self.key+'.wav')
        self.frames = b''.join(bytes([i, 0, i, 0])*RATE for i in range(1, 10))
        with wave.open(str(self.path), 'wb') as f:
            f.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
            f.writeframes(self.frames)

    def render(self, at, duration, **extra):
        cue = dict(audio=self.key, at=at, length=9)
        payload = dict(clips=[cue], keep=duration)
        payload.update(extra)
        result = dub_shot(self.engine, payload, self.root)
        with wave.open(str(result), 'rb') as f:
            return f.readframes(f.getnframes())

    def test_cross_cut_preserves_every_sample(self):
        first = self.render(0, 4)
        second = self.render(-4, 3)
        last = self.render(-7, 2)
        self.assertEqual(first+second+last, self.frames)
        self.assertEqual(self.render(.25, 2), bytes(RATE)+self.frames[:7*RATE])

    def test_reject_bad_source_overlap_and_bad_times(self):
        cue = dict(audio=self.key, at=0, length=9)
        for changes in (dict(clips=[]), dict(keep=True), dict(keep=16), dict(trim=-1),
                        dict(videoJob='../path'), dict(clips=[cue, cue]),
                        dict(clips=[dict(cue, audio='../path')]), dict(clips=[dict(cue, length=8)])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.render(0, 4, **changes)
        for at in [-10, 4, float('nan'), '0', True]:
            with self.assertRaises(ValueError):
                self.render(at, 4)
