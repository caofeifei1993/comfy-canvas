import { $, api, esc, icon, projectUrl, message } from './ui.js';
import { styles, empty, profile, shot, parse, refs, frameInputs, framePrompt, imagePlan, videoPlan, motionModels, motionRoute } from './drama-plan.js';

import {clock, timeline, lengthOf, directions, trimOf, cutEnd, tailIndex, roleScript, shotVoices} from './director.js';
import {importEpisode, planFolder, readFiles, scriptsIn} from './episode.js';
import {colabIssue} from './colab.js';
import {overview, shotPreview, trackPanel, voicePanel, voiceProject} from './episode-ui.js';

const tabs = {
  overview:['LayoutGrid','剧集总览'],
  cast:['Focus','角色库'], places:['Camera','场景库'], look:['SlidersHorizontal','统一画风'],
  shots:['Clapperboard','剧本分镜'], track:['Queue','对白时间轴'],voice:['Film','对白口型'], batch:['Download','批量与导出'],
};
const imageModels = {klein4:'Klein 4B',klein9:'Klein 9B',qwen21:'Qwen-Image 2.1'};
const statuses = {done:'已完成',running:'生成中',queued:'排队中',stopping:'停止中',cancelled:'已取消',failed:'失败'};
const active = j => ['queued','running','stopping'].includes(j?.state);
const failed = j => ['failed','cancelled'].includes(j?.state);
const pad = n => String(n).padStart(3,'0');
const path = (type,k,ext) => projectUrl('/'+type+'/'+encodeURIComponent(k)+'.'+ext);
const asset = key => path('assets',key,'png');
const btn = (act,text,svg='',cls='',value='',disabled=false) =>
  `<button type="button" data-do="${act}" data-value="${esc(value)}" class="${cls}" ${disabled?'disabled':''}>${svg?icon(svg):''}${esc(text)}</button>`;
const opts = (choices,value) => Object.entries(choices).map(([k,v]) =>
  `<option value="${esc(k)}" ${String(value)===k?'selected':''}>${esc(v)}</option>`).join('');
const select = (key, name, values, current) =>
  `<label>${esc(name)}<select data-field="${key}">${opts(values,current)}</select></label>`;
const field = (key,name,value,placeholder='',rows=0,max=500) => {
  const attr = `data-field="${key}" maxlength="${max}" placeholder="${esc(placeholder)}"`;
  return `<label>${esc(name)}${rows?`<textarea ${attr} rows="${rows}">${esc(value)}</textarea>`:
    `<input ${attr} value="${esc(value)}">`}</label>`;
};
const check = (key,label,value) =>
  `<label class="d-check"><input type="checkbox" data-field="${key}" ${value?'checked':''}>${esc(label)}</label>`;
const upload = (kind,label,accept='image/png,image/jpeg,image/webp') =>
  `<label class="d-file">${icon('ImagePlus')}${esc(label)}<input type="file" data-upload="${kind}" accept="${accept}"></label>`;
const hint = text => `<p class="d-hint">${esc(text)}</p>`;
const thumb = (src,alt='') => src ? `<img src="${esc(src)}" alt="${esc(alt)}" loading="lazy">` : icon('Image');
const actions = (...items) => `<div class="d-actions">${items.join('')}</div>`;
const badge = j => j ? `<small class="d-status ${failed(j)?'bad':j.state==='done'?'ok':''}">${statuses[j.state]||'待处理'}</small>` : '';
const miniError = j => j?.error ? `<p class="d-fail">${esc(j.error)}</p>` : '';
const randomSeed = () => crypto.getRandomValues(new Uint32Array(1))[0];

export function dramaStudio(ctx) {
  const box = $('#drama');
  box.addEventListener('play',e=>{
    for(const other of box.querySelectorAll('audio,video'))if(other!==e.target&&!other.paused)other.pause();
  },true);
  let folder=null, available=[], fetching=new Set();
  let state, tab='overview', focus={}, drafting=false, pending=false, last='', notice='', error=false;
  let chosen=new Set(), importDraft=null;
  const kind = () => ['cast','places'].includes(tab) ? tab : 'shots';
  const current = () => state[kind()].find(x=>x.id===focus[kind()]) || state[kind()][0];
  const job = key => ctx.jobs()[key];
  const remote = () => colabIssue(ctx.status()) ? null : ctx.status().remote;
  const selected = () => state.shots.filter(x=>!chosen.size || chosen.has(x.id));
  const done = key => job(key)?.state==='done';
  function tailAsset(r) {
    const link=ctx.board.shots.find(s=>s.studioId===r.id)?.frameLink;
    const prior=state.shots[state.shots.indexOf(r)-1];
    if(!prior || !done(prior.videoJob)) return '';
    const pick=tailIndex(prior);
    if(link?.job===prior.videoJob && link.index===pick && link.asset) return link.asset;
    const take=job(r.videoJob);
    return take?.tailJob===prior.videoJob && take.tailFrame===pick ? take.refs?.[0] : '';
  }
  const shotUrl = r => r.join==='tail' ? (tailAsset(r)?asset(tailAsset(r)):'') : r.ref ? asset(r.ref) : done(r.imageJob) ? path('images',r.imageJob,'png') : '';
  const videoUrl = r => done(r.videoJob) ? path('video',r.videoJob,'mp4') : '';
  const object = key => ['model','video','portrait','style','preset','strength','lora','script','strict','burn','dubTrack','showInnerArt'].includes(key)?state:current();
  const stamp = () => JSON.stringify([remote()?.address,remote()?.videoModels, ...[...state.cast,...state.places,...state.shots]
    .flatMap(r=>[r.imageJob,r.videoJob]).filter(Boolean).map(k=>[k,job(k)?.state,job(k)?.error])]);
  let dock=null, previewUrl='';
  function clearPreview(){
    if(previewUrl)URL.revokeObjectURL(previewUrl);
    previewUrl='';
    box.querySelector('[data-dub-result]')?.replaceChildren();
  }
  function save() {
    if(dock?.plain){
      for(const row of state.shots) {
        const s=ctx.board.shots.find(x=>x.id===row.id);
        if(s&&(row.cues.length||s.cues))s.cues=row.cues;
      }
      ctx.board.voiceMap=state.voiceMap;
      ctx.board.voiceEngine=state.voiceEngine;
      ctx.repaintVoices();
    }else ctx.reflect();
    ctx.save();
  }
  function openVoice(s){
    state=voiceProject(ctx.board,s);
    state.voiceMap??={};
    state.voiceEngine??='indextts2';
    dock={plain:state!==ctx.board.drama};
    focus.shots=dock.plain?s.id:s.studioId;
    tab='track';drafting=false;
    box.classList.add('canvas-dub');
    box.setAttribute('aria-label','镜头配音');
    tell();render(true);box.showModal();
    api('/api/drama/voices').then(v=>{
      available=v;
      if(dock&&box.open&&state.voiceEngine==='mac'&&!pending&&!box.querySelector('input:focus,textarea:focus'))render();
    }).catch(()=>{});
  }
  function jumpVoice(i){
    const row=state.shots[Number(i)];
    if(row){focus.shots=row.id;tell();render(true);}
  }
  function closeDock(){
    clearPreview();
    dock=null;
    box.classList.remove('canvas-dub');
    box.setAttribute('aria-label','AI 短剧工作台');
  }
  async function previewDub(row,video){
    const clips=shotVoices(state.shots,row).map(({cue,at})=>({audio:cue.audio,at,length:cue.length}));
    if(!clips.length||clips.some(c=>!c.audio))return tell('请先采用每句的录音',true);
    if(video&&!done(row.videoJob))return tell('本镜视频还未生成',true);
    pending=true;box.setAttribute('aria-busy','true');clearPreview();
    tell(video?'正在本机合成视频…':'正在合成对白…');
    try{
      const response=await fetch(projectUrl('/api/drama/dub-shot'),{method:'POST',
        headers:{'X-Canvas':'1','Content-Type':'application/json'},
        body:JSON.stringify({clips,keep:lengthOf(row),trim:trimOf(row),videoJob:video?row.videoJob:null})});
      if(!response.ok)throw Error((await response.json()).error||'合成失败');
      previewUrl=URL.createObjectURL(await response.blob());
      const tag=video?'video':'audio',ext=video?'mp4':'wav';
      const el=box.querySelector('[data-dub-result]');
      el.innerHTML=`<${tag} playsinline controls src="${previewUrl}"></${tag}>
        <a href="${previewUrl}" download="镜头${pad(state.shots.indexOf(row)+1)}_配音.${ext}">下载配音版 ${ext.toUpperCase()}</a>`;
      tell('合成完成');
      el.querySelector(tag).play().catch(()=>{});
    }catch(err){tell(err.message,true)}
    finally{pending=false;box.removeAttribute('aria-busy')}
  }
  function tell(text='',bad=false) {
    notice=text; error=bad;
    const note=box.querySelector('#d-notice');
    if (note) { note.textContent=text; note.classList.toggle('bad',bad); }
  }
  function sync() {
    if(dock) {
      if(!pending && last!==stamp()&&!box.querySelector('input:focus,textarea:focus,select:focus')&&
        ![...box.querySelectorAll('audio,video')].some(el=>!el.paused))render();
      return;
    }
    let changed=false;
    for (const s of ctx.board.shots) {
      if(!s.studioId || !s.job || !job(s.job))continue;
      const row=ctx.board.drama?.shots.find(r=>r.id===s.studioId);
      if(row && row.videoJob!==s.job && s.job!==s.studioJob){row.videoJob=s.job;changed=true;}
    }
    if(changed)save();
    // Materialize completed images even when the studio drawer is closed.
    for(const r of ctx.board.drama?.shots||[]) {
      if(!r.ref && done(r.imageJob) && !fetching.has(r.imageJob) && !r.rejected) {
        const jobId=r.imageJob;
        fetching.add(jobId);
        material(jobId).then(key=>{
          if(!r.ref && r.imageJob===jobId) {
            r.ref=key;
            r.takes=[key,...r.takes.filter(x=>x!==key)].slice(0,12);
            save();
            last='';
          }
        }).catch(()=>{tell('分镜图回填失败，请检查素材',true)}).finally(()=>fetching.delete(jobId));
      }
    }
    if (!box.open || pending || !ctx.status().app) return;
    const next=stamp();
    if (next!==last && !box.querySelector(':is(textarea,input,select):focus') &&
        ![...box.querySelectorAll('audio,video')].some(el=>!el.paused)) render();
  }
  function open(target,section) {
    if(section==='track')tab='track';
    if(typeof target==='string'){focus.shots=target; tab='shots';drafting=false;}
    state=ctx.board.drama ??= empty();
    state.voiceMap??={};
    api('/api/drama/voices').then(v=>{available=v;if(box.open&&tab==='track') render()}).catch(()=>{});
    box.showModal();
    render();
  }
  $('#drama-open').onclick=()=>{tab='overview';drafting=false;open()};
  box.addEventListener('cancel',e=>{if(pending)e.preventDefault()});
  box.addEventListener('close',()=>{
    for(const media of box.querySelectorAll('audio,video'))media.pause();
    if(!dock)save();
    closeDock();tell();
  });
  function render(reset=false) {
    const pos = Object.fromEntries([...box.querySelectorAll('[data-scroll]')].map(el=>[el.dataset.scroll,el.scrollTop]));
    const row=current();
    if(dock) {
      clearPreview();
      last=stamp();
      box.innerHTML=voicePanel(state,row,available,{...dock,video:done(row.videoJob),online:!!remote()});
      box.querySelector('[data-scroll=voice]').scrollTop=reset?0:pos.voice||0;
      tell(notice,error);
      return;
    }
    const counts = {cast:state.cast.length,places:state.places.length,shots:state.shots.length,
      voice:state.shots.filter(s=>s.audio).length,batch:state.shots.filter(s=>done(s.videoJob)).length};
    last=stamp();
    box.innerHTML=`<div class="d-top">${icon('Clapperboard')}<strong>AI 短剧工作台</strong><span class="d-project">${esc($('#title').textContent)}</span>
      <span id="d-notice" role="status" class="${error?'bad':''}">${esc(notice)}</span>
      <button data-do="setup" class="d-cloud ${remote()?'online':''}" title="打开环境与模型">${esc(remote()?.gpu||'连接 Colab')}</button>
      <button data-do="close" aria-label="返回画布">${icon('X')}</button></div>
    <div class="d-shell"><nav class="d-menu">${Object.entries(tabs).map(([k,[ico,title]],i)=>
      (i===1?'<small>视觉设定</small>':i===4?'<small>分镜制作</small>':'')+
      `<button data-do="tab" data-value="${k}" aria-pressed="${tab===k}">${icon(ico)}${title}${k in counts?`<b>${counts[k]}</b>`:''}</button>`).join('')}
      <div class="d-foot">${icon('CloudCheck')} 项目内自动保存</div></nav>
      <div class="d-main" data-scroll="main"><div class="d-heading"><h2>${tabs[tab][1]}</h2>
      <div class="d-settings">${select('model','生图',imageModels,state.model)}
      ${select('portrait','画幅',{'false':'横屏 16:9','true':'竖屏 9:16'},state.portrait)}</div></div>
      ${tab==='overview'?overview(state,{title:ctx.board.title,job,badge,shotUrl,videoUrl},folder):tab==='track'?trackPanel(state,available):tab==='look'?look():tab==='batch'?production():kind()!=='shots'?library(row):drafting||!row?scriptPanel():storyboard(row)}
      </div></div>`;
    for (const el of box.querySelectorAll('[data-scroll]'))
      el.scrollTop=reset && el.dataset.scroll!=='list'?0:pos[el.dataset.scroll]||0;
    if(reset) box.querySelector('.d-item.selected')?.scrollIntoView({block:'nearest'});
  }

  const assetIf=x=>x?.ref?asset(x.ref):'';
  function list(title,items,r,lib=false) {
    return `<div class="d-list"><div class="d-list-top"><b>${title} · ${items.length}</b>${btn('new','新增','Plus','d-add')}</div>
      <div data-scroll="list">${items.map((x,i)=>{
        const b=lib?null:refs(state,x);
        const src=lib ? x.ref && asset(x.ref) || (done(x.imageJob)?path('images',x.imageJob,'png'):'') : shotUrl(x)||assetIf(b.people[0]||b.place);
        const text=lib ? x.name||'未命名' : pad(i+1)+' · '+(x.line||x.action||'空白镜头');
        const desc=lib?(x.ref?'已锁定参考图':'待确认参考图'):x.frame+' · '+lengthOf(x)+' 秒'+(x.join==='tail'?' · 尾帧续拍':'')+(x.endRef&&!x.dub?' · 首尾帧':'');
        return `<button class="d-item ${r===x?'selected':''}" data-do="focus" data-value="${x.id}">
          <span class="d-thumb">${thumb(src)}</span><span><b>${esc(text)}</b><small>${esc(desc)}</small>
          ${badge(job(tab==='voice'?x.videoJob:x.imageJob))}</span></button>`;
      }).join('')}</div></div>`;
  }

  function endFrameCard(r, startSrc) {
    const idx=state.shots.indexOf(r), next=state.shots[idx+1];
    const route=motionRoute(state,r,remote());
    const supported=!r.dub && !route.model.startsWith('union-') && route.mode==='fl2va' && state.videoApi?.provider!=='videos';
    const nextBtn=next?.ref && r.endRef!==next.ref ? btn('use-next-ref','复用第 '+pad(idx+2)+' 镜首帧') : '';
    return `<div class="d-endframe">
      <div class="d-endhead"><b>目标尾帧 · 首尾帧过渡（可选）</b>${r.endRef?`<small class="${supported?'ok':'bad'}">${supported?'已启用首尾帧':'当前模式未启用'}</small>`:''}</div>
      ${r.endRef?`<div class="d-endpair">
        <figure>${startSrc?thumb(startSrc,'首帧'):`<div class="d-placeholder">${icon('Film')}<small>${r.join==='tail'?'上镜尾帧':'待定首帧'}</small></div>`}<figcaption>${r.join==='tail'?'首帧（接上镜）':'首帧'}</figcaption></figure>
        <span class="d-arrow">→</span>
        <figure><img src="${esc(asset(r.endRef))}" alt="目标尾帧"><figcaption>目标尾帧</figcaption></figure>
      </div>`:hint('不填仅用首帧生成；绑定尾帧后将按首帧到尾帧平滑过渡。')}
      ${!supported && r.endRef ? hint('仅 LTX-2.5 / MiniMax H3 / Sulphur-3 的首尾帧模式可使用尾帧，当前全能参考或口型模式会忽略。') : ''}
      ${actions(upload('end',r.endRef?'替换尾帧':'上传尾帧'),btn('gallery-end','从项目选图','FolderOpen'),nextBtn,
        r.join!=='tail'&&r.ref&&r.endRef?btn('swap-ends','对调首尾','Replace'):'',r.endRef?btn('clear-end','清空尾帧','X'):'')}
    </div>`;
  }

  function preview(r,lib) {
    if(!lib && r.join==='tail') {
      const previous=state.shots.indexOf(r), parent=state.shots[previous-1];
      const src=shotUrl(r);
      return `<div class="d-preview"><div class="d-art">${src?thumb(src,'上镜剪辑尾帧'):shotPreview(state,r)}</div>
        ${parent?actions(btn('edit','查看上镜 '+pad(previous),'Film','',parent.id),hint('第 '+(tailIndex(parent)+1)+' 帧 → 本镜首帧')):''}
        ${hint('续拍会等待上镜出片，直接使用剪辑尾帧。可额外指定本镜目标尾帧实现无缝转场。')}
        ${endFrameCard(r,src)}</div>`;
    }
    const candidate=job(r.imageJob);
    const src=lib && done(r.imageJob) && r.approvedJob!==r.imageJob ? path('images',r.imageJob,'png') : shotUrl(r);
    const waiting=active(candidate);
    const canApprove=lib && done(r.imageJob) && r.approvedJob!==r.imageJob;
    return `<div class="d-preview">
      <div class="d-art">${src?thumb(src,'当前预览'):!lib?shotPreview(state,r):`<div>${icon(lib?'Focus':'Clapperboard')}<b>${waiting?'正在生成':lib?'上传参考图或生成定妆图':'等待分镜首帧'}</b>
        ${hint(lib?'生成的候选图需要确认后才会用于分镜':'将沿用角色、场景与统一画风')}</div>`}
      ${waiting?badge(candidate):''}</div>
      ${miniError(candidate)}
      ${canApprove?actions(btn('approve',tab==='cast'?'确认定妆':'锁定场景图','CloudCheck','primary'),btn('reject','放弃候选')):''}
      ${r.ref && lib ? `<div class="d-locked">${thumb(asset(r.ref))}<span>已锁定 · ${esc(r.name||'参考图')}<small>仅替换或解锁时改变</small></span>${btn('unlock','解锁')}</div>`:''}
      ${actions(upload('image',lib?'上传并锁定':'上传分镜图'),btn('gallery','从项目选图','FolderOpen'))}
      ${!lib&&r.storyFrames?.length?hint('下方为分镜候选图。点选一张可设为首帧。'):''}
      ${r.takes.length?`<div class="d-takes">${r.takes.map(t=>`<button title="切换到此版本" data-do="take" data-value="${t}">${thumb(asset(t))}</button>`).join('')}</div>`:''}
      ${!lib?endFrameCard(r,src):''}
    </div>`;
  }
  const seed = r => `<div class="d-seed">${field('seed','固定种子',r.seed,'0–4294967295',0,10)}${btn('seed','换种子','Replace')}</div>`;
  function library(r) {
    const person=tab==='cast', title=person?'角色':'场景';
    return `<div class="d-work">${list(title,state[tab],r,true)}
      ${r?`<div class="d-card d-editor" data-scroll="editor">${preview(r,true)}
      <section><h3>${title}设定</h3>${field('name',title+'名称',r.name,person?'如 林夏':'如 雨夜车站',0,40)}
        ${field('description',person?'外貌与辨识特征':'空间与陈设',r.description,person?'脸型、发型、眼睛、身高、标志性配饰':'布局、主色、固定道具和视线方向',4)}
        ${field('wardrobe',person?'固定服装与造型':'时间与光线',r.wardrobe,person?'如 深蓝风衣，左耳银色耳钉':'如 黄昏，侧逆光从左侧窗户照入',2)}
        ${r.sheet?`<details><summary>角色三视图 · 可在左侧切换参考</summary><a href="${asset(r.sheet)}" target="_blank" rel="noopener"><img style="width:100%" src="${asset(r.sheet)}"></a></details>`:''}
        ${seed(r)}${hint('统一画风 · '+state.preset+'。已锁定的参考图会参与下一次生成。')}
        ${actions(btn('generate',person?'生成定妆候选':'生成场景候选','Sparkles','primary','',active(job(r.imageJob))),btn('remove','删除','Trash2','d-remove'))}
      </section></div>`:blank('新建'+title,'可以上传已有参考图，也可以在这里生成候选图。','new','新增'+title)}
      </div>`;
  }
  const blank=(title,detail,act,label)=>`<div class="d-blank d-card">${icon('Clapperboard')}<h3>${title}</h3>${hint(detail)}${btn(act,label,'Plus','primary')}</div>`;
  function look() {
    return `<div class="d-columns"><section class="d-card"><h3>全剧视觉风格</h3>
      <div class="d-presets">${styles.map(([name],i)=>`<button data-do="preset" data-value="${i}" class="d-swatch sw${i}" aria-pressed="${state.preset===name}"><i></i>${name}</button>`).join('')}</div>
      ${field('style','统一提示词',state.style,'描述材质、配色、造型和光线',6,1000)}
      ${check('strict','分镜生图前要求所有出镜角色已锁定定妆图',state.strict)}
      ${modelSelector()}
      ${hint('画风提示词会应用到定妆、场景、分镜及视频。横竖画幅改变后，已生成的素材会保留。')}</section>
      <section class="d-card"><h3>风格 LoRA</h3>${hint('仅用于 Klein 图片生成。上传与当前生图模型匹配的 .safetensors，最大 256 MiB。请自行确认权重对应的模型版本。')}
      ${upload('lora','导入 '+imageModels[state.model]+' LoRA','.safetensors')}
      ${select('lora','使用权重',{'':'不加载',...Object.fromEntries(state.loras.map(l=>[l.id,imageModels[l.model]+' · '+l.name]))},state.lora)}
      <label>强度 <output>${state.strength}</output><input data-field="strength" type="range" min="0.05" max="2" step="0.05" value="${state.strength}"></label>
      ${hint('首次生成时随任务上传到本次 Colab。触发词请填入统一提示词。')}
      ${state.lora?btn('forget','从列表移除','Trash2'):''}</section></div>`;
  }

  function scriptPanel() {
    const example='场景：雨夜车站\n人物：林夏、顾远\n林夏走到站台，握紧手中的车票。\n顾远（轻声）：你还是来了。\n林夏抬头看向顾远。';
    const draft=importDraft?.shots;
    return `<div class="d-columns"><section class="d-card">
      <h3>剧本拆镜</h3>${hint('按场景、人物、动作和对白在本机拆镜。人物姓名与角色库同名时，自动复用定妆和服装。')}
      ${field('script','剧本正文',state.script,example,12,60000)}
      ${actions(btn('parse','预览拆镜','Clapperboard','primary'),btn('example','填入示例'),btn('new','手动建镜','Plus'),state.shots.length?btn('back','返回分镜'):'' )}
      </section><section class="d-card"><h3>${draft?'待加入 · '+draft.length+' 镜':'拆镜预览'}</h3>
      ${draft?`<div class="d-draft">${draft.map((s,i)=>`<p><b>${pad(i+1)} · ${s.frame} · ${s.seconds} 秒</b>${esc(s.action)} ${esc(s.line)}</p>`).join('')}</div>
        ${actions(btn('apply','追加到分镜表','Plus','primary'),btn('back','取消'))}`:
        `<div class="d-sample">${icon('Clapperboard')}<strong>建议格式</strong><pre>${example}</pre>${hint('每行一个动作或一句对白。导入后可逐镜修改出镜角色、景别与运镜。')}</div>`}
      </section></div>`;
  }
  function lineField(r,rows) {
    return r.cues?.length?hint(r.cues.map(c=>c.name+' · '+c.text).join(' / '))+btn('tab','前往对白时间轴编辑','','','track'):field('line','台词',r.line,'无对白可留空',rows,1000);
  }
  function modelSelector(row) {
    const id=row?row.motionModel||'':state.video||'auto';
    const available=remote()?.videoModels;
    const options=Object.entries(motionModels).map(([key,name])=>{
      const {model,method}=motionRoute({...state,video:key},{},remote());
      if(key==='auto'&&available)name='自动 · '+(motionModels[model]||'MiniMax H3')+(method==='ltxhd'?' · 两阶段 8+3 步':'');
      const blocked=key!=='auto'&&available&&!available.includes(model);
      return `<option value="${esc(key)}" ${id===key?'selected':''} ${blocked?'disabled':''}>${esc(name)}${blocked?' · 当前实例不可用':''}</option>`;
    });
    if(row) options.unshift(`<option value="" ${!id?'selected':''}>跟随整集 · ${esc(motionModels[state.video]||'自动')}</option>`);
    return `<label>${row?'本镜视频模型':'整集视频模型'}<select data-field="${row?'motionModel':'video'}">${options.join('')}</select></label>`;
  }
  function motionFields(r) {
    const {model,mode,method}=motionRoute(state,r,remote());
    const control=model.startsWith('union-');
    const ltx=control||model.startsWith('ltx25-');
    const note=r.dub?'本镜由 InfiniteTalk 驱动，需一张清晰单人画面和一段对白录音。':
      control?'上传 2–15 秒人物视频控制动作，画面取自本镜分镜图或上镜剪辑尾帧。':
      mode==='ref2va'?'全能参考会参考上镜画面生成动作，续拍成片的第一帧由画布对齐。':
      '独立镜头使用分镜图，续拍镜头使用上镜剪辑尾帧。';
    return [
      modelSelector(r),
      ltx&&check('twoPass','LTX 两阶段 8+3 步 · 先生成，再放大细化',method==='ltxhd'),
      model.startsWith('ltx25-')&&!r.dub&&check('realTime','LTX 实时动作提示词（起势直达 · 适配2–5秒快节奏）',!!r.realTime),
      model.startsWith('sulphur3')&&mode==='fl2va'&&select('sulphurSteps','采样方式',{turbo8:'Turbo 8 步',turbo4:'Turbo 4 步',pika6:'Pika 6 步'},r.sulphurSteps||'turbo8'),
      hint(note),
      control&&upload('motion','上传动作视频','video/*'),
      control&&r.motionClip&&`<video controls preload="metadata" style="max-width:100%;max-height:170px" src="${path('assets',r.motionClip,'mp4')}"></video>${actions(hint(r.motionDuration+' 秒'),btn('clear-motion','移除动作视频'))}`,
    ].filter(Boolean).join('');
  }
  function storyboard(r) {
    const voice=tab==='voice', binding=refs(state,r), num=pad(state.shots.indexOf(r)+1);
    const vid=job(r.videoJob);
    const moves=['固定镜头','缓慢推近','缓慢拉远','平稳跟拍','向左横移','向右横移','微微上摇','俯拍'];
    const frames=['远景','全景','中景','近景','特写','大特写','过肩镜头'];
    const options=items=>Object.fromEntries(items.map(c=>[c.id,c.name||'未命名']));
    const asOptions=items=>Object.fromEntries(items.map(s=>[s,s]));
    const minimum=motionRoute(state,r,remote()).model.startsWith('ltx25-')?2:5;
    const timing=select('seconds','生成时长',Object.fromEntries(Array.from({length:16-minimum},(_,i)=>[i+minimum,(i+minimum)+' 秒'])),r.seconds);
    const head=actions(btn('add-cue','添加对白','Plus'),btn('retime','重排逐秒动作'),btn('draft','剧本拆镜','Clapperboard'),btn('up','前移','QueueUp'),btn('down','后移','QueueDown'),
      btn('clone','复制','Copy'),btn('remove','删除','Trash2','d-remove'));
    return `<div class="d-work">${list('分镜',state.shots,r)}
    <div class="d-card d-editor" data-scroll="editor">
      <div class="d-wide">${head}</div>
      ${voice?`<div class="d-preview"><div class="d-art">${videoUrl(r)?
        `<video controls playsinline src="${videoUrl(r)}"></video>`:thumb(shotUrl(r))}</div>
        ${badge(vid)}${miniError(vid)}
        ${actions(btn('video','生成此镜视频','Film','primary','',active(vid)),btn('to-board','编辑分镜'))}
        ${hint('使用已确定的分镜图。开启口型时请让说话人单独出镜，优先使用正脸或轻微侧脸。')}</div>`:preview(r,false)}
      <section><h3>镜头 ${num}　${clock(timeline(state.shots)[state.shots.indexOf(r)].start)}</h3>
      ${select('join','镜头接法',{'cut':'独立取景 · 新首帧','tail':'动作延续 · 接上镜剪辑尾帧'},r.join||'cut')}
      ${motionFields(r)}
      ${r.join==='tail'?hint('所有视频模型均可续拍。自动提取上镜剪辑尾帧，对齐本镜剪入的第一帧。可与上镜一起排队。'):''}
      <div class="d-line d-cut">${timing}
        ${select('keep','成片时长',Object.fromEntries(Array.from({length:r.seconds},(_,i)=>[i+1,(i+1)+' 秒'])),lengthOf(r))}
        ${select('trim','素材入点',Object.fromEntries(Array.from({length:Math.max(0,r.seconds-lengthOf(r))*4+1},(_,i)=>[(i/4).toFixed(2),i/4+' 秒'])),trimOf(r).toFixed(2))}
      </div>
      ${hint('生成 '+r.seconds+' 秒素材，剪入 '+trimOf(r)+'–'+cutEnd(r)+' 秒，共 '+lengthOf(r)+' 秒。尾帧续拍接第 '+(tailIndex(r)+1)+' 帧。')}
      ${voice&&videoUrl(r)?actions(btn('play-cut','试看剪辑段','Film')):''}
      ${r.sound?hint(r.sound):''}${r.card?hint(r.card):''}
      ${voice?`${select('speaker','说话人',{'':'未指定',...options(binding.cast)},r.speaker)}
        ${lineField(r,3)}
        ${upload('audio','上传对白录音','audio/*')}
        ${r.audio?`<audio controls src="${path('assets',r.audio,'wav')}"></audio>${actions(hint(r.audioLength+' 秒'),btn('clear-audio','移除录音'))}`:''}
        ${check('dub','InfiniteTalk · 使用原声驱动单人口型',r.dub)}
        ${hint(r.dub?'单人图 + 对白录音，横屏或竖屏 480p，短录音尾部补静音。':'对白时间轴配音可在导出时混入。')}`:
        `<div class="d-line">${select('frame','景别',asOptions(frames),r.frame)}${select('move','运镜',asOptions(moves),r.move)}</div>
        ${select('scene','场景',{'':'不指定',...options(state.places)},r.scene)}
        <b>出镜角色 · 按选取顺序排列</b>
        <div class="d-people">${state.cast.filter(c=>c.name).map(c=>`<button data-do="person" data-value="${c.id}" aria-pressed="${r.cast.includes(c.id)}">
          ${thumb(c.ref&&asset(c.ref))}${r.cast.includes(c.id)?(r.cast.indexOf(c.id)+1)+' · ':''}${esc(c.name)}</button>`).join('')||btn('cast','新建角色','Plus')}</div>
        ${r.join!=='tail'&&r.lookGuide&&r.lookSource ? `<div class="d-lookpair"><figure>${thumb(asset(r.lookSource))}<figcaption>原分镜 · 保留人物与构图</figcaption></figure><figure>${thumb(asset(r.lookGuide))}<figcaption>画风参考 · 光影与材质</figcaption></figure></div>
        ${field('lookDirection','画风与构图补充指令（填入后替代默认参考说明）',r.lookDirection||'','图 1 为分镜，图 2 为画风参考。留空沿用分镜构图。',5,1900)}
        ${actions(upload('guide','换画风参考'),btn('clear-guide','恢复角色与场景参考','X'))}`:
        hint(binding.images.length?'参考图顺序 · '+binding.images.map(c=>c.name).join(' → ')+(binding.pack?'。自动合成人物排位板，按选取顺序从左到右，场景单独参考。':''):'未使用参考图。可在角色库和场景库锁定图片。')}
        ${r.join!=='tail'&&r.ref&&!r.lookGuide&&state.model.startsWith('klein')?upload('guide','以当前分镜为底图，添加画风参考'):''}
        ${r.join!=='tail'&&r.still?field('still','独立首帧构图',r.still,'首帧的角色、位置与构图',3,1500):''}
        ${field('action',r.still||r.join==='tail'?'镜头动作':'首帧画面与动作',r.action,'写清位置、人物朝向、景物和动作',3,1500)}
        ${field('timing','逐秒运镜与对白',r.timing||'','如 0–1 秒，近景，迟夏望向窗外',r.timing?9:3,3500)}
        ${field('end','收尾动作',r.end,'如 停在抬眼的瞬间')}
        ${lineField(r,2)}
        ${seed(r)}
        <details><summary>${r.join==='tail'?'查看续拍提示词':'查看生图提示词'}</summary><pre data-prompt>${esc(framePrompt(state,r))}</pre></details>
        ${r.join==='tail'?actions(btn('video','尾帧续拍','Film','primary','',active(vid)),btn('to-voice','对白与视频')):actions(btn('generate','生成分镜图','Sparkles','primary','',active(job(r.imageJob))),btn('insert','送到画布','LayoutGrid'),btn('to-voice','对白与视频'))}`}
      </section></div></div>`;
  }

  function production() {
    if (!state.shots.length) return blank('还没有分镜','先粘贴剧本拆镜，或手动新增一个镜头。','draft','导入剧本');
    const rows=selected();
    const info=(r)=>{
      const img=job(r.imageJob), video=job(r.videoJob);
      let stale='';
      if(img&&r.inputStamp && r.inputStamp!==signature(r)) stale='设定已变';
      return `<div class="d-row"><input type="checkbox" data-select="${r.id}" aria-label="选择镜头 ${pad(state.shots.indexOf(r)+1)}" ${chosen.has(r.id)?'checked':''}>
        <button class="d-thumb" data-do="edit" data-value="${r.id}">${thumb(shotUrl(r))}</button>
        <button class="d-summary" data-do="edit" data-value="${r.id}"><b>${pad(state.shots.indexOf(r)+1)} · ${esc(r.line||r.action||'空白镜头')}</b>
        <small>${esc(refs(state,r).cast.map(c=>c.name).join('、'))} · 生成 ${r.seconds} 秒 / 成片 ${lengthOf(r)} 秒 ${r.dub?' · 口型':''}</small></button>
        <div>${r.join==='tail'?(r.endRef&&!r.dub?'续拍→尾帧':'尾帧续拍'):r.ref?(r.endRef&&!r.dub?'首尾帧':'已选图'):badge(img)||'待生图'}<small class="bad">${stale}</small></div>
        <button data-do="watch" data-value="${r.id}">${badge(video)||'待生成'}</button>
        ${active(video)||active(img)?btn('cancel','停止','','',active(video)?r.videoJob:r.imageJob):btn('edit','编辑','','',r.id)}
        ${miniError(video)}${miniError(img)}</div>`;
    };
    return `<div class="d-card d-production">
      <div class="d-summary-line"><strong>${chosen.size?'已选':'全部'} ${rows.length} 镜 · ${rows.reduce((n,r)=>n+lengthOf(r),0)} 秒</strong>
       ${hint('独立首帧 '+rows.filter(r=>r.join!=='tail'&&shotUrl(r)).length+' / '+rows.filter(r=>r.join!=='tail').length+'　尾帧续拍 '+rows.filter(r=>r.join==='tail').length+'　成片 '+rows.filter(videoUrl).length+' / '+rows.length)}
      </div>
      ${actions(btn('images','补齐分镜图','Image','primary'),btn('videos','补齐视频','Film'),btn('retry','重试失败项','Replace'),btn('insert','送到画布','LayoutGrid'),
        btn('zip','导出素材包','Download'),btn('srt','字幕 SRT','Download'),btn('mp4','1080p · 30 帧','Film'))}
      <div class="d-actions">${check('burn','烧录字幕',state.burn!==false)}${check('dubTrack','以时间轴录音替换原声（需配齐）',!!state.dubTrack)}${state.innerAtlas?check('showInnerArt','内心独白显示 Q 版角色',state.showInnerArt!==false):''}</div>
      ${hint('未勾选时处理全部镜头。每批按分镜顺序排队，跳过已完成和运行中的任务。更改设定后可在单镜重新生成。')}
      <div class="d-row d-table-head"><input aria-label="全选" type="checkbox" data-all ${chosen.size===state.shots.length?'checked':''}><span>画面</span><span>镜头内容</span><span>分镜图</span><span>视频</span><span>操作</span></div>
      <div data-scroll="queue">${state.shots.map(info).join('')}</div>
    </div>`;
  }
  function signature(row) {
    return JSON.stringify([framePrompt(state,row),frameInputs(state,row),state.model,state.portrait,state.lora,state.strength,row.seed]);
  }
  function gallery(target='ref') {
    const all=[...new Set([...ctx.board.materials.flatMap(m=>m.refs), ...state.cast.flatMap(c=>c.takes),...state.places.flatMap(c=>c.takes),...state.shots.flatMap(c=>[...c.takes,c.endRef].filter(Boolean))])];
    const ready=Object.values(ctx.jobs()).filter(j=>j.mode==='txt2img' && j.state==='done');
    const takeAct=target==='end'?'take-end':'take', chooseAct=target==='end'?'choose-end':'choose';
    const choices=all.map(t=>`<button data-do="${takeAct}" data-value="${t}">${thumb(asset(t))}</button>`)
      .concat(ready.map(j=>`<button data-do="${chooseAct}" data-value="${j.id}">${thumb(path('images',j.id,'png'))}</button>`));
    box.querySelector('.d-main').innerHTML=`<div class="d-heading"><h2>${target==='end'?'选择目标尾帧图':'选择项目图片'}</h2>${btn('back','返回')}</div>
      <div class="d-gallery">${choices.join('')||hint('当前项目没有可用图片。可先上传参考图或生成候选图。')}</div>`;
  }


  async function material(key) {
    return (await api('/api/images/'+key+'/material',{})).id;
  }
  function assign(r,key,source='') {
    if (active(job(r.imageJob))) throw Error('请等待生图结束');
    r.ref=key;
    r.takes=[key,...r.takes.filter(t=>t!==key)].slice(0,12);
    r.approvedJob=source;
    r.imageJob=source;
    r.inputStamp='';
  }
  async function sendImages(rows,group) {
    if (!rows.length) throw Error('没有待生成的图片');
    if (!remote()) throw Error(colabIssue(ctx.status()) || '请先连接 Colab');
    const plans=rows.map(r=>{
      try {return imagePlan(state,r,group);}
      catch(e){throw Error((group==='shots'?pad(state.shots.indexOf(r)+1)+' · ':'')+e.message);}
    });
    const jobs=await api('/api/drama/images',plans);
    jobs.forEach((j,i)=>{
      const r=rows[i];
      if(group==='shots') {r.ref='';r.inputStamp=signature(r);}
      r.imageJob=j.id;
    });
    save();
    ctx.submitted(jobs);
    return jobs.length;
  }
  async function videos(rows,insert=false) {
    if(!rows.length) throw Error('没有待处理的视频');
    if (!insert && !remote()) throw Error(colabIssue(ctx.status()) || '请先连接 Colab');
    const plans=[];
    for (const r of rows) {
      try {
        let key=r.ref;
        if (!key && done(r.imageJob)) key=await material(r.imageJob);
        if (r.join!=='tail'&&r.inputStamp && signature(r)!==r.inputStamp) throw Error('设定已变，请重新生成或明确选用原图');
        if (insert && motionRoute(state,r,remote()).model.startsWith('union-'))throw Error('请从剧集总览同步动作视频与主画布');
        if (r.dub && insert) throw Error('口型镜头请在工作台生成，或先取消口型模式');
        if (insert && r.join==='tail')throw Error('请从剧集总览同步到主画布，以保留尾帧连线');
        plans.push(videoPlan(state,r,key,remote()));
      } catch(e) {throw Error(pad(state.shots.indexOf(r)+1)+' · '+e.message);}
    }
    if (insert) {
      ctx.insert(plans);
      box.close();
      message(plans.length+' 个镜头已加入画布');
      return 0;
    }
    const jobs=await api('/api/jobs/batch',plans);
    jobs.forEach((j,i)=>{rows[i].videoJob=j.id});
    save();
    ctx.submitted(jobs);
    return jobs.length;
  }
  async function submit(act,r) {
    await ctx.flush();
    let n=0;
    if(act==='generate') n=await sendImages([r],kind());
    if(act==='video') n=await videos([r]);
    if(act==='images') n=await sendImages(selected().filter(s=>s.join!=='tail'&&!shotUrl(s)&&!active(job(s.imageJob))), 'shots');
    if(act==='videos') n=await videos(selected().filter(s=>!videoUrl(s)&&!active(job(s.videoJob))));
    if(act==='retry') {
      const pics=selected().filter(s=>s.join!=='tail'&&failed(job(s.imageJob))&&!s.ref);
      const clips=selected().filter(s=>failed(job(s.videoJob))&&(shotUrl(s)||s.join==='tail'));
      if (pics.length) n+=await sendImages(pics,'shots');
      if (clips.length) n+=await videos(clips);
      if (!n) throw Error('没有可重试的失败镜头');
    }
    if(act==='insert') return videos(tab==='batch'?selected():[r],true);
    tell(n+' 项已按顺序加入队列');
  }
  async function download(format) {
    const rows=tab==='track'?state.shots:selected();
    const shots=rows.map(r=>({id:r.id,scene:state.places.find(p=>p.id===r.scene)?.name,
      cast:refs(state,r).cast.map(c=>c.name), frame:r.frame,move:r.move, timing:r.timing, action:r.action,end:r.end,line:r.line,
      keep:lengthOf(r),trim:trimOf(r),join:r.join||'cut',cues:r.cues,seconds:r.seconds,seed:r.seed,prompt:framePrompt(state,r),picture:r.join==='tail'?tailAsset(r)||'':r.ref, audio:r.audio,
      imageJob:r.join!=='tail' && !r.ref && done(r.imageJob)?r.imageJob:null,videoJob:done(r.videoJob)?r.videoJob:null}));
    if(format==='mp4') for(const r of rows){
      const take=job(r.videoJob);
      if(take?.duration && cutEnd(r)>take.duration) throw Error('剪辑范围超过已生成素材时长，请缩短成片或提前入点');
      if(r.join==='tail' && take?.tailJob) {
        const prev=state.shots[state.shots.indexOf(r)-1];
        if(!prev || take.tailJob!==prev.videoJob || take.tailFrame!==tailIndex(prev) || (take.startAt||0)!==Math.round(trimOf(r)*24)) throw Error('上镜剪辑点已变，请重拍对应的续拍镜头或恢复原剪辑点');
      }
    }
    if(format==='mp4'&&shots.some(r=>!r.videoJob)) throw Error('请先完成所选镜头的视频生成');
    tell(format==='mp4'?'正在按顺序合并视频…':'正在整理素材包…');
    const res=await fetch(projectUrl('/api/drama/export'),{method:'POST',headers:{'X-Canvas':'1','Content-Type':'application/json'},
      body:JSON.stringify({format,shots,hd:true,innerAtlas:state.showInnerArt===false?undefined:state.innerAtlas,burn:state.burn!==false,dubTrack:!!state.dubTrack,portrait:state.portrait,style:state.style})});
    if(!res.ok) throw Error((await res.json()).error);
    const link=document.createElement('a');
    link.href=URL.createObjectURL(await res.blob());
    link.download='短剧-'+rows.length+'镜.'+format;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
    tell('已导出 '+rows.length+' 个镜头');
  }

  async function fileInput(file,mode,r) {
    if (!file) return;
    if(mode==='guide') {
      if(!r.lookSource&&!r.ref) throw Error('请先选择一张分镜图');
      if(file.size>25*1024**2) throw Error('图片最大 25 MiB');
      const guide=(await api('/api/assets',file)).id;
      if(guide===(r.lookSource||r.ref)) throw Error('请选择另一张画风参考图');
      r.lookSource=r.lookSource||r.ref;
      r.lookGuide=guide;
      tell('已绑定画风参考，生成分镜图后生效');
    } else if(mode==='end') {
      if(file.size>25*1024**2) throw Error('图片最大 25 MiB');
      r.endRef=(await api('/api/assets',file)).id;
      tell('已绑定目标尾帧 · 首尾帧过渡');
    } else if(mode==='image') {
      if(file.size>25*1024**2) throw Error('图片最大 25 MiB');
      assign(r,(await api('/api/assets',file)).id);
    } else if(mode==='motion') {
      const info=await api('/api/assets/video',file);
      Object.assign(r,{motionClip:info.id,motionDuration:info.duration});
      tell(info.trimmed?'动作参考已保留前 15 秒':'已绑定动作视频');
    } else if(mode==='audio') {
      const info=await api('/api/assets/audio',file);
      Object.assign(r,{audio:info.id,audioLength:info.duration,dub:true,seconds:Math.min(15,Math.max(r.seconds,Math.ceil(info.duration)))});
      tell(info.trimmed?'已保留录音前 15 秒':'对白录音已绑定');
    } else if(mode==='lora') {
      if(!state.model.startsWith('klein')) throw Error('请先选择匹配的 Klein 模型');
      if(!/\.safetensors$/i.test(file.name)||file.size>256*1024**2) throw Error('请上传 256 MiB 以内的 .safetensors');
      const info=await api('/api/drama/lora',file);
      state.loras=state.loras.filter(l=>l.id!==info.id);
      state.loras.push({id:info.id,name:file.name,model:state.model});
      state.lora=info.id;
    }
  }
  function editField(el,commit) {
    const key=el.dataset.field;
    if(!key) return;
    let value=el.type==='checkbox'?el.checked:el.value;
    if(key==='seed') {
      if(!commit) return;
      if(!/^\d+$/.test(value)||Number(value)>=2**32) {el.value=String(current().seed);throw Error('种子范围 0–4294967295');}
      value=Number(value);
    }
    if(key==='join'&&value==='tail'){
      const row=current(), prev=state.shots[state.shots.indexOf(row)-1];
      if(!prev||!row.scene||prev.scene!==row.scene){el.value=row.join||'cut';tell('请选择与上镜同场的镜头',true);return;}
    }
    if(key==='scene'&&value!==current().scene){
      const row=current(), next=state.shots[state.shots.indexOf(row)+1];
      if(row.join==='tail'||next?.join==='tail'){
        el.value=row.scene;tell('换场前请先将相连的续拍镜头切换为独立取景',true);return;
      }
    }
    if(key==='portrait') value=value==='true';
    if(['seconds','strength','keep','trim'].includes(key)) value=Number(value);
    if(['keep','seconds'].includes(key)) {
      const r=current();
      const len=key==='keep'?value:Math.min(value,r.keep||value);
      if(r.cues?.some(c=>c.at>=len)){
        el.value=key==='keep'?lengthOf(r):r.seconds;
        tell('请先移动超出镜头的对白入点',true);return;
      }
      if(key==='seconds'&&r.keep>value) r.keep=value;
      if(trimOf(r)+len>(key==='keep'?r.seconds:value))r.trim=Math.max(0,(key==='keep'?r.seconds:value)-len);
    }
    if(key==='strength') box.querySelector('output').textContent=value;
    if(key==='script') {importDraft=null;box.querySelector('[data-do=apply]')?.setAttribute('disabled','');}
    if(key==='style') state.preset='自定义';
    if(key==='motionModel') current().dub=false;
    object(key)[key]=value;
    if(key==='motionModel'||key==='video') {
      for(const s of key==='video'?state.shots:[current()]) {
        if(s.seconds<5 && !motionRoute(state,s,remote()).model.startsWith('ltx25-')) {
          s.keep??=s.seconds;
          s.seconds=5;
        }
      }
    }
    const prompt=box.querySelector('[data-prompt]');
    if(prompt) prompt.textContent=framePrompt(state,current());
    save();
    if(commit && ['select-one','checkbox'].includes(el.type)) render();
  }
  async function task(fn) {
    if(pending) return;
    pending=true;
    box.setAttribute('aria-busy','true');
    tell('处理中…');
    try {
      await fn();
      if (notice==='处理中…') tell('已完成');
      save();
      await ctx.flush();
    } catch(e) {tell(e.message,true);}
    finally {pending=false;box.removeAttribute('aria-busy');if(box.open)render();}
  }
  function lookup(key) {
    const [i,k]=key.split('-').map(Number);
    const row=state.shots[i];
    return {row,k,c:row.cues[k]};
  }
  function refreshCue(row,repaint=true) {
    row.line=row.cues.map(c=>c.text).join('\n');
    const talk=row.cues.find(c=>c.kind==='对白');
    row.speaker=state.cast.find(x=>x.name===talk?.name)?.id||'';
    // Preserve director-written actions when the dialogue changes.
    const beats=(row.timing||'').split('\n').map(x=>x.replace(/^\d+[–-]\d+秒\s*/,'').split('  对白 · ')[0].split('  旁白 · ')[0].split('  内心 · ')[0]);
    if (beats.length===lengthOf(row)) {
      row.timing=beats.map((text,i)=>[i+'–'+(i+1)+'秒  '+text,...row.cues.filter(c=>Math.floor(c.at)===i).map(c=>c.kind+' · '+c.name+'「'+c.text+'」')].join('  ')).join('\n');
    }
    save();
    if(repaint)render();
  }
  function unsetClip(row,c) {
    if(c.audio && row.audio===c.audio) Object.assign(row,{audio:'',dub:false,audioLength:0});
    delete c.audio;delete c.audioLength;delete c.audioSource;delete c.audition;
  }
  function changeCue(el) {
    if(el.hasAttribute('data-voice-engine')) {
      state.voiceEngine=el.value;save();render();return;
    }
    const name=el.dataset.voice||el.dataset.rate||el.dataset.reference||el.dataset.qwenSpeaker;
    if(name) {
      if(['__proto__','constructor','prototype'].includes(name))return;
      if(!Object.hasOwn(state.voiceMap,name))state.voiceMap[name]={voice:'',rate:195};
      const config=state.voiceMap[name];
      if(el.dataset.qwenSpeaker) {
        config.qwenSpeaker=el.value;
        for(const r of state.shots)for(const c of r.cues||[])if(c.name===name)delete c.audition;
        tell('已更新'+name+'的 Qwen3-TTS 音色，现有录音保留');
        save();render();return;
      }
      if(el.dataset.reference) {
        const file=el.files[0];
        if(!file)return;
        return task(async()=>{
          const result=await api('/api/assets/audio',file);
          if(result.trimmed||result.duration<2)throw Error('请上传 2–15 秒的单人干声');
          Object.assign(config,{reference:result.id,referenceLabel:'自定义 · '+result.duration+' 秒'});
          for(const r of state.shots)for(const c of r.cues||[])if(c.name===name)delete c.audition;
          tell('已更新'+name+'的参考音，现有录音保留');
        });
      }
      if(el.dataset.rate)config.rate=Math.min(320,Math.max(100,Math.round(+el.value)));
      else config.voice=el.value;
      save();render();return;
    }
    const {row,c}=lookup(el.closest('[data-cue]').dataset.cue);
    if(el.hasAttribute('data-clip')) {
      const file=el.files[0];
      if(!file)return;
      return task(async()=>{
        const result=await api('/api/assets/audio',file);
        if(result.trimmed) throw Error('录音超过 15 秒，请先拆句');
        if(dock){
          c.audition={id:result.id,duration:result.duration,source:'导入 · '+c.name};
          tell('已导入试听，采用后写入音轨');return;
        }
        unsetClip(row,c);
        Object.assign(c,{audio:result.id,audioLength:result.duration});
      });
    }
    const key=el.dataset.part;
    if(key==='text'&&c.text===el.value)return;
    if(key==='name'&&(!el.value.trim()||Object.hasOwn(Object.prototype,el.value.trim())||el.value.trim()==='prototype')){
      el.value=c.name;return tell('请输入有效角色名',true);
    }
    if(key==='name')el.value=el.value.trim();
    if(key==='emotion'||key==='intensity') {
      c[key]=key==='intensity'?Number(el.value):el.value;
      delete c.audition;
      save();render();return;
    }
    if(['at','length'].includes(key)) {
      const v=Math.round(Number(el.value)*10)/10;
      if(!Number.isFinite(v) || (key==='at'?v<0||v>=lengthOf(row):v<0.1||v>120)) {
        el.value=c[key];tell('请检查入点是否在本镜内，时长须为 0.1–120 秒',true);return;
      }
      c[key]=v;
    } else {
      if(key==='text'||key==='name') {unsetClip(row,c);delete c.delivery;}
      c[key]=el.value;
      c.person=state.cast.find(x=>x.name===c.name)?.id||'';
    }
    if(dock&&key==='text'){
      clearPreview();
      el.closest('[data-cue]').querySelectorAll('.dub-used,.ep-audition').forEach(item=>item.remove());
      refreshCue(row,false);return;
    }
    refreshCue(row);
  }
  function cueAction(act,key,r) {
    if(act==='add-cue') {
      const name=state.cast.find(c=>c.id===(r.speaker||r.cast[0]))?.name||(dock?'角色 1':'旁白');
      r.cues??=[];
      const occupied=shotVoices(state.shots,r);
      const cursor=occupied.reduce((last,x)=>Math.max(last,x.at+x.cue.length),0);
      const at=+Math.min(lengthOf(r)-.1,cursor).toFixed(2);
      r.cues.push({at,length:+(lengthOf(r)-at).toFixed(1),name,kind:name==='旁白'?'旁白':'对白',text:r.cues.length?'':r.line});
      tab='track';refreshCue(r);
      box.querySelector('[data-cue="'+state.shots.indexOf(r)+'-'+(r.cues.length-1)+'"] textarea')?.focus();return;
    }
    const {row,c,k}=lookup(key);
    if(act==='discard-take') {delete c.audition;save();render();return;}
    if(act==='use-take') {
      const take=c.audition;
      if(!take||take.duration>c.length)throw Error('请先调整对白时长，避免截断台词');
      unsetClip(row,c);
      Object.assign(c,{audio:take.id,audioLength:take.duration,audioSource:take.source});
      save();render();return;
    }
    if(act==='speak')return task(async()=>{
      if(!c.text.trim())throw Error('请先填写台词');
      const pref=state.voiceMap[c.name];
      if(state.voiceEngine==='qwen3tts') {
        if(!remote())throw Error('请先连接 Colab');
        const speaker=pref?.qwenSpeaker||'';
        if(!speaker&&!pref?.reference)throw Error('请先为这个角色选择 Qwen3-TTS 音色或上传参考音');
        const emotion=c.emotion||'自然', intensity=Number(c.intensity||55);
        const spkLabel=speaker||'参考克隆';
        tell('Qwen3-TTS 正在为'+c.name+'配音，首次加载需要一些时间…');
        const info=await api('/api/drama/voice',{engine:'qwen3tts',speaker,reference:speaker?undefined:pref.reference,
          emotion,intensity:intensity/100,instruct:c.delivery||'',text:c.text,length:c.length});
        c.audition={id:info.id,duration:info.duration,source:'Qwen3-TTS · '+c.name+' · '+spkLabel+' · '+emotion+(emotion==='自然'?'':' '+intensity+'%')};
        tell('试听已生成，点击「采用这条」后写入音轨');
        return;
      }
      if(state.voiceEngine==='indextts2') {
        if(!remote())throw Error('请先连接 Colab');
        if(!pref?.reference)throw Error('请先为这个角色上传参考音');
        const emotion=c.emotion||'自然', intensity=Number(c.intensity||55);
        tell('IndexTTS2 正在为'+c.name+'配音，首次加载需要一些时间…');
        const info=await api('/api/drama/voice',{engine:'indextts2',reference:pref.reference,
          emotion,intensity:intensity/100,text:c.text,length:c.length});
        c.audition={id:info.id,duration:info.duration,source:'IndexTTS2 · '+c.name+' · '+emotion+(emotion==='自然'?'':' '+intensity+'%')};
        tell('试听已生成，点击「采用这条」后写入音轨');
        return;
      }
      const info=await api('/api/drama/voice',{voice:pref.voice,rate:pref.rate,text:c.text});
      if(dock){
        c.audition={id:info.id,duration:info.duration,source:'Mac · '+pref.voice};
        tell('试听已生成，采用后写入音轨');return;
      }
      unsetClip(row,c);
      Object.assign(c,{audio:info.id,audioLength:info.duration});
      tell('已生成 '+info.duration+' 秒录音');
    });
    if(act==='lip') {
      if(c.at!==0 || c.audioLength>lengthOf(row) || row.cast.length!==1 || !row.cast.includes(c.person) || row.cues.length!==1)
        throw Error('口型需要单人、单句、本镜 0 秒开口，且录音不长于本镜');
      Object.assign(row,{audio:c.audio,audioLength:c.audioLength,dub:true,speaker:c.person});
      tab='voice';focus.shots=row.id;
    }
    if(act==='split-cue') {
      const pos=Math.ceil(c.text.length/2), part=+(c.length/2).toFixed(1);
      if(c.text.length<2||part+c.at>=lengthOf(row)||c.length<.2)throw Error('请调整入点和时长后再拆分');
      unsetClip(row,c);
      delete c.delivery;
      row.cues.splice(k+1,0,{...c,at:+(c.at+part).toFixed(1),length:+(c.length-part).toFixed(1),text:c.text.slice(pos)});
      c.text=c.text.slice(0,pos);c.length=part;
    }
    if(act==='remove-cue') {unsetClip(row,c);row.cues.splice(k,1);}
    if(act==='unlink-clip')unsetClip(row,c);
    refreshCue(row);
  }
  box.oninput=e=>{
    if(dock&&!pending&&e.target.dataset.part==='text')return changeCue(e.target);
    if(!pending&&e.target.dataset.field)editField(e.target,false);
  };
  box.onchange=e=>{
    const el=e.target;
    if(pending)return;
    if(dock&&el.hasAttribute('data-voice-jump'))return jumpVoice(el.value);
    if(el.matches('[data-folder]')) {
      const files=[...el.files],scripts=scriptsIn(files);
      if(!scripts.length)return tell('未发现带剧本标记的 .md 文件',true);
      try { folder={files,scripts,...readFiles(files)};render(true); }catch(e){tell(e.message,true)}
      return;
    }
    if(el.matches('[data-voice-engine],[data-qwen-speaker],[data-reference],[data-voice],[data-rate],[data-part],[data-clip]'))return changeCue(el);
    if(el.dataset.upload) return task(()=>fileInput(el.files[0],el.dataset.upload,current()));
    if(el.dataset.select) {
      el.checked?chosen.add(el.dataset.select):chosen.delete(el.dataset.select);
      return render();
    }
    if(el.hasAttribute('data-all')) {
      chosen=new Set(el.checked?state.shots.map(s=>s.id):[]);
      return render();
    }
    try{editField(el,true)}catch(e){tell(e.message,true)}
  };
  box.onclick=e=>{
    const button=e.target.closest('button[data-do]');
    if(!button||pending)return;
    const act=button.dataset.do, value=button.dataset.value;
    const group=kind(), items=state[group], r=current(), at=items.indexOf(r);
    tell();
    try {
      if(act==='close'||act==='setup') {
        box.close();
        if(act==='setup') $('#status').click();
        return;
      }
      if(dock&&act==='voice-jump')return jumpVoice(value);
      if(dock&&act==='preview-dub')return previewDub(r,value==='video');
      if(dock&&act==='voice-track'&&!dock.plain){
        closeDock();tab='track';render(true);
        box.querySelector('[data-cue^="'+at+'-"]')?.scrollIntoView({block:'center'});return;
      }
      if(act==='discard-folder') { folder=null;render();return; }
      if(act==='import-episode')return task(async()=>{
        await ctx.flush();
        const file=folder.scripts[Number(box.querySelector('[data-script-list]').value)];
        const plan=await planFolder(folder.files,file);
        const project=await importEpisode(plan,api,tell);
        folder=null;
        location.assign('/?project='+project.id+'&studio=1');
      });
      if(act==='sync-board') {ctx.link();save();box.close();return;}
      if(act==='play-cut'){
        const el=box.querySelector('.d-preview video');
        if(!el)return;
        if(cutEnd(r)>job(r.videoJob).duration)return tell('剪辑范围超过已生成素材的长度',true);
        el.currentTime=trimOf(r);
        let tick;
        const stop=()=>{
          cancelAnimationFrame(tick);
          el.onpause=null;
          el.ontimeupdate=null;
        };
        el.onpause?.();
        const check=()=>{
          cancelAnimationFrame(tick);
          if(!el.isConnected){stop();return;}
          if(el.currentTime>=cutEnd(r)){
            stop();
            el.pause();
            el.currentTime=Math.max(trimOf(r),cutEnd(r)-1/24);
          }else tick=requestAnimationFrame(check);
        };
        el.onpause=stop;
        el.ontimeupdate=check;
        el.play().then(check).catch(()=>{stop();tell('请使用播放器的播放按钮',true);});return;
      }
      if(act==='locate-place') {tab='places';focus.places=value;render(true);return;}
      if(act==='retime') {r.timing=directions(r);save();render();return;}
      if(['speak','use-take','discard-take','lip','split-cue','remove-cue','add-cue','unlink-clip'].includes(act)) return cueAction(act,value,r);
      if(act==='gallery') return gallery('ref');
      if(act==='gallery-end') return gallery('end');
      if(act==='choose'||act==='approve') return task(async()=>{
        const k=value||r.imageJob;
        assign(r,await material(k),k);
      });
      if(act==='choose-end') return task(async()=>{
        r.endRef=await material(value);
        tell('已绑定目标尾帧');
      });
      if(['generate','video','images','videos','retry','insert'].includes(act))
        return task(()=>submit(act,r));
      if(act==='role-script') {
        const md=roleScript(state.shots,ctx.board.title);
        const link=document.createElement('a');
        link.href=URL.createObjectURL(new Blob([md],{type:'text/markdown;charset=utf-8'}));
        link.download='分角色配音台词表.md';
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),60000);
        return;
      }
      if(['mp4','zip','srt'].includes(act)) return task(()=>download(act));
      if(act==='cancel') return task(async()=>{await api('/api/jobs/'+value+'/cancel',{});tell('已请求停止')});
      if(act==='tab') {tab=value;drafting=false;}
      if(act==='focus') focus[group]=value;
      if(group==='shots'&&['up','down','remove','clone'].includes(act)){
        const shifted=act==='up'?[at-1,at,at+1]:act==='down'?[at,at+1,at+2]:act==='remove'?[at+1]:[at+1];
        if(shifted.some(i=>items[i]?.join==='tail'))throw Error('请先将受影响的续拍镜头切换为独立取景，避免接错上镜');
      }
      if(act==='new'||act==='clone') {
        const item=group==='shots'?shot():profile();
        if(act==='clone') Object.assign(item,{...structuredClone(r),id:item.id,join:'cut',cast:[...r.cast],takes:[...r.takes],
          ref:r.ref||'',imageJob:done(r.imageJob)?r.imageJob:'',videoJob:'',audio:'',audioLength:0,dub:false});
        items.splice(act==='clone'?at+1:items.length,0,item);
        focus[group]=item.id; drafting=false;
      }
      if(act==='up'||act==='down') {
        const idx=at+(act==='up'?-1:1);
        if(idx>=0 && idx<items.length) {items.splice(at,1);items.splice(idx,0,r);focus[group]=r.id;}
      }
      if(act==='remove') {
        if(active(job(r.imageJob))||active(job(r.videoJob)))throw Error('请等待任务结束');
        if(group!=='shots' && state.shots.some(s=>s.cast.includes(r.id)||s.scene===r.id||s.speaker===r.id))
          throw Error('此设定仍被分镜使用，请先解除关联');
        if(!confirm('从工作台删除此条目？已生成的记录仍会保留。'))return;
        items.splice(at,1);chosen.delete(r.id);focus[group]=items[at]?.id||items.at(-1)?.id;
      }
      if(act==='take') assign(r,value);
      if(act==='take-end') r.endRef=value;
      if(act==='clear-end') r.endRef='';
      if(act==='use-next-ref') {
        const next=items[at+1];
        if(!next?.ref) throw Error('下一镜尚未确定首帧图');
        r.endRef=next.ref;
      }
      if(act==='swap-ends') {
        if(r.join==='tail'||!r.ref||!r.endRef) throw Error('需要独立首帧与目标尾帧才可对调');
        [r.ref,r.endRef]=[r.endRef,r.ref];
        r.takes=[r.ref,...r.takes.filter(t=>t!==r.ref)].slice(0,12);
      }
      if(act==='reject') r.imageJob=r.approvedJob||'';
      if(act==='unlock') {r.ref='';r.approvedJob='';r.imageJob='';}
      if(act==='seed')r.seed=randomSeed();
      if(act==='forget') {state.loras=state.loras.filter(l=>l.id!==state.lora);state.lora='';}
      if(act==='clear-motion') {delete r.motionClip; delete r.motionDuration;}
      if(act==='clear-audio') Object.assign(r,{audio:'',audioLength:0,dub:false});
      if(act==='clear-guide') {delete r.lookSource;delete r.lookGuide;delete r.lookDirection;}
      if(act==='preset') [state.preset,state.style]=styles[Number(value)];
      if(act==='draft') {tab='shots';drafting=true;importDraft=null;}
      if(act==='back') {drafting=false;importDraft=null;}
      if(act==='example') {
        if(state.script && !confirm('用示例替换输入框中的内容？现有分镜不变。'))return;
        state.script=box.querySelector('[data-field=script]').placeholder;
        importDraft=null;
      }
      if(act==='parse') importDraft=parse(state.script,state);
      if(act==='apply') {
        if(!importDraft) throw Error('剧本已变，请重新预览');
        if(state.shots.length+importDraft.shots.length>300) throw Error('每个项目最多 300 镜，请新建下一集项目');
        const {cast,places,shots}=importDraft;
        state.cast=cast.filter(c=>c.name||c.ref||c.imageJob||c.description||c.wardrobe);
        state.places=places;
        state.shots.push(...shots);
        focus.shots=shots[0].id; drafting=false; importDraft=null;chosen.clear();
        tell('已追加 '+shots.length+' 镜');
      }
      if(act==='cast') tab='cast';
      if(act==='person') {
        if(r.cast.includes(value)) {r.cast=r.cast.filter(k=>k!==value);if(r.speaker===value)r.speaker='';}
        else r.cast.push(value);
      }
      if(act==='to-board'||act==='to-voice'||act==='edit'||act==='watch') {
        if(value)focus.shots=value;
        tab=act==='to-voice'||act==='watch'?'voice':'shots';
        drafting=false;
      }
      save();
      render(true);
    }catch(err){tell(err.message,true)}
  };
  function previous(s) {
    const rows = ctx.board.drama?.shots || [];
    const idx = rows.findIndex(r => r.id === s.studioId);
    if (idx > 0) return ctx.board.shots.find(p => p.studioId === rows[idx-1].id);
  }
  function join(s, on) {
    state = ctx.board.drama;
    const i = state.shots.findIndex(r => r.id === s.studioId);
    const row = state.shots[i];
    if (!row || active(job(s.job))) return message('请先等待本镜任务完成');
    if (on && (!row.scene || state.shots[i-1]?.scene !== row.scene))
      return message('此镜与上镜场景不同，请在短剧工作台确认场景');
    row.join = on ? 'tail' : 'cut';
    save();
    return true;
  }
  return { sync, open, openVoice, previous, join, syncModels:()=>ctx.reflect(), busy: () => pending || drafting || !!dock, refresh() {
    if (box.open) { state=ctx.board.drama; render(); }
  }};
}
