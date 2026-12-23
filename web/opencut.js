import { $, message } from './ui.js';

export function bindEditor(workspace, board, { resizeCanvas, getJob, closeDrawer, clearSelection }) {
  const dock = $('#cut'),
    toggle = $('#cut-toggle'),
    expand = $('#cut-expand');
  const panel = $('#cut-panel'),
    note = $('#cut-note'),
    prompt = $('#cut-prompt');
  let frame,
    loading,
    sending = false;
  dock.hidden = false;
  document.body.classList.add('has-cut');
  const host = () => frame?.contentWindow?.frameEditor;
  const tip = '点击剪辑区后，用空格播放 · S 分割 · ⌘ / Ctrl Z 撤销';

  function layout(mode) {
    const open = mode !== 'closed';
    const full = mode === 'full';
    document.body.classList.toggle('cut-open', open);
    document.body.classList.toggle('cut-full', full);
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    toggle.title = open ? '收起剪辑' : '展开剪辑';
    expand.title = full ? '与画布分屏' : '最大化剪辑';
    expand.setAttribute('aria-label', expand.title);
    $('#cut-size').textContent = full ? '分屏' : '最大化';
    note.textContent = open ? tip : '拖入视频或超分结果';
    if (!open) host()?.pause();
    if (!full) resizeCanvas(open);
  }

  function load() {
    if (host()) return Promise.resolve(host());
    if (loading) return loading;
    prompt.hidden = false;
    prompt.textContent = '正在打开本机 OpenCut Classic…';
    loading = (async () => {
      const check = await fetch('/opencut/', { method: 'HEAD' });
      if (!check.ok) throw Error('首次使用请双击项目目录里的「安装剪辑.command」，安装后收起再展开。');
      frame = document.createElement('iframe');
      frame.title = 'OpenCut Classic 剪辑器';
      frame.allow = 'fullscreen';
      frame.src = '/opencut/?' + new URLSearchParams({ project: workspace.project.id, name: board.title });
      return new Promise((resolve, reject) => {
        const finish = (error) => {
          clearTimeout(timer);
          window.removeEventListener('message', receive);
          if (error) reject(error);
          else resolve(host());
        };
        const receive = (event) => {
          if (event.source !== frame.contentWindow || event.origin !== location.origin) return;
          if (event.data === 'frame:ready' && host()) finish();
          if (event.data?.type === 'frame:failed') finish(Error(event.data.message));
        };
        const timer = setTimeout(() => finish(Error('编辑器加载超时，请收起重试或改用新版 Chrome。')), 60000);
        window.addEventListener('message', receive);
        panel.append(frame);
      });
    })()
      .then((api) => {
        prompt.hidden = true;
        return api;
      })
      .catch((error) => {
        frame?.remove();
        frame = null;
        prompt.textContent = error.message;
        throw error;
      })
      .finally(() => {
        loading = null;
      });
    return loading;
  }

  async function open(full = false) {
    closeDrawer();
    if (panel.hidden || full) layout(full || innerWidth < 820 || innerHeight < 660 ? 'full' : 'split');
    return load();
  }

  toggle.onclick = () => {
    if (!panel.hidden) layout('closed');
    else open().catch(() => {});
  };
  expand.onclick = () => {
    if (document.body.classList.contains('cut-full')) layout('split');
    else open(true).catch(() => {});
  };

  workspace.renameEditor = (name) => host()?.rename(name);
  workspace.flushEditor = async () => {
    if (sending || loading) throw Error('请等待剪辑工程加载或导入完成');
    await host()?.flush();
  };
  const filename = (shot, enhanced) =>
    (shot ? '镜头 ' + String(shot.index).padStart(2, '0') : '生成记录') +
    (enhanced ? ' · 超分' : ' · 原片') +
    '.mp4';

  // A single result honors its version switch, even in the history drawer.
  function visibleSource(button) {
    const player = button.closest('.preview')?.querySelector('video');
    const match = player?.src.match(/\/((video|enhanced)\/[a-f0-9]{32}\.mp4)$/);
    if (!match) return null;
    const node = button.closest('.node');
    const up = board.upscalers.find((u) => u.id === node?.dataset.upscale);
    const shot = board.shots.find((s) => s.id === (up?.source || node?.dataset.shot));
    return { source: match[1], name: filename(shot, match[2] === 'enhanced') };
  }
  function bestSource(shot) {
    const job = getJob(shot.job);
    if (job?.state !== 'done') return null;
    const candidates = board.upscalers
      .filter((u) => u.source === shot.id)
      .map((u) => getJob(u.job))
      .filter((j) => j?.state === 'done' && j.sourceJob === job.id && j.upscaleReady);
    if (job.upscaleReady) candidates.push(job);
    const best = candidates.sort((a, b) => Number(b.created) - Number(a.created))[0];
    return {
      source: (best ? 'enhanced/' + best.id : 'video/' + job.id) + '.mp4',
      name: filename(shot, !!best),
    };
  }
  async function send(items) {
    const sources = items.filter(Boolean);
    if (!sources.length) return message('请先选中有成片的镜头');
    if (sending) return message('正在加入剪辑，请稍候');
    sending = true;
    clearSelection();
    try {
      const api = await open();
      if (api.busy()) return message('请等待当前剪辑操作完成');
      note.textContent = '正在加入 ' + sources.length + ' 段视频…';
      await api.append(sources);
      const skipped = items.length - sources.length;
      message('已加入 ' + sources.length + ' 段' + (skipped ? '，跳过 ' + skipped + ' 个未完成镜头' : ''));
      if (!panel.hidden) frame.focus();
    } catch (error) {
      message(error.message);
    } finally {
      sending = false;
      if (!panel.hidden) note.textContent = tip;
    }
  }
  workspace.cutShots = (shots) => send(shots.map(bestSource));

  // Keep pointer capture in Frame when crossing into the same-origin editor.
  // Native media controls and the canvas's node / wire gestures remain separate.
  let drag;
  function finish(e) {
    if (!drag || (e?.pointerId != null && drag.id !== e.pointerId)) return;
    const current = drag;
    drag = null;
    dock.classList.remove('cut-over', 'cut-dragging');
    $('#cut-ghost').hidden = true;
    if (e?.type === 'pointerup' && current.moved && e.clientY >= dock.getBoundingClientRect().top)
      send([current.item]);
  }
  document.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button || drag || $('#modal').open) return;
      const el = e.target.closest('.cut-source,.result video,.upscale video,.record video');
      if (
        e.shiftKey ||
        e.target.closest('#view.panning,#view.boxing') ||
        !el ||
        (el.matches('video') &&
          el.getBoundingClientRect().bottom - e.clientY <
            Math.min(38, el.getBoundingClientRect().height * 0.36))
      )
        return;
      const item = visibleSource(el);
      if (!item) return;
      drag = { x: e.clientX, y: e.clientY, item, el, id: e.pointerId };
    },
    true,
  );
  document.addEventListener(
    'pointermove',
    (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      if (!drag.moved) {
        if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6) return;
        drag.moved = true;
        dock.classList.add('cut-dragging');
        document.body.setPointerCapture(e.pointerId);
      }
      const ghost = $('#cut-ghost');
      ghost.hidden = false;
      ghost.textContent = drag.item.name;
      ghost.style.transform = `translate(${Math.min(innerWidth - 180, e.clientX + 12)}px,${e.clientY - 42}px)`;
      dock.classList.toggle('cut-over', e.clientY >= dock.getBoundingClientRect().top);
    },
    true,
  );
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture'])
    document.addEventListener(event, finish, true);
  window.addEventListener('blur', () => finish());
  window.addEventListener(
    'keydown',
    (e) => {
      if (e.key === 'Escape') finish();
      if (document.body.classList.contains('cut-full')) e.stopImmediatePropagation();
    },
    true,
  );
  document.addEventListener('dragstart', (e) => {
    if (drag) e.preventDefault();
  });
  document.addEventListener('click', (e) => {
    const button = e.target.closest('.cut-source');
    if (button) send([visibleSource(button)]);
  });
}
