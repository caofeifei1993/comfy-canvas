import { $, api, ask, assetDetails, esc, icon, label, message, methodName, modelName, pictureDetails, resolution } from './ui.js';

const endpoint = '/api/projects/queue';
const clock = (started) => {
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - started));
  return Math.floor(seconds / 60) + ' 分 ' + (seconds % 60) + ' 秒';
};

function control(action, title, content, disabled = false) {
  return '<button data-queue-action="' + action + '" title="' + title + '" aria-label="' + title + '"' +
    (disabled ? ' disabled' : '') + '>' + content + '</button>';
}

function row(job, index, length) {
  const waiting = job.state === 'queued';
  const shot = job.index ? '镜头 ' + String(job.index).padStart(2, '0') : job.id.slice(0, 8);
  const picture = job.mode === 'txt2img';
  const kind = picture ? '生图 · ' + pictureDetails(job) : job.sourceAsset ? assetDetails(job) : job.sourceJob ? '超分 · ' + resolution(job.upscale, job.size)
    : (job.resumeFrom ? '续跑 · ' : '') + modelName(job) + ' · ' + (job.mode === 'ref2va' && !job.videoModel ? 'Ref2VA · ' : job.mode === 't2va' ? '文生视频 · ' : '') +
      (job.model || methodName(job.method)) + ' · ' + resolution(null, job.size) + (job.upscale ? ' → ' + resolution(job.upscale, job.size) : '');
  const controls = waiting
    ? control('first', '置顶', '置顶', !index) +
      control('up', '上移', icon('QueueUp'), !index) +
      control('down', '下移', icon('QueueDown'), index === length - 1) +
      control('cancel', '取消排队', '取消')
    : control('stop', '停止运行', '停止', job.state === 'stopping');
  return '<article class="queue-item' + (waiting ? '' : ' executing') + '" data-id="' + esc(job.id) +
    '" data-project="' + esc(job.project) + '">' +
    '<div class="row">' + (waiting ? '<b class="rank">' + (index + 1) + '</b>' : '<i class="led"></i>') +
    '<strong title="' + esc(job.name) + '">' + esc(job.name) + '</strong><span>' + esc(shot) + '</span></div>' +
    '<p>' + esc(job.prompt) + '</p><div class="queue-meta">' + esc(kind) +
    (picture || job.sourceAsset ? '' : ' · ' + esc(job.duration) + ' 秒' + (job.seed == null ? '' : ' · 种子 ' + esc(job.seed))) +
    '</div><div class="row queue-actions">' +
    (waiting ? '' : '<b>' + esc(label(job)) + '</b><time data-start="' + esc(job.started) + '"></time>') +
    '<span class="spacer"></span>' + controls + '</div></article>';
}

export function generationQueue(closeHistory, poll) {
  const panel = $('#queue-drawer'), button = $('#queue'), list = $('#queue-list');
  const toggle = $('#queue-toggle'), note = $('#queue-note');
  let version = 0, writing = false, previous = '', data;

  function badge(count, paused) {
    $('#count').hidden = !count && !paused;
    $('#count').textContent = paused ? 'Ⅱ ' + count : count;
    button.classList.toggle('paused', !!paused);
    button.title = '生成队列 · ' + (paused ? '已暂停 · ' : '') + count + ' 项';
  }

  function render(next) {
    data = next;
    const { running, waiting, paused } = next;
    badge(running.length + waiting.length, paused);
    note.textContent = paused
      ? (running.length ? '当前任务继续执行，后续任务已暂停。' : '队列已暂停，新加入的任务将等待。')
      : '所有项目共用队列，按顺序逐个执行。';
    const stamp = JSON.stringify(data);
    if (stamp !== previous) {
      previous = stamp;
      toggle.hidden = false;
      toggle.innerHTML = paused ? icon('Queue') + '继续队列' : icon('QueuePause') + '暂停队列';
      toggle.classList.toggle('paused', paused);
      list.innerHTML = (running.length ? '<h3>正在运行</h3>' + running.map((j) => row(j)).join('') : '') +
        '<h3>等待中 <span>' + waiting.length + '</span></h3>' +
        (waiting.length ? waiting.map((j, i) => row(j, i, waiting.length)).join('') :
          '<div class="queue-empty">' + icon('Queue') +
          '<strong>暂无等待任务</strong>在镜头上点击「生成视频」，<br>或框选多个镜头后点击「加入队列」。</div>');
    }
    list.querySelectorAll('time').forEach((el) => { el.textContent = clock(Number(el.dataset.start)); });
  }

  async function refresh() {
    if (panel.hidden || writing) return;
    const request = ++version;
    try {
      const next = await api(endpoint);
      if (request === version) render(next);
    } catch (e) {
      if (request === version) note.textContent = '队列刷新失败 · ' + e.message;
    }
  }

  async function send(command) {
    if (writing) return;
    ++version;
    writing = true;
    panel.inert = true;
    try {
      render(await api(endpoint, command));
    } catch (e) {
      message(e.message);
      previous = '';
    } finally {
      writing = false;
      panel.inert = false;
      if (!previous) refresh();
      poll();
    }
  }

  function open() {
    closeHistory();
    panel.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    refresh();
  }
  function close() {
    panel.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    ++version;
  }

  button.onclick = () => panel.hidden ? open() : close();
  $('#queue-close').onclick = close;
  toggle.onclick = () => send({ action: data.paused ? 'resume' : 'pause' });
  list.onclick = (event) => {
    const target = event.target.closest('[data-queue-action]');
    if (!target || target.disabled) return;
    const action = target.dataset.queueAction;
    const { id, project } = target.closest('article').dataset;
    const submit = () => send({ action, job: id, project });
    if (action === 'stop' || action === 'cancel') {
      const item = [...data.running, ...data.waiting].find((j) => j.id === id && j.project === project);
      if (!item) return;
      const info = '「' + item.name + '」· ' + (item.index ? '镜头 ' + item.index : id.slice(0, 8)) +
        (item.mode === 'txt2img' ? ' · ' + pictureDetails(item) :
          item.sourceAsset ? ' · ' + assetDetails(item) : item.model ? ' · ' + item.model : ' · 种子 ' + item.seed) + '。已保存的记录与文件会保留。' +
        (action === 'stop' && item.provider === 'api' && !item.sourceJob ? '服务商可能仍在处理并计费。' : '');
      const text = action === 'stop' ? '停止运行' : '取消排队';
      ask(text + '？', info, text, submit);
    } else submit();
  };
  return {
    close, open,
    update(summary, localCount) {
      if (panel.hidden) badge(summary ? summary.running + summary.waiting : localCount, summary?.paused);
      else refresh();
    },
  };
}
