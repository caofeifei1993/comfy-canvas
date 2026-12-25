import { colabPanel, transferSummary, suiteModels, isSuite } from './colab.js';
export const $ = (selector) => document.querySelector(selector);
export const esc = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
export const icon = (name) =>
  '<svg class="icon" aria-hidden="true"><use href="/icons.svg#' + name + '"></use></svg>';
export const methodName = (key) =>
  ({ talk6: '单人对白 6 步', omni8: 'Omni 8 步', ltx8: '蒸馏 8 步', ltxhd: '两阶段 8 + 3 步', turbo8: 'Turbo 8 步', pika6: 'Pika 6 步', turbo4: 'Turbo 4 步（试用）' })[key];
export const modelName = (shot) => {
  if (shot.videoModel === 'infinitetalk') return 'InfiniteTalk';
  if (shot.videoApi || shot.provider === 'api') return '视频 API';
  if (isSuite(shot)) return suiteModels[shot.videoModel];
  if (!shot.videoModel || shot.videoModel === 'h3') return 'MiniMax H3';
  if (shot.mode === 'ref2va') return 'Sulphur-3 Ref2VA（试验）';
  return shot.videoModel === 'sulphur3-bf16' ? 'Sulphur-3 BF16' : 'Sulphur-3 W4A8';
};
const fx = { paint: '绘本', cel: '赛璐珞', anime: '动画微动', camera: '运镜', grade: '电影调色' };
const modal = $('#modal'),
  body = $('#body');
let timer;
export function message(text) {
  const el = $('#toast');
  el.textContent = text;
  el.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (el.hidden = true), 3500);
}
let prefix = '';
export function scopeProject(id) {
  if (prefix || !/^[0-9a-f]{32}$/.test(id)) throw Error('项目编号无效');
  prefix = '/p/' + id;
}
export const projectUrl = (path) => prefix + path;
export async function api(path, data, options = {}) {
  const payload = data instanceof File ? data : JSON.stringify(data);
  const res = await fetch(
    path.startsWith('/api/projects') || /^\/p\/[0-9a-f]{32}\//.test(path) ? path : projectUrl(path),
    data === undefined
      ? {}
      : {
          method: 'POST',
          headers: {
            'X-Canvas': '1',
            'Content-Type': data instanceof File ? 'application/octet-stream' : 'application/json',
          },
          body: payload,
          keepalive: !!options.keepalive && new Blob([payload]).size < 60000,
        },
  ).catch(() => {
    throw Error('无法连接本机服务，请双击「启动画布.command」');
  });
  const content = await res.json();
  if (!res.ok) throw Object.assign(Error(content.error || '请求失败'), { status: res.status });
  return content;
}
export function dialog(title, html) {
  $('#modal h2').textContent = title;
  body.innerHTML = html;
  modal.showModal();
}
$('#dismiss').onclick = () => modal.close();
modal.addEventListener('click', (e) => {
  if (e.target === modal && !body.inert) {
    const r = modal.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) modal.close();
  }
});
export function ask(title, info, ok, action, initial) {
  dialog(
    title,
    '<form>' +
      (initial !== undefined
        ? '<input aria-label="名称" maxlength="48" value="' + esc(initial) + '">'
        : '<p class="detail">' + esc(info) + '</p>') +
      '<button class="primary">' +
      esc(ok) +
      '</button></form>',
  );
  confirmForm(action);
}
function confirmForm(action) {
  const input = body.querySelector('input');
  input?.select();
  body.querySelector('form').onsubmit = async (e) => {
    e.preventDefault();
    modal.close();
    try {
      await action(input?.value);
    } catch (err) {
      message(err.message);
    }
  };
}
export function choose(title, items) {
  dialog(
    title,
    items
      .map(
        ([ico, name, _, desc]) =>
          '<button class="choice ' +
          (ico === 'Trash2' ? 'danger' : '') +
          '">' +
          icon(ico) +
          '<div><b>' +
          esc(name) +
          '</b>' +
          (desc ? '<p class="detail">' + esc(desc) + '</p>' : '') +
          '</div></button>',
      )
      .join(''),
  );
  body.querySelectorAll('.choice').forEach(
    (el, i) =>
      (el.onclick = () => {
        modal.close();
        items[i][2]();
      }),
  );
}
export function examples(onSelect) {
  const list = [
    [
      'Camera',
      '缓慢推进',
      '镜头平稳地向主体推进，微风掠过，画面中的细节随风轻轻摆动。保持主体的外观与构图，最后一秒镜头停稳。保留自然环境声。',
    ],
    [
      'Aperture',
      '人物特写',
      '固定机位，人物自然眨眼，视线慢慢移向镜头，嘴角微微扬起。发丝轻动，背景保持虚化。只有轻柔的风声，没有对白。',
    ],
    [
      'Film',
      '风景延时',
      '远景，薄云从左向右缓缓流过，阳光逐渐穿透云层，远处的光影沿山脊移动。相机保持静止，伴随风声和远处的鸟鸣。',
    ],
  ];
  choose(
    '选择示例填入提示词',
    list.map(([ico, name, text]) => [ico, name, () => onSelect(text), text]),
  );
}
export const defaultVideoSize = '864x480';
export function resolution(preset, size = defaultVideoSize) {
  const scale = { 2: 2, 4: 4 }[preset?.at(-1)] || 1;
  return (/^\d{3,4}x\d{3,4}$/.test(size) ? String(size) : defaultVideoSize)
    .split('x').map((n) => n * scale).join(' × ');
}
export function videoSizeField(shot, sizes) {
  const selected = typeof shot.size === 'string' && /^\d{3,4}x\d{3,4}$/.test(shot.size)
    ? shot.size : defaultVideoSize;
  const groups = { 横屏: [], 竖屏: [], 方形: [] };
  for (const size of sizes || [selected]) {
    const [w, h] = size.split('x').map(Number);
    const kind = w === h ? '方形' : w > h ? '横屏' : '竖屏';
    const hint = size === defaultVideoSize ? ' · 默认' : Math.min(w, h) === 720 ? ' · 720p' : '';
    groups[kind].push(`<option value="${esc(size)}" ${size === selected ? 'selected' : ''}>${resolution(null, size)}${hint}</option>`);
  }
  const options = Object.entries(groups).filter(([, items]) => items.length)
    .map(([kind, items]) => `<optgroup label="${kind}">${items.join('')}</optgroup>`).join('');
  const [width, height] = selected.split('x').map(Number);
  const shape = width > height ? 'wide' : width < height ? 'tall' : 'square';
  return `<label class="spec" title="视频分辨率 · 更高分辨率需要更多内存和时间">
    <i class="${shape}"></i>${resolution(null, selected)}${icon('ChevronDown')}
    <select aria-label="视频分辨率" name="videoSize" ${sizes ? '' : 'disabled'}>${options}</select></label>`;
}
export function srFields(preset, mode = 'auto', assetKind, size) {
  const required = mode !== 'auto',
    inline = mode === 'node';
  const enabled = preset && preset !== 'off';
  const scale = enabled ? preset.at(-1) : 'off';
  const kind = enabled && preset.startsWith('anime') ? 'anime' : 'general';
  const zoom = (n) => assetKind ? n + '× 放大' : n + '× · ' + resolution(n, size).replaceAll(' ', '');
  function option(group, key, label, selected) {
    return `<label><input type="radio" name="${group}" value="${key}" ${key === selected ? 'checked' : ''}><span>${label}</span></label>`;
  }
  return `<div class="sr-options">
    ${inline ? '' : '<b>' + (required ? '从原文件生成超分版' : '生成后自动超分') + '</b>'}
    <div class="sr-line">${required ? '' : option('scale', 'off', '关闭', scale)}
      ${option('scale', '2', zoom('2'), scale)}${option('scale', '4', zoom('4'), scale)}</div>
    <div class="sr-model">
      <div class="sr-line">${option('srKind', 'general', '通用 / 实拍', kind)}${option('srKind', 'anime', assetKind === 'image' ? '动漫' : '动漫视频', kind)}</div>
      ${inline || assetKind ? '' : '<p class="detail">Real-ESRGAN 逐帧处理，另存带原声的 MP4。4× 版耗时和文件体积更大。</p>'}
    </div></div>`;
}
export function readPreset(data) {
  return data.get('scale') === 'off' ? 'off' : data.get('srKind') + data.get('scale');
}
export function openUpscale(onSubmit, job) {
  dialog(
    job?.assetKind === 'image' ? '图片超分' : '视频超分',
    '<form>' +
      srFields('general2', 'manual', job?.assetKind, job?.size) +
      '<p class="detail">仅处理原文件，无需生成镜头。进度和结果见「生成记录」。</p><button class="primary">开始超分</button></form>',
  );
  body.querySelector('form').onsubmit = async (e) => {
    e.preventDefault();
    const preset = readPreset(new FormData(e.target));
    modal.close();
    try {
      await onSubmit(preset);
    } catch (err) {
      message(err.message);
    }
  };
}
export function openSettings(s, onSave) {
  if (!s.videoApi && (isSuite(s) || s.videoModel === 'infinitetalk')) {
    const talk = s.videoModel === 'infinitetalk';
    const omni = s.videoModel.startsWith('fastomni-');
    dialog('生成参数', '<form><label class="field">' + modelName(s) + '<select name="method">' +
      (talk ? ['talk6'] : omni ? ['omni8'] : ['ltx8', 'ltxhd']).map(id => '<option value="' + id + '" ' +
        (s.method === id ? 'selected' : '') + '>' + methodName(id) + '</option>').join('') +
      '</select></label><label class="field">随机种子<input type="number" min="0" max="4294967295" step="1" name="seed" value="' +
      esc(s.seed ?? '') + '" placeholder="留空则每次随机"></label><p class="detail">' +
      (talk ? '需要单人首帧和本镜对白录音。' : omni ? '请至少提供一张图或一段视频。' :
        '单阶段直接生成。两阶段先生成低分辨率画面，再放大 2 倍并细化。镜头尺寸为最终输出尺寸。') +
      '</p><button class="primary">保存参数</button></form>');
    body.querySelector('form').onsubmit = (event) => {
      event.preventDefault();
      const data = new FormData(event.target);
      s.method = data.get('method');
      s.seed = data.get('seed') === '' ? null : Number(data.get('seed'));
      modal.close();
      onSave();
    };
    return;
  }
  if (s.videoApi) {
    dialog('视频 API 参数', '<form><p class="detail">' + esc(s.videoApi.model) + ' · ' + esc(s.videoApi.host) +
      '<br>尺寸和时长可在镜头上选择。本机采样、种子和效果不会发送给服务商。</p>' +
      srFields(s.upscale, 'auto', null, s.size) + '<button class="primary">保存参数</button></form>');
    body.querySelector('form').onsubmit = (e) => {
      e.preventDefault();
      s.upscale = readPreset(new FormData(e.target));
      modal.close();
      onSave();
    };
    return;
  }
  dialog(
    '生成参数',
    '<form><label class="field">采样方案<select name="method">' +
      (s.mode === 'ref2va' ? ['pika6'] : ['turbo8', 'pika6', 'turbo4'])
        .map(
          (m) =>
            '<option value="' +
            m +
            '" ' +
            (s.method === m ? 'selected' : '') +
            '>' +
            methodName(m) +
            '</option>',
        )
        .join('') +
      '</select></label><label class="field">随机种子<input type="number" min="0" max="4294967295" step="1" name="seed" value="' +
      (s.seed ?? '') +
      '" placeholder="留空则每次随机"></label>' +
      srFields(s.upscale, 'auto', null, s.size) +
      '<div>效果 LoRA</div><div class="fx">' +
      Object.entries(fx)
        .map(
          ([key, name]) =>
            '<label><input type="checkbox" name="fx" value="' +
            key +
            '" ' +
            (s.effects.includes(key) ? 'checked' : '') +
            '>' +
            name +
            '</label>',
        )
        .join('') +
      '</div><p class="detail">' + modelName(s) + ' · 原片 ' + resolution(null, s.size) + ' · 24 fps<br>自动合成原声。绘本和赛璐珞只能选一种。</p>' +
      '<button class="primary">保存参数</button></form>',
  );
  body.querySelector('form').onchange = (e) => {
    const key = e.target.value;
    if (e.target.checked && ['paint', 'cel'].includes(key))
      body.querySelector('[value="' + (key === 'paint' ? 'cel' : 'paint') + '"]').checked = false;
  };
  body.querySelector('form').onsubmit = (e) => {
    e.preventDefault();
    const data = new FormData(e.target);
    s.seed = data.get('seed') === '' ? null : Number(data.get('seed'));
    s.effects = data.getAll('fx');
    s.method = data.get('method');
    s.upscale = readPreset(data);
    modal.close();
    onSave();
  };
}
function lines(rows) {
  return rows
    .map(
      ([left, right]) =>
        '<div class="row line">' + left + '<div class="spacer"></div>' + esc(right) + '</div>',
    )
    .join('');
}
function amount(bytes) {
  return bytes >= 2 ** 30 ? (bytes / 2 ** 30).toFixed(2) + ' GiB' : (bytes / 2 ** 20).toFixed(1) + ' MiB';
}

export function openStatus(initialGroup) {
  dialog('环境与模型', '<section id="setup"><p class="detail">正在检查本机配置…</p></section>');
  const root = $('#setup');
  const visible = () => modal.open && root.isConnected;
  let timeout, stopping = false;
  modal.addEventListener('close', () => clearTimeout(timeout), { once: true });

  function confirmation(group) {
    root.innerHTML =
      '<h3>' + esc(group.label) + '</h3><p class="detail">以下文件合计 ' + amount(group.bytes) +
      '。将从模型发布源下载到本机，并校验 SHA-256。下载期间暂停新任务，关闭面板后下载会继续。</p>' +
      '<ul>' + group.missing.map((file) => '<li>' + esc(file) + '</li>').join('') + '</ul>' +
      '<div class="row"><button data-back>返回</button><div class="spacer"></div>' +
      '<button class="primary" data-confirm>确认下载</button></div>';
    root.querySelector('[data-back]').onclick = refresh;
    root.querySelector('[data-confirm]').onclick = async (event) => {
      event.currentTarget.disabled = true;
      root.querySelector('[data-back]').disabled = true;
      try {
        await api('/api/models', { group: group.id });
      } catch (err) {
        if (visible()) {
          root.querySelector('[data-back]').disabled = false;
          root.querySelector('[data-confirm]').disabled = false;
          root.querySelector('p').textContent = err.message;
        }
        return;
      }
      if (visible()) refresh();
    };
  }

  function render(info) {
    const t = info.transfer;
    const running = t.state === 'running';
    if (!running) stopping = false;
    const pathsOpen = root.querySelector('details.paths')?.open;
    const infoOpen = root.querySelector('.setup-notice details')?.open;
    const issues = [...info.issues];
    if (info.upscaleMissing.length) issues.push('超分缺少 ' + info.upscaleMissing.join('、'));
    const machine = info.platform + (info.memory ? ' · ' + info.memory + ' GiB 内存' : '');
    const details = '<details class="paths"><summary>查看服务和目录</summary><p class="detail">ComfyUI · 127.0.0.1:8197<br>' +
      esc(info.comfy) + '<br>模型目录<br>' + esc(info.models) + '</p></details>';
    const needsInstall = issues.some((item) => /缺少|未找到 ComfyUI|超分缺少/.test(item));
    const notice = issues.length
      ? '<div class="setup-notice">' + (needsInstall
        ? '<b>仅在本机推理时需要安装本机依赖和模型</b><br>使用 Colab 可直接在顶部连接。使用本机请双击「安装环境.command」并重启画布。'
        : esc(issues[0])) + (needsInstall || issues.length > 1
          ? '<details><summary>检测详情 · ' + issues.length + ' 项</summary><ul>' +
            issues.map((item) => '<li>' + esc(item) + '</li>').join('') + '</ul></details>' : '') + '</div>'
      : '<p class="detail">生成依赖初检通过。生成前会再次校验所选模型。</p>';
    const progress = running
      ? '<div class="transfer"><div class="row"><b>' + esc(t.stage) + '</b><div class="spacer"></div>' +
        '<button data-stop>停止下载</button></div><progress ' +
        (t.total ? 'value="' + t.received + '" max="' + t.total + '"' : '') + '></progress>' +
        '<div class="detail">' + (t.total ? amount(t.received) + ' / ' + amount(t.total) + '<br>' : '') +
        esc(t.file || '') + '</div></div>'
      : t.message ? '<p class="setup-notice ' + (t.state === 'done' ? 'complete' : '') + '">' + esc(t.message) + '</p>' : '';
    const rows = info.groups.map((g) =>
      '<div class="row line"><div><b>' + esc(g.label) + '</b><div class="detail">' +
      (g.missing.length ? '缺 ' + g.missing.length + ' 个文件 · ' + amount(g.bytes) : g.count + ' 个文件大小匹配') +
      '</div></div><div class="spacer"></div>' +
      (g.missing.length ? '<button data-group="' + esc(g.id) + '"' + (running ? ' disabled' : '') + '>下载</button>'
                        : '<span class="complete">已安装</span>') + '</div>'
    ).join('');
    const remote = info.remote;
    root.innerHTML = '<section class="colab-panel"></section>' + (info.colab.operation?.running ? '' : remote ? progress :
      '<div class="row"><b>' + esc(machine) + '</b><div class="spacer"></div>' +
      '<button data-refresh' + (running ? ' disabled' : '') + '>重新检测</button></div>' +
      '<p class="detail">Python ' + esc(info.python) + ' · 可用空间 ' + info.free + ' GiB</p>' +
      notice + details + progress + '<h3>选择模型</h3><p class="detail">按需选择一组即可。共用文件只下载一次，预留 9 GiB 工作空间。</p>' +
      rows);
    colabPanel(root.querySelector('.colab-panel'), info, { api, esc, icon, message, visible, refresh });
    if (info.colab.operation?.running) {
      timeout = setTimeout(refresh, 2500);
      return;
    }
    if (!remote) root.querySelector('.paths').open = !!pathsOpen;
    if (infoOpen && root.querySelector('.setup-notice details')) root.querySelector('.setup-notice details').open = true;
    if (!remote) root.querySelector('[data-refresh]').onclick = refresh;
    for (const button of root.querySelectorAll('[data-group]')) {
      button.onclick = () => confirmation(info.groups.find((g) => g.id === button.dataset.group));
    }
    if (running) {
      const stop = root.querySelector('[data-stop]');
      function stopLabel() {
        stop.disabled = stopping;
        stop.textContent = stopping ? '正在停止…' : '停止下载';
      }
      stopLabel();
      stop.onclick = async () => {
        stopping = true;
        stopLabel();
        try {
          await api('/api/models/cancel', {});
        } catch (err) {
          stopping = false;
          stopLabel();
          root.querySelector('.transfer .detail').textContent = err.message;
        }
      };
      timeout = setTimeout(refresh, 1200);
    }
  }

  async function refresh() {
    clearTimeout(timeout);
    try {
      const info = await api('/api/environment');
      if (visible()) {
        const requested = info.groups.find((g) => g.id === initialGroup);
        initialGroup = null;
        if (requested?.missing.length && info.transfer.state !== 'running') confirmation(requested);
        else render(info);
      }
    } catch (err) {
      if (!visible()) return;
      root.innerHTML = '<p class="detail">' + esc(err.message) + '</p><button>重试</button>';
      root.querySelector('button').onclick = refresh;
    }
  }
  refresh();
}
export function openHelp() {
  dialog(
    '使用画布',
    '<p class="detail">点击素材节点的「图库」，可混选角色卡、人像、服装和姿势。未连接素材时，入口在镜头的「连接素材」旁。导入后关联镜头使用全能参考，最多 3 张图，上一幕取帧占一个位置。选图不会自动生成。</p>' +
    '<p class="detail">点「生成图片」选择本地模型或配置图片 API。完成后在「生成记录」点「用作素材」，可以放到画布或直接连接镜头。</p>' +
    '<p class="detail">镜头顶部可切换文生视频、图生视频和全能参考。文生视频只使用提示词和生成参数，会隐藏当前镜头的素材和取帧连线。切回原模式可以继续使用素材。</p>' +
    '<p class="detail">点左上角「项目」可以新建、切换、复制或删除项目。点项目名可重命名。每个项目独立保存画布、剪辑、素材和生成记录，删除后可在回收站恢复。</p>' +
    '<p class="detail">项目名旁的箭头可撤销或重做移动、复制、删除、换素材和连线。整组操作算一步，最多 60 步。在输入框内按快捷键只编辑文字。</p>' +
    '<p class="detail">点「框选镜头」或按 B，拖动框选镜头卡和视频输出。点卡片可增减选择。拖动选中的镜头或视频输出可整体移动。在当前项目复制会沿用原素材，组内取帧线连接到副本。也可跨项目复制或批量删除，删除前会提示影响范围。按 Esc 退出框选。</p>' +
    '<p class="detail">删除镜头会保留视频。要删除成片，请在视频输出或「生成记录」点击「删除」，在当前项目的回收站可以恢复或永久删除。OpenCut 使用中的视频需要先移出时间线和媒体库。</p>' +
    '<p class="detail">点击顶部「生成队列」查看所有项目的运行进度、调整等待顺序或取消任务。暂停队列会让当前任务正常完成。框选多个已准备好的镜头，点「加入队列」即可批量生成。</p>' +
    '<p class="detail">把原片或超分结果拖到底部「剪辑」，或框选镜头后点「加入剪辑」。批量加入优先使用超分结果。首次使用请双击「安装剪辑.command」。</p>' +
    '<p class="detail">展开 OpenCut 后可最大化。拖边裁剪，选中片段按 S 分割，空格预览。剪辑区的撤销与画布独立。点「背景音乐」配乐，点「导出」下载视频。关闭页面前请等剪辑显示「已保存至本地」。</p>' +
    '<p class="detail">选中素材里的图片或视频，点「超分」，或从素材蓝点拖到超分节点或工具栏超分按钮。成片可以从视频输出的青色圆点拖到空白处，或点「接超分」。点连线可换源或断开。选好倍率和模型，点「开始超分」才会处理。</p>' +
      '<p class="detail">镜头「参数」里的自动超分默认关闭。已有视频也可从生成记录点「超分」。原片和原声保留，取帧始终读取原片。</p>' +
      '<p class="detail">在下一镜点「接上镜尾帧」，可将多镜一起排队。也可从视频输出橙色端口拖到目标镜头或空白处。点「选帧」可指定上镜画面。画布用选帧对齐新片开头，接下来 3 帧渐变到生成画面。</p>' +
      '<p class="detail">图生视频将取帧作为首帧，其余参考图依次用于后续引导。Ref2VA 会将取帧加在已有图片之后。合计最多 3 张图。</p>' +
      '<p class="detail">从素材的蓝色端口拖到镜头，或从镜头的绿色端口反向拖到素材。拖蓝点到空白处，或点素材上的「＋镜头」，可新建共享镜头。按 Esc 取消拖线。</p>' +
      '<p class="detail">替换素材会同步到所有关联镜头。点击连线或镜头中的素材名称可改接、断开或转为独立素材。已提交任务和历史视频不会变化。</p>' +
      '<p class="detail">写下动作、镜头和声音，点击时长旁的尺寸选择视频分辨率，再点「生成视频」。图生视频会按所选画幅居中裁切引导图，素材卡保留完整构图。</p>' +
      '<p class="detail">两张图依次是首帧、尾帧。三张图依次是首帧、中间帧、尾帧。已有两张时，新图会插入中间。</p>' +
      '<p class="detail">选择「全能参考 Ref2VA」或直接拖入视频。可用 1–3 张图、1 段视频和 1 段音频。点击素材标签明确用途，省略标签会自动关联。参考图保留完整构图。</p>' +
      '<p class="detail">视频至少 2 秒，最多截取前 15 秒，按 24 fps 转换。视频原声默认关闭，可选用原声或另加音频。32 GB 机器建议先用一张图和一段短视频。</p>' +
      '<p class="detail">拖动标题可移动节点。双击空白处新建镜头。生成记录保留每次的输入和视频，复用时会带上种子。</p>' +
      lines([
        ['撤销画布操作', '⌘ / Ctrl + Z'],
        ['重做画布操作', '⌘ / Ctrl + Shift + Z 或 Ctrl + Y'],
        ['选择 / 框选 / 抓手', 'V / B / H'],
        ['加选镜头', 'Shift + 拖动空白处'],
        ['在当前项目复制所选镜头', '⌘ / Ctrl + D'],
        ['删除所选镜头', 'Delete / 退格'],
        ['平移', '空格 + 拖动'],
        ['缩放', '滚轮或触控板捏合'],
        ['适应窗口', 'F'],
        ['新建镜头', 'N'],
        ['生成视频', '⌘ / Ctrl + Enter'],
      ]),
  );
}

export const stages = {
  upload: '上传到 Colab',
  receive: '取回成片',
  api_submit: '提交视频 API',
  api_queued: '服务商排队中',
  api_running: '服务商生成中',
  api_download: '取回成片',
  api_convert: '整理视频',
  prepare: '准备输入',
  verify: '核对工作流',
  execute: '启动 ComfyUI',
  encode: '编码参考图',
  sample: '视频采样',
  audio: '解码原声',
  decode: '解码视频',
  mux: '合成音画',
  align: '对齐续拍首帧',
  upscale: '视频超分',
};
export function askResume(j, plan, action) {
  const skipped = plan.completed.map((s) => stages[s]).join('、');
  const pending = ['encode', 'sample', 'audio', 'decode', 'mux'].slice(plan.completed.length);
  if (j.upscale) pending.push('upscale');
  dialog(
    '继续生成？',
    '<form><p class="detail">' +
      modelName(j) + ' · ' + (j.mode === 'ref2va' && !j.videoModel ? 'Ref2VA · ' : j.mode === 't2va' ? '文生视频 · ' : '') + esc(methodName(j.method)) +
      ' · ' + resolution(null, j.size) + ' · ' + esc(j.duration) + ' 秒 · 种子 ' + esc(j.seed) + '</p>' +
      '<div class="resume-plan"><b>将跳过</b><span>' + esc(skipped || '无可用缓存，将从头生成') + '</span>' +
      '<b>待执行</b><span>' + esc(pending.map((s) => stages[s]).join(' → ')) + '</span></div>' +
      '<p class="detail">' +
      (plan.interrupted ? '上次中断的「' + esc(stages[plan.next]) + '」会重新执行。' : '') +
      '将用原任务的素材和参数新建一条记录，保留原记录和缓存。</p>' +
      '<button class="primary">确认继续</button></form>',
  );
  confirmForm(action);
}
export function label(j) {
  if (j.state === 'running' && j.stage === 'weights') return '按需准备模型';
  if (j.mode === 'txt2img' && j.provider === 'colab' && j.state === 'running')
    return j.stage === 'upload' ? '上传图片参数和参考图' : j.stage === 'receive' ? '取回图片' : 'Colab · Qwen 生图中';
  if (j.mode === 'txt2img' && j.state === 'running') return j.provider === 'api' ? '等待图片 API 返回' : '本地生图中';
  if ((j.sourceJob || j.sourceAsset) && j.upscaleError) return '超分未完成';
  if (j.assetKind === 'image' && j.state === 'running') return '图片超分中';
  if (j.stage === 'upscale' && j.state === 'running')
    return '视频超分 · ' + (j.upscaleFrames || 0) + ' / ' + (j.frames || j.duration * 24) + ' 帧';
  if (j.state === 'queued' && j.queuePosition) {
    return (j.queuePaused ? '队列已暂停' : j.sourceJob || j.sourceAsset ? '等待超分' : '等待生成') + ' · 第 ' + j.queuePosition + ' 位';
  }
  if ((j.sourceJob || j.sourceAsset) && j.state === 'queued') return '等待超分';
  if (j.state === 'done' && j.upscaleReady) return '超分完成';
  return {
    queued: '等待生成',
    running: stages[j.stage] || '生成中',
    stopping: '正在停止',
    cancelled: '已取消',
    done: '已完成',
    failed: '生成失败',
  }[j.state];
}
export function progress(j) {
  if (j.state === 'running' && j.stage === 'weights')
    return '<div class="progress"><strong>按需准备模型</strong>' + transferSummary(j.modelProgress, esc) + '</div>';
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - j.started));
  const elapsed = Math.floor(seconds / 60) + ' 分 ' + (seconds % 60) + ' 秒';
  const index = ['encode', 'sample', 'audio', 'decode', 'mux', 'upscale'].indexOf(j.stage);
  return (
    '<div class="progress"><strong>' +
    esc(label(j)) +
    '</strong>' +
    (j.state === 'running'
      ? j.provider === 'api' && !j.sourceJob
        ? '<p>' + esc(j.model) + ' · 已用时 ' + elapsed + '</p>'
        : '<div class="steps">' +
        (j.upscale ? [0, 1, 2, 3, 4, 5] : [0, 1, 2, 3, 4])
          .map((i) => '<i class="' + (i < index ? 'ok' : i === index ? 'now' : '') + '"></i>')
          .join('') +
        '</div><p>' +
        (j.sourceJob ? '原片 · 超分' : '编码 · 采样 · 原声 · 视频 · 合成' + (j.upscale ? ' · 超分' : '')) +
        '</p><p>已用时 ' +
        elapsed +
        '</p>'
      : '') +
    (j.error ? '<p class="danger">' + esc(j.error) + '</p>' : '') +
    '</div>'
  );
}
export function assetDetails(j) {
  const scale = Number(j.upscale.at(-1));
  return (j.assetKind === 'image' ? '图片' : '视频') + '超分 · ' + scale + '× · ' +
    j.width * scale + ' × ' + j.height * scale + (j.duration ? ' · ' + j.duration + ' 秒' : '');
}
export function mediaPreview(j) {
  if (j.assetKind !== 'image') return video(j);
  const path = projectUrl('/' + (j.upscaleReady ? 'enhanced' : 'original') + '/' + j.id + '.png');
  return `<div class="preview"><img alt="图片超分预览" class="sr-image" src="${path}" draggable="false"></div>` +
    (j.upscaleReady ? `<div class="versions">
      <button data-version="original" aria-pressed="false">原图</button>
      <button data-version="enhanced" aria-pressed="true">${esc(j.upscale.at(-1))}×</button>
      <a download="Frame-${j.id.slice(0, 8)}-${j.upscale}.png" href="${path}">${icon('Download')}超分版</a></div>` : '') +
    (j.upscaleError ? '<p class="detail danger">' + esc(j.upscaleError) + '</p>' : '');
}
export function video(j) {
  const mode = j.upscaleReady ? 'enhanced' : 'video';
  return (
    `<div class="preview"><video class="${j.sourceAsset ? 'sr-clip' : ''}" preload="metadata" controls playsinline src="${projectUrl('/' + mode + '/' + j.id + '.mp4')}"></video>
      ${prefix ? '<button class="cut-source" title="点击或拖到下方，加入 OpenCut 当前场景" aria-label="加入剪辑">' + icon('Cut') + '加入剪辑</button>' : ''}</div>` +
    (j.upscaleReady
      ? `<div class="versions">
      <button data-version="video" aria-pressed="false">原片</button>
      <button data-version="enhanced" aria-pressed="true">${j.sourceAsset ? j.upscale.at(-1) + '×' : resolution(j.upscale, j.size)} · ${j.upscale.startsWith('general') ? '通用' : '动漫'}</button>
      <a download="Frame-${j.id.slice(0, 8)}-${j.upscale}.mp4" href="${projectUrl('/enhanced/' + j.id + '.mp4')}">${icon('Download')}超分版</a>
    </div>`
      : '') +
    (j.upscaleError ? '<p class="detail danger">' + esc(j.upscaleError) + '</p>' : '')
  );
}
document.addEventListener('click', (e) => {
  const button = e.target.closest('[data-version]');
  if (!button) return;
  const row = button.closest('.versions'),
    player = row.previousElementSibling.querySelector('video,img');
  player.src = player.src.replace(/\/(video|original|enhanced)\//, '/' + button.dataset.version + '/');
  row.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b === button));
});
function act(j, action, text) {
  return '<button class="action" data-job="' + j.id + '" data-action="' + action + '">' + text + '</button>';
}
export function removeRecordButton(j, compact = false) {
  if (!prefix || !['done', 'failed', 'cancelled'].includes(j.state)) return '';
  if (compact) {
    const name = j.state === 'done' ? j.assetKind === 'image' ? '删除图片' : '删除视频' : '删除记录';
    return '<button class="remove-output" data-job="' + esc(j.id) + '" data-action="trash" title="' + name +
      '" aria-label="' + name + '">' + icon('Trash2') + '</button>';
  }
  return act(j, 'trash', icon('Trash2') + '删除');
}
export function jobControls(j, onCanvas = false) {
  if (j.state === 'stopping') return '';
  if (['running', 'queued'].includes(j.state)) return act(j, 'cancel', '停止');
  if (j.sourceAsset) {
    const image = j.assetKind === 'image';
    const path = projectUrl((image ? '/original/' : '/video/') + j.id + (image ? '.png' : '.mp4'));
    return act(j, 'reveal', icon('FolderOpen') + '目录') + act(j, 'upscale', '重新超分') +
      (j.state === 'done' ? `<a class="action" download href="${path}">${icon('Download')}${image ? '原图' : '原片'}</a>` : '');
  }
  return (
    (j.state === 'failed' && !j.sourceJob && j.backend !== 'colab' && j.provider !== 'api' ? act(j, 'resume', '继续生成') : '') +
    act(j, 'reveal', icon('FolderOpen') + '目录') +
    (j.state === 'done'
      ? act(j, 'upscale', onCanvas ? '直接超分' : '超分') +
        '<a class="action" download="Frame-' +
        j.id.slice(0, 8) +
        '.mp4" href="' +
        projectUrl('/video/' + j.id + '.mp4') +
        '">' +
        icon('Download') +
        (j.upscaleReady ? '原片' : '下载') +
        '</a>'
      : '')
  );
}
export function pictureDetails(j) {
  if (j.provider === 'colab' && ['klein4','klein9'].includes(j.model))
    return 'Colab · FLUX.2 Klein ' + j.model.at(-1) + 'B · ' + (j.refs?.length ? '图片编辑' : '文生图') +
      ' · ' + j.size.replace('x', ' × ') + ' · 种子 ' + j.seed;
  if (j.provider === 'colab')
    return 'Colab · Qwen-Image 2.1 · ' + (j.model === 'qwenpose' ? '人物换姿势' : '文生图') +
      ' · ' + j.size.replace('x', ' × ') + ' · 种子 ' + j.seed;
  const model = j.model === 'zimage' ? 'Z-Image Turbo' : j.model.replace(/^ckpt:/, '');
  return (j.provider === 'api' ? 'API · ' : '本地 · ') + model + ' · ' + j.size.replace('x', ' × ') +
    (j.seed == null ? '' : ' · 种子 ' + j.seed);
}
function pictureRow(j) {
  const src = projectUrl('/images/' + j.id + '.png');
  const ready = j.state === 'done';
  const active = ['queued', 'running', 'stopping'].includes(j.state);
  return (ready ? `<div class="preview"><img class="sr-image" loading="lazy" src="${src}" alt="生成图片" /></div>` : '') +
    (j.stage === 'weights' && j.state === 'running' ? progress(j) : '') +
    '<p>' + esc(j.prompt) + '</p><p class="detail">' + esc(pictureDetails(j)) + '</p>' +
    (j.error ? '<p class="danger">' + esc(j.error) + '</p>' : '') +
    '<div class="row image-actions">' +
    (active ? jobControls(j) : act(j, 'image-reuse', icon('Copy') + '复用')) +
    (ready ? `<a class="action" download="Frame-${j.id.slice(0, 8)}.png" href="${src}">${icon('Download')}下载</a>` +
      '<span class="spacer"></span>' + act(j, 'image-use', icon('ImagePlus') + '用作素材') : '') +
    '</div>';
}
export function historyRow(j) {
  const date = new Date(j.created * 1000).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
  const heading =
    '<div class="row">' +
    esc(label(j)) +
    '<div class="spacer"></div><time>' +
    esc(date) +
    '</time>' + removeRecordButton(j) + '</div>';
  if (j.mode === 'txt2img') return heading + pictureRow(j);
  return heading +
    (j.state === 'done'
      ? mediaPreview(j)
      : j.state === 'running' && j.stage === 'upscale'
        ? '<p class="detail">' + esc(label(j)) + '</p>'
        : '') +
    '<p>' +
    esc(j.prompt) +
    '</p><p class="detail">' +
    (j.sourceAsset ? esc(assetDetails(j)) : modelName(j) + ' · ' + (j.mode === 'ref2va' && !j.videoModel ? 'Ref2VA · ' : j.mode === 't2va' ? '文生视频 · ' : '') +
      esc(j.model || methodName(j.method)) + ' · ' + resolution(j.sourceJob ? j.upscale : null, j.size) +
      ' · ' + esc(j.duration) + ' 秒' + (j.seed == null ? '' : ' · 种子 ' + esc(j.seed))) +
    '</p>' +
    (j.resumeFrom
      ? '<p class="detail">续跑自 ' + esc(j.resumeFrom.slice(0, 8)) +
        (j.resumeStages?.length ? ' · 已跳过' + esc(j.resumeStages.map((s) => stages[s]).join('、')) : '') + '</p>'
      : '') +
    (j.error ? '<p class="danger">' + esc(j.error) + '</p>' : '') +
    '<div class="row">' +
    (j.sourceAsset ? '' : act(j, 'reuse', icon('Copy') + '复用')) +
    '<span class="spacer"></span>' +
    jobControls(j) +
    '</div>';
}
