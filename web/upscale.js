// A manual post-process has its own settings and job. It never enters jobInput().
import { esc, icon, jobControls, removeRecordButton, label, readPreset, srFields, mediaPreview, projectUrl } from './ui.js';

export function createUpscaleCard(number, onPreset) {
  const card = document.createElement('article');
  card.className = 'node upscale';
  card.innerHTML = `
    <button class="port socket in upscale-in" data-socket="up-in" aria-label="连接超分来源" title="拖到素材或视频输出，也可点此选择"></button>
    <div class="subhead">
      <span class="tile">${icon('Upscale')}</span><span class="up-title">超分</span> ${esc(number)}
      <div class="spacer"></div><span class="small">Real-ESRGAN</span>
      <button data-do="up-remove" aria-label="移除超分节点" title="移除超分节点">${icon('Trash2')}</button>
    </div>
    <div class="up-input row">
      <button data-do="up-source" title="选择素材或视频输出">${icon('Film')}<span></span>${icon('ChevronDown')}</button>
      <button data-do="up-unlink" aria-label="断开来源" title="断开来源">${icon('X')}</button>
    </div>
    <div class="up-content"></div>`;
  // Separate form owners keep the radio groups independent across nodes.
  card.addEventListener('change', (e) => {
    if (e.target.matches('input[type=radio]')) onPreset(readPreset(new FormData(e.target.form)));
  });
  card.addEventListener('submit', (e) => e.preventDefault());
  return card;
}

export function paintUpscaleCard(card, {
  source, sourceKey, slot, clipDuration, original, job, preset, locked, busy, ready, missingModel,
}) {
  const image = slot?.startsWith('image:');
  const stale = job && (slot ? !sourceKey || job.sourceAsset !== sourceKey : original && job.sourceJob !== original.id);
  const done = !stale && job?.state === 'done' && job.upscaleReady;
  let name = source || '连接素材或视频输出';
  if (source && !slot) name += original?.state === 'done' ? ' · 原片 · ' + original.duration + ' 秒' : ' · 等待成片';
  if (slot && !sourceKey) name += ' · 待补充';
  if (slot === 'video' && clipDuration) name += ' · ' + clipDuration + ' 秒';
  const hint = image ? '保留原图，超分结果另存为 PNG。' : '保留原片和已有音轨，另存为 MP4。';
  const stamp = JSON.stringify([
    name,
    sourceKey,
    slot,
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
  card.querySelector('.up-title').textContent = image ? '图片超分' : source ? '视频超分' : '超分';
  const picker = card.querySelector('[data-do=up-source]');
  picker.querySelector('span').textContent = name;
  if (image && sourceKey) {
    const thumb = document.createElement('img');
    thumb.alt = '';
    thumb.draggable = false;
    thumb.onload = () => {
      if (thumb.isConnected) picker.querySelector('span').textContent =
        name + ' · ' + thumb.naturalWidth + ' × ' + thumb.naturalHeight;
    };
    thumb.src = projectUrl('/assets/' + sourceKey + '.png');
    picker.firstElementChild.replaceWith(thumb);
  } else picker.firstElementChild.outerHTML = icon(image ? 'Image' : 'Film');
  card.querySelector('[data-do=up-unlink]').hidden = !source;
  for (const btn of card.querySelectorAll('button[data-do], .upscale-in')) btn.disabled = locked;
  const content = card.querySelector('.up-content');
  if (locked) {
    const total = job?.frames || (job?.duration || 0) * 24;
    const progress =
      job?.stage === 'upscale' && total
        ? `<progress value="${Number(job.upscaleFrames) || 0}" max="${total}"></progress>`
        : '<progress></progress>';
    content.innerHTML = `<div class="up-progress"><div class="row">${icon('LoaderCircle')}
      ${job ? esc(label(job)) : '正在提交超分'}<div class="spacer"></div>${job ? jobControls(job) : ''}</div>
      ${progress}<p class="detail">${stale ? '仍处理提交时的文件，结果保存在生成记录。' : hint}</p></div>`;
  } else if (done) {
    content.innerHTML =
      mediaPreview(job) +
      `<div class="row up-complete">${icon('CloudCheck')}超分完成
      <div class="spacer"></div>
      <button class="action" data-job="${esc(job.id)}" data-action="reveal">${icon('FolderOpen')}目录</button>
      <button class="action" data-do="up-edit">${icon('SlidersHorizontal')}调整参数</button>${removeRecordButton(job, true)}</div>`;
  } else {
    const error = !stale && (job?.upscaleError || job?.error);
    const detail =
      error ||
      (stale
        ? (slot ? '素材已变更' : '原片已变更') + '，上次的结果可在生成记录中查看。'
        : job?.state === 'cancelled'
          ? '超分已取消，原文件已保留。'
          : hint);
    const blocked = !source
      ? '请连接图片、视频素材或成片'
      : !ready
        ? (slot ? '等待素材就绪' : '等待原片完成')
        : busy
          ? '该文件正在超分'
          : missingModel
            ? '本机缺少所选超分权重'
            : '';
    content.innerHTML = `<form>${srFields(preset, 'node', slot ? (image ? 'image' : 'video') : original ? null : 'video', original?.size)}</form>
      <p class="detail${error ? ' danger' : ''}">${esc(detail)}</p>
      <button type="button" class="primary" data-do="up-start" ${blocked ? 'disabled' : ''}>
      ${icon('Upscale')}${blocked || (error ? '重试超分' : '开始超分')}</button>`;
  }
  return true;
}
