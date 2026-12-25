const giB = n => (n / 2 ** 30).toFixed(2) + ' GiB';
export const suiteModels = {
  'ltx25-40': 'LTX-2.5 INT8', 'ltx25-80': 'LTX-2.5 BF16',
  'fastomni-40': 'FastH3 Omni INT8', 'fastomni-80': 'FastH3 Omni BF16',
  'union-40': 'LTX-2.5 动作控制 INT8', 'union-80': 'LTX-2.5 动作控制 BF16',
};
export const isSuite = s => Object.hasOwn(suiteModels, s.videoModel);
// Respect an explicitly smaller deployment and the capabilities advertised by the worker.
export const a100HD = remote => Boolean(remote?.videoModels?.includes('ltx25-80') &&
  (remote.tier===80 || (!remote.tier && remote.vramMiB>=75*1024)) &&
  (!remote.gpu || /\bA100\b/i.test(remote.gpu)));
export const suiteMethod = (id,remote) => id.startsWith('fastomni-') ? 'omni8' :
  id==='ltx25-80' && a100HD(remote) ? 'ltxhd' : 'ltx8';
export const suiteChoices = (ref, remote) => Object.keys(suiteModels).filter(id =>
  remote?.videoModels?.includes(id) && ref === !id.startsWith('ltx25-'));
export function colabIssue(status, now = Date.now()) {
  if (status.disconnected) return '画布连接异常，请重连';
  if (!status.remote) return '';
  if (now >= status.remote.expires * 1000) return 'Colab 已到期，请重新连接';
  return status.error ? 'Colab 不可用，请检查连接' : '';
}

export function weightNotice(status, route) {
  const remote = status.remote;
  if (colabIssue(status) || !remote?.lazy || remote.groups?.includes(route)) return null;
  const bytes = remote.extra?.[route];
  if (!Number.isFinite(bytes) || bytes <= 0) return null;
  const drive = remote.cache?.state && remote.cache.state !== 'off';
  const size = giB(bytes);
  return {
    label: '按需加载 ' + size + ' 并生成',
    detail: 'Colab 临时磁盘还需准备 ' + size + ' 权重。' +
      (drive ? '优先从 Google Drive 恢复，缺少的文件会从模型源下载。' : '未启用 Drive 缓存，将从模型源下载缺少的文件。'),
  };
}
const plans = {
  'a100-auto': 'A100 · 按显存自动搭配（推荐）',
  'a100-40': '40 GB · INT8 + Klein 4B',
  'a100-80': '80 GB 以上 · BF16 + Klein 9B',
  lazy: '按需加载 · Qwen 2.1 / H3 / Sulphur-3',
  turbo8: '文生 / 图生 · Turbo 8 步',
  pika6: '文生 / 图生 · Pika 6 步',
  turbo4: '文生 / 图生 · Turbo 4 步',
  ref2va: '全能参考 · Pika 6 步',
  all: 'MiniMax H3 · 全部视频模型',
  studio: '本机同款 · MiniMax H3 + 5 个效果 LoRA',
  'sulphur3-turbo8': 'Sulphur-3 · 文生 / 图生 · W4A8',
  'sulphur3-bf16-turbo8': 'Sulphur-3 · 文生 / 图生 · BF16',
  'sulphur3-ref2va': 'Sulphur-3 · 全能参考 · BF16（试验）',
};
const prefKey = 'frame-h3-next-deployment';
function preferences() {
  try {
    const saved = JSON.parse(localStorage.getItem(prefKey));
    if (saved && Object.hasOwn(plans, saved.plan) && typeof saved.drive === 'boolean') return saved;
  } catch {}
  return {plan: 'turbo8', drive: true, initial: true};
}
export function transferSummary(t, esc) {
  if (!t?.total) return '<progress aria-label="正在准备"></progress>';
  const pct = Math.min(100, Math.max(0, Math.floor(t.received / t.total * 1000) / 10));
  const remaining = t.eta == null ? '' : t.eta < 60 ? Math.max(1,t.eta) + ' 秒'
    : Math.floor(t.eta / 60) + ' 分 ' + t.eta % 60 + ' 秒';
  const done = t.verified === t.files;
  const sources = t.sources?.join(' + ');
  const text = done ? '权重已就绪' : (sources || '准备传输');
  const stale = (Date.now() / 1000 - t.updated) > 20;
  return `<div class="model-meter">
    <div><span>${esc(text)}</span><b>${pct}%</b></div>
    <progress aria-label="模型文件进度" max="100" value="${pct}"></progress>
    <div><span>${giB(t.received)} / ${giB(t.total)}</span><span>已校验 ${Number(t.verified)} / ${Number(t.files)}</span></div>
    ${done ? '' : stale ? '<small>等待云端更新进度…</small>' : `<div><span>${t.speed ? (t.speed/2**20).toFixed(1)+' MiB/s' : '测速中…'}</span>
      <span>${remaining ? '传输约剩 ' + esc(remaining) : '估算剩余时间中'}</span></div>`}
    ${t.file && !done ? '<small title="' + esc(t.file) + '">' + esc(t.file) + '</small>' : ''}
    ${t.hits ? '<small>Drive 已复用 ' + Number(t.hits) + ' 个文件</small>' : ''}
  </div>`;
}

function cacheSummary(cache, esc) {
  if (!cache) return '';
  const label = cache.state === 'off' ? '未启用' : cache.state === 'partial' ? '部分写入失败'
    : cache.state === 'saving' ? '后台写入中' : '已就绪';
  const pct = cache.bytes ? Math.min(100, 100 * cache.written / cache.bytes) : 0;
  return `<div class="cache-state">Google Drive · ${label}
    ${cache.state === 'off' ? '' : '<span>复用 ' + Number(cache.hits) + ' 个 · 新存 ' + Number(cache.saved) + ' / ' + Number(cache.total) + ' 个</span>'}
    ${cache.state === 'saving' ? '<progress aria-label="写入 Drive" value="' + pct + '" max="100"></progress><small>生成可用，写入完成前请保留 GPU。</small>' : ''}
    ${cache.warning ? '<small class="cache-warn">'+esc(cache.warning)+'</small>' : ''}</div>`;
}
// One Colab connection is shared by the canvas projects on this server.
export function colabPanel(root, info, { api, esc, icon, message, visible, refresh }) {
  const { remote, colab } = info;
  const op = colab.operation;
  const pref = preferences(), auth = colab.authorization, sizes = colab.plans;
  const planSize = k => sizes?.[k] != null ? giB(sizes[k]) : (k === 'studio' ? '66.24 GiB' : k === 'all' ? '65.65 GiB' : '40.66 GiB');
  const available = Object.entries(plans).filter(([id]) => id === 'lazy' || id.startsWith('a100-') ? sizes?.[id] === 0 : !id.startsWith('sulphur3') || sizes?.[id]);
  if (!available.some(([id]) => id === pref.plan)) pref.plan = 'turbo8';
  const busy = colab.busy || info.transfer.state === 'running';
  const locked = busy || op?.running;
  const model = remote?.gpu.replace(/^NVIDIA\s+/, '') || '';
  const expired = remote && Date.now() >= remote.expires * 1000;
  let gpu = colab.gpus.find(name => model.includes(name)) || model || 'L4', account, scanning = false, touched = false;
  const find = (selector) => root.querySelector(selector);
  const active = () => root.isConnected && visible();
  const address = remote?.address || colab.last || '';
  const status = remote ? (expired ? '已到期' : '已连接') : '未连接';
  const labels = { pika6: 'Pika 6 步', turbo4: 'Turbo 4 步', turbo8: 'Turbo 8 步', ref2va: 'Ref2VA', effects: '效果 LoRA' };
  function installed(groups) {
    return [['MiniMax H3', ''], ['Sulphur-3 W4A8', 'sulphur3-'], ['Sulphur-3 BF16', 'sulphur3-bf16-']]
      .map(([name, prefix]) => {
        const modes = Object.keys(labels).filter(k => groups.includes(prefix + k) &&
          !(prefix === 'sulphur3-' && k === 'ref2va')).map(k => labels[k]);
        if (prefix === 'sulphur3-bf16-' && groups.includes('sulphur3-ref2va')) modes.push('Ref2VA（试验）');
        return modes.length ? name + ' · ' + modes.join(' / ') : '';
      }).filter(Boolean)
      .concat(Object.entries(suiteModels).filter(([id]) => groups.includes(id)).map(([,label]) => label))
      .concat(['klein4','klein9'].filter(id => remote?.imageModels?.includes(id) && remote.extra?.[id] === 0)
        .map(id => 'FLUX.2 Klein ' + id.at(-1) + 'B'))
      .concat(remote?.imageModels?.includes('qwen21')
        ? ['Qwen-Image 2.1 · ' + (!remote.extra?.qwenpose ? '生图与换姿势已就绪' : !remote.extra?.qwen21 ? '生图已就绪' : '按需加载')] : []).join('\n');
  }
  const expiry = !remote ? '' : remote.expires === Number.MAX_SAFE_INTEGER
    ? '手动释放'
    : '自动释放于 ' + new Date(remote.expires * 1000).toLocaleString('zh-CN', {hour12: false});
  const disable = locked ? ' disabled' : '';
  root.innerHTML = `
    <div class="row cloud-title"><b>${icon('CloudCheck')} Google Colab</b><span class="spacer"></span>
      <span class="gpu-state ${remote && !expired ? 'online' : ''}">${status}</span></div>
    <div data-summary></div>
    <div class="gpu-label">GPU 型号${remote ? '<span>断开后可重新选择</span>' : ''}</div>
    <div class="gpu-types" role="group" aria-label="GPU 型号">
      ${colab.gpus.map(name => `<button data-gpu="${name}" aria-pressed="${name === gpu}" ${remote || locked ? 'disabled' : ''}>${name}</button>`).join('')}
    </div>
    ${remote && !expired ? `<div class="gpu-models"><b>${esc(remote.gpu)}${remote.vramMiB ? " · " + (remote.vramMiB/1024).toFixed(1) + " GiB 显存" : ""}</b>${remote.tier ? '<div class="detail">' + remote.tier + ' GB 方案 · 按需加载</div>' : ''}<b>已安装</b><div class="detail" data-installed>${esc(installed(remote.groups))}</div></div>` : ''}
    ${remote?.lazy && !expired ? '<div data-cloud-state>' + cacheSummary(remote.cache, esc) + '</div>' : ''}
    ${op?.running ? '' : `<div class="deploy-settings">
      <label class="gpu-label" for="initial-models">${remote ? '下次部署' : '启动时加载'}<span data-size></span></label>
      <select id="initial-models" data-plan>${available.map(([k,v]) =>
        '<option value="'+k+'" '+(k === pref.plan ? 'selected' : '')+'>'+v+'</option>').join('')}</select>
      <p data-plan-hint class="detail"></p>
      <p class="detail" data-hf hidden>首次下载
        <a href="https://huggingface.co/Lightricks/LTX-2.5" target="_blank" rel="noreferrer">LTX-2.5</a> 需同意模型条款。
        <span data-hf-klein>80 GB 档使用 <a href="https://huggingface.co/black-forest-labs/FLUX.2-klein-9B" target="_blank" rel="noreferrer">Klein 9B（非商用）</a> 时也需单独授权。</span>
        连接后可填写只读 HF_TOKEN。40 GB 档的 Klein 4B 和 FastH3 可单独使用。</p>
      <label class="drive-switch"><input data-drive type="checkbox" ${pref.drive ? 'checked' : ''}>缓存模型到 Google Drive</label>
      <p class="detail" data-drive-hint></p>
      ${!sizes ? '<p class="cache-warn">当前服务保持原样。用完并断开后，双击「启动测试画布.command」即可启用新版后台。</p>' : ''}
    </div>`}
    ${remote && colab.managed === address && typeof remote.hfConfigured === 'boolean' ? `
      <details class="deploy-settings" data-token-panel>
        <summary>Hugging Face 下载授权 · ${remote.hfConfigured ? '已配置' : '未配置'}</summary>
        <p class="detail">将只读令牌发送至当前 Colab，供受限模型下载使用。仅保留在本次服务内存中。</p>
        <div class="gpu-address">
          <input data-hf-token type="password" aria-label="Hugging Face 只读令牌" autocomplete="off" placeholder="hf_…">
          <button data-hf-set>应用</button>
          ${remote.hfConfigured ? '<button data-hf-clear>清除</button>' : ''}
        </div>
      </details>` : ''}
    <div data-options></div>
    <div class="gpu-label">模型服务地址</div>
    <div class="gpu-address">
      <input data-address aria-label="Colab 模型服务地址" placeholder="粘贴 colab://…/h3 地址" spellcheck="false" autocomplete="off" value="${esc(address)}"${remote ? ' readonly' : ''}>
      ${remote ? '<button data-copy title="复制地址" aria-label="复制地址">' + icon('Copy') + '</button>' :
        '<button data-connect' + disable + '>连接地址</button>'}
    </div>
    ${remote ? `<div class="detail billing">${esc(expiry)} · 断开只切回本机，GPU 仍计费。</div>
      <div class="gpu-actions"><button data-local${disable}>断开连接</button>
      ${colab.managed === address ? '<button data-release class="danger"' + disable + '>释放 GPU</button>' : ''}</div>`
      : '<p class="detail">使用同一 Google 账号的模型地址。连接后，所有项目新提交的镜头会把所选素材和提示词发到 Colab。</p>'}
    ${busy ? '<div class="detail">当前有任务在运行或等待，完成后请重新打开此面板。</div>' : ''}
    ${op ? `<div class="gpu-notice ${op.failed ? 'danger' : ''}">${esc(op.message)}
      ${op.running && !auth ? transferSummary(op.progress, esc) : ''}
      ${op.notice || op.progress?.cache?.warning ? '<small class="cache-warn">'+esc(op.notice || op.progress.cache.warning)+'</small>' : ''}</div>` : ''}
    ${auth ? `<div data-drive-consent>
      ${auth.link ? '<a href="'+esc(auth.link)+'" target="_blank" rel="noreferrer">打开 Google 授权页 ↗</a>' : ''}
      <p class="detail">完成授权后继续。约 ${Math.max(0,auth.until-Math.floor(Date.now()/1000))} 秒后自动跳过缓存。</p>
      <div class="gpu-actions"><button data-skip>跳过缓存</button><button class="primary" data-approved>已授权，继续</button></div>
    </div>` : ''}
    <div role="status" class="detail"></div>
    <section data-confirmation hidden></section>`;
  const note = (text) => { find('[role=status]').textContent = text; };
  const addressField = find('[data-address]');
  if (find('[data-token-panel]')) {
    const changeToken = async clear => {
      const field = find('[data-hf-token]');
      const token = clear ? '' : field.value.trim();
      if (!clear && !token) return note('请输入只读令牌');
      field.value = '';
      const panel = find('[data-token-panel]');
      panel.inert = true;
      note('正在更新本次授权…');
      try {
        await api('/api/colab/hf', {address, token});
        if (active()) refresh();
      } catch (e) {
        note(e.message);
      } finally {
        panel.inert = false;
      }
    };
    find('[data-hf-set]').onclick = () => changeToken(false);
    if (find('[data-hf-clear]')) find('[data-hf-clear]').onclick = () => changeToken(true);
  }
  function describePlan() {
    const suite = pref.plan.startsWith('a100-');
    find('[data-hf]').hidden = !suite && !remote?.videoModels?.includes('ltx25-40');
    find('[data-hf-klein]').hidden = pref.plan==='a100-40' ||
      (pref.plan!=='a100-80' && (remote?.tier===40 || (remote?.imageModels && !remote.imageModels.includes('klein9'))));
    find('[data-size]').textContent = suite ? '按需加载' : '约 ' + planSize(pref.plan);
    find('[data-plan-hint]').textContent = suite
      ? '文生 / 图生用 LTX-2.5，全能参考用 FastH3 Omni，生图用 FLUX.2 Klein。' +
        (pref.plan === 'a100-auto' ? '按实际显存选择 40 GB 或 80 GB 档。' : '显存不足时自动降档。') +
        '仅影响新镜头。' : pref.plan === 'lazy' ? '先启动服务，提交生成任务时再加载所选模型。Qwen 生图约 16.1 GiB，换姿势再加约 152 MiB。'
      : pref.plan === 'studio' ? 'MiniMax H3 · INT8 ConvRot · 15 个文件，含 5 个画面效果。'
      : pref.plan === 'all' ? '一次准备 MiniMax H3 的全部视频模型。'
      : pref.plan === 'sulphur3-ref2va' ? '独立的全能参考权重，作者标注未经专项训练。'
      : pref.plan.startsWith('sulphur3') ? '预载 Turbo 8 步。生成时请在镜头上选择相同版本的 Sulphur-3。'
      : '第一次生成其他模式时自动补齐缺少的文件。';
    find('[data-drive-hint]').textContent = pref.drive
      ? '优先从“我的云端硬盘 / Frame-H3”恢复。缺失文件校验后在后台写入。'
      : '模型只保留在云端临时磁盘。';
  }
  if (find('[data-plan]')) {
    describePlan();
    find('[data-drive]').onchange = find('[data-plan]').onchange = () => {
      delete pref.initial;
      pref.plan = find('[data-plan]').value;
      pref.drive = find('[data-drive]').checked;
      try { localStorage.setItem(prefKey, JSON.stringify(pref)); } catch {}
      describePlan();
    };
  }
  if (auth) {
    const respond = async approved => {
      find('[data-approved]').disabled = find('[data-skip]').disabled = true;
      try { await api('/api/colab/drive', {id: auth.id, approved}); }
      catch (err) { note(err.message); }
      if (active()) refresh();
    };
    find('[data-approved]').onclick = () => respond(true);
    find('[data-skip]').onclick = () => respond(false);
  }
  async function live() {
    if (!active()) return;
    try {
      const data = await api('/api/colab/live');
      if (!active()) return;
      find('[data-cloud-state]').innerHTML = cacheSummary(data.cache, esc) +
        (data.progress ? '<div>正在补齐模型</div>' + transferSummary(data.progress, esc) : '');
      find('[data-installed]').textContent = installed(data.groups);
      if (data.progress || data.cache?.state === 'saving' || busy) setTimeout(live, 4000);
    } catch { if (active()) find('[data-cloud-state]').textContent = '暂时无法读取缓存进度，请稍后重新打开面板。'; }
  }
  if (remote?.lazy && !expired) live();
  function finish(text) {
    if (text) message(text);
    document.dispatchEvent(new Event('frame-backend'));
    if (active()) refresh();
  }
  async function connect(value) {
    const buttons = [...root.querySelectorAll('button:enabled')];
    buttons.forEach(b => b.disabled = true);
    note(value ? '正在检查模型服务…' : '正在断开连接…');
    try {
      await api('/api/colab', { address: value });
      finish(value ? '已连接 Colab 模型服务' : '已断开连接，GPU 仍在运行');
    } catch (err) {
      note(err.message);
      buttons.forEach(b => b.disabled = false);
    }
  }
  function confirm(action, target = '') {
    const release = action === 'release';
    const create = action === 'create';
    const units = create && find('[data-policy]').value === 'limit' ? Number(find('[data-units]').value) : null;
    if (units !== null && !(units >= 1 && units <= 100)) return note('请输入 1 到 100 之间的预算');
    note('');
    const title = release ? '释放 ' + gpu + ' GPU' : create ? '申请 ' + gpu + ' 并部署' : '在现有 ' + gpu + ' 上部署';
    const detail = release
      ? '将结束此 Colab 运行时。云端文件和其他笔记本中未保存的内容会丢失，画布已取回的成片会保留。'
      : (create ? '申请成功后立即开始计费。' : '会在此运行时安装依赖，请先确认没有其他任务。') +
        (pref.plan.startsWith('a100-') ? plans[pref.plan] + '，按需加载。部署时会尝试读取 Colab 中的 HF_TOKEN。' :
          pref.plan === 'lazy' ? '只启动服务，首次生成时加载对应权重。' :
          '启动时加载' + plans[pref.plan] + '，约 ' + planSize(pref.plan) + '。') +
        (pref.drive ? '将授权此运行时挂载 Google Drive，挂载后该运行时可以访问云盘文件。切换模型时，新增权重也会占用云盘空间。' : '本次不挂载 Google Drive。') +
        (units == null ? '需要你手动释放 GPU，关闭画布后仍会计费。'
          : '按 ' + units + ' 个计算单元的预算提前释放。用量回报有延迟，实际费用以 Google 结算为准。');
    const card = find('[data-confirmation]');
    card.innerHTML = `<b>${esc(title)}</b><p class="detail">${detail}</p>
      ${target ? '<code>' + esc(target) + '</code>' : ''}
      <div class="gpu-actions"><button data-back>取消</button>
      <button data-commit class="${release ? 'gpu-destructive' : 'primary'}">确认${release ? '释放' : create ? '申请并计费' : '部署'}</button></div>`;
    root.classList.add('confirming');
    card.hidden = false;
    card.querySelector('[data-back]').focus();
    card.querySelector('[data-back]').onclick = () => {
      root.classList.remove('confirming');
      card.hidden = true;
      card.innerHTML = '';
    };
    card.querySelector('[data-commit]').onclick = async () => {
      card.querySelectorAll('button').forEach(b => b.disabled = true);
      try {
        const data = { action, confirm: true, address: target };
        if (!release) Object.assign(data, { gpu, units, plan: pref.plan, drive: pref.drive });
        await api('/api/colab/manage', data);
        finish();
      } catch (err) {
        card.querySelector('[data-back]').disabled = false;
        card.querySelector('p').textContent = err.message;
      }
    };
  }
  function choices() {
    if (remote || !account || locked) return;
    const options = find('[data-options]');
    const instances = account.instances;
    const match = instances.find(a => a.gpu === gpu);
    if (!instances.length) {
      options.innerHTML = `<div class="gpu-plan"><select aria-label="释放方式" data-policy>
        <option value="limit">按预算自动释放</option><option value="manual">手动释放</option></select>
        <label><input type="number" data-units aria-label="计算单元预算" min="1" max="100" step="0.5" value="10"> 计算单元</label></div>
        <button class="primary gpu-wide" data-create>申请 ${gpu} 并部署模型服务</button>`;
      find('[data-policy]').onchange = e => find('[data-units]').parentElement.hidden = e.target.value !== 'limit';
      find('[data-create]').disabled = !sizes;
      find('[data-create]').onclick = () => confirm('create');
    } else if (!match || instances.length !== 1) {
      options.innerHTML = '<p class="detail">账号已有 ' + instances.map(a => esc(a.gpu)).join('、') +
        ' 在运行。为避免重复计费，暂不申请新实例。可在下方输入已有服务地址。</p>';
    } else {
      const managed = match.address === colab.managed;
      addressField.value = match.address;
      options.innerHTML = `<div class="gpu-actions">
        <button class="primary" data-existing>连接现有 ${gpu}</button>
        ${managed ? '<button class="danger" data-release>释放 GPU</button>' : '<button data-attach>部署模型服务</button>'}
        </div><p class="detail">实例已在计费。${managed ? '重新连接不会重复申请。' : '首次使用空闲实例，请先部署模型服务。'}</p>`;
      find('[data-existing]').onclick = () => connect(match.address);
      if (!managed) {
        find('[data-attach]').disabled = !sizes;
        find('[data-attach]').onclick = () => confirm('attach', match.address);
      }
      else find('[data-release]').onclick = () => confirm('release', match.address);
    }
  }
  function select(name) {
    gpu = name;
    const selectPlan = find('[data-plan]');
    if (selectPlan && name === 'A100' && sizes?.['a100-auto'] === 0 && pref.initial && ['turbo8','lazy'].includes(pref.plan)) {
      selectPlan.value = pref.plan = 'a100-auto';
      describePlan();
    }
    if (selectPlan && name !== 'A100' && pref.plan.startsWith('a100-')) {
      selectPlan.value = pref.plan = 'lazy';
      describePlan();
    }
    root.querySelectorAll('[data-gpu]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.gpu === gpu)));
    choices();
  }
  function summary(error = '') {
    const el = find('[data-summary]');
    const label = scanning ? '正在读取账号…' : account
      ? `余额 <strong>${account.balance.toFixed(2)}</strong> 单元　<span>${account.hourly.toFixed(2)} 单元 / 小时</span>`
      : error ? esc(error) : '读取已登录账号的实例和余额';
    el.innerHTML = `<div>${label}</div><button data-scan ${scanning || op?.running ? 'disabled' : ''}>${account || scanning ? '刷新' : '读取账号'}</button>`;
    find('[data-scan]').onclick = scan;
  }
  async function scan() {
    scanning = true;
    account = null;
    find('[data-options]').innerHTML = '';
    summary();
    try {
      const result = await api('/api/colab/account');
      if (!active()) return;
      account = result;
      scanning = false;
      summary();
      if (!remote && !touched && colab.gpus.includes(result.instances[0]?.gpu)) select(result.instances[0].gpu);
      else choices();
      if (remote && !result.instances.some(i => i.address === address)) note('此实例已离线，请断开后重新选择。');
    } catch (err) {
      scanning = false;
      summary(err.message);
    }
  }
  root.querySelectorAll('[data-gpu]').forEach(b => b.onclick = () => {
    touched = true;
    select(b.dataset.gpu);
    if (!account && !scanning) scan();
  });
  if (remote) {
    find('[data-local]').onclick = () => connect('');
    find('[data-copy]').onclick = async () => {
      try { await navigator.clipboard.writeText(address); message('已复制模型地址'); }
      catch { addressField.select(); note('地址已选中，请复制'); }
    };
    if (find('[data-release]')) find('[data-release]').onclick = () => confirm('release', address);
  } else {
    find('[data-connect]').onclick = () => addressField.value.trim() ? connect(addressField.value.trim()) : note('请先填写模型地址');
  }
  summary();
  if (address && !op?.running) scan();
}
