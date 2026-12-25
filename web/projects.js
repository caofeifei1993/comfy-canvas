import { rememberImport } from './edits.js';
import { $, api, dialog, esc, icon, message, scopeProject } from './ui.js';

const RECENT = 'frame-last-project';
const MIGRATED = 'frame-imported-project';
const apiRoot = '/api/projects';
const route = (id) => apiRoot + '/' + id;
const modal = $('#modal');
const body = $('#body');

function read(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function remember(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // The canonical copy is on disk. Browser storage is optional.
  }
}

function setTitle(name) {
  $('#title').textContent = name;
  document.title = name + ' · Frame';
}

// A single in-flight write per tab. Changes made during it become the next
// snapshot. The revision and idempotency token guard retries and other tabs.
function autosave(project) {
  const key = 'frame-pending-' + project.id;
  let timer, inFlight, pending, previous, writing, blocked;
  let last = JSON.stringify(project.board);
  const badge = $('#saved');
  const state = (label, error = false) => {
    badge.innerHTML = icon(error ? 'Clock3' : 'CloudCheck') + esc(label);
    badge.classList.toggle('save-error', error);
  };
  const cache = () => {
    try {
      if (pending) sessionStorage.setItem(key, JSON.stringify(pending));
      else sessionStorage.removeItem(key);
    } catch {
      // Quota or storage may be disabled. Disk saves still work.
    }
  };
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    if (saved && saved.write !== project.lastWrite) {
      if (saved.revision === project.revision || (saved.previous && saved.previous === project.lastWrite)) {
        pending = saved;
        project.board = saved.board;
      } else {
        remember(key + '-backup-' + Date.now(), JSON.stringify(saved));
        message('项目已在其他窗口更新，旧编辑已另存到浏览器本地备份');
      }
    }
  } catch {
    // A broken cache must not overwrite a good disk copy.
  }
  cache();

  async function drain() {
    while (pending) {
      if (blocked) throw blocked;
      const item = pending;
      item.revision = project.revision;
      writing = item.write;
      cache();
      const result = await api(route(project.id) + '/save', item, { keepalive: true });
      project.revision = result.revision;
      last = JSON.stringify(item.board);
      writing = null;
      if (pending === item) pending = null;
      cache();
    }
    state('已保存至本地');
  }
  async function flush() {
    clearTimeout(timer);
    if (!inFlight && pending) {
      inFlight = drain()
        .catch((err) => {
          if (err.status === 409) {
            blocked = err;
            if (pending) remember(key + '-backup-' + Date.now(), JSON.stringify(pending));
          }
          state(blocked ? '有编辑冲突' : '保存失败 · 重试', true);
          throw err;
        })
        .finally(() => {
          inFlight = null;
        });
    }
    if (inFlight) await inFlight;
    if (pending) await flush();
  }
  function retry() {
    if (pending && !blocked) flush().catch(() => {});
  }
  function save(board) {
    const snapshot = JSON.stringify(board);
    if (!pending && last === snapshot) return;
    if (snapshot === previous && pending) return;
    previous = snapshot;
    pending = {
      revision: project.revision,
      write: crypto.randomUUID(),
      previous: writing,
      board: JSON.parse(snapshot),
    };
    cache();
    if (blocked) return;
    state('保存中…');
    clearTimeout(timer);
    timer = setTimeout(retry, 220);
  }
  badge.onclick = () => {
    if (blocked) message(blocked.message);
    else if (pending) retry();
    else message('画布已保存在本机项目目录');
  };
  window.addEventListener('pagehide', retry);
  window.addEventListener('online', retry);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) retry();
  });
  if (pending) timer = setTimeout(retry, 50);
  // Follow external studio renders only while this tab has no unpublished edits.
  async function followStudio(ready) {
    const clean = () => !blocked && !pending && !inFlight && ready();
    if (!clean()) return;
    const latest = await api(route(project.id));
    if (!clean() || latest.revision <= project.revision || !latest.lastWrite?.startsWith('studio-')) return;
    Object.assign(project, latest);
    last = JSON.stringify(latest.board);
    return latest.board;
  }
  return { save, flush, followStudio };
}

export async function openWorkspace(legacy) {
  // Old single-canvas servers return their normal status for this query.
  const index = await api('/api/status?projects=1');
  if (!index.projects) return null;
  const query = new URLSearchParams(location.search);
  const requested = query.get('project');
  const wanted = requested || read(RECENT);
  let id = index.projects.find((item) => item.id === wanted)?.id || index.default;
  if (index.original && !read(MIGRATED)) {
    const board = legacy();
    if (board?.shots?.length) {
      const imported = await api(apiRoot + '/import', { board });
      remember(MIGRATED, imported.id);
      if (!requested) id = imported.id;
      message('旧画布已导入「' + imported.name + '」，原草稿已保留');
    }
  }
  const project = await api(route(id));
  scopeProject(project.id);
  remember(RECENT, id);
  history.replaceState(null, '', '?project=' + id);
  const sync = autosave(project);
  setTitle(project.name);
  const focusCount = Math.max(1, parseInt(query.get('count'), 10) || 1);
  return {
    project,
    original: id === index.original,
    focus: id === requested && query.get('focus'),
    focusCount,
    ...sync,
  };
}

export function bindProjects(workspace, board, busy) {
  const { project, flush } = workspace;
  const button = $('#projects');
  button.hidden = false;
  let working = false;
  let trashMode = false;

  async function ready() {
    if (busy()) throw Error('正在准备素材或提交任务，请稍后再切换项目');
    await workspace.flushEditor?.();
    await flush();
  }
  function go(id, focus, count = 1) {
    remember(RECENT, id);
    // Navigating discards DOM state, pending media callbacks and polling timers
    // together. Every outstanding request still points at the former project.
    const query = new URLSearchParams({ project: id });
    if (focus) query.set('focus', focus);
    if (count > 1) query.set('count', count);
    location.replace('/?' + query);
  }
  async function run(action) {
    if (working) return;
    working = true;
    body.querySelector('.project-error')?.remove();
    body.classList.add('project-working');
    body.inert = true;
    $('#dismiss').disabled = true;
    try {
      await ready();
      await action();
    } catch (err) {
      if (modal.open) {
        const tip = document.createElement('p');
        tip.className = 'project-error';
        tip.textContent = err.message;
        body.prepend(tip);
      } else message(err.message);
    } finally {
      working = false;
      body.inert = false;
      body.classList.remove('project-working');
      $('#dismiss').disabled = false;
    }
  }
  modal.addEventListener('cancel', (event) => {
    if (working) event.preventDefault();
  });

  function form(action, row, back = true) {
    const remove = action === 'delete';
    const create = action === 'create';
    const copy = action === 'copy';
    const current = row?.id === project.id;
    const title = { create: '新建项目', copy: '复制项目', rename: '重命名项目', delete: '删除项目' }[action];
    const name = create ? '' : copy ? row.name.slice(0, 41) + ' · 副本' : row.name;
    const text = remove
      ? '「' + row.name + '」的画布、剪辑工程、素材和生成记录将一起移入回收站，可随时恢复。'
      : copy
        ? '将复制画布、剪辑工程、全部素材和生成记录。复制大文件可能需要一点时间。'
        : '';
    dialog(
      title,
      '<form id="project-form">' +
        (remove
          ? ''
          : '<label>项目名称<input aria-label="项目名称" placeholder="输入项目名称" maxlength="48" required value="' +
            esc(name) +
            '"></label>') +
        (text ? '<p class="detail">' + esc(text) + '</p>' : '') +
        '<div class="row"><div class="spacer"></div><button type="button">取消</button><button class="primary' +
        (remove ? ' remove-project' : '') +
        '">' +
        (remove ? '移入回收站' : copy ? '复制并打开' : create ? '新建并打开' : '保存') +
        '</button></div></form>',
    );
    const input = $('#project-form input');
    input?.select();
    $('#project-form [type=button]').onclick = () => (back ? list(false) : modal.close());
    $('#project-form').onsubmit = (event) => {
      event.preventDefault();
      run(async () => {
        const name = input?.value.trim();
        if (!remove && !name) throw Error('请输入项目名称');
        const result = create
          ? await api(apiRoot, { name })
          : await api(route(row.id) + '/' + action, {
              name,
              revision: current ? project.revision : row.revision,
            });
        if (create || copy) return go(result.id);
        if (remove && current) return go(result.default);
        if (current) {
          project.name = board.title = result.name;
          project.revision = result.revision;
          setTitle(result.name);
          await workspace.renameEditor?.(result.name);
        }
        if (back) await list(false);
        else modal.close();
      });
    };
  }

  const stats = (counts) =>
    `<div class="copy-stats">
      <span><strong>${counts.shots}</strong>镜头</span>
      <span><strong>${counts.assets}</strong>素材文件</span>
      <span><strong>${counts.videos}</strong>原片</span>
      <span><strong>${counts.enhanced}</strong>超分成片</span>
    </div>`;

  workspace.copyShots = (shots) =>
    run(async () => {
      if (!shots.length) throw Error('请先选择镜头');
      // The untouched first project can still be showing a browser-only blank shot.
      if (!project.board) {
        workspace.save(board);
        await flush();
      }
      const url = route(project.id) + '/copy-shot';
      const batch = shots.length > 1;
      const payload = { shots: shots.map((s) => s.id), revision: project.revision };
      const [index, counts] = await Promise.all([api(apiRoot), api(url, { ...payload, preview: true })]);
      const targets = index.projects.filter((item) => item.id !== project.id);
      const options = targets.map(
        (item) =>
          `<option value="${item.id}" ${item.busy ? 'disabled' : ''}>${esc(item.name)} · ${item.busy ? '任务中' : item.shots + ' 个镜头'}</option>`,
      );
      const extra = counts.shots - shots.length;
      const upstream = extra ? `以上数量包含取帧所需的 ${extra} 个上游镜头。` : '';
      const title = batch
        ? `将 ${shots.length} 个镜头复制到其他项目`
        : '复制镜头 ' + String(shots[0].index).padStart(2, '0') + ' 到其他项目';
      const detail = batch
        ? '共用素材只复制一份，保留连线和生成结果。'
        : '保留素材和连线，原项目不变。复制后可独立编辑。';
      dialog(
        title,
        `<form id="project-form">
        <label>目标项目<select aria-label="目标项目" id="copy-target">
          ${options.join('')}<option value="">＋ 新建项目</option>
        </select></label>
        <label class="field" hidden>新项目名称<input aria-label="新项目名称" placeholder="输入项目名称" maxlength="48"></label>
        ${stats(counts)}
        <p class="detail">${upstream}${detail}</p>
        <div class="row"><div class="spacer"></div><button type="button">取消</button>
        <button class="primary">复制镜头</button></div>
      </form>`,
      );
      const select = $('#copy-target');
      const input = $('#project-form input');
      const submit = $('#project-form .primary');
      select.onchange = () => {
        input.parentElement.hidden = !!select.value;
        input.required = !select.value;
        submit.textContent = select.value ? (batch ? '批量复制' : '复制镜头') : '新建并复制';
      };
      select.onchange();
      $('#project-form [type=button]').onclick = () => modal.close();
      $('#project-form').onsubmit = (event) => {
        event.preventDefault();
        run(async () => {
          const target = targets.find((item) => item.id === select.value);
          const previous = target?.shots ? await api(route(target.id)) : null;
          const result = await api(url, {
            ...payload,
            ...(target
              ? { target: target.id, targetRevision: target.revision }
              : { name: input.value.trim() }),
          });
          if (previous && previous.revision === target.revision) rememberImport(previous, result.revision);
          dialog(
            '复制完成',
            `<div id="project-form">
          <p class="detail">已复制到「${esc(result.name)}」。如果该项目已在其他窗口打开，请刷新查看。</p>
          ${stats(result.copied)}
          <div class="row"><div class="spacer"></div><button type="button">留在原项目</button>
          <button class="primary">打开并定位</button></div></div>`,
          );
          $('#project-form [type=button]').onclick = () => modal.close();
          $('#project-form .primary').onclick = () =>
            run(() => go(result.id, result.focus, batch ? result.copied.shots : 1));
        });
      };
    });

  function rowHtml(item) {
    const current = item.id === project.id;
    const action = (key, symbol, title) =>
      '<button data-project-action="' +
      key +
      '" title="' +
      title +
      '" aria-label="' +
      title +
      '">' +
      icon(symbol) +
      '</button>';
    const when = new Date(item.updated * 1000).toLocaleDateString('zh-CN');
    const details =
      item.shots +
      ' 个镜头' +
      (item.jobs == null ? '' : ' · ' + item.assets + ' 份素材 · ' + item.jobs + ' 条记录');
    return (
      '<article class="project-row' +
      (current ? ' current' : '') +
      '" data-project="' +
      item.id +
      '">' +
      '<button class="project-open" ' +
      (trashMode ? 'disabled' : 'data-project-action="open"') +
      '>' +
      '<span class="project-icon">' +
      icon(current ? 'FolderOpen' : 'Clapperboard') +
      '</span>' +
      '<span class="project-meta"><strong>' +
      esc(item.name) +
      '</strong><small>' +
      esc(details) +
      '<span class="project-date"> · ' +
      esc(when) +
      '</span></small></span>' +
      (current ? '<span class="project-tag">当前</span>' : '') +
      (item.busy ? '<span class="project-tag">任务中</span>' : '') +
      '</button><div class="project-actions">' +
      (trashMode
        ? '<button data-project-action="restore">恢复</button>'
        : action('rename', 'Pencil', '重命名项目') +
          action('copy', 'Copy', '复制项目') +
          action('delete', 'Trash2', '删除项目')) +
      '</div></article>'
    );
  }

  async function list(trash = false) {
    trashMode = trash;
    dialog('项目管理', '<p class="detail">正在读取项目…</p>');
    const marker = body.firstElementChild;
    const index = await api(apiRoot);
    if (!modal.open || !marker.isConnected) return;
    const rows = trashMode ? index.trash : index.projects;
    if (!trashMode) rows.sort((a, b) => Number(b.id === project.id) - Number(a.id === project.id));
    body.innerHTML =
      '<div id="project-list"><div class="project-tools row">' +
      '<button data-tab="live" aria-pressed="' +
      !trashMode +
      '">我的项目 ' +
      index.projects.length +
      '</button>' +
      '<button data-tab="trash" aria-pressed="' +
      trashMode +
      '">回收站 ' +
      index.trash.length +
      '</button>' +
      '<div class="spacer"></div><button data-create class="primary">' +
      icon('Plus') +
      '新建项目</button></div>' +
      (rows.length > 5 ? '<input type="search" aria-label="搜索项目" placeholder="搜索项目">' : '') +
      '<div class="project-rows">' +
      rows.map(rowHtml).join('') +
      '<p class="project-none" ' +
      (rows.length ? 'hidden' : '') +
      '>' +
      (rows.length ? '没有匹配的项目' : '回收站为空') +
      '</p></div>' +
      '<p class="detail">' +
      (trash
        ? '回收站保留完整的项目文件，仍会占用磁盘空间。'
        : '切换项目时自动保存当前画布，已提交的任务会在后台继续。') +
      '</p></div>';
    const search = $('#project-list input');
    if (search)
      search.oninput = () => {
        const filter = search.value.trim().toLowerCase();
        const cards = [...body.querySelectorAll('.project-row')];
        cards.forEach((el, i) => {
          el.hidden = !rows[i].name.toLowerCase().includes(filter);
        });
        $('.project-none').hidden = cards.some((el) => !el.hidden);
      };
    $('#project-list').onclick = (event) => {
      const target = event.target.closest('button');
      if (!target) return;
      if (target.dataset.tab) return run(() => list(target.dataset.tab === 'trash'));
      if (target.hasAttribute('data-create')) return form('create');
      const row = rows.find((item) => item.id === target.closest('[data-project]')?.dataset.project);
      const action = target.dataset.projectAction;
      if (!row || !action) return;
      if (action === 'open') return run(() => (row.id === project.id ? modal.close() : go(row.id)));
      if (action === 'restore')
        return run(async () => {
          await api(route(row.id) + '/restore', {});
          await list(false);
        });
      form(action, row);
    };
  }
  button.onclick = () => run(() => list());
  $('#rename').onclick = () => form('rename', project, false);
}
