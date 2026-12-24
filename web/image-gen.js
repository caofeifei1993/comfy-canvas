import { $, api, dialog, esc, icon, message, openStatus, projectUrl } from './ui.js';
import { openGallery } from './gallery.js';
import { openPoseStudio } from './pose-studio.js';

const endpoint = '/api/images';
let draft = {};

export async function imageDialog(onQueued, previous, materials = []) {
  const modal = $('#modal');
  dialog('生成图片', '<div id="image-loading" class="detail">正在读取可用模型…</div>');
  const loading = $('#image-loading');
  let info;
  try {
    info = await api(endpoint + '/settings');
  } catch (error) {
    loading.textContent = error.message;
    return;
  }
  if (!modal.open || !loading.isConnected) return;
  const initial = previous || draft;
  const cloud = info.qwen || {models: [], sizes: ['1024x1024']};
  const refs = ['qwenpose', 'klein4', 'klein9'].includes(initial.model) ? [...(initial.refs || [])] : [];
  const available = materials.filter(id => /^[a-f0-9]{64}$/.test(id));
  const form = document.createElement('form');
  form.id = 'image-form';
  form.autocomplete = 'off';
  form.innerHTML = `
    <div class="img-tabs">
      <button type="button" data-provider="colab">Colab 生图</button>
      <button type="button" data-provider="local">${icon('Aperture')}本地 ComfyUI</button>
      <button type="button" data-provider="api">${icon('CloudCheck')}图片 API</button>
    </div>
    <section data-pane="colab" hidden>
      <label class="field">Colab · 图片模型
        <select name="qwen">
          <option value="qwen21">Qwen-Image 2.1 · 文生图</option>
          <option value="qwenpose">Qwen-Image 2.1 · 人物换姿势</option>
          ${['klein4','klein9'].filter(id => cloud.models.includes(id) || initial.model === id).map(id =>
            '<option value="' + id + '">FLUX.2 Klein ' + id.at(-1) + 'B · 文生图 / 编辑' +
            (id === 'klein9' ? '（非商用）' : '') + '</option>').join('')}
        </select>
      </label>
      <div class="qw-pair" hidden>
        ${['目标姿势', '人物原图'].map((label,i) => `
          <div class="qw-slot" data-index="${i}">
            <b>${label}</b>
            <button type="button" data-file aria-label="上传${label}"><img hidden alt="${label}"><span>＋ 点击或拖入图片</span></button>
            <input hidden type="file" accept="image/png,image/jpeg,image/webp">
            <div class="qw-actions">
              ${!i ? '<button type="button" data-studio>3D 姿势</button>' : ''}
              <button type="button" data-gallery>图库</button>
              <button type="button" data-remove hidden>清除</button>
            </div>
            <div class="qw-board" ${available.length ? '' : 'hidden'}>${available.map((id,n) =>
              '<button type="button" data-board="' + id + '" title="画布素材 ' + (n+1) + '"><img loading="lazy" src="' +
                projectUrl('/assets/' + id + '.png') + '" alt="画布素材 ' + (n+1) + '"></button>').join('')}</div>
          </div>`).join('')}
      </div>
      <p class="detail" data-cloud-info></p>
    </section>
    <label class="field">图片提示词
      <textarea name="prompt" rows="4" maxlength="6000" required placeholder="例如，清晨的湖面，薄雾穿过松林，逆光，广角构图"></textarea>
    </label>
    <section data-pane="local">
      <label class="field">本地模型
        <select name="checkpoint">${info.local.map((item) =>
          `<option value="${esc(item.id)}">${esc(item.label)}${item.ready ? '' : ' · 待下载'}</option>`).join('')}</select>
      </label>
      <div class="img-setup" hidden>
        <span>首次使用需下载 ${(info.download.bytes / 2 ** 30).toFixed(2)} GiB</span>
        <button type="button" data-download>${icon('Download')}下载模型</button>
      </div>
      <div class="detail" data-install ${info.installed ? 'hidden' : ''}>未检测到 ComfyUI，请双击「安装环境.command」。</div>
      <details class="img-path"><summary>使用自己的 SD 1.5 或 SDXL 模型</summary>
        把含文本编码器和 VAE 的完整 .safetensors 模型放入下方目录，重新打开生图面板即可选择。
        <code>${esc(info.directory)}</code></details>
    </section>
    <section data-pane="api" hidden>
      <details class="img-api">
        <summary>配置 API</summary>
        <label class="field">服务地址 · Base URL<input name="baseURL" type="url" spellcheck="false" placeholder="https://api.openai.com/v1" /></label>
        <label class="field">模型 ID<input name="model" maxlength="150" spellcheck="false" /></label>
        <label class="field">API Key<input name="token" type="password" maxlength="2048" autocomplete="new-password" spellcheck="false" /></label>
        <label class="img-remember" ${info.api.keychain ? '' : 'hidden'}><input name="remember" type="checkbox" /> 保存到 macOS 钥匙串</label>
        <p class="detail">兼容 OpenAI Images 的 /images/generations。配置在本机各项目共用，默认只保留到画布服务停止。</p>
        <div class="img-actions">
          <button type="button" data-config="save">保存配置</button>
          <button type="button" data-config="load" ${info.api.keychain ? '' : 'hidden'}>从钥匙串载入</button>
          <button type="button" data-config="clear">清除配置</button>
        </div>
      </details>
      <p class="detail" data-billing></p>
    </section>
    <div class="img-fields">
      <label class="field">画幅与尺寸<select name="size"></select></label>
      <label class="field" data-seed>随机种子<input type="number" name="seed" min="0" max="4294967295" step="1" placeholder="随机" /></label>
    </div>
    <div class="img-foot">每次生成 1 张，完成后可在「生成记录」中下载或用作素材。</div>
    <p data-error role="alert" hidden></p>
    <button type="submit" class="primary">${icon('Sparkles')}开始生成</button>`;
  loading.replaceWith(form);
  const get = (s) => form.querySelector(s);
  const { prompt, checkpoint, baseURL, model, token, remember, size, seed, qwen } = form.elements;
  const example = prompt.placeholder;
  const recommended = cloud.tier === 80 ? 'klein9' : cloud.tier === 40 ? 'klein4' : 'qwen21';
  qwen.value = [...qwen.options].some(o => o.value === initial.model) ? initial.model
    : cloud.models.includes(recommended) ? recommended : 'qwen21';
  const notice = get('[data-error]');
  const submit = get('[type=submit]');
  const settings = get('.img-api');
  let prefs = info.api;
  let provider = initial.provider || (cloud.models.includes('qwen21') ? 'colab' :
    prefs.configured && !info.local.some((m) => m.ready) ? 'api' : 'local');
  const current = () => info.local.find((item) => item.id === checkpoint.value);
  checkpoint.value = (info.local.find((m) => m.id === initial.model) || info.local.find((m) => m.ready) || info.local[0]).id;
  prompt.value = initial.prompt || '';
  seed.value = initial.seed ?? '';
  const report = (text = '') => {
    notice.textContent = text;
    notice.hidden = !text;
  };
  function update() {
    const pose = provider === 'colab' && qwen.value === 'qwenpose';
    const klein = provider === 'colab' && qwen.value.startsWith('klein');
    get('.qw-pair').hidden = !pose && !klein;
    for (const [i, slot] of form.querySelectorAll('.qw-slot').entries()) {
      const label = klein ? '参考图 ' + (i + 1) + '（可选）' : i ? '人物原图' : '目标姿势';
      slot.querySelector('b').textContent = label;
      slot.querySelector('[data-file]').setAttribute('aria-label', '上传' + label);
    }
    prompt.required = !pose;
    prompt.placeholder = pose ? '可选，补充背景或画风。默认保留人物、发型与服装。' : example;
    if (provider === 'colab') {
      const ready = cloud.models.includes(qwen.value);
      const bytes = cloud.extra?.[qwen.value];
      const repeat = (pose || klein) && refs[0] && refs[0] === refs[1];
      submit.disabled = !ready || !!repeat || (pose && (!refs[0] || !refs[1]));
      get('[data-cloud-info]').textContent = !ready ? (cloud.connected
        ? '当前服务未启用此模型，请检查显存或部署新版服务。' : '请先在 Colab 面板连接模型服务。部署时可选择「按需加载」。')
        : repeat ? '请选择两张不同的图片。' :
          (bytes ? '首次提交将加载约 ' + (bytes / 2 ** 30).toFixed(2) + ' GiB。' : '模型文件已就绪。') +
          (klein ? (refs.some(Boolean) ? '编辑时将把所选图片和提示词发送到 Colab。' : '直接输入提示词生图，添加参考图后可编辑。') :
           pose ? '提交后会把这两张图和提示词发送到 Colab。' : '仅将提示词和生图参数发送到 Colab。');
      return;
    }
    const local = provider === 'local';
    let host = '';
    try { host = new URL(baseURL.value).host; } catch {}
    const changed = !prefs.configured || token.value || baseURL.value.trim() !== prefs.url ||
      model.value.trim() !== prefs.model || remember.checked !== prefs.saved;
    submit.disabled = local ? !current().ready || !info.installed : !!changed;
    get('[data-billing]').textContent = changed
      ? '保存配置后才可提交。保存不会发起生图请求。'
      : '将向 ' + host + ' 发送提示词，可能产生费用。不会发送项目素材。';
    get('.img-setup').hidden = current().ready;
  }
  function select(next, requestedSize = size.value) {
    report();
    provider = next;
    for (const btn of form.querySelectorAll('[data-provider]'))
      btn.setAttribute('aria-pressed', btn.dataset.provider === provider);
    for (const pane of form.querySelectorAll('[data-pane]')) {
      pane.hidden = pane.dataset.pane !== provider;
      for (const field of pane.querySelectorAll('input,select')) field.disabled = pane.hidden;
    }
    seed.disabled = get('[data-seed]').hidden = provider === 'api';
    const sizes = provider === 'local' ? current().sizes : provider === 'colab' ? cloud.sizes : info.apiSizes;
    size.innerHTML = sizes.map((value) => {
      const [w, h] = value.split('x').map(Number);
      return `<option value="${value}">${w === h ? '方形' : w > h ? '横图' : '竖图'} · ${w} × ${h}</option>`;
    }).join('');
    if (sizes.includes(requestedSize)) size.value = requestedSize;
    update();
  }
  function refreshSettings() {
    token.value = '';
    token.placeholder = prefs.configured ? '已配置，留空沿用同一地址的密钥' : '输入服务商密钥';
    baseURL.value = prefs.url;
    model.value = prefs.model;
    remember.checked = prefs.saved;
    settings.open = !prefs.configured;
    settings.querySelector('summary').textContent = prefs.configured ? 'API 已配置 · ' + prefs.model : '配置 API';
    get('[data-config=clear]').hidden = !prefs.configured;
    update();
  }
  async function perform(action) {
    if (form.inert) return;
    report();
    form.inert = true;
    try {
      await action();
    } catch (e) {
      report(e.message);
    } finally {
      form.inert = false;
    }
  }
  for (const btn of form.querySelectorAll('[data-config]')) btn.onclick = () => perform(async () => {
    const action = btn.dataset.config;
    if (action === 'clear' && !window.confirm('清除本机图片 API 配置和钥匙串记录？已排队任务仍按提交时的配置执行。')) return;
    const body = action === 'save' ? { action, url: baseURL.value.trim(), model: model.value.trim(),
      key: token.value.trim(), remember: remember.checked } : { action };
    prefs = await api(endpoint + '/settings', body);
    refreshSettings();
    message(action === 'clear' ? '已清除图片 API 配置' : '图片 API 配置已就绪，尚未调用服务');
  });
  for (const btn of form.querySelectorAll('[data-provider]')) btn.onclick = () => select(btn.dataset.provider);
  for (const slot of form.querySelectorAll('.qw-slot')) {
    const i = Number(slot.dataset.index);
    const at = s => slot.querySelector(s);
    const file = at('input');
    const pick = id => {
      refs[i] = id;
      const img = at('[data-file] img');
      img.hidden = at('[data-remove]').hidden = !id;
      at('[data-file] span').hidden = !!id;
      if (id) img.src = projectUrl('/assets/' + id + '.png');
      else img.removeAttribute('src');
      report();
      update();
    };
    const upload = f => f && perform(async () => {
      if (f.size > 25 * 1024 ** 2) throw Error('单张图片不能超过 25 MB');
      pick((await api('/api/assets', f)).id);
    });
    at('[data-file]').onclick = () => file.click();
    file.onchange = () => { upload(file.files[0]); file.value = ''; };
    slot.ondragover = e => e.preventDefault();
    slot.ondrop = e => { e.preventDefault(); e.stopPropagation(); upload(e.dataTransfer.files[0]); };
    at('[data-remove]').onclick = () => pick(null);
    if (!i) at('[data-studio]').onclick = () => openPoseStudio(pick, size.value);
    at('[data-gallery]').onclick = () => openGallery({ name: i ? '人物原图' : '目标姿势',
      single: i ? 'portrait' : 'pose', apply: ids => pick(ids[0]) });
    for (const btn of slot.querySelectorAll('[data-board]')) btn.onclick = () => pick(btn.dataset.board);
    pick(refs[i]);
  }
  qwen.onchange = () => {
    if (qwen.value === 'qwenpose' && !refs[0] && !refs[1]) size.value = '768x1280';
    report();
    update();
  };
  get('[data-pane=api]').oninput = update;
  checkpoint.onchange = () => select('local', '');
  const values = () => ({ provider, prompt: prompt.value.trim() ||
      (provider === 'colab' && qwen.value === 'qwenpose' ? '保留人物身份、发型与完整服饰，只改变姿势。' : ''), size: size.value,
    ...(provider === 'api' ? { url: prefs.url, model: prefs.model }
      : provider === 'colab' ? {model: qwen.value, refs: qwen.value === 'qwenpose' ? refs.slice() : qwen.value.startsWith('klein') ? refs.filter(Boolean) : [],
          seed: seed.value ? Number(seed.value) : null}
      : { model: checkpoint.value, seed: seed.value ? Number(seed.value) : null }) });
  get('[data-download]').onclick = () => {
    draft = values();
    modal.close();
    openStatus('zimage');
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    if (submit.disabled || form.inert) return;
    perform(async () => {
      const params = values();
      if (!params.prompt) throw Error('请填写图片提示词');
      const job = await api(endpoint, params);
      draft = { ...params, prompt: '', seed: null };
      if (form.isConnected) modal.close();
      onQueued(job);
    });
  };
  modal.addEventListener('close', () => { token.value = ''; }, { once: true });
  refreshSettings();
  select(provider, initial.size);
  if (previous && previous.provider === 'api' && previous.model !== prefs.model)
    report('当前 API 模型与原记录不同，请核对配置后再生成。');
  prompt.focus({ preventScroll: true });
}
