// A manual post-process has its own settings and job. It never enters jobInput().
import { esc, icon, jobControls, removeRecordButton, label, readPreset, srFields, video } from './ui.js';

export function createUpscaleCard(number, onPreset) {
  const card = document.createElement('article');
  card.className = 'node upscale';
  card.innerHTML = `
    <button class="port socket in upscale-in" data-socket="up-in" aria-label="连接视频原片" title="拖到视频输出，或点此选择原片"></button>
    <div class="subhead">
      <span class="tile">${icon('Upscale')}</span>视频超分 ${esc(number)}
      <div class="spacer"></div><span class="small">Real-ESRGAN</span>
      <button data-do="up-remove" aria-label="移除超分节点" title="移除超分节点">${icon('Trash2')}</button>
    </div>
    <div class="up-input row">
      <button data-do="up-source" title="选择原片">${icon('Film')}<span></span>${icon('ChevronDown')}</button>
      <button data-do="up-unlink" aria-label="断开原片" title="断开原片">${icon('X')}</button>
    </div>
    <div class="up-content"></div>`;
  // Separate form owners keep the radio groups independent across nodes.
  card.addEventListener('change', (e) => {
    if (e.target.matches('input[type=radio]')) onPreset(readPreset(new FormData(e.target.form)));
  });
  card.addEventListener('submit', (e) => e.preventDefault());
  return card;
}

export function paintUpscaleCard(card, { source, original, job, preset, locked, busy, ready, missingModel }) {
  const stale = job && original && job.sourceJob !== original.id;
  const done = !stale && job?.state === 'done' && job.upscaleReady;
  const name = source
    ? source + (original?.state === 'done' ? ' · 原片 · ' + original.duration + ' 秒' : ' · 等待成片')
    : '拖入视频连线或选择原片';
  const stamp = JSON.stringify([
    name,
    original?.id,
    original?.state,
    job?.id,
    job?.state,
    job?.stage,
    job?.upscaleReady,
    job?.upscaleError,
    job?.upscaleFrames,
    locked,
    busy,
    ready,
    missingModel,
  ]);
  if (card.dataset.stamp === stamp) return false;
  card.dataset.stamp = stamp;
  card.querySelector('[data-do=up-source] span').textContent = name;
  card.querySelector('[data-do=up-unlink]').hidden = !source;
  for (const btn of card.querySelectorAll('button[data-do], .upscale-in')) btn.disabled = locked;
  const content = card.querySelector('.up-content');
  if (locked) {
    const total = (job?.duration || 0) * 24;
    const progress =
      job?.stage === 'upscale' && total
        ? `<progress value="${Number(job.upscaleFrames) || 0}" max="${total}"></progress>`
        : '<progress></progress>';
    content.innerHTML = `<div class="up-progress"><div class="row">${icon('LoaderCircle')}
      ${job ? esc(label(job)) : '正在提交超分'}<div class="spacer"></div>${job ? jobControls(job) : ''}</div>
      ${progress}<p class="detail">${stale ? '本次仍处理提交时的原片，结果保存在生成记录。' : '保留原片和原声，另存为 MP4。'}</p></div>`;
  } else if (done) {
    content.innerHTML =
      video(job) +
      `<div class="row up-complete">${icon('CloudCheck')}超分完成
      <div class="spacer"></div>
      <button class="action" data-job="${esc(job.id)}" data-action="reveal">${icon('FolderOpen')}目录</button>
      <button class="action" data-do="up-edit">${icon('SlidersHorizontal')}调整参数</button>${removeRecordButton(job, true)}</div>`;
  } else {
    const error = !stale && (job?.upscaleError || job?.error);
    const hint =
      error ||
      (stale
        ? '原片已变更，上次的结果可在生成记录中查看。'
        : job?.state === 'cancelled'
          ? '超分已取消，原片已保留。'
          : '仅处理原片，保留原声，另存为 MP4。');
    const blocked = !source
      ? '请先连接视频输出'
      : !ready
        ? '等待原片完成'
        : busy
          ? '这条原片正在超分'
          : missingModel
            ? '本机缺少所选超分权重'
            : '';
    content.innerHTML = `<form>${srFields(preset, 'node')}</form>
      <p class="detail${error ? ' danger' : ''}">${esc(hint)}</p>
      <button type="button" class="primary" data-do="up-start" ${blocked ? 'disabled' : ''}>
      ${icon('Upscale')}${blocked || (error ? '重试超分' : '开始超分')}</button>`;
  }
  return true;
}
