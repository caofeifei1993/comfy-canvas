import { api, dialog, esc, icon, projectUrl } from './ui.js';
import { openPoseStudio } from './pose-studio.js';

const types = { character: '角色卡', portrait: '人像', costume: '服装', pose: '姿势',
  scene: '场景', light: '光照', prop: '道具', furniture: '家具', expression: '表情', hair: '发型',
  dynasties: '古装', anime: '插画服饰' };
const roles = {
  character: '人物身份、发型和服饰，画面只呈现角色本身，不出现设定表或文字',
  portrait: '面部特征和发型',
  costume: '服装款式、材质和配色',
  pose: '身体姿势与构图',
  studio: '身体姿势与构图', scene: '场景与空间布局', light: '光线方向和色温', prop: '道具外观',
  furniture: '家具样式', expression: '面部表情', hair: '发型与五官细节', dynasties: '古装款式和配色',
  anime: '服饰造型',
};
const catalogs = new Map();
const pageSize = 15;
const thumb = item => projectUrl(item.kind === 'studio' ? '/assets/' + item.id + '.png' :
  '/api/gallery/' + item.kind + '/' + item.id + '/' + item.view);
const key = item => [item.kind, item.id, item.view].join('/');
const tag = i => '&lt;Picture ' + (i + 1) + '&gt;';
const hint = item => (item.view === 'depth' ? '深度图 · ' : '') + item.detail;

export function openGallery({ name, refs = [], usesFrame = false, count, hasPrompt, apply, single }) {
  const limit = single ? 1 : (usesFrame ? 2 : 3) - refs.length;
  let kind = 'character', page = 0, variant = 'normal', loading = false, revision = 0;
  let list = [], filtered = [];
  const selected = [];
  const html = `<section id="gallery">
    <div class="ga-main">
      <nav class="ga-tabs" aria-label="参考素材类型"><button data-studio>3D 姿势</button>${Object.entries(types).map(([k, title]) =>
        `<button data-library="${k}">${title}</button>`).join('')}</nav>
      <div class="ga-tools">
        <input type="search" placeholder="搜索名称、分类、关键词" aria-label="搜索图库" maxlength="80">
        <select aria-label="分类" data-category></select>
        <select aria-label="姿势角度" data-angle hidden></select>
        <label class="ga-depth" hidden><input type="checkbox" data-depth>深度图</label>
      </div>
      <div class="ga-grid" aria-label="参考图列表"></div>
      <div class="ga-pagination"><span data-total></span><div class="spacer"></div>
        <button data-prev aria-label="上一页">上一页</button><span data-page></span>
        <button data-next aria-label="下一页">下一页</button></div>
    </div>
    <section class="ga-recipe">
      <div class="ga-heading"><b>${single ? 'Qwen-Image 2.1' : '全能参考'}</b><span class="spacer"></span><span data-count></span></div>
      <p class="ga-muted">${single ? esc(name) : esc(name) + ' · ' + (count > 1 ? '将同步到 ' + count + ' 个关联镜头' : count ? 'Pika 6 步' : '将新建关联镜头')}</p>
      <div data-selection></div>
      <p class="ga-warning" role="status"></p>
      <div class="spacer"></div>
      <label class="ga-prompt" ${single ? 'hidden' : ''}><input type="checkbox" data-prompt ${hasPrompt || single ? '' : 'checked'}>补充图片用途</label>
      <p class="ga-muted" data-hint ${single ? 'hidden' : ''}></p>
      <button class="primary" data-apply disabled>加入全能参考</button>
      <div class="ga-credit"><a href="https://github.com/anhao/ai-pose-gallery-zh#readme" target="_blank" rel="noreferrer">参考图库 ↗</a> ·
        <a href="https://github.com/Arekejoker/qwen21-nsfw-pose-skill" target="_blank" rel="noreferrer">姿势工作台 ↗</a></div>
    </section>
    <dialog class="ga-preview" aria-label="大图预览">
      <div class="ga-heading"><b></b><span class="spacer"></span>
        <button data-close-zoom aria-label="关闭预览">${icon('X')}</button></div>
      <div class="ga-large"><span role="status"></span><img alt="" hidden></div>
      <button class="primary" data-use></button>
    </dialog></section>`;
  const modal = single ? document.createElement('dialog') : document.querySelector('#modal');
  if (single) {
    modal.className = 'ga-picker';
    modal.innerHTML = '<div class="ga-heading"><b>选择' + esc(name) + '</b><span class="spacer"></span><button aria-label="关闭图库">' + icon('X') + '</button></div>' + html;
    modal.querySelector('button').onclick = () => modal.close();
    modal.onclose = () => modal.remove();
    document.body.append(modal);
    modal.showModal();
  } else dialog('参考图库', html);
  const root = modal.querySelector('#gallery');
  const q = selector => root.querySelector(selector);
  const grid = q('.ga-grid'), search = q('[type=search]'), category = q('[data-category]');
  const angle = q('[data-angle]'), checkbox = q('[data-prompt]'), submit = q('[data-apply]');
  const preview = q('.ga-preview');
  function zoom(i) {
    const item = filtered[page * pageSize + i];
    const img = q('.ga-large img'), status = q('.ga-large span'), use = q('[data-use]');
    const chosen = selected.some(r => key(r) === key(item));
    q('.ga-preview b').textContent = item.title + ' · ' + hint(item);
    img.hidden = true;
    status.textContent = '正在加载大图…';
    img.onload = () => { img.hidden = false; status.textContent = ''; };
    img.onerror = () => { status.textContent = '大图加载失败，请关闭预览后重试。'; };
    img.src = thumb(item) + '/preview';
    use.disabled = !single && !chosen && selected.length >= limit;
    use.textContent = chosen ? '移出已选' : use.disabled ? '参考图位置已满' : '选择这张图';
    use.onclick = () => {
      preview.close();
      grid.querySelector('[data-item="' + i + '"]').click();
    };
    preview.showModal();
  }
  const note = text => q('.ga-warning').textContent = text;
  const active = () => root.isConnected && modal.open;
  function options(select, label, values) {
    select.replaceChildren(new Option(label, ''), ...[...new Set(values)].map(v => new Option(v, v)));
  }
  function details() {
    q('[data-hint]').textContent = (checkbox.checked
      ? '在提示词末尾追加图片标签和参考用途。'
      : '保留已有提示词，不追加说明。') + (usesFrame ? '取帧标签会随图片顺序调整。' : '');
  }
  function selection() {
    const slots = refs.map((id, i) => `<div class="ga-slot"><img src="${projectUrl('/assets/' + id + '.png')}" alt="">
      <span><small>${tag(i)}</small>已有参考图</span></div>`);
    for (const [i, item] of selected.entries()) {
      slots.push(`<div class="ga-slot"><img src="${thumb(item)}" alt="">
        <span title="${esc(item.title)}"><small>${tag(refs.length+i)} · ${types[item.kind] || '3D 姿势'}</small>${esc(item.title)}</span>
        ${i ? '<button data-up="'+i+'" aria-label="向前移动">'+icon('QueueUp')+'</button>' : ''}
        <button data-remove="${i}" aria-label="移除${esc(item.title)}">${icon('X')}</button></div>`);
    }
    while (slots.length < refs.length + limit) {
      slots.push(`<div class="ga-slot ga-empty">＋ 选择图 ${slots.length+1}</div>`);
    }
    if (usesFrame) slots.push('<div class="ga-slot ga-empty">上一镜取帧占用 1 个位置</div>');
    q('[data-selection]').innerHTML = slots.join('');
    q('[data-count]').textContent = (refs.length + selected.length + Number(usesFrame)) + (single ? ' / 1' : ' / 3');
    submit.disabled = !selected.length || loading;
    submit.textContent = loading ? '正在导入…' : single ? '使用这张图' : selected.length ? '加入全能参考 · ' + selected.length + ' 张' : '加入全能参考';
    if (limit <= 0) note('图片位置已满。请先在素材节点移除一张图片。');
    for (const b of grid.querySelectorAll('[data-pick]')) {
      const index = selected.findIndex(item => key(item) === b.dataset.pick);
      b.setAttribute('aria-pressed', String(index >= 0));
      b.querySelector('i').textContent = index >= 0 ? String(refs.length + index + 1) : '+';
    }
  }
  function draw() {
    const pages = Math.max(1, Math.ceil(filtered.length/pageSize));
    page = Math.min(Math.max(0, page), pages - 1);
    const items = filtered.slice(page*pageSize,(page+1)*pageSize);
    grid.innerHTML = items.map((item,i) => `<div class="ga-entry"><button class="ga-card" data-item="${i}" data-pick="${key(item)}"
        title="${esc(item.title+' · '+hint(item))}" aria-label="${esc(item.title+' '+hint(item))}">
        <span class="ga-cover"><img draggable="false" src="${thumb(item)}" alt="" loading="lazy" decoding="async"><i></i></span>
        <b>${esc(item.title)}</b><small>${esc(hint(item))}</small></button>
        <button class="ga-zoom" data-zoom="${i}" title="预览大图" aria-label="预览${esc(item.title)}">${icon('Scan')}</button></div>`).join('') ||
        '<p class="ga-state">没有匹配的参考图，试试其他关键词或分类。</p>';
    grid.scrollTop = 0;
    q('[data-total]').textContent = filtered.length.toLocaleString('zh-CN') + ' 张';
    q('[data-page]').textContent = (page+1) + ' / ' + pages;
    q('[data-prev]').disabled = page === 0;
    q('[data-next]').disabled = page+1 >= pages;
    selection();
  }
  function filter() {
    const terms = search.value.toLowerCase().trim().split(/\s+/);
    filtered = list.filter(r => (!category.value || r.category === category.value) &&
      (kind !== 'pose' || !angle.value || r.angle === angle.value) &&
      terms.every(term => r.search.toLowerCase().includes(term)))
      .map(r => ({...r, kind, view: kind === 'pose' ? variant : 'normal'}));
    page = 0;
    draw();
  }
  async function load(next) {
    kind = next;
    const ticket = ++revision;
    list = filtered = [];
    root.dataset.kind = kind;
    for (const b of root.querySelectorAll('[data-library]'))
      b.setAttribute('aria-pressed', String(b.dataset.library === kind));
    search.value = '';
    angle.hidden = q('.ga-depth').hidden = kind !== 'pose';
    options(category, '全部分类', []);
    options(angle, '全部角度', []);
    grid.innerHTML = '<p class="ga-state">正在读取图库…</p>';
    q('[data-page]').textContent = q('[data-total]').textContent = '';
    q('[data-prev]').disabled = q('[data-next]').disabled = true;
    try {
      if (!catalogs.has(kind)) {
        const result = await api('/api/gallery/' + next);
        catalogs.set(next, result.items);
      }
      if (!active() || revision !== ticket) return;
      list = catalogs.get(kind);
      options(category, '全部分类', list.map(r => r.category));
      if (kind === 'pose') options(angle, '全部角度', list.map(r => r.angle));
      filter();
    } catch (err) {
      if (active() && revision === ticket)
        grid.innerHTML = `<p class="ga-state">${esc(err.message)} <button data-retry>重试</button></p>`;
    }
  }
  grid.addEventListener('error', e => {
    if (e.target.tagName !== 'IMG') return;
    const cover = e.target.closest('.ga-cover');
    if (!cover) return;
    e.target.hidden = true;
    cover.classList.add('ga-missing');
  }, true);
  root.onclick = e => {
    const button = e.target.closest('button');
    if (!button || loading) return;
    const d = button.dataset;
    if ('studio' in d) {
      if (!single && selected.length >= limit) return note('参考图位置已满，请先移除一张。');
      return openPoseStudio((id, title) => {
        if (!active()) return;
        if (single) { apply([id], ''); modal.close(); return; }
        if (refs.includes(id) || selected.some(r => r.id === id)) return note('已选过这张姿势图。');
        selected.push({kind:'studio', id, title, angle:'自选视角', view:'normal'});
        note('');
        selection();
      });
    }
    if ('zoom' in d) return zoom(Number(d.zoom));
    if ('closeZoom' in d) return preview.close();
    if ('use' in d) return;
    if ('library' in d) return load(d.library);
    if ('retry' in d) return load(kind);
    if ('prev' in d || 'next' in d) { page += 'prev' in d ? -1 : 1; draw(); return; }
    if ('apply' in d) return;
    note('');
    if ('remove' in d) selected.splice(Number(d.remove),1);
    if ('up' in d) {
      const i = Number(d.up);
      [selected[i-1],selected[i]] = [selected[i],selected[i-1]];
    }
    if ('pick' in d) {
      const pos = selected.findIndex(r => key(r) === d.pick);
      if (pos >= 0) selected.splice(pos,1);
      else if (single) selected.splice(0,1,filtered[page*pageSize+Number(d.item)]);
      else if (selected.length >= limit) return note('最多 3 张图，先移除一张再选择。');
      else selected.push(filtered[page*pageSize+Number(d.item)]);
    }
    selection();
  };
  search.oninput = category.onchange = angle.onchange = filter;
  q('[data-depth]').onchange = e => { variant = e.target.checked ? 'depth' : 'normal'; filter(); };
  checkbox.onchange = details;
  submit.onclick = async () => {
    if (loading || !selected.length) return;
    note('');
    const items = selected.filter(r => r.kind !== 'studio').map(({kind,id,view}) => ({kind,id,view}));
    const description = checkbox.checked ? selected.map((item, i) => {
      const pose = item.kind === 'pose' || item.kind === 'studio'
        ? '（' + item.title + '，' + item.angle + '），保留人物外观，避免呈现人偶或深度图的画风' : '';
      return '<Picture ' + (refs.length + i + 1) + '> 参考' + roles[item.kind] + pose + '。';
    }).join('') : '';
    loading = true;
    selection();
    root.inert = true;
    try {
      const imported = items.length ? (await api('/api/gallery/import', { items })).refs : [];
      if (!active()) return;
      apply(selected.map(r => r.kind === 'studio' ? r.id : imported.shift()), description);
      modal.close();
    } catch (err) {
      if (active()) note(err.message);
    } finally {
      loading = false;
      root.inert = false;
      if (active()) selection();
    }
  };
  details();
  selection();
  load(single || 'character');
}
