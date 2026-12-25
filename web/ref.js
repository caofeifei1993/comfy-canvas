import { a100HD, isSuite, suiteMethod } from './colab.js';
import { projectUrl, icon, esc, api, choose, defaultVideoSize } from './ui.js';

export const isRef = (s) => s.mode === 'ref2va';
export const isText = (s) => s?.mode === 't2va';
export const selectors = `<div class="modes" aria-label="生成模式">
  <button data-do="t2va" title="只用提示词生成">文生视频</button>
  <button data-do="fl2va" title="按首帧和尾帧生成">图生视频</button>
  <button data-do="ref2va" title="Ref2VA · 参考图片、视频和音频生成">全能参考</button>
</div>`;

export function setMode(s, mode, remote) {
  if (mode === s.mode) return;
  if (!s.videoApi && s.videoModel === 'infinitetalk') {
    s.videoModel = 'h3';
    delete s.guideMethod;
  }
  if (!s.videoApi && isSuite(s)) {
    const tier = s.videoModel.split('-')[1];
    if (mode === 'ref2va') {
      s.guideMethod = s.method;
      s.videoModel = s.referenceModel === 'union-' + tier ? s.referenceModel : 'fastomni-' + tier;
      s.method = suiteMethod(s.videoModel);
    } else if (isRef(s)) {
      s.referenceModel = s.videoModel;
      s.videoModel = 'ltx25-' + tier;
      s.method = ['ltx8','ltxhd'].includes(s.guideMethod) ? s.guideMethod : suiteMethod(s.videoModel,remote);
    }
    s.mode = mode;
    return;
  }
  if (mode === 'ref2va') {
    s.guideMethod = s.method;
    s.method = 'pika6';
  } else if (isRef(s)) {
    s.method = s.guideMethod || 'turbo8';
  }
  s.mode = mode;
}

// Keep specialized input modes. Ordinary frame continuations use the active A100 preset.
export function continuationSettings(take, remote) {
  const hd = a100HD(remote) && !take.videoApi && take.mode!=='ref2va' &&
    (!take.videoModel || take.videoModel==='h3' || /^(ltx25-|sulphur3)/.test(take.videoModel));
  const videoModel = hd ? 'ltx25-80' : take.videoModel || 'h3';
  const talk = videoModel === 'infinitetalk';
  const control = videoModel.startsWith('union-');
  const ref = talk || control || videoModel.startsWith('fastomni-') ||
    (take.mode === 'ref2va' && take.videoApi?.provider !== 'videos');
  const method = hd ? 'ltxhd' : talk ? 'talk6' : isSuite(take) ? (take.method || suiteMethod(videoModel)) :
    ref ? 'pika6' : (take.method || 'turbo8');
  return { frameOnly: !talk && !control, mode: ref ? 'ref2va' : 'fl2va', method, videoModel,
    size: take.size, videoApi: take.videoApi, duration: take.videoApi ? take.duration : 5 };
}

// Media belongs to a source node. A shot stores only its materialId and generation settings.
const mediaKeys = [
  'refs',
  'clip',
  'clipDuration',
  'clipHasAudio',
  'audio',
  'soundtrack',
  'frame',
  'viewMedia',
];

export function makeMaterial(board, source, pos) {
  const m = {
    id: crypto.randomUUID(),
    index: ++board.materialSerial,
    pos,
    mode: source.mode || 'fl2va',
    ...Object.fromEntries(mediaKeys.map((k) => [k, source[k]])),
    refs: [...(source.refs || [])],
    frame: source.frame || 0,
  };
  board.materials.push(m);
  return m;
}

export function upgradeBoard(board) {
  board.upscalers ??= [];
  board.upscaleSerial ??= 0;
  if (board.materials) return board;
  board.materials = [];
  board.materialSerial = 0;
  // Identical file hashes in an old draft did not imply a shared link.
  for (const s of board.shots) {
    s.materialId = makeMaterial(board, s, s.pos.ref).id;
    delete s.pos.ref;
    for (const k of mediaKeys) delete s[k];
  }
  return board;
}

// Frame links are per shot. Never insert into the shared source's own array.
export function combinedMedia(s, material) {
  const key = s.frameLink?.asset;
  if (!key) return material;
  const refs = material?.refs || [];
  return { ...material, refs: isRef(s) ? [...refs, key] : [key, ...refs] };
}

export function jobInput(s, material, tail = null) {
  const keepTailEnd = tail && !tail.canvas && s.studioTail && !isRef(s) && material?.refs?.length === 1;
  const m = tail ? { ...material, refs: (tail.canvas || keepTailEnd) ? material?.refs || [] : [] } :
    isText(s) ? { refs: [] } : combinedMedia(s, material);
  const count = (m?.refs.length || 0) + Number(!!tail);
  if (!m || count > 3 || (tail && isText(s)) || (!tail && !isText(s) && s.frameLink && !s.frameLink.asset))
    throw Error('请检查上一幕的取帧和参考图数量');
  const { prompt, duration, method, seed, effects } = s;
  if (!s.videoApi && s.videoModel === 'infinitetalk' &&
      (!isRef(s) || !m.audio || m.clip || m.soundtrack || count !== 1)) {
    throw Error('InfiniteTalk 需要一张单人图或上镜剪辑尾帧，以及一段对白录音');
  }
  if (!s.videoApi && isSuite(s) && isRef(s)) {
    if (s.videoModel.startsWith('union-') && (!m.clip || count > 1 || m.audio || m.soundtrack))
      throw Error('动作控制需要一段人物视频，可加一张首帧，请关闭参考音轨。');
    if (!tail && !m.refs.length && !m.clip) throw Error('FastH3 Omni 需要图片或视频参考。');
  }
  const startFrame = !tail && !isText(s) && s.frameLink?.asset;
  return {
    shotId: s.id,
    ...(tail ? {tail} : startFrame ? {startFrame} : {}),
    prompt,
    duration,
    size: s.size || defaultVideoSize,
    ...(!s.videoApi && s.videoModel && s.videoModel !== 'h3' ? {videoModel: isRef(s) && s.videoModel.startsWith('sulphur3') ? 'sulphur3' : s.videoModel} : {}),
    ...(s.videoApi ? {} : { method }),
    seed,
    effects,
    ...(s.videoApi ? { provider: 'api', videoApi: s.videoApi, seed: null, effects: [] } : {}),
    ...(s.upscale && s.upscale !== 'off' ? { upscale: s.upscale } : {}),
    refs: [...m.refs],
    ...(isText(s) ? { mode: 't2va' } : {}),
    ...(isRef(s)
      ? {
          mode: 'ref2va',
          clip: m.clip || null,
          audio: m.audio || null,
          soundtrack: !!m.soundtrack,
        }
      : {}),
  };
}

export function mediaTypes(s) {
  const rows = s.refs.map((key, i) => ({
    type: 'image',
    index: i,
    label: '图 ' + (i + 1),
    tag: '<Picture ' + (i + 1) + '>',
    src: projectUrl('/assets/') + key + '.png',
  }));
  if (s.clip)
    rows.push({ type: 'video', label: '视频', tag: '<Video 1>', src: projectUrl('/assets/') + s.clip + '.mp4' });
  if (s.audio)
    rows.push({ type: 'audio', label: '音频', tag: '<Audio 1>', src: projectUrl('/assets/') + s.audio + '.wav' });
  return rows;
}

export function referencePanel(s, maxPics = 3) {
  const rows = mediaTypes(s);
  let item =
    rows.find((m) => m.type === s.viewMedia && (m.type !== 'image' || m.index === s.frame)) || rows[0];
  s.viewMedia = item?.type || 'image';
  if (item?.type === 'image') s.frame = item.index;
  const player = !item
    ? `<button class="drop" data-do="pick">${icon('Film')}<strong>添加参考素材</strong><span>拖入图片、视频或音频</span></button>`
    : `<div class="preview ref-preview">
     ${
       item.type === 'image'
         ? `<img src="${esc(item.src)}" alt="参考图" draggable="false">`
         : item.type === 'video'
           ? `<video playsinline preload="metadata" controls src="${esc(item.src)}"></video>`
           : `<audio controls preload="metadata" src="${esc(item.src)}"></audio>`
     }
     <div class="img-tools">
      <button data-do="replace">${icon('Replace')}替换</button>
      <button data-do="remove" title="移除当前素材" aria-label="移除当前素材">${icon('Trash2')}</button>
     </div></div>`;
  const tabs = rows
    .map(
      (m, i) =>
        `<button data-media="${i}" aria-pressed="${m === item}" class="${m === item ? 'active' : ''}">${m.label}</button>`,
    )
    .join('');
  const toggle =
    s.clip && s.clipHasAudio && !s.audio
      ? `<label class="use-track"><input type="checkbox" data-soundtrack ${s.soundtrack ? 'checked' : ''}>参考视频原声</label>`
      : '';
  const tip = !item
    ? '最多 ' + maxPics + ' 张图、1 段视频和 1 段音频'
    : item.type === 'video'
      ? `视频 ${s.clipDuration || 15} 秒 · 24 fps`
      : item.type === 'image'
        ? '保留完整画面'
        : '独立音频优先';
  return (
    player +
    (tabs ? `<div class="media-tabs">${tabs}</div>` : '') +
    `<div class="media-add">
      <button data-do="image" ${s.refs.length >= maxPics ? 'disabled' : ''}>${icon('Plus')}图片</button>
      <button data-do="video">${icon(s.clip ? 'Replace' : 'Plus')}视频</button>
      <button data-do="audio">${icon(s.audio ? 'Replace' : 'Plus')}音频</button>
    </div><div class="media-hint"><span>${tip}</span>${toggle}</div>`
  );
}

export function updateGenerator(s, gen, material) {
  const ref = isRef(s);
  gen.classList.toggle('text-only', isText(s));
  gen.querySelector('.socket.in').hidden = isText(s);
  gen.querySelector('.source-chip').hidden = isText(s);
  for (const el of gen.querySelectorAll('.modes button'))
    el.setAttribute('aria-pressed', el.dataset.do === (s.mode || 'fl2va'));
  gen.querySelector('.tag').textContent = s.videoApi ? '视频 API' :
    s.videoModel==='infinitetalk' ? 'InfiniteTalk' : isSuite(s) ? (s.videoModel.startsWith('fastomni-') ? 'FastH3 Omni' : 'LTX-2.5') : s.videoModel && s.videoModel !== 'h3' ? 'Sulphur-3' : ref ? 'Pika 6 步' : 'MiniMax H3';
  const field = gen.querySelector('textarea');
  field.placeholder = isText(s) ? '直接描述主体、场景、动作和镜头运动，无需上传素材。' : ref
    ? '描述想要的动作、运镜和声音。可以点击下方标签指定素材用途。'
    : '描述你想要的画面、动作和镜头运动…';
  const box = gen.querySelector('.bindings');
  box.hidden = !ref || !material || (!s.videoApi && (s.videoModel?.startsWith('union-') || s.videoModel==='infinitetalk'));
  if (box.hidden) {
    box.replaceChildren();
    return;
  }
  const tags = mediaTypes(material).map((m) => m.tag);
  if (material.soundtrack) tags.push('<Audio 1>');
  box.innerHTML = tags.length
    ? tags.map((t) => `<button data-insert="${esc(t)}" title="插入素材标签">${esc(t)}</button>`).join('')
    : '添加素材后可在这里引用';
}

const imageTypes = 'image/jpeg,image/png,image/webp';
const videoTypes = 'video/mp4,video/quicktime,video/webm,.mov,.m4v';
const audioTypes = 'audio/mpeg,audio/wav,audio/x-wav,audio/flac,audio/mp4,.m4a,.aac,.ogg';
export function accepted(s, mode) {
  if (mode === 'replace') mode = isRef(s) ? s.viewMedia : 'image';
  return (
    { image: imageTypes, video: videoTypes, audio: audioTypes }[mode] ||
    [imageTypes, videoTypes, audioTypes].join(',')
  );
}

function classify(file) {
  if (file.type.startsWith('video/') || /\.(mp4|mov|webm|m4v)$/i.test(file.name)) return 'video';
  if (file.type.startsWith('audio/') || /\.(mp3|wav|flac|m4a|aac|ogg)$/i.test(file.name)) return 'audio';
  if (file.type.startsWith('image/') || /\.(jpeg|jpg|webp|png)$/i.test(file.name)) return 'image';
  throw Error('请添加图片、视频或音频文件');
}

export async function uploadMedia(s, files, mode, frame, hasFrame = false) {
  const types = files.map(classify);
  const replace = mode === 'replace';
  const target = replace ? (isRef(s) ? s.viewMedia : 'image') : mode;
  if (target !== 'add' && types.some((t) => t !== target)) throw Error('请选择对应类型的素材');
  const pics = types.filter((k) => k === 'image').length;
  if (hasFrame && !replace && pics + s.refs.length > 2)
    throw Error('有镜头正在使用上一幕取帧，此素材最多另加两张图片');
  if (pics > (replace ? 1 : 3 - s.refs.length)) throw Error('每个镜头最多添加 3 张图片');
  for (const type of ['video', 'audio']) {
    if (types.filter((t) => t === type).length > 1) throw Error('每个镜头可参考 1 段视频和 1 段音频');
  }
  const ref = isRef(s) || types.some((t) => t !== 'image');
  const next = { ...s, refs: [...s.refs] };
  if (ref) next.mode = 'ref2va';
  const notices = [];
  let insertedAt;
  for (const [i, file] of files.entries()) {
    const type = types[i];
    const max = { image: 25, video: 250, audio: 50 }[type];
    if (file.size > max * 1024 ** 2) throw Error('当前文件上限 ' + max + ' MB');
    const info = await api('/api/assets' + (type === 'image' ? '' : '/' + type), file);
    if (type === 'video') {
      next.clip = info.id;
      next.clipHasAudio = info.hasAudio;
      next.clipDuration = info.duration;
      next.soundtrack = false;
    } else if (type === 'audio') {
      next.audio = info.id;
      next.soundtrack = false;
    } else {
      if (replace) next.refs[frame] = info.id;
      else if (!ref && (s.refs.length === 2 || (hasFrame && s.refs.length === 1))) {
        next.frame = hasFrame ? 0 : 1;
        insertedAt = next.frame;
        next.refs.splice(next.frame, 0, info.id);
      } else {
        next.refs.push(info.id);
        if (ref) next.frame = next.refs.length - 1;
      }
      if (!ref && info.cropped) notices.push('生成时将按各镜头的分辨率居中裁切，素材保持不变');
    }
    next.viewMedia = type;
    if (info.trimmed) notices.push('只保留了素材的前 15 秒');
  }
  if (ref && !isRef(s)) notices.unshift('已切换到 Ref2VA · Pika 6 步');
  for (const k of mediaKeys) s[k] = next[k];
  s.mode = next.mode;
  return { notice: [...new Set(notices)].join(' · '), insertedAt };
}

export function referenceExamples(s, onSelect) {
  const who = s.refs.length ? '<Picture 1> 中的主体' : '画面中的主体';
  const motion = s.clip ? '参考 <Video 1> 的动作与节奏，' : '缓缓转身，';
  const sound = s.audio || s.soundtrack ? '参考 <Audio 1> 的音色和环境氛围。' : '保留自然环境声。';
  const list = [
    ['Film', '动作参考', `${who}保持原有外观，${motion}动作自然连贯，最后一秒停稳。${sound}`],
    [
      'Camera',
      '镜头运动',
      `以${who}为中心，${s.clip ? '跟随 <Video 1> 的镜头运动和景别变化' : '镜头从远处缓慢推进'}，光线自然，主体始终清晰。${sound}`,
    ],
    [
      'Aperture',
      '环境与风格',
      `保持${who}的细节，${s.refs.length > 1 ? '以 <Picture 2> 为场景参考，' : ''}${s.clip ? '借鉴 <Video 1> 的光影变化，' : ''}暖色侧光缓缓扫过画面，背景轻微虚化。${sound}`,
    ],
  ];
  choose(
    '选择参考提示词',
    list.map(([ico, name, text]) => [ico, name, () => onSelect(text), text]),
  );
}
