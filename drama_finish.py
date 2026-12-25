"""Edit-time subtitle and audio tracks for the local drama exporter."""
from pathlib import Path
import math
import subprocess as sp
import wave

from PIL import Image, ImageDraw, ImageFont

from drama_tools import asset
from h3.validation import require

FPS = 30
RATE = 32000


def track(assets, rows):
    at, cues = 0, []
    for row in rows:
        keep = row.get('keep') or row.get('seconds', 5)
        require(type(keep) is int and 1 <= keep <= 15, '剪辑保留时长须为 1–15 秒')
        items = row.get('cues')
        if not items and row.get('line'):
            items = [dict(text=row['line'], at=0, length=keep, name=row.get('speaker', ''))]
        if items is None:
            items = []
        require(isinstance(items, list) and len(items) <= 32, '单镜对白数量无效')
        for c in items:
            require(isinstance(c, dict) and isinstance(c.get('text'), str) and len(c['text']) <= 1000, '字幕无效')
            start, length = c.get('at'), c.get('length')
            require(all(type(t) in (int, float) and math.isfinite(t) for t in (start, length))
                    and 0 <= start < keep and 0.1 <= length <= 120, '请检查对白入点和长度')
            text = ' '.join(c['text'].split())
            if text:
                source = asset(assets, c['audio'], 'wav') if c.get('audio') else None
                cues.append((at+start, at+start+length, text, source))
        at += keep
    return at, sorted(cues, key=lambda t:t[0])


def caption_track(rows, cues):
    """Optional phrase timings belong to a particular recording and its exact text."""
    phrases = {}
    for row in rows:
        for cue in row.get('cues') or []:
            marks = cue.get('phrases')
            if not (cue.get('audio') and cue.get('audio') == cue.get('timedAudio')
                    and isinstance(marks, list) and 1 < len(marks) <= 100):
                continue
            if not all(isinstance(m, list) and len(m) == 2 and type(m[0]) in (int, float)
                       and math.isfinite(m[0]) and isinstance(m[1], str) and m[1] for m in marks):
                continue
            if marks[0][0] == 0 and all(a[0] < b[0] for a,b in zip(marks,marks[1:])):
                phrases[cue['audio'], ''.join(m[1] for m in marks)] = marks
    subtitles = []
    for a,b,text,source in cues:
        marks = phrases.get((source.stem, text)) if source else None
        if not marks or marks[-1][0] >= b-a:
            subtitles.append((a,b,text,source))
            continue
        for (start,words),(end,_) in zip(marks,marks[1:]+[[b-a,'']]):
            subtitles.append((a+start,a+end,words,source))
    return sorted(subtitles, key=lambda t:t[0])


def chunks(cues, limit=32):
    for start, end, text, _ in cues:
        parts = []
        while len(text) > limit:
            # Prefer clause breaks and keep closing marks with the previous line.
            punctuation = '，！？。；…、：」”）,.!?;: '
            minimum = max(1, limit // 3)
            last = min(limit, len(text) - minimum)
            j = next((i for i in range(last, minimum-1, -1)
                      if text[i-1] in punctuation and text[i] not in punctuation), None)
            if j is None:
                j = min(limit, (len(text)+1)//2) if len(text) < 2*limit else limit
                while j > 1 and text[j] in punctuation:
                    j -= 1
            parts.append(text[:j])
            text = text[j:]
        parts.append(text)
        total = sum(map(len, parts))
        at = start
        for part in parts:
            until = at+(end-start)*len(part)/total
            yield at, until, part
            at = until


def stamp(t):
    h, ms = divmod(round(t*1000), 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def srt(cues, target):
    target.write_text(''.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n'
                              for i, (a, b, text) in enumerate(chunks(cues), 1)), encoding='utf-8-sig')
    return target


def font_for(size):
    for path in ('/System/Library/Fonts/STHeiti Medium.ttc', '/System/Library/Fonts/PingFang.ttc',
                 '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 'C:/Windows/Fonts/msyh.ttc'):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise ValueError('未检测到中文字体，请安装思源黑体或选择只下载 SRT')


def captions(root, cues, w, h, duration):
    """One transparent still per change. No shell, filter language or font markup from users."""
    point = 48 if w>h else 44
    font = font_for(point)
    max_chars = (w-140)//point
    events = list(chunks(cues, max_chars))
    frames = {0, duration*FPS}
    for a,b,_ in events:
        frames.update((round(a*FPS),round(b*FPS)))
    frames = sorted(frames)
    playlist = []
    for i, (x,y) in enumerate(zip(frames,frames[1:])):
        current = [t for a,b,t in events if round(a*FPS)<=x<round(b*FPS)]
        require(len(current)<=3,'同一时间超过三行字幕，请调整时间轴')
        image = Image.new('RGBA',(w,260))
        draw = ImageDraw.Draw(image)
        for k, txt in enumerate(reversed(current)):
            draw.text((w//2,213-k*66),txt,font=font,anchor='mm',fill='white',stroke_width=3,stroke_fill='black')
        name = f'sub{i}.png'
        image.save(root/name)
        playlist.extend([f"file '{name}'",f'option framerate {FPS}',f'duration {(y-x)/FPS:.9f}'])
    (root/'sub.txt').write_text('\n'.join(playlist)+'\n')


def voice_track(root,cues,duration):
    # Read only normalized project WAVs. No truncation or implicit speedup.
    cursor = 0
    with wave.open(str(root/'dialogue.wav'), 'wb') as dst:
        dst.setparams((2,2,RATE,0,'NONE','not compressed'))
        def silence(count):
            while count > 0:
                n = min(count,RATE)
                dst.writeframesraw(bytes(n*4))
                count -= n
        for a,b,_,source in cues:
            require(source,'有台词未配音，请补齐录音或切换为保留视频原声')
            with wave.open(str(source),'rb') as src:
                require((src.getnchannels(),src.getsampwidth(),src.getframerate())==(2,2,RATE),'对白录音格式无效')
                start = round(a*RATE)
                require(start>=cursor and src.getnframes()<=round((b-a)*RATE)+1,
                        '对白重叠或录音超长，请调整时间轴 '+stamp(a))
                silence(start-cursor)
                dst.writeframesraw(src.readframes(src.getnframes()))
                cursor=start+src.getnframes()
        silence(duration*RATE-cursor)


def thought_events(rows):
    """Anchor sprite changes to the spoken cue, including cross-shot thoughts."""
    offset = 0
    for row in rows:
        for cue in row.get('cues') or []:
            art = cue.get('reaction')
            if cue.get('kind') != '内心' or not isinstance(art, dict) or art.get('actor') != cue.get('name'):
                continue
            cells, pivot = art.get('cells'), art.get('pivot', .5)
            require(isinstance(cells, list) and len(cells) == 2 and
                    all(type(i) is int and 0 <= i < 8 for i in cells), 'Q 版表情索引无效')
            require(type(pivot) in (int, float) and .1 <= pivot <= .9, '请检查 Q 版表情切换时间')
            start = offset + cue['at']
            length = cue['length']
            for k, (a, b) in enumerate(((0, pivot), (pivot, 1))):
                yield start + a*length, start + b*length, cells[k], art.get('side') == 'right'
        offset += row.get('keep') or row.get('seconds', 5)


def composite(cmd, rows, atlas, burn, dub, height):
    """A fixed 4 by 2 alpha atlas is an edit layer only. Never feed it back as a tail frame."""
    events = list(thought_events(rows)) if atlas else []
    require(len(events) <= 128, '一次最多导出 64 处 Q 版独白')
    filters = []
    src = '0:v'
    if events:
        with Image.open(atlas, formats=['PNG']) as img:
            require(img.mode == 'RGBA' and 8 <= img.width <= 4096 and 4 <= img.height <= 2048,
                    '请使用透明的四列两行 Q 版表情图')
        index = 1 + bool(burn) + bool(dub)
        cmd.extend(['-protocol_whitelist','file','-i',str(atlas.resolve())])
        tiles = sorted(set(x[2] for x in events))
        filters.append(f'[{index}:v]format=rgba,split={len(tiles)}' + ''.join(f'[t{i}]' for i in tiles))
        edge = min(390, round(height*.31))
        for i in tiles:
            hits = [k for k,x in enumerate(events) if x[2] == i]
            filters.append(f'[t{i}]crop=floor(iw/4):floor(ih/2):floor(iw*{i%4}/4):floor(ih*{i//4}/2):exact=1,'
                           f'scale={edge}:{edge}:flags=lanczos,format=rgba,split={len(hits)}' +
                           ''.join(f'[a{k}]' for k in hits))
        for k, (a,b,_,right) in enumerate(events):
            x = 'W-w-0.037*W' if right else '0.037*W'
            # Short eased entrances. The character never crosses the subtitle baseline.
            y = f'H-h-0.165*H+0.18*h*pow(max(0,1-(t-{a:.5f})/0.135),2)'
            filters.append(f"[{src}][a{k}]overlay=x='{x}':y='{y}':eof_action=repeat:"
                           f"enable='gte(t,{a:.5f})*lt(t,{b:.5f})'[r{k}]")
            src = f'r{k}'
    if burn:
        filters.append(f'[{src}][1:v]overlay=0:H-h-{round(height*.075)}:eof_action=repeat[v]')
        src = 'v'
    if filters:
        cmd.extend(['-filter_complex',';'.join(filters),'-map',f'[{src}]','-c:v','libx264','-preset',
                    'veryfast','-crf','17','-pix_fmt','yuv420p','-r',str(FPS)])
    else:
        cmd.extend(['-map','0:v','-c:v','copy'])


def render(root, payload, files, duration, cues, *, atlas=None):
    w,h=(1080,1920) if payload.get('portrait') else (1920,1080)
    ff = ['ffmpeg','-nostdin','-v','error','-n','-threads','3']
    dub=payload.get('dubTrack') is True
    burn=payload.get('burn',True) and cues
    require(all(b<=duration+1e-6 for _,b,_,_ in cues),'对白超出所选成片，请检查收尾时长')
    if dub:
        require(cues,'没有可以混音的对白')
        voice_track(root,cues,duration)
    if burn:
        captions(root,caption_track(payload['shots'],cues),w,h,duration)
    names=[]
    for i,(row,f) in enumerate(zip(payload['shots'],files)):
        length=row.get('keep') or row.get('seconds',5)
        start=row.get('trim',0)
        require(type(start) in (int,float) and 0<=start<=15-length,'裁切范围错误')
        name=f'cut{i}.mkv'
        # Use PCM for the intermediate tracks to avoid an AAC priming delay per cut.
        vf=(f'fps={FPS},scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,'
            f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1')
        sp.run([*ff,'-protocol_whitelist','file','-ss',str(start),'-i',str(f['mp4'].resolve()),
                '-t',str(length),'-map','0:v:0','-map','0:a:0','-vf',vf,'-af','apad',
                '-c:v','libx264','-preset','veryfast','-crf','16','-pix_fmt','yuv420p',
                '-c:a','pcm_s16le','-ar','48000','-ac','2',name],cwd=root,check=True,timeout=300)
        names.extend([f"file '{name}'",f'duration {length}'])
    (root/'cuts.txt').write_text('\n'.join(names)+'\n')
    cmd=[*ff,'-f','concat','-safe','1','-i','cuts.txt']
    if burn:
        cmd+=['-protocol_whitelist','file','-f','concat','-safe','0','-i','sub.txt']
    if dub:
        cmd+=['-i','dialogue.wav']
    composite(cmd, payload['shots'], atlas, burn, dub, h)
    cmd+=['-map',('2:a' if burn else '1:a') if dub else '0:a','-t',str(duration),
          '-c:a','aac','-ar','48000','-b:a','192k','-movflags','+faststart','episode.mp4']
    sp.run(cmd, cwd=root, check=True, timeout=3600)
    return root/'episode.mp4'
