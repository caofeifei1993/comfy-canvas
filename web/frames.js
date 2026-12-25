import { projectUrl, $, api, dialog, esc, icon, message } from './ui.js';
import { isRef, isText, setMode } from './ref.js';

const imageUrl = (key) => projectUrl('/assets/') + key + '.png';
const endpoint = (job) => '/api/frames/' + job;
const labelFor = (link) => (link.pick == null ? '自动尾帧' : '固定第 ' + (link.pick + 1) + ' 帧');

// Manual links normally use the already-previewed still. For a reshoot in the
// same batch, or a running parent, wait for that new take instead.
export function frameDependency(s, board, selected, jobs) {
  const link = s.frameLink;
  if (!link || isText(s)) {
    if (s.studioTail) throw Error('请在短剧工作台重新同步续拍镜头，或切回图生视频');
    return null;
  }
  const parent = board.shots.find(p => p.id === link.source);
  if (!parent) throw Error('找不到上一幕，请重新连接');
  const included = selected.includes(parent);
  const state = jobs[parent.job]?.state;
  if (!s.studioTail && !included && !['queued', 'running'].includes(state)) return null;
  if (included && selected.indexOf(parent) >= selected.indexOf(s)) throw Error('请将上镜排在续拍镜头之前');
  if (!included && !['queued', 'running', 'done'].includes(state)) throw Error('请一并选中来源镜头，或先生成上镜');
  const tail = {source: parent.id, job: included ? null : parent.job, pick: link.pick ?? null};
  if (!s.studioTail) tail.canvas = true;
  else {
    if (!Number.isInteger(link.pick)) throw Error('请在短剧工作台重新同步上镜');
    const row = board.drama?.shots.find(r => r.id === s.studioId);
    if (row?.trim) tail.entry = Math.round(row.trim * 24);
  }
  return tail;
}

// Edges point at a shot ID. Only the last successfully extracted frame points at a job ID.
// A frame selection belongs to one destination even when other shots share the same source.
export function frameLinks({ shots, jobOf, materialOf, refresh, name }) {
  const sourceOf = (link) => shots().find((s) => s.id === link.source);
  const targets = (source) => shots().filter((s) => s.frameLink?.source === source.id);
  const requests = new Map();
  const attempts = new WeakMap();
  const displayed = new WeakMap();

  function wouldLoop(source, target) {
    const seen = new Set([target.id]);
    for (let s = source; s; s = s.frameLink && sourceOf(s.frameLink)) {
      if (seen.has(s.id)) return true;
      seen.add(s.id);
    }
    return false;
  }
  function blocked(s) {
    if (isText(s)) return '';
    const link = s.frameLink;
    if (!link) return '';
    if (materialOf(s)?.refs.length >= 3) return '取帧占用一张图，请减少参考图';
    const source = sourceOf(link);
    if (!source) return '找不到上一幕，请重新连接';
    const job = jobOf(source);
    if (!source.job) return !s.studioTail && link.asset ? '' : '等待上一幕生成，可一起排队';
    if (!job) return '正在核对上一幕';
    if (job.state === 'done') {
      if (link.asset && link.job === job.id) {
        if (s.studioTail && link.index !== link.pick) return '上镜短于剪辑点，请检查保留时长';
        return '';
      }
      return attempts.get(link)?.error ? '取帧失败，请重试' : '正在提取画面…';
    }
    if (['failed', 'cancelled'].includes(job.state)) return !s.studioTail && link.asset ? '' : '上一幕没有可用成片';
    return '等待上一幕完成';
  }
  function paint(s, el) {
    const link = isText(s) ? null : s.frameLink;
    el.hidden = !link;
    if (!link) {
      el.replaceChildren();
      return;
    }
    const source = sourceOf(link),
      job = source && jobOf(source);
    const problem = blocked(s),
      error = attempts.get(link)?.error;
    const clamped = link.pick != null && link.index < link.pick;
    const previous = !source?.job || (job && ['failed', 'cancelled'].includes(job.state));
    const role = isRef(s) ? '首帧 · 图 ' + ((materialOf(s)?.refs.length || 0) + 1) : '首帧';
    const desc =
      problem ||
      (previous
        ? '保留上次成功取帧'
        : clamped
          ? '新片较短，暂用尾帧'
          : role + ' · 第 ' + (link.index + 1) + ' / ' + link.count + ' 帧');
    const action = error ? '重试' : '选帧';
    el.innerHTML =
      (link.asset
        ? '<img alt="上一幕取帧" draggable="false" src="' + esc(imageUrl(link.asset)) + '">'
        : icon('Film')) +
      '<div class="frame-info"><b>' +
      esc(source ? name(source) : '上一幕') +
      ' · ' +
      (s.studioTail ? '剪辑尾帧 → 首帧' : labelFor(link) + ' → 首帧') +
      '</b><span>' +
      esc(desc) +
      '</span></div>' +
      '<button data-do="pick-frame" ' +
      (!error && (!link.asset || !job || job.id !== link.job || job.state !== 'done') ? 'disabled' : '') +
      '>' +
      action +
      '</button>' +
      '<button data-do="unlink-frame" title="断开取帧连接" aria-label="断开取帧连接">' +
      icon('X') +
      '</button>';
    el.title = error || '更换上一幕的视频后自动同步';
  }
  function watch(s) {
    if (isText(s)) return;
    const link = s.frameLink;
    if (!link) return;
    const source = sourceOf(link),
      job = source && jobOf(source);
    const stamp = job?.id + '/' + job?.state;
    if (displayed.get(link) !== stamp) {
      displayed.set(link, stamp);
      refresh(s);
    }
    if (job?.state !== 'done' || (link.job === job.id && link.asset) || attempts.get(link)?.id === job.id)
      return;
    const attempt = { id: job.id };
    attempts.set(link, attempt);
    const key = job.id + '/' + link.pick;
    if (!requests.has(key)) {
      requests.set(
        key,
        api(endpoint(job.id), { frame: link.pick }).finally(() => requests.delete(key)),
      );
    }
    const current = () =>
      s.frameLink === link && shots().includes(s) && source.job === job.id && attempts.get(link) === attempt;
    requests.get(key).then(
      ({ id, index, count }) => {
        if (!current()) return;
        Object.assign(link, { asset: id, job: job.id, index, count });
        refresh(s, true);
      },
      (err) => {
        if (!current()) return;
        attempt.error = err.message;
        refresh(s);
        message(name(s) + ' 取帧失败，' + err.message);
      },
    );
  }
  function bind(source, s) {
    if (s.studioTail) return message('请在短剧工作台切换为独立取景再连线');
    if (wouldLoop(source, s)) return message('不能将视频接回自身或上游镜头');
    if (materialOf(s)?.refs.length >= 3) return message('取帧占用一张图，请先留出一个参考图位置');
    if (isText(s)) setMode(s, 'fl2va');
    else if (s.frameLink?.source === source.id) return edit(s);
    s.frameLink = { source: source.id, pick: null };
    watch(s);
    return true;
  }
  function disconnect(s) {
    if (s.studioTail) return message('请在短剧工作台将镜头接法改为独立取景');
    delete s.frameLink;
    refresh(s, true);
  }
  function edit(s) {
    const link = s.frameLink;
    const source = sourceOf(link);
    if (!source || jobOf(source)?.state !== 'done') return message('上一幕完成后可重新选帧');
    if (attempts.get(link)?.error) {
      attempts.delete(link);
      watch(s);
      refresh(s);
      return;
    }
    if (link.job !== source.job || !link.asset) return message('正在提取画面，请稍候');
    if (s.studioTail) return message('剪辑尾帧由上镜的保留时长决定，请在短剧工作台调整');
    picker(link, name(source) + ' → ' + name(s), (pick) => {
      if (s.frameLink !== link || source.job !== link.job) return message('上一幕已更新，请重新选帧');
      if (link.pick === pick) return;
      // A new object invalidates any previous asynchronous request for this edge.
      s.frameLink = { source: source.id, pick };
      refresh(s, true);
      watch(s);
    });
  }
  return { targets, blocked, paint, watch, bind, disconnect, edit, wouldLoop };
}

function picker(link, title, onChoose) {
  const modal = $('#modal'),
    count = link.count;
  let index = link.index,
    automatic = link.pick == null,
    timer,
    loaded = link.index;
  dialog(
    '选择画面 · ' + title,
    `
    <div class="frame-picker">
      <div class="frame-view"><img alt="选帧预览" src="${esc(imageUrl(link.asset))}"><span hidden>读取画面中…</span></div>
      <div class="row frame-meta"><button data-tail>自动尾帧</button><button data-fixed>固定帧号</button>
        <div class="spacer"></div><output></output></div>
      <input type="range" min="1" max="${count}" step="1" aria-label="逐帧预览">
      <div class="row frame-tools">
        <button data-prev aria-label="上一帧">− 1 帧</button>
        <label>第 <input type="number" min="1" max="${count}" step="1" aria-label="帧号"> / ${count} 帧</label>
        <button data-next aria-label="下一帧">+ 1 帧</button>
      </div>
      <p class="detail"></p>
      <button class="primary">应用选帧</button>
    </div>`,
  );
  const box = $('.frame-picker'),
    find = (selector) => box.querySelector(selector);
  const slider = find('[type=range]'),
    number = find('[type=number]'),
    preview = find('img');
  const note = find('.frame-view span'),
    apply = find('.primary');
  function show(i, tail = false) {
    index = Math.max(0, Math.min(count - 1, Math.round(i)));
    automatic = tail;
    number.value = slider.value = index + 1;
    find('[data-tail]').setAttribute('aria-pressed', tail);
    find('[data-fixed]').setAttribute('aria-pressed', !tail);
    find('[data-prev]').disabled = index === 0;
    find('[data-next]').disabled = index === count - 1;
    find('output').textContent = (index / 24).toFixed(3) + ' 秒 · 24 fps';
    find('p').textContent = tail
      ? '上一幕重新生成后，始终使用新视频的最后一帧。'
      : '上一幕重新生成后沿用此帧号。若新片较短，暂用尾帧。';
    clearTimeout(timer);
    preview.onload = preview.onerror = null;
    const src = index === link.index ? imageUrl(link.asset) : projectUrl(endpoint(link.job)) + '/' + index + '.png';
    if (loaded === index && preview.getAttribute('src') === src) {
      apply.disabled = false;
      note.hidden = true;
      return;
    }
    loaded = -1;
    apply.disabled = true;
    note.hidden = false;
    note.textContent = '读取画面中…';
    // Preview PNGs are never added to the asset library. Decode only the final slider position.
    timer = setTimeout(() => {
      preview.onload = () => {
        loaded = index;
        note.hidden = true;
        apply.disabled = false;
      };
      preview.onerror = () => {
        note.textContent = '预览失败，请重新选择';
      };
      preview.src = src;
    }, 100);
  }
  slider.oninput = () => show(slider.valueAsNumber - 1);
  number.oninput = () => {
    if (number.value && number.validity.valid) show(number.valueAsNumber - 1);
  };
  number.onchange = () => {
    number.value = index + 1;
  };
  find('[data-prev]').onclick = () => show(index - 1);
  find('[data-next]').onclick = () => show(index + 1);
  find('[data-tail]').onclick = () => show(count - 1, true);
  find('[data-fixed]').onclick = () => show(index);
  apply.onclick = () => {
    modal.close();
    onChoose(automatic ? null : index);
  };
  modal.addEventListener(
    'close',
    () => {
      clearTimeout(timer);
      preview.removeAttribute('src');
    },
    { once: true },
  );
  show(index, automatic);
}
