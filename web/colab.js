const giB = n => (n / 2 ** 30).toFixed(2) + ' GiB';
const plans = {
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
  return {plan: 'turbo8', drive: true};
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
  const available = Object.entries(plans).filter(([id]) => id === 'lazy' ? sizes?.lazy === 0 : !id.startsWith('sulphur3') || sizes?.[id]);
  if (!available.some(([id]) => id === pref.plan)) pref.plan = 'turbo8';
  const busy = colab.busy || info.transfer.state === 'running';
  const locked = busy || op?.running;
  const model = remote?.gpu.replace(/^NVIDIA\s+/, '') || '';
  const expired = remote && Date.now() >= remote.expires * 1000;
  let gpu = model || 'L4', account, scanning = false, touched = false;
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
      }).filter(Boolean).concat(remote?.imageModels?.includes('qwen21')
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
    ${remote ? `<div class="gpu-models"><b>${esc(remote.gpu)} · 已安装</b><div class="detail">${esc(installed(remote.groups))}</div></div>` : ''}
    ${remote?.lazy ? '<div data-cloud-state>' + cacheSummary(remote.cache, esc) + '</div>' : ''}
    ${op?.running ? '' : `<div class="deploy-settings">
      <label class="gpu-label" for="initial-models">${remote ? '下次部署' : '启动时加载'}<span data-size></span></label>
      <select id="initial-models" data-plan>${available.map(([k,v]) =>
        '<option value="'+k+'" '+(k === pref.plan ? 'selected' : '')+'>'+v+'</option>').join('')}</select>
      <p data-plan-hint class="detail"></p>
      <label class="drive-switch"><input data-drive type="checkbox" ${pref.drive ? 'checked' : ''}>缓存模型到 Google Drive</label>
      <p class="detail" data-drive-hint></p>
      ${!sizes ? '<p class="cache-warn">当前服务保持原样。用完并断开后，双击「启动测试画布.command」即可启用新版后台。</p>' : ''}
    </div>`}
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
  function describePlan() {
    find('[data-size]').textContent = '约 ' + planSize(pref.plan);
    find('[data-plan-hint]').textContent = pref.plan === 'lazy' ? '先启动服务，提交生成任务时再加载所选模型。Qwen 生图约 16.1 GiB，换姿势再加约 152 MiB。'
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
      find('.gpu-models .detail').textContent = installed(data.groups);
      if (data.progress || data.cache?.state === 'saving' || busy) setTimeout(live, 4000);
    } catch { if (active()) find('[data-cloud-state]').textContent = '暂时无法读取缓存进度，请稍后重新打开面板。'; }
  }
  if (remote?.lazy) live();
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
        (pref.plan === 'lazy' ? '只启动服务，首次生成时加载对应权重。' :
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
