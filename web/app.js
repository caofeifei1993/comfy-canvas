import { suiteModels, isSuite, suiteMethod, suiteChoices, colabIssue, weightNotice } from './colab.js';
import { mirror, pullFromCanvas } from './episode.js';
import { dramaStudio } from './drama.js';
import { voiceStrip } from './episode-ui.js';
import { jobTrash } from './job-trash.js';
import { generationQueue } from './queue.js';
import { bindEditor } from './opencut.js';
import { editHistory } from './edits.js';
import { openWorkspace, bindProjects } from './projects.js';
import { shotSelection, shotGroup, duplicateGroup } from './selection.js';
import { frameLinks, frameDependency } from './frames.js';
import { openGallery } from './gallery.js';
import { createUpscaleCard, paintUpscaleCard } from './upscale.js';
import {
  isRef,
  isText,
  upgradeBoard,
  makeMaterial,
  jobInput,
  continuationSettings,
  combinedMedia,
  selectors,
  referencePanel,
  updateGenerator,
  accepted,
  uploadMedia,
  mediaTypes,
  setMode,
  referenceExamples,
} from './ref.js';
import {
  icon,
  projectUrl,
  esc,
  $,
  ask,
  message,
  api,
  openHelp,
  openSettings,
  openUpscale,
  defaultVideoSize,
  videoSizeField,
  resolution,
  examples,
  openStatus,
  label,
  jobControls,
  removeRecordButton,
  askResume,
  stages,
  progress,
  video,
  historyRow,
  methodName,
  modelName,
  choose,
  dialog,
} from './ui.js';

const view = $('#view'),
  nodes = $('#nodes'),
  world = $('#world'),
  drawer = $('#drawer');
const KEY = 'frame-h3-canvas-v2';
const LEGACY_KEY = 'frame-h3-canvas-v1';
function legacyBoard() {
  try {
    return JSON.parse(localStorage.getItem(KEY) || localStorage.getItem(LEGACY_KEY));
  } catch {
    return null;
  }
}
document.body.inert = true;
const launchParams = new URLSearchParams(location.search);
const startStudio = launchParams.get('studio');
const startVoice = Number(launchParams.get('voice'))-1;
let workspace;
try {
  workspace = await openWorkspace(legacyBoard);
} catch (err) {
  document.body.inert = false;
  document.body.innerHTML = '<main class="project-failed"><h2>暂时无法打开项目</h2><p>' +
    esc(err.message) + '</p><a class="primary" href="/">重新打开画布</a></main>';
  throw err;
}
document.body.inert = false;
const active = (job) => ['running', 'queued', 'stopping'].includes(job?.state);
const image = (key) => projectUrl('/assets/') + key + '.png';
const values = () => Object.values(jobs);
const compact = () => view.clientWidth < 690;
const bounds = () => view.getBoundingClientRect();
let jobs = {},
  status = { error: '正在连接本机服务', jobs: [] };
const cached = workspace ? workspace.project.board : legacyBoard();
const board = upgradeBoard(cached?.shots?.length ? cached : { title: '未命名画布', shots: [], serial: 0 });
let tx = 0,
  ty = 0,
  zoom = 1,
  selected,
  space = false,
  hand = false,
  boxing = false,
  drag,
  upload,
  polling;
let layer = 1;
const panels = new Map(),
  materials = new Map(),
  upscalers = new Map(),
  submittingUpscale = new Set(),
  sending = new Set(),
  pendingImages = new Set();
const selection = workspace && shotSelection(board, panels, workspace, {
  move: beginGroupMove,
  enqueue: enqueueSelection,
  duplicate: duplicateSelection,
  remove: confirmRemoveSelection,
});
const materialOf = (s) => board.materials.find((m) => m.id === s?.materialId);
const linked = (m) => board.shots.filter((s) => s.materialId === m.id);
const mediaUsers = (m) => linked(m).filter(s => !isText(s));
const busy = (s) => !isText(s) && pendingImages.has(s?.materialId);
const hasMedia = (m) => !!(m.refs.length || m.clip || m.audio);
const num = (item) => String(item.index).padStart(2, '0');
const materialName = (m) => '素材 ' + num(m);
const shotName = (s) => '镜头 ' + num(s);
const upTargets = (s) => board.upscalers.filter((u) => u.source === s.id);
const upSource = (u) => (u.slot ? board.materials : board.shots).find((s) => s.id === u.source);
const upSourceCard = (u) => u.slot ? materials.get(u.source) : panels.get(u.source)?.result;
const upLocked = (u) => sending.has(u.id) || active(jobs[u.job]);
const panelOf = (m) => materials.get(m.id);
const frames = frameLinks({
  shots: () => board.shots,
  jobOf: (s) => jobs[s.job],
  materialOf,
  name: shotName,
  refresh(s, persist) {
    if (!panels.has(s.id)) return;
    updateShot(s);
    const m = materialOf(s);
    if (m && panelOf(m).dataset.frameUse !== frameUse(m)) refs(m);
    generationButton(s);
    connect();
    if (persist) save();
  },
});

for (const el of document.querySelectorAll('[data-icon]')) el.outerHTML = icon(el.dataset.icon);

// Visiting from another browser must not claim the old project's empty draft
// before the browser that owns the legacy board has had a chance to import it.
let initializing = true;
let edits;
function save(kind) {
  if (initializing && workspace?.original && !cached) return;
  try {
    board.camera = { tx, ty, zoom, width: view.clientWidth, height: view.clientHeight };
    edits?.capture(kind);
    if (workspace) workspace.save(board);
    else localStorage.setItem(KEY, JSON.stringify(board));
  } catch {
    $('#saved').textContent = '草稿保存失败';
  }
}

function point(x, y) {
  return { x: (x - tx) / zoom, y: (y - ty - bounds().top) / zoom };
}
function transform() {
  world.style.transform = 'translate(' + tx + 'px,' + ty + 'px) scale(' + zoom + ')';
  const step = 24 * zoom * (zoom < 0.5 ? 3 : 1);
  view.style.backgroundSize = step + 'px ' + step + 'px';
  view.style.backgroundPosition = tx - step / 2 + 'px ' + (ty - step / 2) + 'px';
  $('#scale').textContent = Math.round(zoom * 100) + '%';
}
function zoomAt(amount, x = view.clientWidth / 2, y = bounds().top + view.clientHeight / 2) {
  const p = point(x, y);
  zoom = Math.min(2.5, Math.max(0.08, amount));
  tx = x - p.x * zoom;
  ty = y - bounds().top - p.y * zoom;
  transform();
  save();
}
function layout(x, y, refMode = false) {
  return compact()
    ? { ref: { x: x + 29, y }, gen: { x, y: y + (refMode ? 428 : 352) } }
    : { ref: { x, y: y + 7 }, gen: { x: x + 470, y } };
}
function elements(shots) {
  if (!shots) return [...nodes.children].filter(el => !el.hidden);
  const list = new Set();
  for (const s of shots) {
    if (upscalers.has(s.id)) {
      list.add(upscalers.get(s.id));
      const result = upSourceCard(s);
      if (result) list.add(result);
      continue;
    }
    const m = materialOf(s);
    if (m && !isText(s)) list.add(panelOf(m));
    const upstream = panels.get(s.frameLink?.source)?.result;
    if (upstream && !isText(s)) list.add(upstream);
    for (const el of Object.values(panels.get(s.id))) list.add(el);
  }
  return [...list];
}
function range(boxes = [...nodes.children]) {
  boxes = boxes.filter(el => !el.hidden);
  return {
    x: Math.min(...boxes.map((el) => el.offsetLeft)),
    y: Math.min(...boxes.map((el) => el.offsetTop)),
    r: Math.max(...boxes.map((el) => el.offsetLeft + el.offsetWidth)),
    b: Math.max(...boxes.map((el) => el.offsetTop + el.offsetHeight)),
  };
}
function fit(shots) {
  fitCards(elements(shots));
}
function fitCards(boxes) {
  const { x, y, r, b } = range(boxes),
    mobile = compact();
  const w = view.clientWidth,
    h = view.clientHeight;
  const pad = mobile ? 24 : w < 920 ? 145 : 185;
  const split = document.body.classList.contains('cut-open');
  zoom = Math.max(0.08, Math.min(1, (w - pad) / (r - x), (h - (split ? 45 : mobile ? 85 : 140)) / (b - y)));
  tx = Math.round((w - (x + r) * zoom) / 2 + (!mobile && w < 1000 ? 22 : 0));
  ty = Math.round((h - (y + b) * zoom) / 2 - (split ? 0 : mobile ? 25 : 15));
  transform();
  save();
}
function move(el, pos) {
  el.style.left = pos.x + 'px';
  el.style.top = pos.y + 'px';
}
function position(s) {
  for (const [key, el] of Object.entries(panels.get(s.id))) move(el, s.pos[key]);
}
function shotLayout(x, y) {
  return { gen: { x, y }, result: compact() ? { x: x + 18, y: y + 496 } : { x: x + 530, y: y + 5 } };
}
// Leave space for the player that replaces the controls when processing finishes.
const layoutHeight = (el) => (el.matches('.upscale') ? Math.max(430, el.offsetHeight) : el.offsetHeight);
function arrange() {
  let y = 0;
  const stack = compact();
  function placeUpscaler(u, x, top) {
    const el = upscalers.get(u.id);
    u.pos = { x, y: top };
    move(el, u.pos);
    return top + layoutHeight(el) + 64;
  }
  function placeShot(s) {
    const group = panels.get(s.id);
    s.pos = shotLayout(stack ? 0 : 470, y);
    if (stack) s.pos.result.y = y + group.gen.offsetHeight + 55;
    position(s);
    y = Math.max(...Object.values(group).map((el) => el.offsetTop + el.offsetHeight)) + 64;
    if (stack && s.job) y = Math.max(y, s.pos.result.y + 430 + 64);
    let next = stack ? y : s.pos.result.y;
    for (const u of upTargets(s)) {
      next = placeUpscaler(u, s.pos.result.x + (stack ? 0 : 490), next);
      y = Math.max(next, y);
    }
  }
  for (const m of board.materials) {
    const el = panelOf(m);
    if (el.hidden) continue;
    const top = y;
    if (stack) y += el.offsetHeight + 58;
    const targets = mediaUsers(m);
    targets.forEach(placeShot);
    for (const u of upTargets(m)) y = placeUpscaler(u, stack ? 18 : 470, y);
    const lastGen = panels.get(targets.at(-1)?.id)?.gen;
    const height = lastGen ? lastGen.offsetTop + lastGen.offsetHeight - top : 0;
    m.pos = stack ? { x: 29, y: top } : { x: 0, y: top + Math.max(0, (height - el.offsetHeight) / 2) };
    move(el, m.pos);
    y = Math.max(y, top + el.offsetHeight + 64) + 30;
  }
  board.shots.filter((s) => !s.materialId || isText(s)).forEach(placeShot);
  for (const u of board.upscalers) if (!upSource(u)) y = placeUpscaler(u, stack ? 18 : 470, y);
  connect();
  fit();
}
function portCenter(el, out, upscale = false) {
  const x = el.offsetLeft,
    y = el.offsetTop,
    w = el.offsetWidth,
    h = el.offsetHeight;
  const ratio = upscale && out && el.matches('.result') ? 0.76 : 0.5;
  return compact() ? { x: x + w * ratio, y: y + (out ? h : 0) } : { x: x + (out ? w : 0), y: y + h * ratio };
}
function curve(a, b) {
  const { x, y } = a,
    { x: u, y: v } = b;
  if (compact()) {
    // Route long vertical branches beside the intervening cards.
    if (v - y > 350 || v <= y) {
      const left = Math.min(x, u) - 232;
      return `M ${x} ${y} C ${x} ${y + 48} ${left} ${y + 8} ${left} ${y + 44} L ${left} ${v - 44} C ${left} ${v - 8} ${u} ${v - 48} ${u} ${v}`;
    }
    const dy = Math.max(18, (v - y) / 2);
    return `M ${x} ${y} C ${x} ${y + dy} ${u} ${v - dy} ${u} ${v}`;
  }
  if (u < x) {
    const mid = Math.abs(v - y) > 440 ? (v + y) / 2 : Math.min(y, v) - 275;
    return `M ${x} ${y} C ${x + 78} ${y} ${x + 78} ${mid} ${x} ${mid} H ${u} C ${u - 78} ${mid} ${u - 78} ${v} ${u} ${v}`;
  }
  const dx = Math.max(42, (u - x) * 0.5);
  return `M ${x} ${y} C ${x + dx} ${y} ${u - dx} ${v} ${u} ${v}`;
}
function connect() {
  const paths = [];
  for (const m of board.materials) {
    const el = panelOf(m);
    if (!el) continue;
    const users = linked(m);
    el.hidden = users.length > 0 && users.every(isText) && !upTargets(m).length;
  }
  for (const s of board.shots) {
    const group = panels.get(s.id);
    if (!group) continue;
    const m = materialOf(s);
    if (m && !isText(s)) {
      const a = portCenter(panelOf(m), true),
        b = portCenter(group.gen, false);
      const d = curve(a, b),
        id = 'link' + s.index;
      paths.push(`<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}">
        <stop stop-color="#92bded"/><stop offset="1" stop-color="#b8e688"/></linearGradient>
        <g class="edge" data-shot="${esc(s.id)}"><title>${materialName(m)} → ${shotName(s)} · 点击更换或断开</title>
        <path class="wire" d="${d}" stroke="url(#${id})"/><path class="hit" d="${d}"/></g>`);
    }
    const source = panels.get(s.frameLink?.source);
    const upstream = source?.result || source?.gen;
    if (upstream && !isText(s)) {
      const d = curve(portCenter(upstream, true), portCenter(group.gen, false));
      paths.push(`<g class="edge frame-edge" data-shot="${esc(s.id)}"><title>上一幕取帧 → ${shotName(s)} · 点击选帧</title>
        <path class="wire" d="${d}" stroke="#ffbe86"/><path class="hit" d="${d}"/></g>`);
    }
    if (group.result)
      paths.push(
        `<path class="wire" d="${curve(portCenter(group.gen, true), portCenter(group.result, false))}" stroke="#bd9fef"/>`,
      );
  }
  for (const u of board.upscalers) {
    const result = upSourceCard(u),
      card = upscalers.get(u.id);
    if (!result || !card) continue;
    const d = curve(portCenter(result, true, true), portCenter(card, false));
    paths.push(`<g class="edge upscale-edge" data-upscale="${esc(u.id)}"><title>${u.slot ? '素材' : '原片'} → 超分 ${num(u)} · 点击更换或断开</title>
      <path class="wire" d="${d}" stroke="var(--aqua)"/><path class="hit" d="${d}"/></g>`);
  }
  $('#links').innerHTML = paths.join('');
}

function select(s, el) {
  selection?.clear();
  selected = s;
  document.querySelector('.node.selected')?.classList.remove('selected');
  if (el) {
    el.classList.add('selected');
    el.style.zIndex = ++layer;
  }
}
function applySuite(s, tier) {
  if (!tier || ![40, 80].includes(tier)) return;
  const id = (isRef(s) ? 'fastomni-' : 'ltx25-') + tier;
  if (!status.remote?.videoModels?.includes(id)) return;
  s.videoModel = id;
  s.method = suiteMethod(id,status.remote);
  if (!s.size || s.size === defaultVideoSize) s.size = tier === 80 ? '1280x720' : '864x480';
}

function add(source = {}, at = null, focus = true, shared = null) {
  const top = nodes.children.length ? range().b + 90 : 0;
  const start = layout(at?.x ?? 0, at?.y ?? top, isRef(source));
  const m = source.frameOnly ? null : shared || makeMaterial(board, source, start.ref);
  const s = {
    id: crypto.randomUUID(),
    index: ++board.serial,
    materialId: m?.id || null,
    pos: shotLayout(start.gen.x, start.gen.y),
    prompt: source.prompt || '',
    mode: source.mode || 'fl2va',
    guideMethod: source.guideMethod,
    ...(source.videoApi ? { videoApi: source.videoApi, localSize: source.localSize, localDuration: source.localDuration } : {}),
    duration: source.duration || 5,
    size: source.size || defaultVideoSize,
    upscale: source.upscale || 'off',
    method: source.method || (isRef(source) ? 'pika6' : 'turbo8'),
    videoModel: source.videoModel || 'h3',
    effects: [...(source.effects || [])],
    seed: source.seed ?? null,
    job: null,
  };
  if (!source.videoModel && !source.videoApi && !source.method && !source.effects?.length)
    applySuite(s, status.remote?.tier);
  if (isSuite(s) && !s.videoApi) {
    if (!isRef(s) && !s.videoModel.startsWith('ltx25-')) s.videoModel = 'ltx25-' + s.videoModel.split('-')[1];
    const valid = s.videoModel.startsWith('fastomni-') ? ['omni8'] : ['ltx8','ltxhd'];
    if (!valid.includes(s.method)) s.method = suiteMethod(s.videoModel,status.remote);
  }
  board.shots.push(s);
  if (shared) refs(m);
  else if (m) mountMaterial(m);
  mount(s);
  select(s, focus ? panels.get(s.id).gen : null);
  if (focus) fit([s]);
  return s;
}
function branch(m, at, prompt = '') {
  if (pendingImages.has(m.id)) return message('正在准备素材，请稍候');
  const siblings = mediaUsers(m);
  const sibling = siblings.find(isRef) || siblings[0];
  const mode = sibling?.mode || m.mode;
  const method = sibling?.method || (isRef(m) ? 'pika6' : 'turbo8');
  const el = panelOf(m);
  const start = compact()
    ? { x: m.pos.x - 29, y: m.pos.y + el.offsetHeight + 58 }
    : { x: m.pos.x + 470, y: m.pos.y };
  const p = at ? { x: at.x - (compact() ? 207 : 0), y: at.y - (compact() ? 0 : 203) } : start;
  const s = add({ mode, method, prompt, videoModel: sibling?.videoModel, duration: sibling?.duration, size: sibling?.size, videoApi: sibling?.videoApi }, null, false, m);
  placeBranch(s, p, at, siblings);
  message(shotName(s) + ' 已连接 ' + materialName(m));
}
function clearPosition(g, p) {
  // Keep the user's manual layout. Move only the new card clear of existing nodes.
  const neighbors = [...nodes.children].filter(
    (n) => n !== g && p.x < n.offsetLeft + n.offsetWidth + 40 && p.x + g.offsetWidth + 40 > n.offsetLeft,
  );
  for (const n of neighbors.sort((a, b) => a.offsetTop - b.offsetTop)) {
    if (p.y < n.offsetTop + layoutHeight(n) + 50 && p.y + layoutHeight(g) + 50 > n.offsetTop)
      p.y = n.offsetTop + layoutHeight(n) + 64;
  }
  return p;
}
function placeBranch(s, p, at, siblings) {
  const g = panels.get(s.id).gen;
  clearPosition(g, p);
  s.pos = shotLayout(p.x, p.y);
  position(s);
  select(s, g);
  connect();
  const rect = g.getBoundingClientRect();
  if (
    !at ||
    rect.right > bounds().right ||
    rect.left < 0 ||
    rect.top < bounds().top ||
    rect.bottom > bounds().bottom
  )
    fit([...siblings, s]);
  else save();
}

function connectFrame(source, target) {
  if (busy(target)) return message('正在准备素材，请稍候');
  if (!source || active(jobs[target.job]) || sending.has(target.id)) return message('请先确认上镜并等待本镜生成结束');
  const wasText = isText(target);
  if (target.studioId && source.studioId && !target.studioTail && studio.previous(target) === source) {
    if (frames.wouldLoop(source, target)) return message('不能将视频接回自身或上游镜头');
    if (!studio.join(target, true)) return;
  } else if (!frames.bind(source, target)) return;
  if (wasText) {
    if (isText(target)) setMode(target, 'fl2va');
    refreshShot(target);
    connect();
  }
  const gen = panels.get(target.id).gen;
  select(target, gen);
  const rect = gen.getBoundingClientRect();
  if (rect.top >= bounds().top && rect.top < bounds().bottom && rect.bottom > bounds().bottom - 64)
    fit([source, target]);
  else save();
  message(shotName(target) + ' 将以 ' + shotName(source) + (target.studioTail ? ' 的剪辑尾帧开场' : ' 的尾帧开场'));
}
function nextShot(source, at) {
  if (jobs[source.job]?.state !== 'done') return message('请先完成上一幕的视频生成');
  const output = panels.get(source.id).result;
  const p = at
    ? { x: at.x - (compact() ? 207 : 0), y: at.y - (compact() ? 0 : 220) }
    : compact()
      ? { x: source.pos.result.x - 18, y: source.pos.result.y + output.offsetHeight + 64 }
      : { x: source.pos.result.x + output.offsetWidth + 110, y: source.pos.result.y };
  const input = continuationSettings(jobs[source.job],status.remote);
  const s = add(input, null, false);
  connectFrame(source, s);
  if (input.frameOnly) return placeBranch(s, p, at, []);
  // Talk and motion control need a fresh audio or video input next to the new shot.
  const m = materialOf(s);
  const left = clearPosition(panelOf(m), {...p});
  m.pos = left;
  move(panelOf(m), left);
  const target = compact() ? {x:left.x - 29, y:left.y + panelOf(m).offsetHeight + 58} :
    {x:left.x + 470, y:left.y};
  placeBranch(s, target, null, []);
}
function outputMenu(source) {
  if (jobs[source.job]?.state !== 'done') return;
  choose(shotName(source) + ' · 视频输出', [
    ['Plus', '新建下一幕', () => nextShot(source), '默认取尾帧作为首帧，不会自动生成'],
    ['Upscale', '接超分节点', () => addUpscaler(source), '连接完整原片，手动开始超分'],
    ...board.shots
      .filter((s) => !frames.wouldLoop(source, s))
      .map((s) => [
        'Film',
        (s.frameLink?.source === source.id ? '选帧 · ' : '连接 ') + shotName(s),
        () => connectFrame(source, s),
        s.prompt.slice(0, 38),
      ]),
  ]);
}
// Follow the chosen material slot, not later preview tab changes. Submissions
// always reference a single immutable asset or completed job.
function materialSlot(m) {
  if (!m || !materials.has(m.id)) return;
  if (isRef(m) && m.viewMedia === 'audio') return null;
  if (isRef(m) && m.viewMedia === 'video') return 'video';
  return m.refs.length ? 'image:' + m.frame : m.clip ? 'video' : null;
}
function slotAsset(m, slot) {
  return slot === 'video' ? m?.clip : m?.refs[Number(slot.slice(6))];
}
function slotName(slot) {
  return slot === 'video' ? '视频' : '图 ' + (Number(slot.slice(6)) + 1);
}
function shiftImageLinks(m, start, offset) {
  // Inserting a middle frame or deleting a preceding picture moves its index.
  for (const u of upTargets(m)) {
    if (!u.slot?.startsWith('image:')) continue;
    const i = Number(u.slot.slice(6));
    if (i >= start) u.slot = 'image:' + (i + offset);
  }
}
function sourceIssue(s, slot) {
  if (!s) return;
  if (pendingImages.has(s.id)) return '正在准备素材，请稍候';
  if (materials.has(s.id)) {
    if (!slot || !slotAsset(s, slot)) return '请先在素材节点选中图片或视频，音频不能超分';
  } else if (jobs[s.job]?.state !== 'done') return '请连接已完成的视频输出';
}
function upscaleFrom(el) {
  const id = el.closest('[data-upscale]')?.dataset.upscale;
  return id && board.upscalers.find((u) => u.id === id);
}
function repaintUpscalers() {
  const running = new Set(
    values()
      .filter(active)
      .map((j) => j.sourceAsset || j.sourceJob)
      .filter(Boolean),
  );
  let changed = false;
  for (const u of board.upscalers) {
    const el = upscalers.get(u.id);
    if (!el) continue;
    const s = upSource(u);
    const key = u.slot ? slotAsset(s, u.slot) : s?.job;
    const original = u.slot ? null : jobs[key];
    const kind = u.preset.slice(0, -1);
    const updated = paintUpscaleCard(el, {
      source: s && (u.slot ? materialName(s) + ' · ' + slotName(u.slot) : shotName(s)),
      slot: u.slot,
      sourceKey: key,
      clipDuration: s?.clipDuration,
      original,
      job: jobs[u.job],
      preset: u.preset,
      locked: upLocked(u),
      busy: running.has(key) || submittingUpscale.has(key),
      ready: u.slot ? !!key && !pendingImages.has(s?.id) : original?.state === 'done' && !sending.has(s?.id),
      missingModel: !!status.upscaleModels && !status.upscaleModels.includes(kind),
    });
    changed ||= updated;
  }
  if (changed) connect();
}
function mountUpscaler(u) {
  const el = createUpscaleCard(num(u), (preset) => {
    if (upLocked(u)) return;
    u.preset = preset;
    repaintUpscalers();
    save();
  });
  el.dataset.upscale = u.id;
  upscalers.set(u.id, el);
  nodes.append(el);
  move(el, u.pos);
}
function addUpscaler(source = null, at = null) {
  const slot = materialSlot(source);
  const issue = sourceIssue(source, slot);
  if (issue) return message(issue);
  clearSelection();
  const near =
    source ||
    (panels.get(selected?.id)?.result ? selected : board.shots.find((s) => panels.get(s.id)?.result));
  const result = slot ? panelOf(source) : panels.get(near?.id)?.result;
  const pos = at
    ? { x: at.x - (compact() ? 189 : 0), y: at.y - (compact() ? 0 : 148) }
    : result
      ? compact()
        ? { x: result.offsetLeft, y: result.offsetTop + result.offsetHeight + 64 }
        : { x: result.offsetLeft + result.offsetWidth + 110, y: result.offsetTop }
      : { x: compact() ? 18 : 470, y: range().b + 70 };
  const u = {
    id: crypto.randomUUID(),
    index: ++board.upscaleSerial,
    pos,
    source: source?.id || null,
    ...(slot && { slot }),
    job: null,
    preset: 'general2',
  };
  board.upscalers.push(u);
  if (slot) refs(source);
  mountUpscaler(u);
  repaintUpscalers();
  const el = upscalers.get(u.id);
  move(el, clearPosition(el, pos));
  select(u, el);
  connect();
  if (!source) fit();
  else {
    const rect = el.getBoundingClientRect();
    if (
      !at ||
      rect.left < 0 ||
      rect.right > bounds().right ||
      rect.top < bounds().top ||
      rect.bottom > bounds().bottom - 64
    )
      fit([u]);
    else save();
  }
}
function linkUpscaler(u, s, slot = materialSlot(s)) {
  if (upLocked(u)) return message('请等待本次超分结束');
  const issue = sourceIssue(s, slot);
  if (issue) return message(issue);
  if (u.source !== (s?.id || null) || u.slot !== slot) {
    const old = u.slot && upSource(u);
    u.source = s?.id || null;
    if (slot) u.slot = slot;
    else delete u.slot;
    u.job = null;
    if (old) refs(old);
    if (slot) refs(s);
  }
  select(u, upscalers.get(u.id));
  repaintUpscalers();
  connect();
  save();
}
function upscaleMenu(u) {
  if (upLocked(u)) return message('请等待本次超分结束');
  const choices = board.shots
    .filter((s) => s.id !== u.source && jobs[s.job]?.state === 'done')
    .map((s) => [
      'Film',
      '连接 ' + shotName(s),
      () => linkUpscaler(u, s),
      '原片 · ' + jobs[s.job].duration + ' 秒',
    ]);
  for (const m of board.materials) {
    for (const item of mediaTypes(m)) {
      if (item.type === 'audio') continue;
      const slot = item.type === 'video' ? 'video' : 'image:' + item.index;
      if (m.id === u.source && slot === u.slot) continue;
      choices.push([slot === 'video' ? 'Film' : 'Image', materialName(m) + ' · ' + item.label,
        () => linkUpscaler(u, m, slot), '直接超分，无需生成镜头']);
    }
  }
  if (u.source) choices.push(['X', '断开来源', () => linkUpscaler(u, null), '保留原文件和生成记录']);
  if (!choices.length) return message('请先上传图片、视频或生成成片');
  choose('超分 ' + num(u) + ' · 选择来源', choices);
}
async function submitUpscale(key, upscale, kind) {
  if (submittingUpscale.has(key)) throw Error('该文件正在提交超分');
  submittingUpscale.add(key);
  repaintUpscalers();
  try {
    const job = kind
      ? await api('/api/upscale/asset', { asset: key, kind, upscale })
      : await api('/api/upscale/' + key, { upscale });
    jobs[job.id] = job;
    return job;
  } finally {
    submittingUpscale.delete(key);
    repaintUpscalers();
  }
}
async function startUpscaler(u) {
  const s = upSource(u);
  if (upLocked(u) || !s || sending.has(s.id) || sourceIssue(s, u.slot)) return;
  const key = u.slot ? slotAsset(s, u.slot) : s.job;
  const kind = u.slot && (u.slot === 'video' ? 'video' : 'image');
  sending.add(u.id);
  try {
    const job = await submitUpscale(key, u.preset, kind);
    u.job = job.id;
    save('sync');
    poll();
  } catch (err) {
    message(err.message);
  } finally {
    sending.delete(u.id);
    repaintUpscalers();
  }
}
function upscaleAction(u, action) {
  if (upLocked(u)) return;
  if (action === 'up-source') return upscaleMenu(u);
  if (action === 'up-unlink') return linkUpscaler(u, null);
  if (action === 'up-start') return startUpscaler(u);
  if (action === 'up-edit') {
    u.job = null;
    repaintUpscalers();
    save();
  }
  if (action === 'up-remove') {
    ask('移除超分节点？', '只移除节点及其连线，原片和超分记录都会保留。', '移除', () => {
      upscalers.get(u.id).remove();
      upscalers.delete(u.id);
      board.upscalers = board.upscalers.filter((item) => item !== u);
      if (u.slot && upSource(u)) refs(upSource(u));
      select(upSource(u) || board.shots[0]);
      connect();
      save();
    });
  }
}
function node(s, key, html) {
  const article = document.createElement('article');
  article.className = 'node ' + key;
  if (selection?.has(s.id)) article.classList.add('batch-selected');
  article.dataset.shot = s.id;
  article.dataset.key = key;
  article.innerHTML = html;
  panels.get(s.id)[key] = article;
  nodes.append(article);
  return article;
}
const portIn = '<i class="port in"></i>',
  portOut = '<i class="port out"></i>';
const btn = (action, symbol, title, cls = '') =>
  '<button class="' +
  cls +
  '" data-do="' +
  action +
  '" title="' +
  title +
  '" aria-label="' +
  title +
  '">' +
  icon(symbol) +
  '</button>';
function head(s, symbol, text, extra) {
  return (
    '<div class="subhead"><span class="tile">' +
    icon(symbol) +
    '</span>' +
    text +
    '<div class="spacer"></div>' +
    extra +
    '</div>'
  );
}
function mountMaterial(m) {
  const el = document.createElement('article');
  el.className = 'node ref';
  el.dataset.material = m.id;
  materials.set(m.id, el);
  nodes.append(el);
  move(el, m.pos);
  refs(m);
}
function handle(side) {
  const hint = side === 'out' ? '拖到镜头或超分节点，拖到空白处新建镜头' : '拖到素材连接，点击更换或断开';
  return `<button class="port socket ${side}" data-socket="${side}" title="${hint}" aria-label="${hint}"></button>`;
}
// A shared material can be a first frame for one shot and a tail for another.
function frameUse(m) {
  const targets = mediaUsers(m);
  if (!targets.some((s) => s.frameLink)) return 'none';
  return targets.every((s) => s.frameLink) ? 'all' : 'mixed';
}
function refs(s) {
  const el = panelOf(s);
  const targets = mediaUsers(s);
  const use = frameUse(s),
    maxPics = use === 'none' ? 3 : 2;
  el.dataset.frameUse = use;
  if (targets.length) s.mode = targets.some(isRef) ? 'ref2va' : 'fl2va';
  const prefix =
    handle('out') +
    head(
      s,
      isRef(s) ? 'Film' : 'Image',
      materialName(s),
      `<span class="small source-count">${targets.length ? targets.length + ' 个镜头' : upTargets(s).length ? '已接超分' : '未连接'}</span>
      <button class="branch gallery-open" data-do="gallery" title="从图库挑选全能参考图片">${icon('LayoutGrid')}图库</button>
      <button class="branch material-upscale" data-do="up-add" title="将当前图片或视频连接到超分节点">${icon('Upscale')}超分</button>
      <button class="branch" data-do="branch" title="新建共用此素材的镜头">${icon('Plus')}镜头</button>` +
        btn('material-menu', 'Ellipsis', '素材操作'),
    );
  if (isRef(s)) {
    el.innerHTML = prefix + referencePanel(s, maxPics);
    return;
  }
  const imgs = s.refs,
    labels =
      use === 'mixed'
        ? ['图 1', '图 2']
        : use === 'all'
          ? imgs.length === 1
            ? ['尾帧']
            : ['中间帧', '尾帧']
          : [['首帧'], ['首帧', '尾帧'], ['首帧', '中间帧', '尾帧']][Math.max(0, imgs.length - 1)];
  s.frame = Math.max(0, Math.min(s.frame, imgs.length - 1));
  el.innerHTML =
    prefix +
    (imgs.length
      ? '<div class="preview"><img draggable="false" alt="引导图预览" src="' +
        image(imgs[s.frame]) +
        '">' +
        '<div class="img-tools"><button data-do="replace">' +
        icon('Replace') +
        '替换</button>' +
        btn('remove', 'Trash2', '移除图片') +
        '</div></div>'
      : '<button class="drop" data-do="pick">' +
        icon('ImagePlus') +
        '<strong>' +
        (use === 'all' ? '添加尾帧（可选）' : '点击上传参考图') +
        '</strong><span>或拖入、粘贴图片</span></button>') +
    '<div class="ref-foot">' +
    (imgs.length
      ? imgs
          .map(
            (id, i) =>
              '<button class="' +
              (s.frame === i ? 'active' : '') +
              '" data-frame="' +
              i +
              '"><img src="' +
              image(id) +
              '" alt="">' +
              labels[i] +
              '</button>',
          )
          .join('')
      : '<button class="make-picture" data-do="make-picture">' + icon('WandSparkles') + '生成图片</button>') +
    '<div class="spacer"></div>' +
    (!isRef(s) && use !== 'all' && imgs.length === 2
      ? '<button data-do="swap-frames" title="对调首帧与尾帧">' + icon('Replace') + '对调首尾</button>'
      : '') +
    (imgs.length < maxPics
      ? '<button data-do="more">' +
        icon('Plus') +
        (use === 'all'
          ? imgs.length
            ? '添加中间帧'
            : '添加尾帧'
          : use === 'mixed'
            ? '添加引导图'
            : imgs.length === 0
              ? '多图引导'
              : imgs.length === 1
                ? '添加尾帧'
                : '添加中间帧') +
        '</button>'
      : '') +
    '</div>';
}
function videoRoute(s) {
  if (s.videoModel === 'infinitetalk') return 'infinitetalk';
  if (isSuite(s)) return s.videoModel + (s.method === 'ltxhd' ? '-hd' : '');
  const base = isRef(s) ? 'ref2va' : s.method;
  if (!s.videoModel || s.videoModel === 'h3') return base;
  return isRef(s) ? 'sulphur3-ref2va' : s.videoModel + '-' + base;
}
function modelIssue(s) {
  if (s.videoApi) return status.videoCatalog?.api.some((m) => m.id === s.videoApi.id)
    ? '' : '请在「管理」中载入视频 API';
  const issue = colabIssue(status);
  if (issue) return issue;
  if (s.studioPending && !isText(s) && !s.frameLink && materialOf(s)?.studioRefs === JSON.stringify(materialOf(s)?.refs))
    return '请先在工作台为此镜头生成或指定分镜图';
  if (!s.videoModel || s.videoModel === 'h3') return '';
  if (s.videoModel === 'infinitetalk') return status.remote?.videoModels?.includes('infinitetalk')
    ? '' : '请连接支持 InfiniteTalk 的 Colab';
  if (isSuite(s)) {
    if (!status.remote) return '请连接 Colab 或切换模型';
    return suiteChoices(isRef(s), status.remote).includes(s.videoModel) ? '' : '请切换适配当前显存的模型';
  }
  if (!status.videoModels?.includes(s.videoModel)) return '请升级测试画布服务后使用 Sulphur-3';
  if (status.remote && !status.remote.videoModels?.includes(isRef(s) ? 'sulphur3' : s.videoModel))
    return '当前 Colab 服务不支持 Sulphur-3';
  return '';
}
function modelRow(s, gen) {
  const models = status.videoCatalog;
  const row = gen.querySelector('.video-model');
  row.hidden = false;
  const sulphur = s.videoModel?.startsWith('sulphur3');
  const h3 = !models || (!isRef(s) && s.method === 'turbo8') ? 'h3' : isRef(s) ? 'ref2va' : s.method;
  const selected = s.videoApi?.id || (isSuite(s) || s.videoModel === 'infinitetalk' ? s.videoModel : sulphur ? isRef(s) ? 'sulphur3' : s.videoModel : h3);
  const option = (id, name, disabled = false) =>
    `<option value="${esc(id)}" ${id === selected ? 'selected' : ''} ${disabled ? 'disabled' : ''}>${esc(name)}</option>`;
  const apiModels = (models?.api || []).map((m) => option(m.id, m.model + ' · ' + m.host));
  if (s.videoApi && !models?.api.some((m) => m.id === selected))
    apiModels.unshift(option(selected, s.videoApi.model + ' · 需载入 API', true));
  const missing = (m) => m && !m.ready && !status.remote;
  const h3Models = models ? models.local.filter((m) => !m.id.startsWith('sulphur3')).map((m) =>
    option(m.id === 'turbo8' ? 'h3' : m.id, m.label + (missing(m) ? ' · 缺文件' : ''), missing(m))).join('')
    : option('h3', 'MiniMax H3');
  const other = (isRef(s) ? ['sulphur3'] : ['sulphur3', 'sulphur3-bf16']).map((key) => {
    const shot = { ...s, videoApi: null, videoModel: key };
    const route = models?.local.find((m) => m.id === videoRoute(shot));
    return option(key, modelName(shot) + (missing(route) ? ' · 缺文件' : ''));
  }).join('');
  const matching = suiteChoices(isRef(s), status.remote);
  const recommended = (isRef(s) ? 'fastomni-' : 'ltx25-') + status.remote?.tier;
  const cloud = matching.map(id => option(id, suiteModels[id] + (id === recommended ? ' · 推荐' : '')));
  if (isRef(s) && (status.remote?.videoModels?.includes('infinitetalk') || s.videoModel==='infinitetalk'))
    cloud.push(option('infinitetalk','InfiniteTalk · 单人对白'));
  if (!s.videoApi && isSuite(s) && !matching.includes(selected))
    cloud.unshift(option(selected, suiteModels[selected] + ' · 当前不可用', true));
  row.innerHTML = `<label>视频模型<select name="videoModel" aria-label="视频模型">
    ${cloud.length ? '<optgroup label="Colab · A100 方案">' + cloud.join('') + '</optgroup>' : ''}
    <optgroup label="${status.remote ? 'Colab' : '本地 · ComfyUI'}">${h3Models}${other}</optgroup>
    ${models ? '<optgroup label="视频 API">' + apiModels.join('') + option('configure', '＋ 配置视频 API…') + '</optgroup>' : ''}
    </select></label>${models ? '<button data-do="video-models" title="检测本地模型或配置视频 API">管理</button>' : ''}`;
}

function switchVideoModel(s, id) {
  const apiModel = status.videoCatalog?.api.find((m) => m.id === id);
  if (apiModel) {
    if (!s.videoApi) {
      s.localSize = s.size || defaultVideoSize;
      s.localDuration = s.duration;
    }
    s.videoApi = apiModel;
    if (s.frameLink && apiModel.provider === 'videos' && isRef(s)) setMode(s, 'fl2va');
    const orientation = (size) => {
      const [w, h] = size.split('x').map(Number);
      return Math.sign(w - h);
    };
    const { sizes, durations } = apiModel;
    if (!sizes.includes(s.size))
      s.size = sizes.find((size) => orientation(size) === orientation(s.size || defaultVideoSize)) || sizes[0];
    if (!durations.includes(s.duration))
      s.duration = durations.reduce((a, b) => Math.abs(b - s.duration) < Math.abs(a - s.duration) ? b : a);
    message(apiModel.model + ' · ' + resolution(null, s.size) + ' · ' + s.duration + ' 秒');
  } else {
    const cloud = suiteChoices(isRef(s), status.remote).includes(id);
    const talk = isRef(s) && id === 'infinitetalk' && status.remote?.videoModels?.includes(id);
    if (!cloud && !talk && !['h3', 'sulphur3', 'sulphur3-bf16', 'pika6', 'turbo4', 'ref2va'].includes(id)) return;
    if (s.videoApi) {
      s.size = s.localSize || defaultVideoSize;
      s.duration = s.localDuration || 5;
      delete s.videoApi;
      delete s.localSize;
      delete s.localDuration;
    }
    if (cloud || talk) {
      if (talk) {
        const [w,h] = (s.size || defaultVideoSize).split('x').map(Number);
        s.size = w < h ? '480x864' : '864x480';
      }
      s.method = talk ? 'talk6' : suiteMethod(id,status.remote);
      s.effects = [];
      s.upscale = 'off';
      delete s.guideMethod;
    } else if (isSuite(s) || s.videoModel === 'infinitetalk') {
      s.method = isRef(s) ? 'pika6' : 'turbo8';
      delete s.guideMethod;
    }
    s.videoModel = cloud || talk || id.startsWith('sulphur3') ? id : 'h3';
    if (s.videoModel === 'h3' && status.videoCatalog) {
      if (id === 'ref2va') setMode(s, 'ref2va');
      else {
        if (isRef(s)) setMode(s, 'fl2va');
        s.method = id === 'h3' ? 'turbo8' : id;
      }
    }
  }
  if (s.frameLink) frames.watch(s);
  if (materialOf(s)) refreshMedia(materialOf(s));
  else {
    refreshShot(s);
    connect();
  }
  save();
  if (compact()) fit([s]);
}

async function manageVideoModels(s) {
  try {
    const { manageModels } = await import('./video-models.js');
    await manageModels(s.videoApi, (data, choice) => {
      status.videoCatalog = { local: data.routes, api: data.choices };
      board.shots.forEach(refreshShot);
      if (choice && board.shots.includes(s)) switchVideoModel(s, choice.id);
    });
  } catch (e) {
    message(e.message);
  }
}

function videoApiIssue(s) {
  if (!s.videoApi || isText(s)) return '';
  const m = materialOf(s);
  const count = (m?.refs.length || 0) + Number(!!s.frameLink);
  if (s.videoApi.provider === 'videos' && (isRef(s) || count > 1))
    return '此接口支持文生视频或单张首帧，请切换生成模式或减少参考图';
  if (isRef(s) && s.videoApi.provider === 'ark' && m?.clip)
    return '暂不向方舟发送本地视频，请移除视频参考或更换模型';
  if (!isRef(s) && count > 2) return '首尾帧模式最多两张图片，多图参考请切换全能参考';
  return '';
}

function uploadNotice(shots) {
  const targets = new Set(shots.filter((s) => s.videoApi).map((s) => s.videoApi.model + ' @ ' + s.videoApi.host));
  if (!targets.size) return '';
  return '将向 ' + [...targets].join('、') + ' 发送对应镜头的提示词和所用参考素材，服务商可能计费。停止本地等待不会撤销已提交的任务。';
}

function settingsRow(s) {
  const gen = panels.get(s.id).gen;
  modelRow(s, gen);
  const minSeconds = s.videoModel?.startsWith('ltx25-') ? 2 : 5;
  if (!s.videoApi && s.duration < minSeconds) s.duration = minSeconds;
  const durations = s.videoApi?.durations || Array.from({length: 16 - minSeconds}, (_, i) => i + minSeconds);
  const sulphur = !s.videoApi && s.videoModel?.startsWith('sulphur3');
  const note = gen.querySelector('.model-note');
  note.hidden = !sulphur;
  note.textContent = isRef(s) ? 'Ref2VA 试验版 · 未经专项训练，将使用独立的 BF16 权重。'
    : s.videoModel === 'sulphur3-bf16' ? 'BF16 原版 · 主模型 37.46 GiB，L4 建议选 W4A8。'
    : 'W4A8 量化版 · 主模型 10.65 GiB，适合低显存环境。';
  if (!s.videoApi && s.videoModel === 'infinitetalk') {
    note.hidden = false;
    note.textContent = '口型驱动 · 请连接单人画面或上镜尾帧，并添加本镜对白录音。';
  }
  if (!s.videoApi && isSuite(s)) {
    note.hidden = false;
    note.textContent = s.videoModel.startsWith('fastomni-') ? '全能参考 · 8 步，至少添加一张图片或一段视频。'
      : s.videoModel.startsWith('union-') ? '动作控制 · 单人动作视频 + 可选首帧，请关闭参考音轨。'
      : s.method === 'ltxhd' ? '两阶段 · 低分辨率生成后放大 2 倍并细化至所选尺寸。'
      : '蒸馏 8 步 · 可在「参数」开启两阶段放大。';
  }
  gen.querySelector('.gen-foot').innerHTML =
    '<label class="combo">' +
    icon('Clock3') +
    esc(s.duration) +
    ' 秒' +
    icon('ChevronDown') +
    '<select aria-label="视频时长">' +
    durations.map((n) => `<option value="${esc(n)}" ${s.duration === n ? 'selected' : ''}>${esc(n)} 秒</option>`).join('') +
    '</select></label>' +
    videoSizeField(s, s.videoApi?.sizes || (s.videoModel === 'infinitetalk' ? ['864x480','480x864'] : status.videoSizes)) +
    '<div class="spacer"></div>' +
    '<button data-do="settings" class="settings ' +
    ((s.upscale && s.upscale !== 'off') || (!s.videoApi && (s.effects.length || s.method !== 'turbo8' || s.seed != null))
      ? 'tuned'
      : '') +
    '" title="' +
    esc(s.videoApi?.model || methodName(s.method)) + (s.upscale && s.upscale !== 'off' ? ' · 超分后 ' + resolution(s.upscale, s.size) : '') +
    '">' +
    icon('SlidersHorizontal') +
    '参数</button>';
}
function paintVoice(s) {
  const button=panels.get(s.id)?.gen?.querySelector('[data-do=voice-panel]');
  if(button)button.innerHTML=voiceStrip(board,s);
}
function updateShot(s) {
  paintVoice(s);
  const g = panels.get(s.id).gen;
  const m = materialOf(s);
  const chip = g.querySelector('.source-chip');
  const thumb = m?.refs.length
    ? m.refs.map((id) => `<img src="${esc(image(id))}" draggable="false" alt="">`).join('')
    : icon(m?.clip ? 'Film' : 'Image');
  const role =
    s.frameLink && !isRef(s) && m?.refs.length ? (m.refs.length === 1 ? ' · 尾帧' : ' · 中间及尾帧') : '';
  chip.innerHTML =
    thumb + (m ? materialName(m) + role : s.frameLink ? '加参考图' : '连接素材') + icon('ChevronDown');
  chip.title = m ? '更换或断开素材连接' : '选择已有素材或新建素材';
  g.classList.toggle('detached', !m);
  g.querySelector('[data-do=shot-gallery]').hidden = !!m || isText(s);
  const previous = g.querySelector('[data-do=previous-frame]');
  previous.hidden = !!(s.frameLink && !isText(s)) || board.shots.indexOf(s) < 1;
  previous.title = isText(s) ? '切换至图生视频，用上一镜尾帧开场' : '也可以在上一镜生成前连线，一起排队';
  frames.paint(s, g.querySelector('.frame-strip'));
  updateGenerator(s, g, combinedMedia(s, m));
  checkBindings(s);
}
// Never silently change a prompt when a shared input is removed or rewired.
function checkBindings(s) {
  const g = panels.get(s.id).gen;
  const warning = g.querySelector('.binding-warning');
  const tags = new Set(Array.from(g.querySelectorAll('[data-insert]'), (el) => el.dataset.insert));
  if (s.frameLink && isRef(s)) tags.add('<Picture ' + ((materialOf(s)?.refs.length || 0) + 1) + '>');
  const missing =
    isRef(s) &&
    (s.materialId || s.frameLink) &&
    s.prompt.match(/<(?:Picture|Video|Audio)\s+\d+>/g)?.find((tag) => !tags.has(tag));
  warning.hidden = !missing;
  warning.textContent = missing ? '缺少 ' + missing + '，请检查素材或提示词' : '';
  return missing;
}
function mount(s, redraw = true) {
  panels.set(s.id, {});
  const g = node(
    s,
    'gen',
    handle('in') +
      head(
        s,
        'Clapperboard',
        selectors,
        '<span class="tag"></span>' + btn('menu', 'Ellipsis', '镜头操作'),
      ) +
      '<div class="model-note" hidden></div>' +
      '<button data-do="previous-frame" class="previous-frame" hidden>' + icon('Film') + '接上镜尾帧</button>' +
      '<div class="frame-strip" hidden></div><div class="prompt"><div class="field-caption"><span class="shot-no">' +
      shotName(s) +
      '</span><button class="source-chip" data-do="link"></button>' +
      '<button class="branch gallery-open" data-do="shot-gallery" hidden>' + icon('LayoutGrid') + '图库</button>' +
      '<div class="spacer"></div><button class="example" data-do="example">' +
      icon('WandSparkles') +
      '示例提示词</button></div>' +
      '<textarea aria-label="提示词" rows="4" maxlength="6000" placeholder="描述你想要的画面、动作和镜头运动…"></textarea><div class="chars"></div></div>' +
      '<div class="bindings" hidden></div><div class="binding-warning" hidden></div><div class="video-model" hidden></div><button data-do="voice-panel" class="canvas-voice" title="角色台词、试听与配音合成"></button><div class="gen-foot"></div><button class="primary" data-do="generate"></button>',
  );
  if(s.studioId) {
    const link=document.createElement('button');
    link.className='studio-jump';
    link.textContent=s.studioLabel;
    link.title='查看此镜的参考素材、逐秒动作与对白';
    link.onclick=e=>{e.stopPropagation();studio.open(s.studioId);};
    g.querySelector('.prompt').before(link);
  }
  const field = g.querySelector('textarea');
  field.value = s.prompt;
  field.oninput = () => {
    s.prompt = field.value;
    const wasHidden = g.querySelector('.binding-warning').hidden;
    checkBindings(s);
    if (wasHidden !== g.querySelector('.binding-warning').hidden) connect();
    g.querySelector('.chars').textContent = s.prompt.length + ' / 6000';
    save('prompt:' + s.id);
  };
  field.onblur = () => edits?.endTyping();
  g.querySelector('.chars').textContent = s.prompt.length + ' / 6000';
  settingsRow(s);
  updateShot(s);
  renderJob(s, redraw);
}
function generationButton(s) {
  const group = panels.get(s.id);
  const button = group.gen.querySelector('[data-do=generate]');
  const j = jobs[s.job];
  const processing = active(j) || sending.has(s.id);
  const issue = modelIssue(s);
  const waiting = !s.videoApi && videoRoute(s) === 'ref2va' && status.refReady === false;
  const notice = !s.videoApi && !processing && !issue && weightNotice(status, videoRoute(s));
  button.title = notice?.detail || issue || '';
  group.gen.querySelector('[name=videoModel]').disabled = processing;
  const hint =
    status.refProgress == null
      ? (status.remote ? 'Colab 缺少 Ref2VA' : '请点顶部状态下载模型')
      : status.refProgress >= 100
        ? '正在核对权重'
        : '权重下载 ' + status.refProgress + '%';
  const frameStatus = frames.blocked(s);
  const missingSource = !isText(s) && !s.materialId && !s.frameLink;
  button.disabled = processing || !!issue || waiting || busy(s) || missingSource || !!frameStatus;
  const html = processing
    ? icon('LoaderCircle') + (active(j) ? label(j) : '提交中')
    : issue ? issue : frameStatus
      ? frameStatus
      : missingSource
        ? '请先连接素材'
        : busy(s)
          ? '正在准备素材…'
          : waiting
            ? icon('Download') + hint
            : icon('Sparkles') + (notice?.label || '生成视频') +
              '<span class="key">⌘ ↵</span>';
  if (button.dataset.render !== html) {
    button.innerHTML = html;
    button.dataset.render = html;
  }
}
function renderJob(s, redraw = true) {
  const group = panels.get(s.id),
    j = jobs[s.job],
    g = group.gen;
  generationButton(s);
  if (j) {
    if (!group.result) {
      g.insertAdjacentHTML('beforeend', portOut);
      node(s, 'result', '');
    }
    const result = group.result;
    const rank = j.state === 'queued' ? label(j) : '';
    if (result.dataset.state !== j.state || result.dataset.id !== j.id || j.state === 'running' ||
        result.dataset.rank !== rank) {
      result.dataset.rank = rank;
      result.dataset.state = j.state;
      result.dataset.id = j.id;
      result.innerHTML =
        portIn +
        (j.state === 'done'
          ? '<button class="port socket out output-port" data-socket="output" aria-label="拖到下一个镜头取帧" title="拖到镜头或空白处，自动提取尾帧"></button>' +
            '<button class="port socket out upscale-out" data-socket="up-out" aria-label="拖出原片连接超分" title="拖到空白处新建超分节点，或接到已有超分节点"></button>'
          : '') +
        head(s, 'Film', '视频输出', '<span class="small">' + resolution(null, j.size) + ' · ' + j.duration + ' 秒 · 24 fps</span>' + removeRecordButton(j, true)) +
        (j.state === 'done'
          ? video(j) +
            '<div class="output-branches"><button class="continue-shot" data-do="next-shot">' +
            icon('Plus') +
            '用尾帧续接下一幕</button><button class="attach-upscale" data-do="up-add" title="新建超分节点，也可从青色圆点拖线">' +
            icon('Upscale') +
            '接超分</button></div>'
          : progress(j)) +
        '<div class="row"><span class="detail">' +
        (j.mode === 'ref2va' && !j.videoModel ? 'Ref2VA · ' : j.mode === 't2va' ? '文生视频 · ' : '') +
        modelName(j) + ' · ' + esc(j.model || methodName(j.method)) +
        '</span><div class="spacer"></div>' +
        jobControls(j, true) +
        '</div>';
    }
  } else if (group.result) {
    group.result.querySelector('video')?.pause();
    group.result.remove();
    delete group.result;
    g.querySelector('i.port.out')?.remove();
  }
  position(s);
  if (redraw) connect();
}
function discardMaterial(m) {
  if (linked(m).length || upTargets(m).length) return;
  panelOf(m).remove();
  materials.delete(m.id);
  board.materials = board.materials.filter((other) => other !== m);
  if (selected === m) select(board.shots[0]);
}
function beginGroupMove(shots) {
  const group = shotGroup(board, shots);
  const scale = zoom;
  let dx = 0;
  let dy = 0;
  // Preview in the DOM only. Async frame updates can save the board mid-drag.
  // Commit even the reserved position for a result that hasn't appeared yet.
  function paint(x, y, commit = false) {
    function place(el, pos) {
      const next = { x: pos.x + x, y: pos.y + y };
      if (el) move(el, next);
      if (commit) Object.assign(pos, next);
    }
    for (const s of shots) {
      const cards = panels.get(s.id);
      place(cards.gen, s.pos.gen);
      place(cards.result, s.pos.result);
    }
    for (const m of group.materials) place(panelOf(m), m.pos);
    for (const u of group.upscalers) place(upscalers.get(u.id), u.pos);
    connect();
  }
  return {
    preview(x, y) {
      dx = x / scale;
      dy = y / scale;
      paint(dx, dy);
    },
    finish(commit) {
      if (!commit) return paint(0, 0);
      paint(dx, dy, true);
      save();
    },
  };
}

function editableGroup(group) {
  const reason = group.shots.some((s) => active(jobs[s.job]) || sending.has(s.id))
    ? '请先等待选中的镜头完成或停止生成'
    : group.upscalers.some(upLocked)
      ? '请等待关联的超分任务完成'
      : group.shots.some(busy)
        ? '请等待素材准备完成'
        : '';
  if (reason) message(reason);
  return !reason && group.shots.length > 0;
}

function duplicateSelection(shots) {
  const group = shotGroup(board, shots);
  if (!editableGroup(group)) return;
  const copies = duplicateGroup(board, group, range().b + 90);
  const used = new Set(shots.map((s) => s.materialId));
  for (const m of board.materials) if (used.has(m.id)) refs(m);
  for (const s of copies.shots) mount(s, false);
  copies.upscalers.forEach(mountUpscaler);
  repaintUpscalers();
  connect();
  if (hand) mode(false, false);
  selected = copies.shots[0];
  selection.replace(copies.shots);
  // Fit only the new cards. Their shared inputs may be far away on the canvas.
  fitCards([
    ...copies.shots.flatMap((s) => Object.values(panels.get(s.id))),
    ...copies.upscalers.map((u) => upscalers.get(u.id)),
  ]);
  edits.capture('copy');
  message('已复制 ' + shots.length + ' 个镜头，可拖动副本调整位置');
}

function confirmRemoveSelection(shots) {
  const group = shotGroup(board, shots);
  if (!editableGroup(group)) return;
  const effects = [
    group.upscalers.length && `同时移除 ${group.upscalers.length} 个关联超分节点。`,
    group.downstream.length && `将断开 ${group.downstream.length} 个未选镜头的上一幕取帧连线。`,
    '保留素材文件、共用素材节点、成片和生成记录。',
  ].filter(Boolean).join('');
  dialog(
    `删除选中的 ${shots.length} 个镜头？`,
    `<form id="project-form">
      <p class="detail">${effects}</p>
      <div class="row"><div class="spacer"></div><button type="button" autofocus>取消</button>
      <button class="primary remove-project" id="confirm-delete-selection">确认删除</button></div>
    </form>`,
  );
  $('#project-form [type=button]').onclick = () => $('#modal').close();
  $('#project-form').onsubmit = (e) => {
    e.preventDefault();
    $('#modal').close();
    removeGroup(group, true);
  };
}

function removeGroup(group, removeUpscalers = false) {
  if (!editableGroup(group)) return;
  clearSelection();
  const affected = new Set();
  for (const s of group.shots) {
    affected.add(s.materialId);
    Object.values(panels.get(s.id)).forEach((el) => el.remove());
    panels.delete(s.id);
  }
  board.shots = board.shots.filter((s) => !group.ids.has(s.id));
  for (const u of group.upscalers) {
    if (removeUpscalers) {
      upscalers.get(u.id).remove();
      upscalers.delete(u.id);
    } else {
      u.source = null;
      u.job = null;
    }
  }
  if (removeUpscalers) board.upscalers = board.upscalers.filter((u) => !group.ids.has(u.source));
  // Invalidate pending frame callbacks before redrawing or saving anything.
  for (const target of group.downstream) {
    delete target.frameLink;
    affected.add(target.materialId);
    refreshShot(target);
  }
  for (const m of board.materials) {
    if (!affected.has(m.id)) continue;
    if (!linked(m).length && !hasMedia(m)) discardMaterial(m);
    else refs(m);
  }
  repaintUpscalers();
  if (!board.shots.length) add({}, null, false);
  select(board.shots[0]);
  connect();
  fit();
}

function shotTail(s, shots) {
  const tail = frameDependency(s, board, shots, jobs);
  if (tail && s.studioTail && (isRef(s) ? materialOf(s)?.refs.length : (materialOf(s)?.refs.length || 0) > 1))
    throw Error(isRef(s) ? '全能参考续拍请先移除多余静态图' : '短剧续拍使用上镜剪辑尾帧作首帧，最多额外指定 1 张目标尾帧');
  return tail;
}

function batchInput(s, shots) {
  if (modelIssue(s)) throw Error(modelIssue(s));
  if (!board.shots.includes(s) || active(jobs[s.job]) || sending.has(s.id)) throw Error('镜头已移除或正在生成');
  if (busy(s)) throw Error('素材正在上传，请稍候');
  const tail = shotTail(s, shots);
  const issue = !tail && frames.blocked(s);
  if (issue) throw Error(issue);
  if (!s.prompt.trim()) throw Error('请先填写提示词');
  const material = materialOf(s);
  if (!isText(s) && !s.frameLink && !material?.refs.length && !(isRef(s) && (material?.clip || material?.audio)))
    throw Error('请先连接参考素材');
  if (checkBindings(s)) throw Error('请补齐提示词引用的素材');
  const issueApi = videoApiIssue(s);
  if (issueApi) throw Error(issueApi);
  return jobInput(s, material, tail);
}

function enqueueSelection(shots) {
  const prepare = () => shots.map((s) => {
    try {
      return batchInput(s, shots);
    } catch (err) {
      throw Error(shotName(s) + ' · ' + err.message);
    }
  });
  try {
    prepare();
  } catch (err) {
    return message(err.message);
  }
  const info = uploadNotice(shots) + '将按画布顺序逐个生成，使用提交时的素材和参数。' +
    (shots.some(s => !isText(s) && s.frameLink) ? '连续镜头会等待本次上镜出片，按尾帧或选定帧对齐下一镜首帧。' : '') +
    (status.queue?.paused ? '队列已暂停，需点击「继续队列」才会开始。' : '已有生成记录会保留。');
  ask('将 ' + shots.length + ' 个镜头加入队列？', info, '确认加入', async () => {
    const items = prepare();
    for (const s of shots) {
      sending.add(s.id);
      renderJob(s);
    }
    repaintUpscalers();
    try {
      const submitted = await api('/api/jobs/batch', items);
      for (const [i, job] of submitted.entries()) {
        jobs[job.id] = job;
        shots[i].job = job.id;
      }
      for (const s of shots) frames.targets(s).forEach(frames.watch);
      save();
      clearSelection();
      queuePanel.open();
      poll();
    } finally {
      for (const s of shots) {
        sending.delete(s.id);
        if (panels.has(s.id)) renderJob(s);
      }
      repaintUpscalers();
    }
  });
}

async function generate(s) {
  if (!s || active(jobs[s.job]) || sending.has(s.id)) return;
  if (busy(s)) return message('参考素材正在上传，请稍候');
  if (modelIssue(s)) return message(modelIssue(s));
  if (!s.videoApi && videoRoute(s) === 'ref2va' && status.refReady === false) return message('Ref2VA 权重尚未就绪，可先准备参考素材');
  const m = materialOf(s);
  const frameStatus = frames.blocked(s);
  if (frameStatus) return message(frameStatus);
  if (!isText(s) && !m && !s.frameLink) return sourceMenu(s);
  if (!isText(s) && !s.frameLink && !m.refs.length && !(isRef(s) && (m.clip || m.audio))) {
    message(isRef(s) ? '请先添加一种参考素材' : '请先添加一张首帧参考图');
    pick(m);
    return;
  }
  if (!s.prompt.trim()) {
    message('请先填写提示词');
    panels.get(s.id).gen.querySelector('textarea').focus();
    return;
  }
  if (checkBindings(s)) {
    panels.get(s.id).gen.querySelector('textarea').focus();
    return message('请先补齐提示词引用的素材，或修改提示词');
  }
  const issueApi = videoApiIssue(s);
  if (issueApi) return message(issueApi);
  if (s.videoApi && !window.confirm(uploadNotice([s]) + '\n确认加入生成队列？')) return;
  sending.add(s.id);
  renderJob(s);
  repaintUpscalers();
  try {
    const job = await api('/api/jobs', jobInput(s, m, shotTail(s, [])));
    jobs[job.id] = job;
    s.job = job.id;
    renderJob(s);
    frames.targets(s).forEach(frames.watch);
    fit([s]);
    save();
    poll();
  } catch (e) {
    message(e.message);
  } finally {
    sending.delete(s.id);
    renderJob(s);
    repaintUpscalers();
  }
}
function pick(s, mode = 'add') {
  upload = { s, mode, frame: s.frame };
  $('#file').accept = accepted(s, mode);
  $('#file').multiple = mode === 'add' || mode === 'image';
  $('#file').value = '';
  $('#file').click();
}
function refreshShot(s) {
  settingsRow(s);
  updateShot(s);
  generationButton(s);
}
function refreshMedia(m) {
  const targets = linked(m);
  panelOf(m).hidden = false;
  refs(m);
  for (const s of targets) {
    refreshShot(s);
    if (!isText(s) && compact() && s.pos.gen.y >= m.pos.y && Math.abs(s.pos.gen.x + 29 - m.pos.x) < 380) {
      const offset = m.pos.y + panelOf(m).offsetHeight + 42 - s.pos.gen.y;
      if (offset > 0) {
        s.pos.gen.y += offset;
        s.pos.result.y += offset;
      }
      const min = s.pos.gen.y + panels.get(s.id).gen.offsetHeight + 42;
      if (s.pos.result.y < min) s.pos.result.y = min;
      position(s);
    }
  }
  connect();
}
function syncMedia(m) {
  const pulled = pullFromCanvas(board, m);
  refreshMedia(m);
  if (pulled) studio.reflect();
  repaintUpscalers();
  save();
  const n = linked(m).length;
  if (n > 1) message(materialName(m) + ' 已同步到 ' + n + ' 个镜头');
}
function chooseGallery(m, detachedShot) {
  const targets = m ? mediaUsers(m) : [detachedShot];
  const existing = m ? [...m.refs] : [];
  const usesFrame = targets.some(s => s.frameLink);
  openGallery({
    name: m ? materialName(m) : shotName(detachedShot),
    refs: existing,
    count: targets.length,
    usesFrame,
    hasPrompt: targets.some(s => s.prompt.trim()),
    apply(ids, description) {
      const current = m ? mediaUsers(m) :
        board.shots.filter(s => s === detachedShot && !isText(s) && !materialOf(s));
      if ((m && (!board.materials.includes(m) || pendingImages.has(m.id) || m.refs.join() !== existing.join())) ||
          current.length !== targets.length || current.some((s, i) => s !== targets[i]) ||
          current.some(s => s.frameLink) !== usesFrame)
        throw Error('素材或关联镜头已变化，请重新打开图库。');
      if (!ids.length || existing.length + ids.length + Number(usesFrame) > 3)
        throw Error('图片和上一镜取帧合计最多 3 张。');
      if (new Set([...existing, ...ids]).size !== existing.length + ids.length)
        throw Error('选中了已有的参考图，请移除重复图片。');
      const prompts = targets.map(s => {
        let text = s.prompt;
        // In Ref2VA the upstream frame follows all images on the shared node.
        if (isRef(s) && s.frameLink)
          text = text.replaceAll('<Picture ' + (existing.length + 1) + '>',
            '<Picture ' + (existing.length + ids.length + 1) + '>');
        if (description) text = [text, description].filter(Boolean).join('\n');
        if (text.length > 6000) throw Error(shotName(s) + ' 提示词已超出 6000 字，请取消补充图片用途。');
        return text;
      });
      // Closing the picker without importing must leave a detached shot untouched.
      if (!m) m = newMaterial(detachedShot);
      m.frame = existing.length;
      m.viewMedia = 'image';
      m.mode = 'ref2va';
      m.refs.push(...ids);
      if (!targets.length) branch(m, null, description);
      const shots = mediaUsers(m);
      for (const [i, s] of shots.entries()) {
        setMode(s, 'ref2va');
        if (s.frameLink) frames.watch(s);
        s.prompt = prompts[i] ?? description;
        const g = panels.get(s.id).gen;
        g.querySelector('textarea').value = s.prompt;
        g.querySelector('.chars').textContent = s.prompt.length + ' / 6000';
      }
      syncMedia(m);
      if (compact() || !targets.length) fit(shots);
      message('已加入 ' + ids.length + ' 张参考图，' + shots.length + ' 个镜头使用全能参考');
    },
  });
}
async function importImages(m, files, mode = 'add', frame = m.frame) {
  if (!files.length || !materials.has(m.id)) return;
  if (pendingImages.has(m.id)) return message('正在读取参考素材');
  pendingImages.add(m.id);
  repaintUpscalers();
  linked(m).forEach(generationButton);
  const el = panelOf(m);
  el.classList.add('uploading');
  const before = isRef(m);
  try {
    const { notice, insertedAt } = await uploadMedia(m, files, mode, frame, frameUse(m) !== 'none');
    if (insertedAt !== undefined) shiftImageLinks(m, insertedAt, 1);
    if (!before && isRef(m)) {
      for (const s of mediaUsers(m)) setMode(s, 'ref2va');
    }
    syncMedia(m);
    if (notice) message(notice);
  } catch (e) {
    message(e.message);
  } finally {
    pendingImages.delete(m.id);
    repaintUpscalers();
    linked(m).forEach(generationButton);
    el.classList.remove('uploading');
  }
}
$('#file').onchange = (e) => {
  if (upload && board.materials.includes(upload.s)) {
    importImages(upload.s, [...e.target.files], upload.mode, upload.frame);
  }
};
function shotFrom(el) {
  const id = el.closest('.node')?.dataset.shot;
  return id && board.shots.find((s) => s.id === id);
}
function materialFrom(el) {
  const id = el.closest('.ref')?.dataset.material;
  return id && board.materials.find((m) => m.id === id);
}
nodes.addEventListener('focusin', (e) => {
  const item = upscaleFrom(e.target) || materialFrom(e.target) || shotFrom(e.target);
  if (item && selected !== item) select(item, e.target.closest('.node'));
});
const current = () => selected || board.shots[0];
const sourceFor = (item) => (materials.has(item.id) ? item : materialOf(item));

function rewire(s, m) {
  if (isText(s) && m) return message('请先切换到图生视频或全能参考');
  const old = materialOf(s);
  if (old === m) return;
  if (s.frameLink && m?.refs.length >= 3) return message('上一幕取帧占用一张图，最多另接两张图片');
  if (busy(s) || pendingImages.has(m?.id)) return message('请稍候，正在准备素材');
  s.materialId = m?.id || null;
  if (old) {
    if (m && !linked(old).length && !hasMedia(old)) discardMaterial(old);
    else refreshMedia(old);
  }
  if (m) {
    // A new, untouched shot follows the reference mode. Configured shots keep their settings.
    const blank =
      !s.prompt && !s.job && s.method === 'turbo8' && !s.effects.length && s.seed == null && s.duration === 5;
    if (isRef(m) && (blank || (!m.refs.length && (m.clip || m.audio)))) setMode(s, 'ref2va');
    refreshMedia(m);
  } else {
    refreshShot(s);
    connect();
  }
  select(s, panels.get(s.id).gen);
  save();
  message(shotName(s) + (m ? ' 已连接 ' + materialName(m) : ' 已断开素材连接'));
}
function newMaterial(s, original) {
  const x = compact() ? s.pos.gen.x + 29 : s.pos.gen.x - 470;
  let y = compact() ? s.pos.gen.y - 430 : s.pos.gen.y;
  for (const n of [...nodes.children].sort((a, b) => b.offsetTop - a.offsetTop)) {
    if (
      x + 390 > n.offsetLeft &&
      x < n.offsetLeft + n.offsetWidth + 34 &&
      y + 420 > n.offsetTop &&
      y < n.offsetTop + n.offsetHeight + 34
    )
      y = n.offsetTop - 430;
  }
  const m = makeMaterial(board, original || s, { x, y });
  mountMaterial(m);
  rewire(s, m);
  fit([s]);
  return m;
}
function sourceMenu(s) {
  const m = materialOf(s);
  const choices = board.materials
    .filter((other) => other !== m)
    .map((other) => [
      'Image',
      '连接 ' + materialName(other),
      () => rewire(s, other),
      mediaTypes(other)
        .map((item) => item.label)
        .join(' · ') || '空素材',
    ]);
  if (m) {
    choices.push(['Copy', '转为独立素材', () => newMaterial(s, m), '复制当前素材，以后单独修改']);
    choices.push(['X', '断开连接', () => rewire(s, null), '保留镜头参数和原素材']);
  }
  choices.push(['Plus', '连接新素材', () => newMaterial(s)]);
  if (s.frameLink) choices.push(['X', '断开上一幕取帧', () => s.studioTail ? studio.join(s, false) : frames.disconnect(s)]);
  choose(shotName(s) + (m ? ' · ' + materialName(m) : ' · 连接素材'), choices);
}
function materialMenu(m) {
  const targets = linked(m);
  const choices = [
    ['Plus', '新建共享镜头', () => branch(m), '新镜头会跟随这份素材更新'],
    ['WandSparkles', '生成图片', () => openImages(undefined, m), 'Qwen 2.1、生图 API 或本地 ComfyUI'],
    ['Upscale', '接超分节点', () => addUpscaler(m), '处理当前图片或视频，不生成镜头'],
    ...upTargets(m).map((u) => ['X', '断开超分 ' + num(u), () => linkUpscaler(u, null)]),
    ...board.shots
      .filter((s) => !isText(s) && s.materialId !== m.id)
      .map((s) => ['Clapperboard', '连接 ' + shotName(s), () => rewire(s, m), s.prompt.slice(0, 44)]),
    ...targets.map((s) => ['X', '断开 ' + shotName(s), () => rewire(s, null)]),
  ];
  if (!targets.length && !upTargets(m).length)
    choices.push([
      'Trash2',
      '移除素材节点',
      () =>
        ask('移除' + materialName(m) + '？', '只移除画布上的节点，保留本地文件。', '移除', () => {
          discardMaterial(m);
          connect();
          save();
        }),
    ]);
  choose(materialName(m) + ' · ' + targets.length + ' 个镜头', choices);
}
function uploadTarget(item) {
  if (isText(item) && panels.has(item.id)) {
    message('文生视频无需素材，添加素材请先切换模式');
    return null;
  }
  if (upscalers.has(item.id)) {
    message('请先把图片或视频拖入素材节点，再连接到超分');
    return null;
  }
  return sourceFor(item) || newMaterial(item);
}
document.addEventListener('paste', (e) => {
  if ($('#modal').open) return;
  const files = [...e.clipboardData.files].filter((f) => /^(image|video|audio)\//.test(f.type));
  if (files.length) {
    e.preventDefault();
    const m = uploadTarget(current());
    if (m) importImages(m, files);
  }
});
const dropItem = (target) => upscaleFrom(target) || materialFrom(target) || shotFrom(target) || current();
document.addEventListener('dragover', (e) => {
  e.preventDefault();
  document.querySelector('.ref.over')?.classList.remove('over');
  const m = sourceFor(dropItem(e.target));
  if (m) panelOf(m).classList.add('over');
});
document.addEventListener('dragleave', (e) => {
  if (!e.relatedTarget) document.querySelector('.ref.over')?.classList.remove('over');
});
document.addEventListener('drop', (e) => {
  e.preventDefault();
  document.querySelector('.ref.over')?.classList.remove('over');
  if ($('#modal').open || !e.dataTransfer.files.length) return;
  const m = uploadTarget(dropItem(e.target));
  if (!m) return;
  select(m, panelOf(m));
  importImages(m, [...e.dataTransfer.files]);
});

function shotMenu(s) {
  choose('镜头 ' + String(s.index).padStart(2, '0'), [
    [
      'Copy',
      '复制镜头',
      () => {
        add({ ...s, ...(combinedMedia(s, materialOf(s)) || {}), mode: s.mode });
        edits.capture('copy');
      },
      '复制一份独立素材和当前参数',
    ],
    ...(workspace
      ? [['FolderOpen', '复制到其他项目', () => workspace.copyShots([s]), '带上素材、连线、原片与超分结果']]
      : []),
    ['Focus', '定位到此镜头', () => fit([s])],
    ['Image', '素材连接', () => sourceMenu(s)],
    [
      'SlidersHorizontal',
      '生成参数',
      () =>
        openSettings(s, () => {
          settingsRow(s);
          save();
        }),
    ],
    [
      'Trash2',
      '删除镜头',
      () =>
        ask(
          '删除这个镜头？',
          frames.targets(s).length || upTargets(s).length
            ? '同时断开此镜头的取帧和超分连线，保留其他节点及生成记录。'
            : '只移除当前镜头，保留已有素材、其他镜头和生成记录。',
          '删除',
          () => removeGroup(shotGroup(board, [s])),
        ),
    ],
  ]);
}
function mediaAction(m, button) {
  if (pendingImages.has(m.id)) return message('请稍候，正在准备素材');
  if (button.dataset.media !== undefined || button.dataset.frame !== undefined) {
    const item = mediaTypes(m)[Number(button.dataset.media ?? button.dataset.frame)];
    m.viewMedia = item.type;
    if (item.index !== undefined) m.frame = item.index;
    refs(m);
    save('sync');
    return;
  }
  switch (button.dataset.do) {
    case 'gallery':
      return chooseGallery(m);
    case 'make-picture':
      return openImages(undefined, m);
    case 'up-add':
      return addUpscaler(m);
    case 'branch':
      return branch(m);
    case 'material-menu':
      return materialMenu(m);
    case 'image':
    case 'video':
    case 'audio':
    case 'replace':
      return pick(m, button.dataset.do);
    case 'swap-frames':
      if (!isRef(m) && m.refs.length === 2) {
        m.refs.reverse();
        syncMedia(m);
      }
      break;
    case 'pick':
    case 'more':
      return pick(m);
    case 'remove':
      if (isRef(m) && m.viewMedia === 'video') {
        m.clip = null;
        m.clipHasAudio = false;
        m.clipDuration = null;
        m.soundtrack = false;
      } else if (isRef(m) && m.viewMedia === 'audio') m.audio = null;
      else {
        const index = m.frame;
        const targets = upTargets(m).filter((u) => u.slot === 'image:' + index);
        if (targets.some(upLocked)) return message('请等待这张图片超分完成后再移除');
        for (const u of targets) {
          u.source = u.job = null;
          delete u.slot;
        }
        shiftImageLinks(m, index + 1, -1);
        m.refs.splice(index, 1);
      }
      syncMedia(m);
      break;
  }
}
nodes.addEventListener('click', (e) => {
  const button = e.target.closest('button');
  if (!button) return;
  const m = materialFrom(button);
  const s = shotFrom(button);
  const u = upscaleFrom(button);
  if (button.dataset.socket) {
    if (e.detail === 0) activateSocket(button.dataset.socket, u || m || s);
    return;
  }
  if (u) return upscaleAction(u, button.dataset.do);
  if (m) return mediaAction(m, button);
  if (!s) return;
  if (button.dataset.do==='voice-panel') return studio.openVoice(s);
  if (busy(s)) return message('请稍候，正在准备素材');
  if (button.dataset.insert) {
    const field = panels.get(s.id).gen.querySelector('textarea');
    field.focus();
    field.setRangeText(button.dataset.insert + ' ', field.selectionStart, field.selectionEnd, 'end');
    field.oninput();
    return;
  }
  switch (button.dataset.do) {
    case 'up-add':
      return addUpscaler(s);
    case 'next-shot':
      return nextShot(s);
    case 'previous-frame':
      return connectFrame(s.studioId ? studio.previous(s) : board.shots[board.shots.indexOf(s)-1], s);
    case 'pick-frame':
      return frames.edit(s);
    case 'unlink-frame':
      return s.studioTail ? studio.join(s, false) : frames.disconnect(s);
    case 'link':
      return sourceMenu(s);
    case 'shot-gallery':
      if (!isText(s)) return chooseGallery(materialOf(s), s);
      break;
    case 't2va':
    case 'fl2va':
    case 'ref2va': {
      if ((s.mode || 'fl2va') === button.dataset.do) break;
      if (s.studioTail && button.dataset.do === 't2va') return message('先断开上镜尾帧，再切换文生视频');
      const changedText = isText(s) || button.dataset.do === 't2va';
      setMode(s, button.dataset.do, status.remote);
      if (s.frameLink) frames.watch(s);
      if (materialOf(s)) refreshMedia(materialOf(s));
      else {
        refreshShot(s);
        connect();
      }
      save();
      if (compact() || changedText) fit([s]);
      if (isText(s)) panels.get(s.id).gen.querySelector('textarea').focus({ preventScroll: true });
      break;
    }
    case 'video-models':
      return manageVideoModels(s);
    case 'settings':
      openSettings(s, () => {
        settingsRow(s);
        save();
      });
      break;
    case 'menu':
      shotMenu(s);
      break;
    case 'example':
      (isRef(s) ? referenceExamples.bind(null, combinedMedia(s, materialOf(s)) || { refs: [] }) : examples)(
        (text) => {
          const field = panels.get(s.id).gen.querySelector('textarea');
          field.value = text;
          field.oninput();
          field.focus();
        },
      );
      break;
    case 'generate':
      generate(s);
      break;
  }
});
nodes.addEventListener('change', (e) => {
  if (e.target.matches('[data-soundtrack]')) {
    const m = materialFrom(e.target);
    m.soundtrack = e.target.checked;
    syncMedia(m);
    return;
  }
  if (!e.target.matches('select')) return;
  const s = shotFrom(e.target);
  if (e.target.name === 'videoModel') {
    if (e.target.value !== 'configure') return switchVideoModel(s, e.target.value);
    settingsRow(s);
    return manageVideoModels(s);
  }
  if (e.target.name === 'videoSize') {
    s.size = e.target.value;
    const [width, height] = s.size.split('x').map(Number);
    const notice = [];
    if (!s.videoApi && status.remote && !(status.remote.videoSizes || [defaultVideoSize]).includes(s.size))
      notice.push('当前 Colab 服务不支持这个尺寸，请选 864 × 480 或重新部署新版服务');
    else if (!s.videoApi && Math.min(width, height) >= 720) notice.push('高分辨率需要更多内存和时间，建议先选 5 秒');
    if (s.upscale && s.upscale !== 'off') notice.push('自动超分后 ' + resolution(s.upscale, s.size));
    if (notice.length) message(notice.join('。'));
  } else s.duration = Number(e.target.value);
  settingsRow(s);
  save();
});

function showRecords() {
  queuePanel.close();
  const records = $('#records');
  if (!values().length) {
    records.innerHTML =
      '<div class="empty">' +
      icon('History') +
      '还没有生成记录<p class="detail">图片和视频会保存在这台 Mac 上</p></div>';
    return;
  }
  records.querySelector('.empty')?.remove();
  for (const row of records.querySelectorAll('.record')) {
    if (!jobs[row.id.slice(4)]) row.remove();
  }
  let before = records.firstElementChild;
  for (const j of values().sort((a, b) => b.created - a.created)) {
    let el = $('#job-' + j.id);
    if (!el) {
      el = document.createElement('div');
      el.id = 'job-' + j.id;
      el.className = 'record';
      records.insertBefore(el, before);
    }
    before = el.nextElementSibling;
    const stamp = [j.state, j.stage, j.upscaleFrames, j.queuePosition, j.queuePaused].join(':');
    if (el.dataset.status !== stamp) {
      el.innerHTML = historyRow(j);
      el.dataset.status = stamp;
    }
  }
}
async function checkResume(j, button) {
  const path = '/api/jobs/' + j.id + '/resume';
  button.disabled = true;
  button.textContent = '检查缓存…';
  let plan;
  try {
    plan = await api(path);
  } finally {
    button.disabled = false;
    button.textContent = '继续生成';
  }
  if ($('#modal').open) return;
  askResume(j, plan, async () => {
    const shot = board.shots.find((s) => s.job === j.id && s.id === j.shotId) ||
      board.shots.find((s) => s.job === j.id);
    const lock = shot?.id || j.id;
    if (sending.has(lock)) return;
    sending.add(lock);
    if (shot) renderJob(shot);
    try {
      const next = await api(path, plan);
      jobs[next.id] = next;
      if (shot && board.shots.includes(shot) && shot.job === j.id) {
        shot.job = next.id;
        frames.targets(shot).forEach(frames.watch);
        save();
      } else {
        drawer.hidden = false;
      }
      if (!drawer.hidden) showRecords();
      message('已加入队列，将从「' + stages[plan.next] + '」继续');
      poll();
    } finally {
      sending.delete(lock);
      if (shot && panels.has(shot.id)) renderJob(shot);
      repaintUpscalers();
    }
  });
}
let recordVersion = 0;
const trash = jobTrash(workspace, board,
  () => pendingImages.size || sending.size || submittingUpscale.size,
  ({ id, job, board: saved }) => {
    recordVersion++;
    if (job) jobs[id] = job;
    else delete jobs[id];
    for (const kind of ['shots', 'upscalers']) {
      const restored = new Set((saved?.[kind] || []).filter((n) => n.job === id).map((n) => n.id));
      for (const node of board[kind]) {
        if (!job && node.job === id) node.job = null;
        if (job && !node.job && restored.has(node.id)) node.job = id;
        if (!job && node.frameLink?.job === id) {
          node.frameLink = { ...node.frameLink };
          delete node.frameLink.job;
        }
      }
    }
    for (const s of board.shots) renderJob(s, false);
    board.shots.forEach(frames.watch);
    repaintUpscalers();
    connect();
    save('sync');
    if (!drawer.hidden) showRecords();
  });
const queuePanel = generationQueue(closeDrawer, poll);
async function openImages(previous, material) {
  // An already connected backend can still be serving its original static file list.
  if (status.app && !status.videoSizes)
    return message('当前画布服务版本较早。请在断开 Colab 后重新打开「启动测试画布.command」。');
  let imageDialog;
  try {
    ({ imageDialog } = await import('./image-gen.js'));
  } catch {
    return message('无法打开生图面板，请检查画布服务后刷新页面');
  }
  closeDrawer();
  imageDialog((job) => {
    jobs[job.id] = job;
    drawer.hidden = false;
    showRecords();
    drawer.scrollTop = 0;
    poll();
    message('图片已加入生成队列');
  }, previous, [...new Set([...(material?.refs || []), ...board.materials.flatMap(m => m.refs)])]);
}
$('#image-new').onclick = $('#image-tool').onclick = () => openImages();

function usePicture(job) {
  const addPicture = async (shot) => {
    const { id } = await api('/api/images/' + job.id + '/material', {});
    if (shot && (!board.shots.includes(shot) || busy(shot) || isText(shot)))
      throw Error('镜头已变化或素材正在上传，请重新选择');
    closeDrawer();
    clearSelection();
    const source = { refs: [id], mode: shot?.mode || 'fl2va' };
    if (shot) return newMaterial(shot, source);
    const m = makeMaterial(board, source, { x: compact() ? 29 : 0, y: range().b + 64 });
    mountMaterial(m);
    select(m, panelOf(m));
    connect();
    fitCards([panelOf(m)]);
  };
  const option = (s) => () => addPicture(s).catch((err) => message(err.message));
  choose('用作图片素材', [
    ['Plus', '放到画布', option(), '新建独立素材，可拖线连接镜头或超分'],
    ...board.shots.filter((s) => !isText(s)).map((s) => [
      'Clapperboard', '连接 ' + shotName(s), option(s),
      hasMedia(materialOf(s) || { refs: [] }) ? '改接新素材，保留原素材节点和已有成片' : '使用这张图片作为参考',
    ]),
  ]);
}
function closeDrawer() {
  queuePanel.close();
  drawer.querySelectorAll('video').forEach((el) => el.pause());
  drawer.hidden = true;
  if (!$('#trash-list').hidden) trash.showHistory();
}
$('#closeDrawer').onclick = closeDrawer;
$('#history').onclick = () => {
  queuePanel.close();
  if (!drawer.hidden) return closeDrawer();
  drawer.hidden = false;
  showRecords();
};
document.addEventListener('click', async (e) => {
  const el = e.target.closest('[data-job]');
  if (!el) return;
  const key = el.dataset.job,
    j = jobs[key];
  try {
    switch (el.dataset.action) {
      case 'image-use':
        usePicture(j);
        break;
      case 'image-reuse':
        openImages(j);
        break;
      case 'trash':
        trash.confirm(j);
        break;
      case 'upscale':
        openUpscale(async (upscale) => {
          await submitUpscale(j.sourceAsset || key, upscale, j.assetKind);
          drawer.hidden = false;
          showRecords();
          poll();
        }, j);
        break;
      case 'resume':
        await checkResume(j, el);
        break;
      case 'cancel':
        const manual = j?.sourceJob || j?.sourceAsset;
        ask(
          manual ? '停止本次超分？' : '停止这次生成？',
          !manual && j?.provider === 'api' && j.state === 'running' ? '本机会停止等待结果，服务商可能仍在处理并计费。' :
            manual ? '原文件和生成记录都会保留。' : '已完成的阶段和日志将保留，本次任务不会重新提交。',
          manual ? '停止超分' : '停止生成',
          async () => {
            await api('/api/jobs/' + key + '/cancel', {});
            poll();
          },
        );
        break;
      case 'reveal':
        await api('/api/jobs/' + key + '/reveal', {});
        break;
      case 'reuse':
        closeDrawer();
        add(j);
        break;
    }
  } catch (err) {
    message(err.message);
  }
});

async function poll() {
  if (polling) return;
  polling = true;
  try {
    const known = new Set(Object.keys(jobs));
    const version = recordVersion;
    const next = await api('/api/status');
    if (version !== recordVersion) return;
    const sizesChanged = JSON.stringify(status.videoSizes) !== JSON.stringify(next.videoSizes) ||
      JSON.stringify(status.videoCatalog) !== JSON.stringify(next.videoCatalog) ||
      JSON.stringify(status.remote?.videoModels) !== JSON.stringify(next.remote?.videoModels) ||
      status.remote?.tier !== next.remote?.tier || !!status.remote !== !!next.remote;
    const firstNewBoard = !status.app;
    const justConnected = status.app && !status.remote && next.remote;
    status = next;
    if ((firstNewBoard || justConnected) && status.remote?.tier && board.shots.length === 1) {
      const s = board.shots[0];
      if (!s.job && !s.prompt && !s.videoApi && s.videoModel === 'h3' && s.method === 'turbo8' &&
          !s.effects.length && !s.frameLink && !materialOf(s)?.refs?.length && s.upscale === 'off') {
        applySuite(s, status.remote.tier);
        updateShot(s);
      }
    }
    if (sizesChanged) board.shots.forEach(settingsRow);
    const updated = Object.fromEntries(status.jobs.map((j) => [j.id, j]));
    // A submission can complete while an older status request is in flight.
    for (const j of values()) if (!known.has(j.id) && !updated[j.id]) updated[j.id] = j;
    for (const s of board.shots) {
      const rendered = panels.get(s.id)?.result?.dataset;
      if (s.job && !updated[s.job] && known.has(s.job)) {
        delete jobs[s.job];
        renderJob(s);
      }
      if (
        updated[s.job] &&
        (rendered?.id !== s.job ||
          rendered?.state !== updated[s.job].state ||
          updated[s.job].state === 'running' ||
          JSON.stringify(updated[s.job]) !== JSON.stringify(jobs[s.job]))
      ) {
        const pollingWasActive = active(jobs[s.job]);
        jobs[s.job] = updated[s.job];
        renderJob(s);
        if (jobs[s.job].state === 'done' && pollingWasActive) message('视频已生成，可以播放或下载');
      }
    }
    jobs = updated;
    if (sizesChanged && status.remote && board.drama?.shots?.length &&
        (!board.drama.video || board.drama.video==='auto' || board.drama.shots.some(r=>r.motionModel==='auto'))) {
      studio.syncModels();
    }
    studio.sync();
    if (workspace && board.shots.some(s=>s.productionKey || s.studioId)) {
      const idle = () => !drag && !pendingImages.size && !sending.size && !submittingUpscale.size &&
        !studio.busy() && !$('#modal').open && !document.querySelector(':is(input,textarea,select,[contenteditable=true]):focus') &&
        ![...document.querySelectorAll('audio,video')].some(el=>!el.paused);
      const latest = await workspace.followStudio(idle);
      if (latest) {
        const camera = board.camera;
        Object.assign(board, upgradeBoard(latest), {camera});
        renderEdit(true);
        studio.refresh();
        edits.capture('sync');
      }
    }
    repaintUpscalers();
    board.shots.forEach(frames.watch);
    if (!drawer.hidden) showRecords();
  } catch (err) {
    status = { ...status, error: err.message, disconnected: true };
  } finally {
    polling = false;
  }
  for (const s of board.shots) {
    generationButton(s);
  }
  const count = values().filter(active).length;
  queuePanel.update(status.queue, count);
  $('#status').className = status.error ? 'warn' : 'ready';
  $('#status span').textContent = status.disconnected ? '连接异常' : status.gpuOperation?.running
    ? (status.gpuOperation.action === 'release' ? '正在释放 GPU' : 'Colab 部署中') : status.downloading
    ? '模型下载中' : status.remote ? (status.error ? 'Colab 已到期' : count ? 'Colab 生成中' : 'Colab 就绪')
    : status.error ? '环境待配置' : status.queue?.paused && !status.queue.running ? '队列已暂停'
    : count ? '正在生成' : status.busyElsewhere ? '其他项目运行中' : 'ComfyUI 就绪';
}
$('#status').onclick = openStatus;
document.addEventListener('frame-backend', poll);
$('#help').onclick = openHelp;
$('#rename').onclick = () =>
  ask(
    '画布名称',
    '',
    '保存',
    (name) => {
      board.title = name.trim() || '未命名画布';
      $('#title').textContent = board.title;
      save();
    },
    board.title,
  );

function mode(useHand, useBox = boxing) {
  hand = useHand;
  boxing = !!selection && useBox;
  view.classList.toggle('panning', hand || space);
  view.classList.toggle('boxing', boxing && !space);
  $('#select').classList.toggle('active', !hand && !boxing);
  $('#hand').classList.toggle('active', hand);
  $('#marquee').classList.toggle('active', boxing);
  $('#marquee').setAttribute('aria-pressed', String(boxing));
  selection?.enable(boxing);
}
function clearSelection() {
  mode(false, false);
  selection?.clear();
}
$('#select').onclick = clearSelection;
$('#hand').onclick = () => mode(true, false);
$('#marquee').onclick = () => mode(false, !boxing);
$('#clear-selection').onclick = clearSelection;
$('#insert').onclick = () => {
  const m = uploadTarget(current());
  if (m) pick(m);
};
$('#add-upscale').onclick = () => addUpscaler();
$('#plus').onclick = () => zoomAt(zoom * 1.16);
$('#minus').onclick = () => zoomAt(zoom / 1.16);
$('#scale').onclick = () => zoomAt(1);
$('#fit').onclick = () => fit();
$('#arrange').onclick = arrange;
$('#new').onclick = $('#add').onclick = () => {
  clearSelection();
  add();
  if (board.shots.length === 2 && !compact()) fit();
};
view.addEventListener(
  'wheel',
  (e) => {
    if (e.target.closest('textarea') && e.target.scrollHeight > e.target.clientHeight && !e.ctrlKey) return;
    e.preventDefault();
    if (drag) return;
    zoomAt(
      zoom * Math.exp(-Math.max(-240, Math.min(240, e.deltaY)) * (e.ctrlKey ? 0.011 : 0.0018)),
      e.clientX,
      e.clientY,
    );
  },
  { passive: false },
);
view.addEventListener('dblclick', (e) => {
  if (e.target.closest('.node,.edge') || hand || space || boxing || e.shiftKey || drag) return;
  const { x, y } = point(e.clientX, e.clientY);
  add({}, { x, y }, false);
  save();
});
function openSocket(item) {
  if (pendingImages.has(item.id) || busy(item)) return message('正在准备素材，请稍候');
  if (materials.has(item.id)) materialMenu(item);
  else sourceMenu(item);
}
function activateSocket(socket, item) {
  if (socket === 'up-in') return upscaleMenu(item);
  if (socket === 'up-out') return addUpscaler(item);
  if (socket === 'output') return outputMenu(item);
  openSocket(item);
}
$('#links').addEventListener('click', (e) => {
  const edge = e.target.closest('.edge');
  if (!edge || hand || space) return;
  const u = upscaleFrom(edge);
  if (u) return upscaleMenu(u);
  const s = board.shots.find((s) => s.id === edge.dataset.shot);
  if (!s) return;
  if (edge.classList.contains('frame-edge')) frames.edit(s);
  else openSocket(s);
});

function wireTarget(e) {
  // Pointer capture keeps drags alive outside the card. Hit-test the actual release point.
  const el = document.elementFromPoint(e.clientX, e.clientY);
  if (drag.out && el?.closest('#add-upscale')) return { toolbar: true };
  if (!el || !view.contains(el)) return {};
  const card = el.closest('.node');
  if (!card) return { blank: true };
  if (drag.out && card.matches('.upscale')) return { card };
  if (drag.socket === 'up-in') return card.matches('.ref') || card.querySelector('.upscale-out') ? { card } : {};
  if (drag.socket === 'up-out') return {};
  if (drag.out ? card.matches(drag.output ? '.gen' : '.gen:not(.text-only)') : card.matches('.ref') || card.querySelector('.output-port'))
    return { card };
  return {};
}
function previewWire(e) {
  const { card, blank, toolbar } = wireTarget(e);
  $('#add-upscale').classList.toggle('wire-target', !!toolbar);
  if (card !== drag.target) {
    drag.target?.classList.remove('wire-target');
    card?.classList.add('wire-target');
    drag.target = card;
  }
  const { out, el } = drag;
  const upscale = toolbar || drag.socket === 'up-in' || drag.socket === 'up-out' || card?.matches('.upscale');
  const frameWire = drag.output || card?.matches('.result');
  const start = portCenter(el, out, upscale);
  const end = card ? portCenter(card, !out, upscale) : point(e.clientX, e.clientY);
  const line = $('#live-wire');
  line.setAttribute('d', out ? curve(start, end) : curve(end, start));
  line.classList.toggle('snapped', !!card);
  line.classList.toggle('frame-preview', !!frameWire);
  line.classList.toggle('up-preview', !!upscale);
  const tip = $('#wire-tip');
  tip.hidden = false;
  tip.textContent = upscale
    ? card
      ? '松开连接来源，手动开始超分'
      : toolbar || (out && blank)
        ? '松开新建超分节点'
        : out
          ? '拖到超分节点或空白处'
          : '拖到图片、视频素材或已完成的视频输出'
    : frameWire
      ? card
        ? '松开连接上一幕画面'
        : blank
          ? '松开，用尾帧续接下一幕'
          : '拖到下一个镜头'
      : card
        ? '松开连接 ' + (out ? shotName(shotFrom(card)) : materialName(materialFrom(card)))
        : out && blank
          ? '松开新建共享镜头'
          : out
            ? '拖到镜头、超分节点或空白处'
            : '拖到素材节点';
  tip.style.left = Math.max(6, Math.min(e.clientX + 18, innerWidth - tip.offsetWidth - 10)) + 'px';
  tip.style.top = Math.max(bounds().top + 4, e.clientY - 44) + 'px';
}
view.addEventListener('pointerdown', (e) => {
  if (e.button === 2 || drag) return;
  closeDrawer();
  const el = e.target.closest('.node'),
    m = materialFrom(e.target),
    u = el && upscaleFrom(el);
  const item = u || m || shotFrom(e.target);
  const pan = hand || space || e.button === 1;
  const shot = !m && !u && shotFrom(e.target);
  const control = e.target.closest('button,textarea,select,video,audio,input,a,label,.edge');
  const shiftSelect = e.shiftKey && !control && (!el || shot);
  const moveSelected = shot && selection?.has(shot.id) && !control && !e.target.closest('.prompt,.progress');
  if (selection && !pan && (boxing || shiftSelect || moveSelected)) {
    e.preventDefault();
    document.activeElement?.blur();
    document.querySelector('.node.selected')?.classList.remove('selected');
    drag = { id: e.pointerId, selection: selection.begin(e, shot) };
    view.setPointerCapture(e.pointerId);
    view.classList.add(drag.selection.moving ? 'moving' : 'selecting');
    return;
  }
  const socket = e.target.closest('[data-socket]')?.dataset.socket;
  const wire = !pan && !!socket;
  if (!pan && el) {
    select(item, el);
    if (!wire && e.target.closest('button,textarea,select,video,audio,input,a,label,.prompt,.progress'))
      return;
    if (wire) {
      if (u && upLocked(u)) return message('请等待本次超分结束');
      if (busy(item) || pendingImages.has(item.id)) return message('正在准备素材，请稍候');
      e.preventDefault();
    }
  } else if (!pan) {
    if (e.target.closest('.edge')) return;
    select(selected);
  }
  const pos = pan || !el || wire ? null : m || u ? item.pos : item.pos[el.dataset.key];
  drag = {
    id: e.pointerId,
    x: e.clientX,
    y: e.clientY,
    pos,
    el,
    item,
    wire,
    socket,
    output: el?.matches('.result'),
    out: !!m || el?.matches('.result'),
    startX: pos ? pos.x : tx,
    startY: pos ? pos.y : ty,
  };
  view.setPointerCapture(e.pointerId);
  view.classList.add(wire ? 'wiring' : 'moving');
});
view.addEventListener('pointermove', (e) => {
  if (drag?.id !== e.pointerId) return;
  if (drag.selection) return drag.selection.move(e);
  const dx = e.clientX - drag.x,
    dy = e.clientY - drag.y;
  if (drag.wire) {
    if (Math.hypot(dx, dy) > 4) drag.moved = true;
    if (drag.moved) previewWire(e);
  } else if (drag.pos) {
    // Do not expose an intermediate position to an unrelated asynchronous save.
    drag.preview = { x: drag.startX + dx / zoom, y: drag.startY + dy / zoom };
    move(drag.el, drag.preview);
    connect();
  } else {
    tx = drag.startX + dx;
    ty = drag.startY + dy;
    transform();
  }
});
function endDrag(e) {
  if (!drag || (e && e.pointerId !== drag.id)) return;
  const prev = drag;
  const finish = prev.wire && e?.type === 'pointerup';
  const { card, blank, toolbar } = finish ? wireTarget(e) : {};
  drag = null;
  view.classList.remove('moving', 'wiring', 'selecting');
  if (prev.selection) return prev.selection.end(e);
  if (prev.pos) {
    if (e?.type === 'pointerup' && prev.preview) {
      Object.assign(prev.pos, prev.preview);
      save();
    }
    move(prev.el, prev.pos);
    connect();
    return;
  }
  if (!prev.wire) return save();
  prev.target?.classList.remove('wire-target');
  $('#add-upscale').classList.remove('wire-target');
  $('#live-wire').removeAttribute('d');
  $('#wire-tip').hidden = true;
  if (!finish) return;
  if (!prev.moved && Math.hypot(e.clientX - prev.x, e.clientY - prev.y) <= 4)
    return activateSocket(prev.socket, prev.item);
  if (toolbar) return addUpscaler(prev.item);
  if (card) {
    if (prev.socket === 'up-in') linkUpscaler(prev.item, materialFrom(card) || shotFrom(card));
    else if (card.matches('.upscale')) linkUpscaler(upscaleFrom(card), prev.item);
    else if (prev.output) connectFrame(prev.item, shotFrom(card));
    else if (card.matches('.result')) connectFrame(shotFrom(card), prev.item);
    else if (prev.out) rewire(shotFrom(card), prev.item);
    else rewire(prev.item, materialFrom(card));
  } else if (prev.out && blank) {
    const create = prev.socket === 'up-out' ? addUpscaler : prev.output ? nextShot : branch;
    create(prev.item, point(e.clientX, e.clientY));
  }
}
for (const event of ['pointerup', 'pointercancel', 'lostpointercapture'])
  view.addEventListener(event, endDrag);
window.addEventListener('blur', () => {
  space = false;
  mode(hand);
  endDrag();
});
window.addEventListener('keydown', (e) => {
  if ($('#modal').open || $('#drama').open || e.isComposing) return;
  if (drag) {
    if (e.key === 'Escape') endDrag();
    return;
  }
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    if (boxing || selection?.size) return message('请先退出框选，再选择要生成的镜头');
    const item = current();
    if (upscalers.has(item.id)) return message('请在超分节点中点击「开始超分」');
    if (materials.has(item.id)) {
      const shots = linked(item);
      if (shots.length !== 1) return message('请先选中要生成的镜头');
      generate(shots[0]);
    } else generate(item);
    return;
  }
  if (e.target.closest('textarea,input,select,video,audio,[contenteditable=true]') || e.altKey) return;
  if (e.metaKey || e.ctrlKey) {
    const key = e.key.toLowerCase();
    if (key === 'z' || (key === 'y' && !e.shiftKey)) {
      e.preventDefault();
      edits.travel(key === 'y' || e.shiftKey);
      return;
    }
  }
  if (selection?.size) {
    const duplicate = (e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'd';
    const remove = !e.metaKey && !e.ctrlKey && (e.key === 'Delete' || e.key === 'Backspace');
    if (duplicate || remove) {
      e.preventDefault();
      if (!e.repeat) $(duplicate ? '#duplicate-selection' : '#delete-selection').click();
      return;
    }
  }
  if (e.metaKey || e.ctrlKey) return;
  if (e.code === 'Space' && !e.target.closest('button')) {
    e.preventDefault();
    space = true;
    mode(hand);
  }
  if (e.repeat) return;
  switch (e.key.toLowerCase()) {
    case 'escape':
      closeDrawer();
      clearSelection();
      break;
    case 'v':
      clearSelection();
      break;
    case 'b':
      if (selection) mode(false, !boxing);
      break;
    case 'h':
      mode(true, false);
      break;
    case 'n':
      $('#new').click();
      break;
    case 'f':
      fit();
      break;
  }
});
window.addEventListener('keyup', (e) => {
  if (e.code === 'Space') {
    space = false;
    mode(hand);
  }
});
let mobile = compact();
window.addEventListener('resize', () => {
  if (drag) endDrag();
  if (compact() !== mobile) {
    mobile = compact();
    arrange();
  } else fit();
});
if (workspace) {
  $('#marquee').hidden = $('#selection-hint').hidden = false;
  board.title = workspace.project.name;
  // Keep the original viewport when returning from a split or maximized editor.
  let previousCamera;
  function resizeCanvas(split) {
    if (split) {
      previousCamera ??= board.camera;
      fit();
    } else {
      const camera = previousCamera;
      previousCamera = null;
      if (!camera) return;
      if (camera.width !== view.clientWidth || camera.height !== view.clientHeight) return fit();
      ({ tx, ty, zoom } = camera);
      transform();
      save();
    }
  }
  bindEditor(workspace, board, { resizeCanvas, closeDrawer, clearSelection, getJob: id => jobs[id] });
  bindProjects(workspace, board, () => pendingImages.size || sending.size || submittingUpscale.size);
}
$('#title').textContent = board.title;
function mountGraph() {
  board.materials.forEach(mountMaterial);
  for (const s of board.shots) mount(s, false);
  board.upscalers.forEach(mountUpscaler);
  repaintUpscalers();
  connect();
}

function renderEdit(external = false) {
  const selectedId = selected?.id;
  const group = board.shots.filter((s) => selection?.has(s.id));
  const keepBox = boxing && group.length;
  clearSelection();
  upload = null;
  nodes.replaceChildren();
  panels.clear();
  materials.clear();
  upscalers.clear();
  mountGraph();
  selected = [...board.shots, ...board.materials, ...board.upscalers].find((item) => item.id === selectedId) || board.shots[0];
  if (keepBox) mode(false, true);
  if (group.length) selection.replace(group);
  const c = board.camera;
  if (c && c.width === view.clientWidth && c.height === view.clientHeight) {
    ({ tx, ty, zoom } = c);
    transform();
    if (external !== true) save();
  } else fit();
  board.shots.forEach(frames.watch);
}

function canRestore(next) {
  if (drag || $('#modal').open) return false;
  if (pendingImages.size || sending.size || submittingUpscale.size) {
    message('正在处理素材或提交任务，请稍后再试');
    return false;
  }
  // An old undo step may contain a node removed before its output went to the trash.
  if (status.app) {
    for (const node of [...next.shots, ...next.upscalers]) {
      if (node.job && !jobs[node.job]) node.job = null;
      if (node.frameLink?.job && !jobs[node.frameLink.job]) delete node.frameLink.job;
    }
  }
  const retained = new Map([...next.shots, ...next.upscalers].map((node) => [node.id, node.job]));
  if ([...board.shots, ...board.upscalers].some((node) => active(jobs[node.job]) && retained.get(node.id) !== node.job)) {
    message('该操作会移除正在处理的任务，请等任务结束后再试');
    return false;
  }
  return true;
}

function historyButtons(undo, redo) {
  for (const [id, label, key, action] of [
    ['#undo', '撤销', '⌘ / Ctrl + Z', undo],
    ['#redo', '重做', '⌘ / Ctrl + Shift + Z', redo],
  ]) {
    const button = $(id);
    button.disabled = !action;
    button.title = label + (action ? ' · ' + action : '') + '  ' + key;
  }
}

if (board.shots.length) {
  mountGraph();
  selected = board.shots[0];
  const c = board.camera;
  if (c && c.width === view.clientWidth && c.height === view.clientHeight) {
    ({ tx, ty, zoom } = c);
    transform();
    save();
  } else if (board.shots[0].productionKey || board.shots[0].studioId) fit([board.shots[0]]);
  else if (c && c.width < 690 !== compact()) arrange();
  else fit();
} else {
  add({}, null, false);
  fit();
}
initializing = false;
edits = editHistory(board, workspace?.project, { render: renderEdit, buttons: historyButtons, allowed: canRestore });
$('#undo').onclick = () => edits.travel(false);
$('#redo').onclick = () => edits.travel(true);
const studio = dramaStudio({
  board, status: () => status, jobs: () => jobs, save: () => save('sync'),
  repaintVoices(){ board.shots.forEach(paintVoice); },
  reflect() {
    this.repaintVoices();
    for (const s of mirror(board,jobs,status.remote)) {
      const card=panels.get(s.id)?.gen;
      if(!card)continue;
      const m=materialOf(s);
      if(m&&panelOf(m))refs(m);
      const label=card.querySelector('.studio-jump');
      if(label)label.textContent=s.studioLabel;
      card.querySelector('textarea').value=s.prompt;
      card.querySelector('.chars').textContent=s.prompt.length+' / 6000';
      settingsRow(s);
      updateShot(s);
      if(s.frameLink)frames.watch(s);
      renderJob(s,false);
    }
    connect();
  },
  link() {
    let first;
    for(const r of board.drama.shots) {
      let s=board.shots.find(s=>s.studioId===r.id);
      if(!s){
        s=add({mode:'ref2va',method:'omni8',videoModel:'fastomni-40'},null,false);
        s.studioId=r.id;
        materialOf(s).studioRow=r.id;
      }
      first??=s;
    }
    this.reflect();
    if(first)fit([first]);
  },
  flush: () => workspace?.flush(), submitted(items) {
    for (const job of items) jobs[job.id] = job;
    poll();
  },
  insert(plans) {
    const created = plans.map(p => add(p, null, false));
    fit(created);
    save();
  },
});
poll().then(() => {
  const voiceShot=board.shots.find(s=>s.studioId && s.studioId===board.drama?.shots?.[startVoice]?.id)||board.shots[startVoice];
  if(voiceShot)studio.openVoice(voiceShot);
  else if(startStudio==='1'||startStudio==='track')studio.open(undefined,startStudio);
  const start = board.shots.findIndex((s) => s.id === workspace?.focus);
  if (start < 0) return;
  const group = board.shots.slice(start, start + workspace.focusCount);
  select(group[0], panels.get(group[0].id).gen);
  const ids = new Set(group.map((s) => s.id));
  fit([...group, ...board.upscalers.filter((u) => ids.has(u.source))]);
});
setInterval(poll, 2500);
