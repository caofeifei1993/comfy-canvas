import {empty, parse, profile, refs, videoPlan, framePrompt} from './drama-plan.js';
import {clock,timeline,voices,lengthOf,trimOf,cutEnd} from './director.js';

export const scriptsIn = files => [...files].filter(f=>/\.md$/i.test(f.name)&&/剧本|screenplay|script/i.test(f.name)).sort((a,b)=>a.name.localeCompare(b.name));
const clean=s=>s.replace(/[*`]/g,'').trim();
export function readFiles(files) {
  const docs=[], images=new Map();
  for (const f of files) {
    if (/\.md$/i.test(f.name) && /导演|人物|场景|风格/.test(f.name)) docs.push(f);
    const m=f.name.normalize('NFC').match(/^([CS]\d{2,3})[_-](.+?)\.(png|jpe?g|webp)$/i);
    if(!m)continue;
    if(f.size>25*1024*1024) throw Error(f.name+' 超过 25 MiB');
    const code=m[1].toUpperCase();
    if(!images.has(code)) images.set(code,{name:m[2].split(/[_-]/)[0]});
    const item=images.get(code);
    const key=/三视图|设定板|sheet/i.test(m[2])?'sheet':'ref';
    if(item[key]) throw Error(code+' 有重复的'+(key==='sheet'?'设定板':'立绘或场景图')+'，请按编号区分');
    item[key]=f;
  }
  return {docs,images};
}
async function documentText(f) {
  if(f.size>1024*1024) throw Error('文档超过 1 MiB，请分集选择');
  return (await f.text()).normalize('NFC');
}
export async function planFolder(files,scriptFile,sheet) {
  if(!scriptFile) throw Error('请选择含「剧本」Markdown 的项目文件夹');
  const {docs,images}=readFiles(files);
  const script=await documentText(scriptFile);
  if(script.length>60000) throw Error('剧本超过 6 万字，请分集导入');
  const drama={...empty(),script,document:scriptFile.name,sourceNotes:[],voiceMap:{}};
  const tables=new Map();
  for (const doc of docs) {
    const text=await documentText(doc);
    if (text.length<100000 && drama.sourceNotes.length<10) drama.sourceNotes.push({name:doc.name,text});
    for(const raw of text.split('\n')){
      const cells=raw.split('|').slice(1,-1).map(clean);
      if(/^[CS]\d{2,3}$/.test(cells[0]) && cells.length>=3) tables.set(cells[0],cells);
    }
  }
  const codes=[...new Set([...images.keys(),...tables.keys()])].sort();
  if(codes.length>200)throw Error('单集角色和场景总数上限 200');
  for(const code of codes) {
    const row=tables.get(code)||[], item=images.get(code);
    const actor=code.startsWith('C');
    const p=Object.assign(profile(row[1]||item?.name||code),{code,
      description:(actor?row[2]:row[4])?.slice(0,500)||'',wardrobe:(actor?row[5]:row[2])?.slice(0,500)||''});
    (actor?drama.cast:drama.places).push(p);
  }
  drama.portrait=/9\s*[:：]\s*16\s*竖|竖屏/.test(script.slice(0,500));
  Object.assign(drama,parse(script,drama,sheet));
  for (const name of new Set(voices(drama.shots).map(x=>x.cue.name))) {
    const role=drama.cast.find(c=>c.name===name);
    const options=/女|闺蜜|舍长/.test(role?.description)?['Tingting','Flo','Shelley','Sandy','Meijia']:['Eddy','Reed','Rocko','Grandpa'];
    const used=Object.values(drama.voiceMap).map(p=>p.voice);
    const voice=name==='旁白'?'Meijia':options.find(v=>!used.includes(v))||'';
    if(!['__proto__','constructor','prototype'].includes(name))drama.voiceMap[name]={voice,rate:195};
  }
  const title=script.match(/^#\s*(.+)$/m)?.[1]||scriptFile.name.replace(/\.md$/i,'');
  return {images,drama,title:clean(title).replace(/剧本[：:]/,' · ').replace(/\s+/g,' ').slice(0,70)};
}

export function mirror(board, jobs={}, remote) {
  const d=board.drama;
  const updates=[];
  for(const {row:r,start,end} of timeline(d.shots)) {
    const s=board.shots.find(x=>x.studioId===r.id);
    if(!s) continue;
    const m=board.materials.find(x=>x.id===s.materialId);
    const {people,place}=refs(d,r);
    const keys=[place?.ref,...people.map(x=>x.ref)].filter(Boolean);
    const index=d.shots.indexOf(r);
    const parent=index>0?d.shots[index-1]:null;
    const source=parent && board.shots.find(x=>x.studioId===parent.id);
    const tail=!!(r.join==='tail' && source && r.scene && parent.scene===r.scene);
    const plan=videoPlan(d,tail?r:{...r,join:'cut'},r.ref,remote,{preview:true});
    const first=!!r.ref&&!tail&&plan.mode==='fl2va';
    const pending=!tail&&!r.ref;
    const nextRefs=pending?keys.slice(0,3):plan.refs;
    const hasEnd=!r.dub&&plan.mode==='fl2va'&&!!r.endRef;
    const prompt=(pending?[framePrompt(d,r),r.timing].filter(Boolean).join('\n'):plan.prompt).slice(0,6000);
    const media=JSON.stringify(nextRefs),prev=JSON.stringify(m?.refs);
    const label=clock(start)+' – '+clock(end)+'　成片 '+lengthOf(r)+' 秒'+(trimOf(r)?'（取 '+trimOf(r)+'–'+cutEnd(r)+' 秒）':'')+'　'+(tail?'接上镜第 '+(plan.tail.pick+1)+' 帧'+(hasEnd?' → 尾帧':''):(place?.name||'未选场景')+(hasEnd?' · 首尾帧':''));
    const job=r.videoJob||null;
    const follow=m && (!m.studioRefs||m.studioRefs===prev) && m.studioRow===r.id;
    const write=s.studioPrompt===undefined||s.prompt===s.studioPrompt;
    const repoint=tail && (s.frameLink?.source!==source.id || s.frameLink?.pick!==plan.tail.pick);
    const profile=[plan.videoModel,plan.mode,plan.method,plan.size].join('/');
    const duration=s.videoApi?s.duration:r.seconds;
    const mediaChanged=follow&&(prev!==media||m.studioClip!==(plan.clip||'')||m.studioAudio!==(plan.audio||''));
    const changed=repoint || !!s.studioFirst!==first || !!s.studioTail!==tail || !!s.studioPending!==pending ||
      s.studioProfile!==profile || (write&&s.prompt!==prompt) || mediaChanged || s.studioLabel!==label ||
      s.studioJob!==job||s.studioImage!==r.imageJob||s.duration!==duration||s.seed!==r.seed;
    if (!changed) continue;
    if(write) s.prompt=s.studioPrompt=prompt;
    if(follow) {
      if(!m.clip||m.clip===m.studioClip) Object.assign(m,{clip:plan.clip,clipDuration:plan.clip?r.motionDuration:undefined,clipHasAudio:false,soundtrack:false});
      if(!m.audio||m.audio===m.studioAudio)m.audio=plan.audio;
      Object.assign(m,{refs:nextRefs,studioRefs:media,frame:0,studioClip:plan.clip||'',studioAudio:plan.audio||''});
    }
    if(!s.job||s.job===s.studioJob) s.job=job;
    if(repoint)s.frameLink={source:source.id,pick:plan.tail.pick};
    if(!tail&&s.studioTail)delete s.frameLink;
    if(!s.videoApi&&s.studioProfile!==profile) {
      Object.assign(s,{mode:plan.mode,videoModel:plan.videoModel,method:plan.method,size:plan.size});
      if(follow)m.mode=plan.mode;
    }
    Object.assign(s,{studioJob:job,studioImage:r.imageJob,studioLabel:label,seed:r.seed,duration,
      studioFirst:first,studioTail:tail,studioPending:pending,studioProfile:profile});

    updates.push(s);
  }
  return updates;
}
export function pullFromCanvas(board,m) {
  const d=board?.drama;
  if(!d || !m?.studioRow || m.mode==='ref2va') return false;
  const r=d.shots?.find(x=>x.id===m.studioRow);
  const s=board.shots?.find(x=>x.studioId===m.studioRow);
  if(!r || !s || s.studioPending || s.mode==='ref2va') return false;
  const list=m.refs||[];
  if(r.join==='tail') {
    const endRef=list[0]||'';
    if((r.endRef||'')===endRef) return false;
    r.endRef=endRef;
    return true;
  }
  const ref=list[0]||'', endRef=list[1]||'';
  if((r.ref||'')===ref && (r.endRef||'')===endRef) return false;
  r.ref=ref;
  r.endRef=endRef;
  if(ref && !r.takes?.includes(ref)) r.takes=[ref,...(r.takes||[])].slice(0,12);
  return true;
}
export function episodeBoard(title,drama) {
  const count=drama.shots.length;
  const board={title,drama,shots:[],materials:[],upscalers:[],serial:count,materialSerial:count,upscaleSerial:0};
  drama.shots.forEach((r,i)=>{
    const y=i*710,index=i+1;
    const id=crypto.randomUUID();
    board.materials.push({id,index,studioRow:r.id,pos:{x:0,y:y+7},mode:'ref2va',refs:[],frame:0});
    board.shots.push({id:'drama-v-'+r.id,index,studioId:r.id,materialId:id,pos:{gen:{x:470,y},result:{x:1000,y:y+5}},
      mode:'ref2va',videoModel:'fastomni-40',method:'omni8',upscale:'off',effects:[],job:null,prompt:''});
  });
  mirror(board);
  return board;
}
export async function importEpisode(plan,post,progress=()=>{}) {
  const {drama,images,title}=plan;
  const p=await post('/api/projects',{name:title});
  const route='/api/projects/'+p.id;
  try {
    for(const x of [...drama.cast,...drama.places]){
      const pair=images.get(x.code);
      for (const key of ['ref','sheet']) if(pair?.[key]) {
        progress('导入 '+pair[key].name);
        x[key]=(await post('/p/'+p.id+'/api/assets',pair[key])).id;
      }
      x.takes=[...new Set([x.ref,x.sheet].filter(Boolean))];
      if(!x.ref&&x.sheet)x.ref=x.sheet;
    }
    const board=episodeBoard(p.name,drama);
    return await post(route+'/save',{board,revision:p.revision,write:crypto.randomUUID()});
  } catch(err) {
    // Optimistic revision protects already-saved projects on a lost response.
    try { await post(route+'/delete',{revision:p.revision}); } catch {}
    throw err;
  }
}
