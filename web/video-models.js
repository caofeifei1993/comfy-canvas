import { $, api, dialog, esc, message, openStatus } from './ui.js';

const tips = {
  ark: '支持文字、首尾帧和参考图片。可填模型 ID 或方舟接入点 ID。暂不接收本地视频。',
  minimax: '使用 MiniMax H3 的 v2 接口。支持文字、首尾帧或多素材参考。',
  videos: '需要兼容 POST /videos、任务查询和 /content 下载。支持文字或单张首帧，地址通常以 /v1 结尾。',
};

export async function manageModels(current, update) {
  let data = await api('/api/video-models');
  update(data);
  dialog('视频模型', `<form id="video-api" autocomplete="off">
    <details class="video-local"><summary></summary><div></div>
      <button type="button" data-refresh>重新检测</button>
      <button type="button" data-download>环境与模型下载</button>
    </details>
    <label class="field">视频服务<select name="provider">${data.services.map((service) =>
      `<option value="${service.id}" ${service.id === current?.provider ? 'selected' : ''}>${esc(service.name)}</option>`
    ).join('')}</select></label>
    <p class="detail" data-tip></p>
    <label class="field">服务地址（Base URL）<input name="url" type="url" required placeholder="https://…/v1"></label>
    <label class="field">API Key<input type="password" name="key" autocomplete="new-password" maxlength="2048"></label>
    <label class="field">模型 ID，每行一个<textarea name="models" rows="3" required spellcheck="false"></textarea></label>
    ${data.keychain ? '<label><input type="checkbox" name="remember"> 保存在本机 macOS 钥匙串</label>' : ''}
    <p class="detail">默认仅本次服务有效。配置由本机项目共用，保存时不会请求服务商。</p>
    <p role="alert" class="danger"></p>
    <div class="row">
      ${data.keychain ? '<button type="button" data-action="load">从钥匙串载入</button>' : ''}
      <button type="button" data-action="clear">清除此服务</button><div class="spacer"></div>
      <button class="primary">保存并选用</button>
    </div>
  </form>`);
  const modal = $('#modal'), form = $('#video-api'), fields = form.elements;
  const provider = fields.provider;
  const error = form.querySelector('[role=alert]');
  const local = form.querySelector('details');
  const active = () => modal.open && form.isConnected;
  const paintLocal = () => {
    local.querySelector('summary').textContent =
      '本地模型 · ' + data.routes.filter((r) => r.ready).length + ' / ' + data.routes.length + ' 个方案就绪';
    local.querySelector('div').innerHTML = data.routes.map((r) =>
      `<p>${esc(r.label)} · ${r.ready ? '就绪' : '缺少 ' + r.missing.length + ' 个文件'}</p>`
    ).join('') + '<p class="detail">' + data.roots.map(esc).join('<br>') + '</p>' +
      (data.unsupported.length ? '<p class="detail">其他权重（未适配）<br>' + data.unsupported.map(esc).join('<br>') + '</p>' : '');
  };
  const fill = () => {
    const entry = data.services.find((service) => service.id === provider.value);
    fields.url.value = entry.url;
    fields.models.value = entry.models.join('\n');
    fields.key.value = '';
    fields.key.placeholder = entry.configured ? '已配置，同地址留空可沿用' : '输入此服务的密钥';
    if (fields.remember) fields.remember.checked = entry.saved;
    form.querySelector('[data-tip]').textContent = tips[entry.id];
    error.textContent = '';
  };
  modal.addEventListener('close', () => { fields.key.value = ''; }, { once: true });
  form.querySelector('[data-refresh]').onclick = async () => {
    try {
      const fresh = await api('/api/video-models');
      if (!active()) return;
      data = fresh;
      paintLocal();
      update(data);
    } catch (err) {
      error.textContent = err.message;
    }
  };
  form.querySelector('[data-download]').onclick = () => {
    modal.close();
    openStatus();
  };
  provider.onchange = fill;
  paintLocal();
  fill();
  async function configure(action) {
    const id = provider.value;
    if (action === 'clear' && !confirm('清除此视频服务的临时配置和已存密钥？已排队的任务仍会使用提交时的配置。')) return;
    form.inert = true;
    try {
      const params = { action, provider: id };
      if (action === 'save') Object.assign(params, {
        url: fields.url.value.trim(), key: fields.key.value.trim(), remember: !!fields.remember?.checked,
        models: fields.models.value.split(/\s+/).filter(Boolean),
      });
      const result = await api('/api/video-models', params);
      data = { ...data, ...result };
      if (!active()) return;
      fill();
      const choices = data.choices.filter((c) => c.provider === id);
      const choice = choices.find((c) => c.id === current?.id) || choices[0];
      update(data, choice);
      if (choice) modal.close();
      else message('已清除此视频服务');
    } catch (err) {
      error.textContent = err.message;
    } finally {
      form.inert = false;
    }
  }
  form.onsubmit = (e) => { e.preventDefault(); configure('save'); };
  for (const button of form.querySelectorAll('[data-action]'))
    button.onclick = () => configure(button.dataset.action);
}
