import {a100HD,suiteModels,suiteMethod} from './colab.js';
import { direct, lengthOf, tailIndex, trimOf, shotVoices } from './director.js';
// Keep project data serializable. Never put an access token or a binary in the board.
export const styles = [
  ['半写实国漫', '精致的半写实国漫 CG，清晰发丝，柔和轮廓光，电影景深，克制的冷暖对比'],
  ['电影写实', '电影剧照，自然肤质，真实镜头透视，柔和环境光，细腻颗粒'],
  ['平涂动画', '手绘二维动画，干净线稿，赛璐珞色块，层次清晰的光影'],
  ['自定义', ''],
  ['柔光 3D 漫剧', '当代校园恋爱短剧，精致的半写实三维国漫，乙女游戏电影过场质感。清透冷白肤色，眼尾和鼻尖微粉，精细的上下睫毛，虹膜有小而清晰的眼神光，柔润唇色，分束发丝有细而柔和的轮廓高光。低饱和暖棕环境与冷灰阴影，柔和侧逆光，暗部保留细节，浅景深虚化背景。人物身份、发色、服装与校园环境保持原设定。'],
];
export const id = () => crypto.randomUUID();
const random = () => crypto.getRandomValues(new Uint32Array(1))[0];
export const profile = (name = '') => ({id:id(), name, description:'', wardrobe:'', seed:random(), takes:[], ref:''});
export const shot = () => ({id:id(), scene:'', cast:[], frame:'中景', move:'固定镜头', action:'', end:'',
  speaker:'', line:'', seconds:5, seed:random(), takes:[], ref:'', endRef:'', audio:'', audioLength:0, dub:false});
export const empty = () => ({cast:[], places:[], shots:[], script:'', style:styles[0][1], preset:styles[0][0],
  model:'klein4', video:'auto', portrait:false, loras:[], lora:'', strength:0.7, strict:true});

// Common Chinese scene headings, dialogue blocks, directions and prose paragraphs.
// Parsing is pure, so previewing or dismissing an import can't mutate the project.
export function parse(script, state, sheet) {
  const timed=direct(script,state,{profile,shot},sheet);
  if (timed) return timed;
  const cast = state.cast.map(c => ({...c})), places = state.places.map(p => ({...p}));
  const shots = [];
  function find(list, name) {
    let item = list.find(x => x.name === name);
    if (!item) { item = profile(name); list.push(item); }
    return item;
  }
  let scene = '';
  for (let line of script.split(/\r?\n/)) {
    line = line.trim().replace(/^[#*]+\s*/, '');
    if (!line) continue;
    const place = line.match(/^(?:场景|地点|第[一二三四五六七八九十百\d]+场|场次\s*\d+|内景|外景|INT\.|EXT\.|\d+[-－]\d+)\s*[:：.、\s-]*([^：:]{1,60})$/i)
      || line.match(/^【([^】]{1,60})】$/);
    if (place) { scene = find(places, place[1].trim()).id; continue; }
    const people = line.match(/^(?:角色|人物|出场)[:：]\s*(.+)/);
    if (people) {
      for (const name of people[1].split(/[，、,\s]+/).filter(Boolean)) find(cast,name);
      continue;
    }
    line = line.replace(/^(?:镜头\s*\d*|画面|动作|分镜\s*\d*|特写|对白)\s*[:：.、]\s*|^[△▲]\s*/, '');
    const dialogue = line.match(/^([^：:，。！？“”【】（）()\s]{1,16})\s*(?:[（(]([^）)]*)[）)])?\s*[:：]\s*(.+)/);
    const speaker = dialogue && !/^(旁白|画外音|OS|VO|内心|音效)$/i.test(dialogue[1]) ? find(cast, dialogue[1]) : null;
    const body = dialogue ? dialogue[3] : line;
    const pieces = body.match(/[^。！？!?\n]+[。！？!?]*[”」]?/g) || [body];
    const beats = [];
    for (let text of pieces) {
      const limit = dialogue ? 38 : 80;
      while (text.length > limit) {
        const at = Math.max(text.lastIndexOf('，',limit),text.lastIndexOf('、',limit));
        const split = at > limit/2 ? at+1 : limit;
        beats.push(text.slice(0,split));
        text = text.slice(split);
      }
      if (dialogue && beats.length && beats.at(-1).length+text.length <= 30) beats[beats.length-1] += text;
      else if (text.trim()) beats.push(text.trim());
    }
    for (const text of beats) {
      const row = shot();
      Object.assign(row, {scene, speaker:speaker?.id || '', line:dialogue ? text : '',
        action:speaker ? speaker.name + (dialogue[2] ? '，'+dialogue[2] : '，自然开口说话') :
          dialogue ? dialogue[1] + '，延续当前场景' : text,
        move:/走|追|跑|穿过/.test(text) && !dialogue ? '平稳跟拍' : '固定镜头',
        frame:speaker ? '近景' : /全景|远景|街道|天空/.test(text) ? '全景' : /特写|眼神|手指/.test(text) ? '特写' : '中景',
        seconds:dialogue ? Math.min(15,Math.max(5,Math.ceil(text.length/4))) : 5});
      shots.push(row);
    }
  }
  for (const row of shots) {
    row.cast = cast.filter(c => c.name && (row.speaker === c.id || row.action.includes(c.name))).map(c=>c.id);
  }
  if (!shots.length || shots.length > 300) throw Error('请粘贴含动作或对白的剧本，每次可拆 1–300 镜');
  return {shots, cast, places};
}

export function refs(state, row) {
  const cast = row.cast.map(k=>state.cast.find(c=>c.id===k)).filter(Boolean);
  const place = state.places.find(p=>p.id===row.scene);
  const people = cast.filter(x=>x.ref);
  const pack=people.length>2 || (people.length===2 && !!place?.ref);
  return {cast, place, people, pack, images:[...people, ...(place?.ref ? [place] : [])]};
}

// Keep the exact words on the timeline. The silent video pass only needs acting cues.
function motionTiming(state,row) {
  const onScreen = (state.cast||[]).filter(p=>row.cast?.includes(p.id)).map(p=>p.name);
  const speech=state.shots ? shotVoices(state.shots,row).filter(x=>x.cue.text?.trim()) : [];
  if(speech.length && !row.dub) {
    const beats=(row.timing||'').replace(/  (对白|旁白|内心) · [^「\n]+「[^」]*」/g,'');
    const acting=speech.map(({cue:c,at,incoming})=>{
      const a=Math.max(0,at), b=Math.min(lengthOf(row),at+Math.min(c.length,c.audioLength||c.length));
      if(b<=a) return '';
      const range=a+'–'+(+b.toFixed(2))+'秒 ';
      if(c.kind!=='对白')return range+'内心活动，嘴唇保持闭合，以眼神和呼吸表演';
      if(onScreen.length && !onScreen.includes(c.name))return range+'画外有人说话，画内人物只做倾听反应，嘴唇不动';
      return range+c.name+(incoming?'接着说话':'自然开口说话')+'，嘴唇随普通话节奏轻动，其他人不说话';
    });
    return [beats,...acting,'其余时间嘴唇自然闭合'].filter(Boolean).join('\n');
  }
  return (row.timing||'').replace(/  (对白|旁白|内心) · ([^「\n]+)「[^」]*」/g,
    (_,type,name)=>type!=='对白'?'，保持神态，嘴唇不动':
      onScreen.length&&!onScreen.includes(name)?'，声音来自画外，画内角色不说话':'，'+name+'自然开口说话，嘴唇微动');
}

function endSupported(state, row, remote) {
  if (!row.endRef || row.dub) return false;
  const {model, mode} = motionRoute(state, row, remote);
  return mode === 'fl2va' && !model.startsWith('union-') && state.videoApi?.provider !== 'videos';
}

export function continuationPrompt(state, row, hasEnd = endSupported(state, row)) {
  if(row.realTime && !row.dub && row.motionModel?.startsWith('ltx25-')) return liveAction(state,row,true,hasEnd);
  const style=(state.style||'').replace(/。+$/,'');
  return [style,'从输入首帧无缝继续同一动作，保持位置、视线、衣着、道具与光线，不切机位',
    row.frame,row.move,row.action,'前 '+lengthOf(row)+' 秒完成动作，'+(hasEnd?'平滑过渡并收束至目标尾帧画面，':'之后自然保持，')+'内心与旁白不张嘴',
    motionTiming(state,row),row.end && '最后'+row.end,'画面干净，无文字，无字幕，无音乐'].filter(Boolean).join('。');
}

function liveAction(state,row,tail,hasEnd=false) {
  const brief=tail
    ?(hasEnd?'从上一镜尾帧接着动，视线和惯性连续，在 '+lengthOf(row)+' 秒内平滑过渡并收束至目标尾帧画面':'从上一镜尾帧接着动，视线和惯性连续')
    :(hasEnd?'从首帧姿态起势，保持人物外貌、服装与场景空间连贯，在 '+lengthOf(row)+' 秒内自然过渡并对齐目标尾帧画面':'从首帧姿态立即起势，人物外貌和服装与原画一致');
  return [brief,'正常生活速度，单一连续镜头',row.frame,row.move,row.action,
    motionTiming(state,row),hasEnd?(row.end?'收在目标尾帧（'+row.end+'）':'对齐目标尾帧构图'):(row.end&&'收在'+row.end),'保留自然重心变化和惯性，画面干净，不加字幕'].filter(Boolean).join('。');
}

export function frameInputs(state,row) {
  return row.lookSource && row.lookGuide ? [row.lookSource,row.lookGuide] : refs(state,row).images.map(c=>c.ref);
}

export function framePrompt(state, row) {
  if(row.join==='tail') return continuationPrompt(state,row);
  if(row.lookSource && row.lookGuide && row.lookDirection?.trim())
    return [row.lookDirection.trim(),state.style].filter(Boolean).join('\n');
  if(row.lookSource && row.lookGuide) return [
    '以图 1 为唯一分镜底图，严格保留图 1 的人物身份和人数、表情动作、衣服、道具、构图和背景空间。只迁移图 2 的三维渲染质感、面部光影和调色，不复制图 2 的人物、服装、物品、背景和文字。',
    state.style, row.frame, row.still||row.action, '单幅无字电影镜头，画面边缘干净，无标志或字幕'
  ].filter(Boolean).join('。');
  const {cast, place, images, pack, people} = refs(state, row);
  return [state.style, '一幅完整的电影分镜，单画面，不含字幕、水印、文字或分格',
    ...(pack?['参考图 1 是多人物定妆排列，按从左到右顺序分别为 '+people.map(x=>x.name).join('、')+'。只参考各自长相衣着，避免复制拼图、灰底和边框，保持人物独立，按此顺序站位',place?.ref&&'参考图 2 对应'+place.name+'，保持场景透视、照明和空间布局']:
      images.map((x,i)=>'参考图 '+(i+1)+' 对应'+x.name+(x===place ? '，保持空间和主光方向' : '，保持脸型、五官、发型与衣着'))),
    ...cast.map((c,i)=>[c.name,cast.length===2 ? (i?'画面右侧':'画面左侧') : '',c.description,c.wardrobe].filter(Boolean).join('，')),
    place && [place.name,place.description,place.wardrobe].filter(Boolean).join('，'),
    row.frame, row.still||row.action].filter(Boolean).join('。\n');
}

export const activeStyle = state => {
  const lora = state.loras.find(x=>x.id===state.lora);
  return lora ? {id:lora.id,model:lora.model,strength:state.strength} : undefined;
};

export function imagePlan(state, row, kind) {
  const isShot = kind==='shots', person = kind==='cast';
  if(isShot && row.join==='tail')throw Error('续拍镜头会自动提取上镜尾帧，无需单独生图');
  const {cast, images, pack, people, place} = isShot ? refs(state,row) : {cast:[],images:row.ref?[row]:[]};
  const prompt = isShot ? framePrompt(state,row) :
    [state.style, person ? '单人角色定妆照，正面略侧，五官清晰，干净背景，完整上半身' :
      '场景设定图，空镜，全景，清晰交代布局、光线与道具位置',
      row.ref && '保持参考图 1 的主体特征',row.name,row.description,row.wardrobe,'画面不含文字和水印'].filter(Boolean).join('。');
  if (!(isShot ? row.action : row.name).trim()) throw Error(isShot?'请填写分镜画面':'请填写名称');
  if (state.strict && cast.some(c=>!c.ref)) throw Error('先确认定妆图 · '+cast.filter(c=>!c.ref).map(c=>c.name).join('、'));
  if (people?.length>8) throw Error('单张人物排位板最多八人，建议拆成正反打');
  if (new Set(images.map(c=>c.ref)).size!==images.length) throw Error('不同主体请使用不同的参考图');
  const style = activeStyle(state);
  if (style && style.model!==state.model) throw Error('请在画风中切换到匹配生图模型的 LoRA');
  const guided=isShot && row.lookSource && row.lookGuide;
  if(guided && row.lookSource===row.lookGuide) throw Error('请为画风参考选择另一张图');
  if ((images.length||guided) && state.model==='qwen21') throw Error('带定妆或场景图的镜头请使用 Klein 4B / 9B');
  return {provider:'colab', model:state.model, shotId:'drama-i-'+row.id, prompt,
    seed:row.seed, ...(guided ? {refs:frameInputs(state,row)} : pack ? {lineup:people.map(c=>c.ref),refs:place?.ref?[place.ref]:[]} : {refs:images.map(c=>c.ref)}), ...(style ? {style}:{}),
    size:person?'1024x1024':state.portrait?'768x1280':'1280x768'};
}

// The workbench and the canvas use the same model/mode/step combinations.
export const motionModels = {
  auto: '自动 · 按显存选择',
  turbo8: 'MiniMax H3 · 首帧 8 步', turbo4: 'MiniMax H3 · 首帧 4 步', pika6: 'MiniMax H3 · 首帧 6 步',
  ref2va: 'MiniMax H3 · 全能参考',
  sulphur3: 'Sulphur-3 W4A8', 'sulphur3-bf16':'Sulphur-3 BF16', 'sulphur3-ref':'Sulphur-3 · 全能参考 BF16',
  ...suiteModels,
};
export function motionRoute(state,row,remote) {
  let id = row.motionModel || state.video || 'auto';
  if (row.dub) return {model:'infinitetalk',method:'talk6',mode:'ref2va'};
  if (id==='auto') {
    const available=remote?.videoModels;
    id=a100HD(remote)?'ltx25-80':
      state.autoFallback==='turbo8'&&(!available||available.includes('h3'))?'turbo8':
      available?.includes('fastomni-80')?'fastomni-80':available?.includes('fastomni-40')?'fastomni-40':
      available || row.join==='tail' ? 'turbo8' : 'fastomni-40';
  }
  if (Object.hasOwn(suiteModels,id)) {
    const ltx=!id.startsWith('fastomni-');
    const method=ltx&&typeof row.twoPass==='boolean'?(row.twoPass?'ltxhd':'ltx8'):suiteMethod(id,remote);
    return {model:id,method,
      mode:id.startsWith('ltx25-')?'fl2va':'ref2va'};
  }
  if (!Object.hasOwn(motionModels,id)) throw Error('未知动作模型，请重新选择');
  const ref=id==='ref2va'||id==='sulphur3-ref';
  const model=id==='sulphur3-ref'?'sulphur3':id.startsWith('sulphur3')?id:'h3';
  return {model,method:ref?'pika6':model==='h3'?id:row.sulphurSteps||'turbo8',mode:ref?'ref2va':'fl2va'};
}

export function videoPlan(state,row,still,remote,{preview=false}={}) {
  const {people}=refs(state,row);
  const {model,method,mode}=motionRoute(state,row,remote);
  const tail=row.join==='tail', control=model.startsWith('union-');
  const ref=mode==='ref2va' && !control && !row.dub;
  const end=row.endRef||'';
  if(!preview && end) {
    if(row.dub) throw Error('口型镜头仅使用单人图，请先取消口型或移除尾帧');
    if(control) throw Error('动作控制不支持同时锁定尾帧，请先移除尾帧');
    if(mode!=='fl2va') throw Error('全能参考模式不按首尾帧过渡，请切换 LTX-2.5 / MiniMax H3 / Sulphur-3 或移除尾帧');
    if(state.videoApi?.provider==='videos') throw Error('当前视频 API 仅支持单首帧，请移除尾帧或更换模型');
  }
  const hasEnd=Boolean(end && !row.dub && !control && mode==='fl2va' && state.videoApi?.provider!=='videos');
  const hd=model.endsWith('-80');
  const size=state.portrait?(hd?'720x1280':'480x864'):(hd?'1280x720':'864x480');
  const plan={shotId:'drama-v-'+row.id,mode,method,videoModel:model,size,
    duration:row.seconds,seed:row.seed,refs:[],clip:control?row.motionClip||null:null,
    audio:row.dub||ref?row.audio||null:null,soundtrack:false,effects:[]};
  if(tail) {
    const prev=state.shots[state.shots.indexOf(row)-1];
    if(!prev || !row.scene || prev.scene!==row.scene)throw Error('上一镜缺失或场景不同，请改为独立取景');
    plan.tail={source:'drama-v-'+prev.id,job:prev.videoJob||null,pick:tailIndex(prev)};
    if (trimOf(row)) plan.tail.entry=Math.round(trimOf(row)*24);
    if(hasEnd) plan.refs.push(end);
  } else if(still) {
    plan.refs.push(still);
    if(hasEnd) plan.refs.push(end);
  } else if(!preview) throw Error('请先确认或生成分镜图');
  if(!preview) {
    if(row.dub&&!row.audio)throw Error('口型镜头需要对白录音');
    if(row.dub&&row.audioLength>row.seconds+.01)throw Error('对白录音长于镜头，请延长镜头');
    if(control&&!plan.clip)throw Error('LTX 动作控制需要上传单人动作视频');
    if(remote?.videoModels&&!remote.videoModels.includes(model))throw Error('当前 Colab 未提供该模型，请检查显存和模型配置');
  }
  if(tail) {
    plan.prompt=[ref&&'使用参考图 1 作为上一镜的最后画面',row.dub&&'保持同一人，按录音自然说话',
      continuationPrompt(state,row,hasEnd)].filter(Boolean).join('。');
  } else if(row.realTime && mode==='fl2va' && model.startsWith('ltx25-')) {
    plan.prompt=liveAction(state,row,false,hasEnd);
  } else if(mode==='fl2va' || control) {
    const style=(state.style||'').replace(/。+$/,'');
    plan.prompt=[style,hasEnd?'以首帧起始、以目标尾帧收束，保持角色面貌、服装与场景空间连贯，在 '+lengthOf(row)+' 秒内自然过渡至尾帧画面':'保持首帧的角色面貌、位置、服装和布景，单一连续镜头',row.frame,row.move,row.action,
      hasEnd?'前 '+lengthOf(row)+' 秒完成动作与过渡，末尾对齐尾帧构图，内心与旁白不张嘴':'前 '+lengthOf(row)+' 秒完成动作，之后自然保持，内心与旁白不张嘴',motionTiming(state,row),row.end&&'最后'+row.end,
      !row.cues?.length && row.line && '角色自然开口说话','画面干净，无文字，无字幕，无音乐'].filter(Boolean).join('。');
  } else {
    if(ref) for(const c of people) if(!plan.refs.includes(c.ref)&&plan.refs.length<3)plan.refs.push(c.ref);
    const speaker=state.cast.find(c=>c.id===row.speaker);
    plan.prompt=[row.dub?'单人讲话，保持脸型和身份，口型自然':'以 <Picture 1> 的构图、站位与光线为准',
      ...plan.refs.slice(1).map((k,i)=>'<Picture '+(i+2)+'> 保持'+people.find(c=>c.ref===k).name+'的外观'),
      state.style,row.frame,row.move,row.action,row.keep&&'剪辑取前 '+lengthOf(row)+' 秒，动作完成后自然保持，内心和旁白不张嘴',
      motionTiming(state,row),row.end&&'最后'+row.end,
      !row.cues?.length&&row.line&&(speaker?.name||'角色')+'自然开口说话','不含文字和字幕'].filter(Boolean).join('。');
  }
  return plan;
}
