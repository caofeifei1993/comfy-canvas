import {esc, icon, projectUrl} from './ui.js';
import {clock, countWords, timeline, voices, lengthOf, tailIndex,trimOf,shotVoices} from './director.js';
import {refs, framePrompt} from './drama-plan.js';
const thumb = (key,alt='')=>key?`<img src="${projectUrl('/assets/'+encodeURIComponent(key)+'.png')}" loading="lazy" alt="${esc(alt)}" title="${esc(alt)}">`:'';
const action=(name,text,value='',cls='')=>`<button data-do="${name}" data-value="${esc(value)}" class="${cls}">${esc(text)}</button>`;
const options=(values,current)=>values.map(v=>`<option value="${esc(v)}" ${current===v?'selected':''}>${esc(v||'仅上传录音')}</option>`).join('');
const number=n=>String(n).padStart(2,'0');
export function folderPicker() {
  return `<label class="d-file import-folder">${icon('FolderOpen')}导入漫剧文件夹<input type="file" data-folder multiple webkitdirectory></label>`;
}
export function shotPreview(d,r) {
  if(r.join!=='tail' && r.lookSource && r.lookGuide) {
    return `<div class="ep-ref">${thumb(r.lookSource,'分镜构图参考')}<div>${thumb(r.lookGuide,'画风参考')}</div><span>构图参考 · 待生图</span></div>`;
  }
  if(r.join!=='tail' && r.storyFrames?.length) {
    return `<div class="ep-ref">${thumb(r.storyFrames[0],'分镜预览')}<div>${r.storyFrames.slice(1).map(k=>thumb(k,'动作参考')).join('')}</div><span>分镜预览 · 待选首帧</span></div>`;
  }
  const {place,people}=refs(d,r);
  return `<div class="ep-ref">${thumb(place?.ref,place?.name)}<div>${people.map(c=>thumb(c.ref,c.name)).join('')}</div>
    <span>${r.join==='tail'?'待接上镜剪辑尾帧':place?.ref||people.length?'参考素材 · 待生图':'待补参考图'}</span></div>`;
}
function savedPreview(d,clip=d.savedPreview) {
  if(!clip || !/^[a-f0-9]{64}$/.test(clip.asset)) return '';
  const url=projectUrl('/assets/'+clip.asset+'.mp4');
  const segment=Number.isInteger(clip.startIndex)&&clip.startIndex>=0?d.shots.slice(clip.startIndex,clip.startIndex+(clip.jobs?.length||0)):d.shots;
  const current=(clip===d.savedPreview || clip===d.storyPreview) && clip.jobs?.length===segment.length && segment.every((r,i)=>r.videoJob===clip.jobs[i] && (!clip.cuts || clip.cuts[i]===trimOf(r)+'/'+lengthOf(r)));
  const label=clip.name||'已保存的试片',kind=clip.fullEpisode?'成片':'试片';
  return `<details class="ep-playback"><summary>${icon('Clapperboard')} 播放${kind}　${esc(label)}${current?'':'　· 历史版本'}</summary>
    <video controls playsinline preload="none" aria-label="${esc(label)}" src="${url}"></video>
    <a href="${url}" download="${esc(label)}.mp4">下载${kind} MP4</a>
  </details>`;
}
export function overview(d,ctx,folder) {
  const shots=timeline(d.shots);
  const cues=voices(d.shots);
  const missing=d.places.filter(c=>!c.ref);
  const tight=cues.filter(({cue:c})=>countWords(c.text)>4.4*c.length);
  const tails=shots.filter(({row:r})=>r.join==='tail').length;
  const twoFrames=shots.filter(({row:r})=>!r.dub && r.endRef).length;
  const done=shots.filter(({row:r})=>r.join!=='tail' && ctx.shotUrl(r)).length;
  const previews=d.places.filter(x=>x.ref).map(c=>thumb(c.ref,c.name));
  return `<div class="ep-home">
    <div class="ep-lead"><div><small>${esc(d.document||'我的漫剧')}　/　${d.portrait?'竖屏 9:16':'横屏 16:9'}</small>
    <h3>${esc(ctx.title)}</h3>
    <p>${shots.length} 镜　·　${clock(shots.at(-1)?.end||0)}　·　${d.cast.filter(x=>x.ref).length} 位已定妆　·　${cues.length} 条台词</p>
    <div class="d-actions">${folderPicker()}${action('tab','对白时间轴','track')}${action('tab','批量与导出','batch')}</div>
    </div><div class="ep-covers">${previews.slice(0,3).join('')}</div></div>
    ${d.storyPreview?savedPreview(d,d.storyPreview):''}
    ${savedPreview(d)}
    ${d.previousPreview?savedPreview(d,d.previousPreview):''}
    ${folder?`<div class="d-card"><strong>选择剧集 · 导入到独立项目</strong>
      <select data-script-list>${folder.scripts.map((f,i)=>`<option value="${i}">${esc(f.name)}</option>`).join('')}</select>
      <small>只读取选中的剧本、设定文档和有编号的图片，脚本和小说原文不会上传。已识别 ${folder.images.size} 组素材。</small>
      <div class="d-actions">${action('import-episode','确认导入','','primary')+action('discard-folder','取消')}</div></div>`:''}
    ${shots.length?`<div class="ep-checks"><span>独立首帧　${done} / ${shots.length-tails}　·　首尾帧　${twoFrames} 镜　·　尾帧续拍　${tails} 镜</span>
       ${missing.map(x=>action('locate-place','待补图 · '+x.name,x.id)).join('')}
       ${tight.length?action('tab',tight.length+' 句语速偏快','track'):''}
       ${action('sync-board','同步到主画布')}
       </div>
       <div class="ep-grid">${shots.map(({row:r,start,end},ix)=>{
         const {place,cast}=refs(d,r), url=ctx.shotUrl(r), movie=ctx.videoUrl(r);
         const status=ctx.job(r.videoJob)||ctx.job(r.imageJob);
         return `<article class="ep-card"><button data-do="edit" data-value="${esc(r.id)}" class="ep-still">
           ${url?`<img src="${esc(url)}" alt="分镜 ${ix+1}" loading="lazy">`:shotPreview(d,r)}
           ${r.endRef?`<span class="ep-endpip">${thumb(r.endRef,'目标尾帧')}<i>尾</i></span>`:''}
           <b>${number(ix+1)}</b></button>
           <div class="ep-info"><small>${clock(start)} – ${clock(end)}　·　成片 ${lengthOf(r)} 秒　·　${esc(r.frame)}　${esc(place?.code||'')} ${r.join==='tail' && ix?'· 接 '+number(ix)+' 镜第 '+(tailIndex(shots[ix-1].row)+1)+' 帧':''}${r.endRef && !r.dub?' · 首尾帧':''}</small>
           <strong>${esc(cast.map(c=>c.name).join(' / ')||place?.name||'空镜')}</strong>
           <p>${esc(r.action)}</p>
           <details><summary>提示词与逐秒安排</summary><pre>${esc(framePrompt(d,r)+(r.join==='tail'?'':'\n\n'+(r.timing||'')))}</pre></details>
           <div class="d-actions">${action('edit','编辑',r.id)}${action('watch',movie?'查看视频':'对白与视频',r.id)}
           ${status?ctx.badge(status):''}</div></div></article>`;
       }).join('')}</div>`:`<div class="d-card"><h3>选择项目根目录</h3><p>剧本用「剧本_EP01.md」命名。人物图使用 C01_姓名_定妆立绘.png、C01_姓名_三视图.png，场景图使用 S01_地点.png。</p>
       <small>已有台词稿也可以直接粘贴拆镜。导入后可在这里预览参考图、镜头内容与任务进度。</small>${action('draft','粘贴剧本')}</div>`}
    ${(d.sourceNotes||[]).map(s=>`<details><summary>${esc(s.name)}</summary><pre>${esc(s.text)}</pre></details>`).join('')}
   </div>`;
}

const emotions=['自然','自动','开心','生气','难过','害怕','厌恶','低落','惊讶','平静'];
const play=(key,name)=>`<audio controls preload="metadata" aria-label="${esc(name)}" src="${projectUrl('/assets/'+encodeURIComponent(key)+'.wav')}"></audio>`;

function referenceCard(actor,name,pref) {
  return `<div class="ep-speaker"><div>${thumb(actor?.ref,name)}
    <div><b>${esc(name)}</b><small>${esc(pref.reference?'音色参考 · '+(pref.referenceLabel||'项目录音'):'还没有参考音')}</small></div>
    <label class="d-file">${pref.reference?'更换':'上传'}<input type="file" data-reference="${esc(name)}" accept="audio/*" aria-label="${esc(name)}参考音"></label>
    </div>${pref.reference?play(pref.reference,name+'参考音'):''}</div>`;
}

function audition(c,key) {
  if(!c.audition)return '';
  const take=c.audition;
  return `<div class="ep-audition"><small>${esc(take.source)} · ${Number(take.duration)} 秒 · 试听</small>
    ${play(take.id,c.name+'试听')}<div class="d-actions">
    ${take.duration>c.length?'<small class="ep-warn">超出时长，调整时长或拆句后再采用</small>':action('use-take','采用这条',key,'ok')}
    ${action('discard-take','放弃试听',key)}</div></div>`;
}

function innerArt(d,c) {
  if(!d.innerAtlas || d.showInnerArt===false || c.kind!=='内心' || !c.reaction || c.reaction.actor!==c.name) return '';
  const cells=c.reaction.cells;
  if(!Array.isArray(cells) || cells.length!==2 || !cells.every(n=>Number.isInteger(n)&&n>=0&&n<8))return '';
  const tiles=cells.map(n=>`<span class="ep-gesture" style="--gx:${n%4};--gy:${Math.floor(n/4)}">${thumb(d.innerAtlas,'内心表情')}</span>`);
  return `<div class="ep-thought">${tiles[0]}<span>→</span>${tiles[1]}<small>Q 版独白 · ${esc(c.name)}</small></div>`;
}

export const qwenSpeakers = [
  ['', '上传参考音（音色克隆）'],
  ['vivian', 'Vivian · 清亮女声'],
  ['serena', 'Serena · 温婉女声'],
  ['uncle_fu', 'Uncle_Fu · 沉稳男声'],
  ['dylan', 'Dylan · 北京男声'],
  ['eric', 'Eric · 川渝男声'],
  ['ryan', 'Ryan · 动感男声'],
  ['aiden', 'Aiden · 清朗男声'],
  ['ono_anna', 'Ono_Anna · 娇俏女声'],
  ['sohee', 'Sohee · 柔和女声'],
];
function qwenCard(actor, name, pref) {
  const spk = pref.qwenSpeaker || '';
  const opts = qwenSpeakers.map(([v, label]) =>
    `<option value="${esc(v)}" ${v === spk ? 'selected' : ''}>${esc(label)}</option>`).join('');
  const label = spk
    ? '预设 · ' + (qwenSpeakers.find(([v]) => v === spk)?.[1] || spk)
    : (pref.referenceLabel || '可选预设或上传 2–15 秒干声');
  return `<div class="ep-speaker"><div>${thumb(actor?.ref, name)}<div><b>${esc(name)}</b><small>${esc(label)}</small></div></div>
    <select aria-label="${esc(name)} Qwen3-TTS 音色" data-qwen-speaker="${esc(name)}">${opts}</select>
    ${spk ? '' : `<div class="d-actions"><label class="d-file">${pref.reference ? '更换参考音' : '上传参考音'}<input type="file" accept="audio/*" data-reference="${esc(name)}"></label>${pref.reference ? '<small>已上传</small>' : ''}</div>${pref.reference ? play(pref.reference, name + '参考音') : ''}`}
  </div>`;
}

export function trackPanel(d,available) {
  const cues=voices(d.shots), duration=timeline(d.shots).at(-1)?.end||0;
  const names=[...new Set([...cues.map(t=>t.cue.name),...d.cast.map(c=>c.name).filter(Boolean),'旁白'])];
  const map=d.voiceMap||{}, index=d.voiceEngine==='indextts2', qwen=d.voiceEngine==='qwen3tts', cloud=index||qwen;
  const speakers=[...new Set(cues.map(t=>t.cue.name))];
  return `<div class="ep-home">
    <div class="ep-checks"><strong>${clock(duration)}　·　${cues.length} 句　·　${cues.filter(c=>c.cue.audio).length} 条录音</strong>
    <div class="d-settings"><label>配音引擎<select data-voice-engine>
      <option value="qwen3tts" ${qwen?'selected':''}>Qwen3-TTS · Colab</option>
      <option value="indextts2" ${index?'selected':''}>IndexTTS2 · Colab</option>
      <option value="mac" ${cloud?'':'selected'}>Mac 内置</option></select></label></div>
    ${action('role-script','下载分角色台词')+action('srt','下载字幕 SRT')+action('tab','返回总览','overview')}
    </div>
    ${cloud?`<p class="d-hint">已配置 ${speakers.filter(name=>qwen?(map[name]?.qwenSpeaker||map[name]?.reference):map[name]?.reference).length} / ${speakers.length} 位发声角色。${qwen?'可选 Qwen3-TTS 内置预设音色（支持情绪指令）或上传 2–15 秒单人干声克隆。':'请使用有权使用的 2–15 秒单人干声。'}试听时会将该句发送到已连接的 Colab，采用后才会替换录音。</p>`:''}
    <div class="ep-voices${cloud?' ep-refs':''}">${(cloud?speakers:names).map(name=>{
      const pref=map[name]||{};
      const actor=d.cast.find(c=>c.name===name);
      if(qwen)return qwenCard(actor,name,pref);
      if(index)return referenceCard(actor,name,pref);
      return `<div>${thumb(actor?.ref,name)}<label>${esc(name)}<select data-voice="${esc(name)}" aria-label="${esc(name)}音色">${options(['',...available],pref.voice||'')}</select></label>
        <label>语速<input type="number" min="100" max="320" value="${Number(pref.rate)||195}" data-rate="${esc(name)}"></label></div>`;
    }).join('')}</div>
    <p class="d-hint">入点从本镜开头计算，允许跨镜延续。橙色提示按每秒 4.4 字估算。${cloud?'自然沿用音色本底语气，也可逐句指定情绪和强度。':'可逐句上传录音或使用 Mac 内置配音。'}</p>
    <div class="ep-track">${cues.map(({row:r,cue:c,start,end},i)=>{
      const order=d.shots.indexOf(r), key=order+'-'+r.cues.indexOf(c);
      const warn=[end>duration+.001?'超出片尾':'',c.at>=lengthOf(r)?'入点越界':'',i && start<cues[i-1].end-.001?'与前句重叠':'',
        c.audioLength>c.length?'录音超时':'',countWords(c.text)>c.length*4.4?'建议 '+(countWords(c.text)/4.4).toFixed(1)+' 秒':''].filter(Boolean);
      return `<div data-cue="${key}" class="ep-cue">
        <div><button data-do="edit" data-value="${esc(r.id)}">镜头 ${number(order+1)}</button>
        <small>${clock(start)} – ${clock(end)}</small></div>
        <div><select aria-label="发声角色" data-part="name">${options(names,c.name)}</select><select aria-label="说话方式" data-part="kind">${options(['对白','内心','旁白'],c.kind)}</select>
        ${cloud?`<select data-part="emotion" aria-label="表演情绪">${options(emotions,c.emotion||'自然')}</select>
          ${c.emotion&&c.emotion!=='自然'?`<select data-part="intensity" aria-label="情绪强度">${[25,45,55,70,85,100].map(n=>`<option value="${n}" ${n===Number(c.intensity||55)?'selected':''}>强度 ${n}%</option>`).join('')}</select>`:''}`:''}</div>
        <div><textarea rows="2" data-part="text" aria-label="对白文本" maxlength="1000">${esc(c.text)}</textarea>
        ${innerArt(d,c)}${cloud&&c.delivery?`<small>${esc(c.delivery)}</small>`:''}<small class="ep-warn">${esc(warn.join(' · '))}</small>${c.audio&&c.audioSource?`<small>${esc(c.audioSource)}</small>`:''}${c.audio?play(c.audio,c.name+'当前录音'):''}${audition(c,key)}</div>
        <div><label>入点<input type="number" data-part="at" step=".1" min="0" value="${Number(c.at)}"></label>
        <label>时长<input type="number" data-part="length" min=".1" step=".1" value="${Number(c.length)}"></label></div>
        <div class="d-actions"><label class="d-file">上传<input type="file" data-clip accept="audio/*"></label>
        ${qwen?(map[c.name]?.qwenSpeaker||map[c.name]?.reference?action('speak','生成试听',key,'ok'):'<small>请先选音色或传参考音</small>')
          :index?(map[c.name]?.reference?action('speak','生成试听',key,'ok'):'<small>请先上传参考音</small>')
          :available.includes(map[c.name]?.voice)?action('speak','Mac 配音',key):''}
        ${c.audio?action('unlink-clip','清除录音',key):''}
        ${c.audio&&c.kind==='对白'?action('lip','绑定口型',key):''}
        ${action('split-cue','拆句',key)+action('remove-cue','移除',key)}</div></div>`;
    }).join('')}</div>
    <small>在「剧本分镜」选择镜头后可追加对白。</small></div>`;
}

// Canvas shots outside a drama keep their own timeline. Studio shots share the episode's cues.
export function voiceProject(board,s) {
  if(s.studioId && board.drama?.shots.some(r=>r.id===s.studioId))return board.drama;
  return {cast:[],places:[],voiceMap:board.voiceMap||{},voiceEngine:board.voiceEngine||'indextts2',
    shots:board.shots.filter(x=>!x.studioId||x===s).map(x=>({id:x.id,seconds:x.duration||5,
      cast:[],line:'',cues:x.cues||[],videoJob:x.job}))};
}
export function voiceStrip(board,s) {
  const d=voiceProject(board,s), r=d.shots.find(x=>x.id===(d===board.drama?s.studioId:s.id));
  const items=shotVoices(d.shots,r),first=items[0];
  const count=items.filter(x=>x.cue.audio).length;
  const text=first?first.cue.name+' · '+(first.cue.text||'填写台词'):'添加角色台词';
  const status=!first?'＋':first.incoming?'承接 '+number(first.owner+1):items.some(x=>x.cue.audition)?'待采用':
    count===items.length?'已配音':count?count+'/'+items.length:'待配音';
  return icon('Waveform')+'配音<span>'+esc(text)+'</span><b class="'+(count&&count===items.length?'ready':'')+'">'+status+'</b>';
}
const wavLink=(id,label)=>`<a download="${esc(label)}.wav" href="${projectUrl('/assets/'+encodeURIComponent(id)+'.wav')}">下载 WAV</a>`;
export function voicePanel(d,r,available,{video,online,plain}) {
  const rows=d.shots, index=rows.indexOf(r), seq=timeline(rows), shot=seq[index];
  const entries=shotVoices(rows,r), ready=entries.length && entries.every(x=>x.cue.audio);
  const names=[...new Set([...d.cast.map(c=>c.name), ...Object.keys(d.voiceMap),...rows.flatMap(x=>(x.cues||[]).map(c=>c.name))].filter(Boolean))];
  const indextts=d.voiceEngine==='indextts2', qwen=d.voiceEngine==='qwen3tts', cloud=indextts||qwen;
  const active=entries.filter(x=>!x.incoming);
  const content=entries.map(({cue:c,owner,key,incoming,at})=>{
    if(incoming)return `<section class="dub-carry"><strong>承接镜头 ${number(owner+1)} · ${esc(c.name)}</strong>
      <small>本镜 0–${+Math.min(c.length+at,lengthOf(r)).toFixed(2)} 秒　·　${c.audio?'已配音':'待配音'}</small>
      <p>${esc(c.text)}</p>${action('voice-jump','到原镜头编辑',owner)}</section>`;
    const pref=d.voiceMap[c.name]||{}, actor=d.cast.find(x=>x.name===c.name);
    const speak=qwen?!!(pref.qwenSpeaker||pref.reference):indextts?!!pref.reference:available.includes(pref.voice);
    const warn=[c.at>=lengthOf(r)?'入点超过本镜':'',c.at+c.length+shot.start>seq.at(-1).end+.001?'超出片尾':'',
      c.audioLength>c.length?'录音过长':'',entries.some(x=>x.key!==key && x.at<c.at+c.length-.001 && x.at+x.cue.length>c.at+.001)?'台词时段重叠':''].filter(Boolean).join(' · ');
    return `<section class="dub-cue" data-cue="${key}">
      <div class="dub-pair"><label>角色${plain?`<input list="dub-names" data-part="name" maxlength="30" value="${esc(c.name)}">`:
        `<select data-part="name">${options(names,c.name)}</select>`}</label>
      <label>表演方式<select data-part="kind">${options(['对白','内心','旁白'],c.kind)}</select></label></div>
      <textarea data-part="text" rows="2" aria-label="角色台词" placeholder="输入这一句台词…" maxlength="1000">${esc(c.text)}</textarea>
      ${c.delivery?`<small>${esc(c.delivery)}</small>`:''}
      <div class="dub-times">
        <label>入点（秒）<input type="number" data-part="at" min="0" max="${lengthOf(r)-.1}" step=".1" value="${Number(c.at)}"></label>
        <label>时长（秒）<input type="number" data-part="length" min=".1" max="120" step=".1" value="${Number(c.length)}"></label>
        ${cloud?`<label>情绪<select data-part="emotion">${options(emotions,c.emotion||'自然')}</select></label>
        <label>强度<select data-part="intensity" ${c.emotion&&c.emotion!=='自然'?'':'disabled'}>${[25,45,55,70,85,100].map(n=>`<option value="${n}" ${n===Number(c.intensity||55)?'selected':''}>${n}%</option>`).join('')}</select></label>`:''}
      </div>
      ${warn?`<small class="ep-warn">${esc(warn)}</small>`:''}
      ${qwen?`<div class="ep-voices">${qwenCard(actor,c.name,pref)}</div>`:indextts?`<div class="ep-voices">${referenceCard(actor,c.name,pref)}</div>`:
        `<div class="dub-pair"><label>Mac 音色<select data-voice="${esc(c.name)}">${options(['',...available],pref.voice||'')}</select></label>
          <label>语速<input data-rate="${esc(c.name)}" type="number" min="100" max="320" value="${Number(pref.rate)||195}"></label></div>`}
      <div class="d-actions">
        ${speak?action('speak',c.audio||c.audition?'重新生成试听':'生成试听',key,'primary'):''}
        <label class="d-file">导入录音<input type="file" accept="audio/*" data-clip></label>
        ${action('split-cue','拆句',key)+action('remove-cue','移除台词',key)}</div>
      ${audition(c,key)}
      ${c.audio?`<div class="dub-used">${innerArt(d,c)}<small class="ok">已采用　${esc(c.audioSource||c.name)} · ${Number(c.audioLength)} 秒</small>
        ${play(c.audio,c.name+'已采用')}<div class="d-actions">${wavLink(c.audio,c.name+'-'+key)}${action('unlink-clip','清除录音',key)}</div></div>`:''}
    </section>`;
  }).join('');
  return `<div class="d-top">${icon('Waveform')}<strong>镜头配音</strong>
    <span id="d-notice" role="status"></span><button data-do="close" aria-label="返回画布">${icon('X')}</button></div>
    <div class="dub-scroll" data-scroll="voice">
    <div class="dub-nav">${index?action('voice-jump','‹',index-1):''}
      <select aria-label="切换镜头" data-voice-jump>${seq.map(({row,start},i)=>{
        const cues=shotVoices(rows,row), x=cues[0];
        return `<option value="${i}" ${i===index?'selected':''}>${number(i+1)}　${clock(start)}　${x?(cues.every(t=>t.cue.audio)?'✓ ':'')+esc(x.cue.name)+(x.incoming?' · 承接':''):'无台词'}</option>`;
      }).join('')}</select>${index+1<rows.length?action('voice-jump','›',index+1):''}</div>
    <div class="dub-nav"><span>${clock(shot.start)} – ${clock(shot.end)} · ${lengthOf(r)} 秒</span>
      <select aria-label="配音引擎" data-voice-engine><option value="qwen3tts" ${qwen?'selected':''}>Qwen3-TTS · Colab</option><option value="indextts2" ${indextts?'selected':''}>IndexTTS2 · Colab</option><option value="mac" ${cloud?'':'selected'}>Mac 内置</option></select></div>
    <datalist id="dub-names">${options(names,'')}</datalist>
    ${content||'<div class="dub-empty">本镜没有台词，保留无对白画面或添加一句。</div>'}
    ${cloud&&active.length?`<small>${online?'生成试听时将本句发送到当前 Colab。':'生成前请连接 Colab。'}${qwen?'可选 Qwen3-TTS 内置预设音色或上传 2–15 秒单人干声克隆。':'同角色共用参考音，请使用有权使用的 2–15 秒单人干声。'}</small>`:''}
    <div class="d-actions">${action('add-cue','＋ 添加台词')+(!plain?action('voice-track','全剧对白时间轴'):'')}</div>
    </div>
    <div class="dub-out"><div data-dub-result></div>
      <div class="d-actions">${ready?action('preview-dub','试听本镜','','ok'):''}
      ${ready&&video?action('preview-dub','合成配音视频','video','primary'):''}
      <small>${ready?(video?'合成时用配音替换原声，保留原片。':'视频完成后可合成配音版。'):entries.length?'采用所有台词的录音后可试听本镜。':'项目内自动保存'}</small></div></div>`;
}
