"""Exercise the scheduler with temporary jobs. Never start the model worker."""
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import ROOT, Scheduler
from projects import ORIGINAL, Projects
from server import Handler, ThreadingHTTPServer
from test_engine import fixture_asset


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.scheduler = Scheduler(start=False)
        self.projects = Projects(self.root, scheduler=self.scheduler)
        self.a = self.projects.engines[ORIGINAL]
        self.second = self.projects.create("另一项目")["id"]
        self.b = self.projects.engines[self.second]
        self.asset = fixture_asset(self.a.assets)
        self.assertEqual(self.asset, fixture_asset(self.b.assets))
        self.enterContext(patch("engine.preflight"))

    def item(self, index):
        return dict(shotId=str(index), prompt="测试镜头 " + str(index), refs=[self.asset], seed=index)

    def action(self, action, job=None, project=ORIGINAL):
        return self.projects.queue_view(dict(action=action, project=project, job=job and job["id"]))

    def test_drama_tail_tracks_the_cut_and_rejects_reordering(self):
        import media
        from engine import normalize_image
        self.action("pause")
        next_shot = dict(self.item(2), refs=[], tail=dict(source="1", pick=71))
        a,b = self.a.add_many([self.item(1), next_shot])
        self.assertEqual(b['tailJob'],a['id'])
        self.assertEqual(b['tailFrame'],71)
        for action, job in [('up',b),('first',b),('down',a)]:
            with self.assertRaisesRegex(ValueError,'连续镜头'):
                self.action(action,job)
        with self.assertRaises(ValueError):
            self.b.add(dict(next_shot,tail=dict(source='1',pick=71,job=a['id'])))
        self.action("resume")
        _,parent = self.scheduler.take()
        original=self.a.jobs/parent['id']/'video.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=128x96:r=24:d=5',
                        '-c:v','libx264',str(original)],check=True,timeout=20)
        self.a.change(parent,state='done')
        _,child = self.scheduler.take()
        self.a.resolve_tail(child)
        frame=lambda index: normalize_image(media.decode_frame(original,index),self.a.assets,preserve=True)['id']
        self.assertEqual(child['refs'],[frame(71)])
        self.assertNotEqual(child['refs'],[frame(119)])

    def test_cut_frame_across_cloud_models(self):
        import time
        from h3 import catalog
        import media
        from engine import normalize_image
        self.action("pause")
        self.scheduler.remote = dict(expires=time.time()+60, lazy=True, imageModels=['klein4'],
                                     groups=[], videoModels=list(catalog.CLOUD_VIDEO),
                                     videoSizes=['864x480'])
        clip, sound = 'c'*64, 'd'*64
        sample = self.a.assets / (clip+'.mp4')
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=128x96:r=24:d=5',
                        '-c:v','libx264',str(sample)],check=True,timeout=20)
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','anullsrc=r=32000:cl=stereo',
                        '-t','1',str(self.a.assets/(sound+'.wav'))],check=True,timeout=20)
        plans=[self.item(0)]
        for i,model in enumerate(catalog.CLOUD_VIDEO,1):
            p=dict(self.item(i), videoModel=model, mode='fl2va', refs=[], size='864x480',
                   tail=dict(source=str(i-1),pick=101))
            if model.startswith(('fastomni-', 'union-')) or model=='infinitetalk':
                p.update(mode='ref2va')
            if model.startswith('union-'):
                p.update(clip=clip,method='ltxhd')
            if model=='infinitetalk':
                p.update(method='talk6',audio=sound)
            plans.append(p)
        result=self.a.add_many(plans)
        self.action('resume')
        expected=normalize_image(media.decode_frame(sample,101),self.a.assets,preserve=True)['id']
        for i,job in enumerate(result):
            _,current=self.scheduler.take()
            self.assertEqual(current['id'],job['id'])
            if i:
                self.assertEqual(current['refs'],[])
                self.assertEqual(current['tailJob'],result[i-1]['id'])
                self.a.resolve_tail(current)
                self.assertEqual(current['refs'],[expected])
                self.assertEqual(current.get('videoModel', 'h3'),plans[i]['videoModel'])
                self.assertTrue(catalog.video_route(current))
            (self.a.jobs/current['id']/'video.mp4').write_bytes(sample.read_bytes())
            self.a.change(current,state='done')

    def test_tail_preserves_required_inputs(self):
        self.action('pause')
        base=dict(self.item(2),refs=[],mode='ref2va',tail=dict(source='1',pick=42))
        for params in [dict(videoModel='infinitetalk',method='talk6'),
                       dict(videoModel='union-40'),dict(videoModel='ltx25-40',mode='t2va'),
                       dict(videoModel='h3',refs=[self.asset])]:
            with self.assertRaises(ValueError):
                self.a.add_many([self.item(1),dict(base,**params)])
        self.assertFalse(self.projects.queue_view()['waiting'])


    def test_drama_tail_not_replaced_by_stale_image(self):
        self.action('pause')
        second = dict(self.item(2),refs=[],tail=dict(source='1',pick=71))
        for bad in [second,dict(second,tail=None),dict(second,tail={'source':'1','pick':-1})]:
            with self.assertRaises(ValueError):
                self.a.add(bad)
        first,second=self.a.add_many([self.item(1),second])
        self.action('cancel',first)
        self.action('resume')
        _,child=self.scheduler.take()
        with self.assertRaisesRegex(ValueError,'上镜未完成'):
            self.a.resolve_tail(child)
        self.assertFalse(child['refs'])


    def test_studio_transfers_wait_for_the_parent(self):
        import time
        self.scheduler.remote = dict(expires=time.time()+100, groups=['turbo8'])
        parent, child, sibling = self.a.add_many([
            dict(self.item(1),shotId='drama-v-1'),
            dict(self.item(2),shotId='drama-v-2',refs=[],tail=dict(source='drama-v-1',pick=95)),
            dict(self.item(3),shotId='drama-v-3')])
        self.assertTrue(parent['studioBatch'])
        self.assertEqual(parent['studioBatch'],child['studioBatch'])
        _,first = self.scheduler.take()
        self.scheduler.transmitting[first['id']] = first['studioBatch']
        self.assertFalse(self.scheduler.can_claim())
        self.scheduler.transmitting.clear()
        _,second = self.scheduler.take()
        self.scheduler.transmitting[second['id']] = second['studioBatch']
        self.assertTrue(self.scheduler.can_claim())
        self.action('pause')
        self.assertFalse(self.scheduler.can_claim())

    def test_cross_project_dispatch(self):
        self.action("pause")
        a, b = self.a.add_many([self.item(1), self.item(2)])
        c = self.b.add(self.item(3))
        d = self.a.add(self.item(4))
        self.assertEqual(self.a.snapshot()["queue"], dict(paused=True, waiting=4, running=0))
        self.assertEqual(self.b.snapshot()["jobs"][0]["queuePosition"], 3)
        with self.assertRaises(ValueError):
            self.action("first", c)
        self.action("cancel", b)
        self.action("down", a)
        self.action("first", d)
        view = self.action("up", a)
        self.assertEqual([j["seed"] for j in view["waiting"]], [4, 1, 3])
        self.assertEqual(self.b.snapshot()["jobs"][0]["queuePosition"], 3)
        first = []
        claimed = threading.Event()

        def claim():
            first.append(self.scheduler.take())
            claimed.set()

        thread = threading.Thread(target=claim, daemon=True)
        thread.start()
        self.assertFalse(claimed.wait(0.1))
        self.action("resume")
        self.assertTrue(claimed.wait(2))
        thread.join(1)
        engine, job = first[0]
        self.assertIs(engine, self.a)
        self.assertEqual(job["id"], d["id"])
        for act in ("cancel", "first"):
            with self.assertRaises(ValueError):
                self.action(act, d)
        self.action("pause")
        self.assertEqual(job["state"], "running")
        self.action("stop", d)
        with patch.object(engine, "render") as render:
            engine.process_job(job)
            render.assert_not_called()
        self.assertEqual(job["state"], "cancelled")
        self.action("resume")
        for expected in [a, c]:
            engine, job = self.scheduler.take()
            self.assertEqual(job["id"], expected["id"])
            engine.change(job, state="done")
        self.assertFalse(self.scheduler.busy())
        self.assertFalse(self.projects.queue_view()["waiting"])

    def test_video_sizes_and_upscale(self):
        one, two = self.a.add_many([dict(self.item(1), size="720x1280"), self.item(2)])
        self.assertEqual([j["size"] for j in self.projects.queue_view()["waiting"]], ["720x1280", "864x480"])
        _, job = self.scheduler.take()
        self.a.change(job, state="done")
        (self.a.jobs / one["id"] / "video.mp4").write_bytes(b"test fixture")
        with patch("engine.upscale.validate"):
            enhanced = self.a.enhance_existing(one["id"], {"upscale": "general2"})
        self.assertEqual(enhanced["size"], "720x1280")
        self.assertEqual(two["size"], "864x480")

    def test_batch_validation_and_rollback(self):
        one = self.item(1)
        for items in ([], {}, [one, one], [one, dict(self.item(2), prompt="")]):
            with self.assertRaises(ValueError):
                self.a.add_many(items)
        with patch.object(self.a, "change", side_effect=[None, OSError("disk")]):
            with self.assertRaises(OSError):
                self.a.add_many([one, self.item(2)])
        self.assertFalse(self.a.records)
        self.assertFalse(list(self.a.jobs.iterdir()))
        self.assertTrue(self.scheduler.pending.empty())
        self.a.add(one)
        with self.assertRaises(ValueError):
            self.a.add_many([one, self.item(2)])
        self.assertEqual(self.scheduler.pending.qsize(), 1)

    def test_running_progress_and_restart(self):
        self.a.add(self.item(1))
        _, job = self.scheduler.take()
        self.a.change(job, stage="execute")
        logs = self.a.jobs / job["id"] / "H3/记录"
        logs.mkdir(parents=True)
        (logs / "encode.成功.json").touch()
        self.b.add(self.item(2))
        view = self.action("pause")
        self.assertEqual(view["running"][0]["stage"], "sample")
        self.assertEqual(view["waiting"][0]["name"], "另一项目")
        reopened = Projects(self.root, scheduler=Scheduler(start=False))
        self.assertEqual(reopened.queue_view(), dict(paused=False, running=[], waiting=[]))
        for engine in reopened.engines.values():
            self.assertEqual(engine.snapshot()["jobs"][0]["state"], "failed")


def browser():
    with (tempfile.TemporaryDirectory() as tmp, patch("engine.preflight"),
          ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server):
        projects = Projects(Path(tmp), scheduler=Scheduler(start=False))
        asset = fixture_asset(projects.engines[ORIGINAL].assets)
        second = projects.create("另一个测试项目")["id"]
        other = projects.engines[second]
        other.add(dict(prompt="日出时，远处的灯塔亮起。", refs=[fixture_asset(other.assets)], seed=90))
        _, job = projects.scheduler.take()
        other.change(job, stage="sample")
        server.projects = projects
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run(["node", str(ROOT / "tests/queue.cjs"), str(server.server_port), asset],
                           check=True, timeout=75)
            assert job["state"] == "running" and not projects.scheduler.paused
        finally:
            server.shutdown()


if __name__ == "__main__":
    if "--browser" in sys.argv:
        browser()
    else:
        unittest.main()
