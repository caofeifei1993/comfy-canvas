import { $, api, assetDetails, dialog, esc, icon, label, message, pictureDetails, resolution } from './ui.js';

function describe(j) {
  const date = new Date(j.created * 1000).toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
  if (j.mode === 'txt2img') return esc(date) + ' · ' + esc(pictureDetails(j));
  if (j.sourceAsset) return esc(date) + ' · ' + esc(assetDetails(j));
  return esc(date) + ' · ' + resolution(j.sourceJob ? j.upscale : null, j.size) + ' · ' + esc(j.duration) + ' 秒' +
    (j.model ? ' · ' + esc(j.model) : ' · 种子 ' + esc(j.seed));
}

function trashRow(j) {
  const id = esc(j.id);
  return '<article class="record recycled"><div class="row"><strong>' +
    esc(j.mode === 'txt2img' ? '生成图片' : j.sourceAsset ? '素材超分' : j.sourceJob ? '独立超分' : j.state === 'done' ? '生成视频' : label(j)) +
    '</strong><span class="spacer"></span><time>' + describe(j) + '</time></div><p>' +
    esc(j.prompt) + '</p><div class="row"><button class="action" data-restore="' + id + '">恢复</button>' +
    '<span class="spacer"></span><button class="action" data-purge="' + id + '">永久删除</button></div></article>';
}

export function jobTrash(workspace, board, busy, changed) {
  const toggle = $('#trash-toggle'), list = $('#trash-list'), history = $('#records');
  const modal = $('#modal');
  let writing = false, request = 0, items = [];

  function showHistory() {
    ++request;
    list.hidden = true;
    history.hidden = false;
    $('#history-title').textContent = '生成记录';
    toggle.innerHTML = icon('Trash2') + '回收站';
  }
  async function showTrash() {
    const version = ++request;
    history.querySelectorAll('video').forEach((video) => video.pause());
    history.hidden = true;
    list.hidden = false;
    $('#history-title').textContent = '生成回收站';
    toggle.innerHTML = icon('History') + '返回记录';
    list.textContent = '正在读取…';
    try {
      const rows = await api('/api/projects/' + workspace.project.id + '/job-trash');
      if (version !== request) return;
      items = rows;
      list.innerHTML = rows.length
        ? '<p class="detail">仅显示本项目删除的记录。永久删除后才会释放任务目录占用的空间。</p>' +
          rows.map(trashRow).join('')
        : '<div class="empty">' + icon('Trash2') + '回收站为空</div>';
    } catch (e) {
      if (version === request) list.textContent = e.message;
    }
  }

  async function apply(j, action) {
    if (writing) return;
    if (busy()) throw Error('请等待素材上传和任务提交完成');
    writing = true;
    try {
      await workspace.flushEditor?.();
      await workspace.flush();
      const project = workspace.project;
      const result = await api('/api/projects/' + project.id + '/jobs/' + j.id + '/' + action,
        { revision: project.revision });
      if (action === 'purge') {
        await showTrash();
        message('已永久删除该任务和本地文件');
      } else {
        project.revision = result.revision;
        changed(result);
        if (action === 'restore') {
          showHistory();
          $('#job-' + j.id)?.scrollIntoView({ block: 'nearest' });
          message('已恢复到生成记录');
        } else message('已移至「生成记录」里的回收站');
      }
    } finally {
      writing = false;
    }
  }

  function confirm(j, action = 'trash') {
    if (!j || !workspace || writing) return;
    const purge = action === 'purge';
    const title = purge ? '永久删除这条记录？' : j.mode === 'txt2img' ? '删除图片生成记录？' : j.sourceAsset ? '删除素材超分记录？' :
      j.state === 'done' ? '删除这个视频？' : '删除这条记录？';
    const count = [...board.shots, ...board.upscalers].filter((s) => s.job === j.id).length;
    const files = j.mode === 'txt2img' ? '本次图片生成记录和结果' : j.sourceAsset ? '本次超分记录及素材副本' :
      j.sourceJob ? '本次超分结果及其原片副本' : j.upscaleReady ? '原片和自动超分版本' :
      j.state === 'done' ? '原片' : '任务记录';
    const info = purge ? files + '、日志和任务目录内的缓存将永久删除，无法恢复。' :
      files + '和任务目录会移至本项目回收站。' +
      (count ? '将清除 ' + count + ' 个节点的当前输出。' : '') +
      (j.sourceAsset ? '保留原素材和其他连线。' : j.sourceJob ? '原始生成记录仍然保留。' :
        '保留镜头、素材、已取帧和单独生成的超分记录。');
    dialog(title, '<form id="confirm-trash"><p class="detail">' + describe(j) + '</p><p class="job-excerpt">' +
      esc(j.prompt) + '</p><p class="detail">' + esc(info) + '</p><p class="danger" role="alert" hidden></p>' +
      '<div class="row"><button type="button" class="action">取消</button><button class="primary remove-project">' +
      (purge ? '确认永久删除' : '移至回收站') + '</button></div></form>');
    const form = $('#confirm-trash'), error = form.querySelector('[role=alert]');
    form.querySelector('[type=button]').onclick = () => modal.close();
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (writing) return;
      const prevent = (e) => e.preventDefault();
      modal.addEventListener('cancel', prevent);
      $('#dismiss').disabled = $('#body').inert = true;
      try {
        await apply(j, action);
        modal.close();
      } catch (e) {
        error.hidden = false;
        error.textContent = e.message;
      } finally {
        modal.removeEventListener('cancel', prevent);
        $('#dismiss').disabled = $('#body').inert = false;
      }
    };
  }

  if (workspace) toggle.hidden = false;
  toggle.onclick = () => list.hidden ? showTrash() : showHistory();
  list.onclick = async (event) => {
    const button = event.target.closest('button');
    if (!button || writing) return;
    const { restore, purge } = button.dataset;
    const job = items.find((j) => j.id === (restore || purge));
    if (!job) return;
    if (purge) return confirm(job, 'purge');
    button.disabled = true;
    try {
      await apply(job, 'restore');
    } catch (e) {
      message(e.message);
    } finally {
      button.disabled = false;
    }
  };
  return { confirm, showHistory };
}
