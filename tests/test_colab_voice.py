"""Offline checks for a preview. No session, model or GPU required."""
import io
import shutil
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import colab_voice as voice


def wav(seconds):
    data = io.BytesIO()
    with wave.open(data, 'wb') as dst:
        dst.setparams((1, 2, 22050, 0, "NONE", ""))
        dst.writeframes(b'\x00\x10' * int(seconds * 22050))
    return data.getvalue()


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.assets = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = '1' * 64
        (self.assets / (self.key+'.wav')).write_bytes(wav(3))
        self.data = dict(reference=self.key, text="你好。", length=2, emotion="平静", intensity=.45)

    def test_invalid_request(self):
        for field, value in [('reference', '../bad'), ('emotion', 'test'), ('text', '  '),
                             ('intensity', float('nan')), ('length', True), ('length', 0)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                voice.request({**self.data,field:value}, self.assets)

    def test_kernel_uses_only_internal_keys(self):
        script = voice.kernel_code('frame_'+'a'*24, 'voice_'+'0'*32, True)
        compile(script, '<voice>', 'exec')
        self.assertNotIn(self.data['text'], script)
        self.assertIn('--drive', script)
        self.assertNotIn('--drive', voice.kernel_code('frame_'+'a'*24, 'voice_'+'0'*32, False))

    def test_active_job_or_disconnected(self):
        scheduler = SimpleNamespace(lock=threading.RLock(), check_gpu_idle=lambda:None,
                                    busy=lambda:True, closing=False, remote=None,
                                    transfers=SimpleNamespace(status={'state':'idle'}), gpu_operation=None)
        engine = SimpleNamespace(assets=self.assets, scheduler=scheduler)
        with patch.object(voice, 'request', return_value=(b'',{})), patch.object(voice.colab_control, 'lease', return_value=None):
            with self.assertRaisesRegex(ValueError, '队列'):
                voice.record(engine, self.data)
            scheduler.busy = lambda:False
            with self.assertRaisesRegex(ValueError, '连接'):
                voice.record(engine, self.data)
        self.assertIsNone(scheduler.gpu_operation)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg and ffprobe required')
    def test_normalized_clip_and_duration(self):
        ref, params = voice.request(self.data, self.assets)
        self.assertEqual(params['text'], '你好。')
        self.assertNotIn('reference', params)
        ready = voice.preview(self.assets, ref, 3.5)
        with wave.open(str(self.assets/(ready['id']+'.wav'))) as src:
            self.assertEqual((src.getnchannels(),src.getframerate()),(2,32000))
            self.assertEqual(src.getnframes(), 96000)
        self.assertGreater(voice.preview(self.assets, ref, 1)['duration'], 1)
        with self.assertRaisesRegex(ValueError, '拆句'):
            voice.preview(self.assets, wav(16), 17)

    def test_qwen3tts_requests_and_runtime(self):
        import json, zipfile
        import colab_deploy
        from h3 import qwen3_runtime

        ref, params = voice.request(
            dict(engine='qwen3tts', speaker='vivian', text='青瓦巷到了。', length=2.5,
                 emotion='开心', intensity=.85, instruct='温柔轻快'),
            self.assets,
        )
        self.assertIsNone(ref)
        self.assertEqual(params['engine'], 'qwen3tts')
        self.assertEqual(params['speaker'], 'vivian')
        self.assertEqual(params['instruct'], '温柔轻快')

        for bad in (dict(speaker='bad_spk'), dict(speaker='', reference=None), dict(speaker='vivian', instruct='a'*301)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                voice.request(dict(engine='qwen3tts', text='你好。', length=2, **bad), self.assets)

        clone_ref, clone_params = voice.request(
            dict(engine='qwen3tts', speaker='', reference=self.key, text='借过一下。', length=2),
            self.assets,
        )
        self.assertTrue(clone_ref.startswith(b'RIFF'))
        self.assertEqual(clone_params['speaker'], '')

        qscript = voice.kernel_code('frame_' + 'a'*24, 'voice_' + '0'*32, True, 'qwen3tts')
        compile(qscript, '<qwen_voice>', 'exec')
        self.assertIn('h3.qwen3_runtime', qscript)
        self.assertIn('speakerAudio', qscript)
        self.assertNotIn('青瓦巷', qscript)

        self.assertIn('情绪浓烈地', qwen3_runtime.build_instruct('开心', .85, '笑意'))
        self.assertEqual(qwen3_runtime.build_instruct('自然', .55), '')
        self.assertEqual(qwen3_runtime.detect_language('青瓦巷'), 'Chinese')
        self.assertEqual(qwen3_runtime.detect_language('Hello world'), 'Auto')

        manifest = json.loads(qwen3_runtime.MANIFEST.read_text())
        self.assertEqual(len(manifest), 33)
        for row in manifest.values():
            self.assertRegex(row['sha256'], '^[a-f0-9]{64}$')
            self.assertRegex(row['revision'], '^[a-f0-9]{40}$')
            self.assertGreater(row['size'], 0)

        bundle = self.assets / 'bundle.zip'
        colab_deploy.bundle(bundle)
        with zipfile.ZipFile(bundle) as zf:
            names = set(zf.namelist())
            self.assertIn('h3/qwen3_runtime.py', names)
            self.assertIn('h3/qwen3tts.json', names)
