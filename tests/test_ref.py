"""Offline checks. No torch, model loading, ComfyUI server or prompt submission."""
import json
import struct
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

from test_engine import fixture_asset
from engine import make_job, prepare, read_json, normalize_image
from PIL import Image
import media
import ref2va


def sample_media(root):
    video = root/"clip.mov"
    audio = root/"sound.wav"
    sp.run(["ffmpeg", "-nostdin", "-v","error","-f","lavfi","-i","smptebars=s=320x480:r=30:d=3",
            "-f","lavfi","-i","sine=duration=3","-c:v","libx264","-c:a","aac",str(video)],check=True)
    sp.run(["ffmpeg", "-nostdin","-v","error","-i",str(video),"-vn",str(audio)],check=True)
    return video, audio


class RefTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.assets = self.root/"assets"
        self.assets.mkdir()
        self.key = fixture_asset(self.assets)
        self.form = dict(mode="ref2va", prompt="保持角色外观，慢慢推进。", refs=[self.key], seed=42)

    def package(self, job):
        folder = self.root/job["id"]
        folder.mkdir()
        cmd, args = prepare(folder,job,self.assets)
        self.assertTrue(cmd[-1].endswith("/ref2va.py"))
        for op in ("打包","核包"):
            sp.run([*cmd,op,*args],check=True)
        path = folder/"H3"
        enc = read_json(path/"encode.json")
        sample = read_json(path/"sample.json")
        self.assertEqual(enc["4"]["class_type"],"MiniMaxH3ReferenceToVideo")
        self.assertEqual(enc["4"]["inputs"]["length"],124)
        self.assertEqual(enc["20"]["inputs"]["conditioning"],["4",0])
        self.assertEqual(sample["4"]["inputs"]["length"],124)
        self.assertEqual(sample["1"]["inputs"]["unet_name"],ref2va.MODEL)
        self.assertEqual(sample["2"]["inputs"]["lora_name"],ref2va.LORA)
        self.assertNotIn("fl2va",json.dumps(sample).lower())
        self.assertEqual(sample["7"]["inputs"]["sampler_name"],"lcm")
        self.assertEqual(len(sample["8"]["inputs"]["sigmas"].split(",")),7)
        self.assertEqual(sample["6"]["inputs"]["noise_seed"],42)
        self.assertEqual(read_json(path/"decode.json")["4"]["inputs"]["length"],120)
        return enc

    def test_images(self):
        src=self.root/"portrait.png"
        Image.new("RGB",(540,960),"red").save(src)
        key = normalize_image(src.read_bytes(),self.assets,preserve=True)["id"]
        with Image.open(self.assets/(key+".png")) as pic:
            self.assertEqual(pic.size,(540,960))
        job=make_job(dict(self.form,refs=[self.key,key]),self.assets)
        enc=self.package(job)
        inputs=enc["4"]["inputs"]
        self.assertEqual(inputs["ref_images.ref_image_1"],["11",0])
        self.assertIn("<Picture 2>",inputs["prompt"])
        self.assertNotIn("audio_vae",inputs)
        self.assertNotIn("MiniMaxH3AddGuide",str(enc))

    def test_clips_and_audio(self):
        video,audio=sample_media(self.root)
        with video.open("rb") as f:
            v=media.receive(f,video.stat().st_size,"video",self.assets)
        self.assertTrue(v["hasAudio"])
        with audio.open("rb") as f:
            a=media.receive(f,audio.stat().st_size,"audio",self.assets)
        self.assertEqual(v["duration"],3)
        params=dict(self.form,clip=v["id"],soundtrack=True)
        job=make_job(params,self.assets)
        enc=self.package(job)
        self.assertEqual(enc["31"]["class_type"],"GetVideoComponents")
        inputs=enc["4"]["inputs"]
        self.assertEqual(inputs["ref_videos.ref_video_0"],["31",0])
        self.assertEqual(inputs["ref_video_audios.ref_video_audio_0"],["31",1])
        self.assertEqual(inputs["audio_vae"],["5",0])
        self.assertTrue(all(tag in inputs["prompt"] for tag in ["<Picture 1>","<Video 1>","<Audio 1>"]))
        with self.assertRaises(ValueError):
            make_job(dict(params,audio=a["id"]),self.assets)
        for extra in [dict(refs=[],clip=v["id"],audio=a["id"]),dict(audio=a["id"])]:
            job=make_job(dict(self.form,**extra),self.assets)
            enc=self.package(job)
            self.assertEqual(enc["4"]["inputs"]["ref_audios.ref_audio_0"],["32",0])
            self.assertNotIn("ref_video_audios.ref_video_audio_0",enc["4"]["inputs"])
        for change in [dict(method="turbo8"),dict(prompt="<Picture 2>"),dict(clip="../x"),
                       dict(mode="fl2va",clip=v["id"]),dict(refs=[])]:
            with self.assertRaises(ValueError):
                make_job(dict(self.form,**change),self.assets)

    def test_no_weights_load(self):
        path = self.root/"fixture.bin"
        blocks = [{"__dict__":{"kind":"video_audio","latent":{"__tensor__":"v"},
                               "audio_latent":{"__tensor__":"a"}}}]
        entry = {"options":{"__dict__":{"minimax_refs":{"__list__":blocks}}}}
        header = json.dumps({"__metadata__":{"h3_conditioning_json":json.dumps([entry])},
                             "v":{}, "a":{}}).encode()
        path.write_bytes(struct.pack("<Q",len(header))+header)
        ref2va.verify_condition(path,[{"kind":"video_audio"}])
        with self.assertRaises(ValueError):
            ref2va.verify_condition(path,[{"kind":"image"}])


if __name__ == "__main__":
    unittest.main()
