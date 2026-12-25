import unittest
from pathlib import Path

import drama_finish
import ltx_video
from engine import make_job


class ShortSceneTests(unittest.TestCase):
    def test_phrase_timings_follow_original_recording_and_words(self):
        cue = dict(audio='take1', timedAudio='take1', phrases=[[0, '算了，'], [1.25, '走吧！']])
        rows = [dict(cues=[cue])]
        source = Path('take1.wav')
        clips = [(5, 8, '算了，走吧！', source)]
        self.assertEqual(drama_finish.caption_track(rows, clips),
                         [(5, 6.25, '算了，', source), (6.25, 8, '走吧！', source)])
        for changed in [[(5, 8, '那就走吧！', source)], [(5, 6, '算了，走吧！', source)],
                        [(5, 8, '算了，走吧！', Path('take2.wav'))]]:
            self.assertEqual(drama_finish.caption_track(rows, changed), changed)
        cue['timedAudio'] = 'earlier'
        self.assertEqual(drama_finish.caption_track(rows, clips), clips)

    def test_native_ltx_duration(self):
        for model in ('ltx25-40','ltx25-80'):
            for duration in (2,3,4,5):
                job=make_job(dict(mode='t2va', videoModel=model, prompt='看向门口', duration=duration,
                                  size='1280x720', method='ltxhd'), Path('.'))
                graph=ltx_video.graph(job)
                values={n['class_type']: n['inputs'] for n in graph.values()}
                self.assertEqual(values['EmptyLTXVLatentVideo']['length'],duration*24+1)
                self.assertEqual(values['ImageFromBatch']['length'],duration*24)
        for model,duration in [('ltx25-80',1),('h3',4),('ltx25-40',16)]:
            with self.assertRaises(ValueError):
                make_job(dict(mode='t2va', videoModel=model, prompt='test', duration=duration),Path('.'))

    def test_thought_follows_speech_across_cut(self):
        cue=dict(kind='内心',name='女主',at=1,length=6,reaction=dict(actor='女主',cells=[0,1],pivot=.5,side='right'))
        rows=[dict(keep=2),dict(keep=3,cues=[cue]),dict(keep=4)]
        self.assertEqual(list(drama_finish.thought_events(rows)),[(3,6,0,True),(6,9,1,True)])
        cue['name']='其他人'
        self.assertFalse(list(drama_finish.thought_events(rows)))
        cue.update(name='女主',kind='对白')
        self.assertFalse(list(drama_finish.thought_events(rows)))
        cue.update(kind='内心')
        cue['reaction']['cells']=[0,8]
        with self.assertRaises(ValueError):
            list(drama_finish.thought_events(rows))
