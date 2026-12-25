// Timecodes are edit time. A short insert can be cut out of a longer model take.
export const lengthOf = s => s.keep || s.seconds;
export const trimOf = s => Number.isFinite(s.trim) ? s.trim : 0;
export const cutEnd = s => trimOf(s)+lengthOf(s);
export const tailIndex = s => Math.round(cutEnd(s)*24)-1;
export function clock(t) {
  const n=Math.round(t*10);
  return [Math.floor(n/600), Math.floor(n/10)%60].map(x=>String(x).padStart(2,'0')).join(':')+(n%10?'.'+n%10:'');
}
export const countWords = text => (text.match(/[\p{L}\d]/gu)||[]).length;
export function timeline(shots) {
  let at=0;
  return shots.map(row=>{
    const start=at;
    at+=lengthOf(row);
    return {row,start,end:at};
  });
}
export function voices(shots) {
  return timeline(shots).flatMap(({row,start})=>(row.cues || []).map(cue=>({
    row,cue,start:start+cue.at,end:start+cue.at+cue.length,
  }))).sort((a,b)=>a.start-b.start);
}
// A line belongs to one shot, but can occupy the following shots as well.
export function shotVoices(rows, row) {
  const i=rows.findIndex(r=>r===row || (r.id && r.id===row.id));
  if(i<0)return [];
  const end=lengthOf(row), result=[];
  let offset=0;
  for(let j=i;j>=0 && offset>-135;j--) {
    const owner=rows[j];
    (owner.cues||[]).forEach((cue,k)=>{
      const at=+(offset+cue.at).toFixed(3);
      if(j===i || (at<end && at+cue.length>.0001))
        result.push({cue,at,owner:j,key:j+'-'+k,incoming:j!==i});
    });
    if(j)offset-=lengthOf(rows[j-1]);
  }
  return result.sort((a,b)=>a.at-b.at);
}
const lines = text => text.replace(/\r/g,'').split('\n');
const clean = s=>s.replace(/[*`#]/g,'').replace(/^\s*[-+]\s+/,'').trim();
const seconds = (m,s)=>Number(m)*60+Number(s);
const tc = /^(\d{1,3}):([0-5]\d)\s*[–—~至-]\s*(\d{1,3}):([0-5]\d)(.*)$/;
export function timedBlocks(text) {
  const out=[];
  for(const raw of lines(text)) {
    const line=clean(raw), m=line.match(tc);
    if (m) {
      const start=seconds(m[1],m[2]), end=seconds(m[3],m[4]);
      if(end<=start || start!==(out.at(-1)?.end||0)) throw Error('请检查时间码是否连续，起点应为 '+clock(out.at(-1)?.end||0));
      if(end>3600) throw Error('单次可拆一小时以内的剧本');
      out.push({start,end,head:m[5],body:[]});
    } else if (out.length && line && line!=='---' && !raw.startsWith('#')) out.at(-1).body.push(line);
  }
  return out;
}
export function dialogue(body,names) {
  const result=[];
  for (const line of body) {
    if (/^(音效|配乐|字卡|画面字卡|片尾字卡|本集全部有声文本)/.test(line)) continue;
    const explicit=line.match(/^([^\s，。！？“”：:（）()]{1,14})(?:[（(]([^）)]*)[）)])?[：:](.+)$/);
    if (explicit&&!/^(画面|动作|主观|支点|分镜|闪回|特写|切回|场景)/.test(explicit[1])) {
      const [,name,note='',text]=explicit;
      result.push({name,note,kind:/旁白|画外音|VO/.test(name)?'旁白':/OS|内心/i.test(note+name)?'内心':'对白',
        text:text.trim().replace(/^“|”$/g,'')});
      continue;
    }
    let from=0;
    // Dialogue can follow an acting cue directly, without a colon.
    for (const m of line.matchAll(/(?:[：:]|(?:扬眉|笑道|问道|说道|嘀咕|低语|喊道|回嘴|探头))\s*“([^”]+)”/g)) {
      const lead=line.slice(from,m.index);
      const who=[...names,'老师'].filter(Boolean).sort((a,b)=>lead.lastIndexOf(b)-lead.lastIndexOf(a))[0];
      result.push({name:lead.includes(who)?who:'待指定',note:'',kind:'对白',text:m[1]});
      from=m.index+m[0].length;
    }
  }
  return result;
}
export function directions(r,custom) {
  const beats=custom || r.action.split(/[，；。！、]|→/).map(x=>x.trim()).filter(Boolean);
  const len=lengthOf(r);
  const cues=r.cues||[];
  return Array.from({length:len},(_,i)=>{
    const idx=Math.floor(i*beats.length/len);
    const next=Math.max(idx+1,Math.floor((i+1)*beats.length/len));
    const action=beats.slice(idx,next).join('，')||r.action;
    const prev=i>0 && idx===Math.floor((i-1)*beats.length/len);
    const moment=i===0?r.frame+'，'+r.move+'，':prev?(i===len-1?'停在':'延续'):'';
    const cue=cues.filter(c=>Math.floor(c.at)===i).map(c=>c.kind+' · '+c.name+'「'+c.text+'」');
    return [i+'–'+(i+1)+'秒  '+moment+action,...cue].join('  ');
  }).join('\n');
}
export function placeCues(rows,speech,offsets) {
  const list=timeline(rows), span=list.at(-1).end;
  const weights=speech.map(c=>Math.max(4,countWords(c.text)));
  const sum=weights.reduce((a,b)=>a+b,0);
  let cursor=0;
  for (let i=0;i<speech.length;i++) {
    const c=speech[i], start=offsets?.[i]?.[0]??cursor;
    const end=offsets?.[i]?.[1]??Math.min(span,+(cursor+span*weights[i]/sum).toFixed(1));
    const slot=list.find(x=>x.start<=start && start<x.end);
    if (!slot || end<=start || end>span) throw Error('对白时间超出段落，请核对 '+c.text.slice(0,10));
    const r=slot.row;
    r.cues.push({...c,at:+(start-slot.start).toFixed(1),length:+(end-start).toFixed(1)});
    r.line=r.cues.map(t=>t.text).join('\n');
    if(c.kind==='对白' && !r.speaker) r.speaker=c.person||'';
    cursor=end;
  }
}
// The optional shot sheet contains data only. Never execute or interpolate folder contents.
export function direct(script,state,builders,sheet) {
  const blocks=timedBlocks(script);
  if(!blocks.length) return null;
  const {shot,profile}=builders;
  const cast=state.cast.map(c=>({...c})), places=state.places.map(p=>({...p})), shots=[];
  const slot=(list,name,code)=>{
    let item=list.find(x=>code?x.code===code:x.name===name);
    if(!item) {item={...profile(name),code};list.push(item);}
    return item;
  };
  for (const b of blocks) for(const raw of b.body) {
    const name=raw.match(/^([^：:，。？！【】（）()\s]{1,12})(?:（[^）]*）)?：“/)?.[1];
    if(name && !/旁白|特写|镜头|音效|画面|画外音/.test(name) && !cast.some(c=>c.name===name))slot(cast,name);
  }
  if(sheet && (!Array.isArray(sheet)||sheet.length!==blocks.length)) throw Error('导演表与剧本段落数量不符');
  for (const [idx,b] of blocks.entries()) {
    const spec=sheet?.[idx], span=b.end-b.start;
    const speech=dialogue(b.body,cast.map(c=>c.name));
    const story=b.body.filter(x=>!/^(音效|旁白|片尾|画面字卡|本集全部|---)/.test(x))
      .map(x=>x.replace(/^[^：]{0,25}：/,'').replace(/“[^”]*”/g,'').trim()).filter(Boolean).join('。');
    const code=b.head.match(/\bS\d{2,3}\b/i)?.[0].toUpperCase();
    const label=clean(b.head.split(/[｜|]/)[1]||'').replace(/^S\d+\s*/,'');
    const count=Math.max(1,Math.round(span/4));
    const actions=story.split(/[。；！]/).filter(x=>x.trim());
    const parts=spec?.cuts||Array.from({length:count},(_,i)=>{
      const slice=a=>Math.floor(a*span/count);
      const a=Math.floor(i*actions.length/count), z=Math.floor((i+1)*actions.length/count);
      const desc=actions.slice(a,Math.max(a+1,z)).join('。')||label||'人物对话';
      const who=cast.filter(c=>c.name && desc.includes(c.name));
      const speaker=speech[Math.floor(speech.length*i/count)];
      if(!who.length && speaker?.kind==='对白') {
        const c=cast.find(c=>c.name===speaker.name);
        if(c) who.push(c);
      }
      return {keep:slice(i+1)-slice(i),scene:code,cast:who.map(c=>c.code||c.id),action:desc,
        frame:/特写|指尖|眼神/.test(desc)?'特写':i===0?'中景':'近景',
        move:/跑|走|冲进/.test(desc)?'平稳跟拍':i%2?'缓慢推近':'固定镜头'};
    });
    const rows=parts.map((p,k)=>{
      if(!Number.isInteger(p.keep)||p.keep<1||p.keep>15||typeof p.action!=='string'||!p.action.trim()) throw Error('第 '+(idx+1)+' 段分镜或时长不合法');
      const scene=p.scene||code;
      const place=scene?slot(places,p.location||label||scene,scene):label?slot(places,label):null;
      const members=p.cast.map(x=>cast.find(c=>c.code===x||c.id===x));
      if(members.some(c=>!c)) throw Error('未找到分镜中引用的角色 '+p.cast.join('、'));
      const row=Object.assign(shot(),{block:idx+1,join:p.join==='tail'?'tail':'cut',scene:place?.id||'',cast:members.map(c=>c.id),cues:[],keep:p.keep,
        seconds:Math.max(5,p.keep),action:p.action,frame:p.frame||'中景',move:p.move||'固定镜头',end:p.beats?.at(-1)||'',
        sound:k===0?b.body.filter(x=>/^音效/.test(x)).join('\n'):'',
        card:k===parts.length-1?b.body.filter(x=>/^(画面字卡|片尾字卡)/.test(x)).join('\n'):''});
      if(p.beats && (p.beats.length!==p.keep||p.beats.some(x=>typeof x!=='string')))throw Error('逐秒内容数量不符');
      return row;
    });
    if(!rows.length||timeline(rows).at(-1).end!==span)throw Error('分镜总时长与剧本不符，段落 '+(idx+1));
    speech.forEach((c,i)=>{
      c.name=spec?.names?.[i]||c.name;
      c.person=cast.find(x=>x.name===c.name)?.id||'';
    });
    placeCues(rows,speech,spec?.times);
    rows.forEach((r,k)=>{r.timing=directions(r,parts[k].beats);});
    for(const row of rows) {
      if(row.join==='tail' && (!row.scene || row.scene!==shots.at(-1)?.scene))
        throw Error('尾帧续拍必须紧跟同场景的上一镜');
      shots.push(row);
    }
  }
  if(shots.length>300) throw Error('单个项目最多 300 镜，请分集导入');
  return {cast,places,shots};
}

// Keep performance notes and voice settings out of the script fed to a speech model.
export function roleScript(shots,title) {
  const groups=new Map();
  const safe=value=>String(value||'').replace(/\s+/g,' ').replace(/[\\|<>]/g,m=>'\\'+m);
  voices(shots).filter(x=>x.cue.text.trim()).forEach(({row,cue,start,end},i)=>{
    const name=cue.name||'未指定角色';
    if(!groups.has(name))groups.set(name,[]);
    groups.get(name).push('| '+[i+1,shots.indexOf(row)+1,clock(start)+'–'+clock(end),
      safe(cue.kind),safe(cue.text)].join(' | ')+' |');
  });
  if(!groups.size)throw Error('请先在时间轴添加台词');
  const lines=['# '+safe(title)+' 分角色配音台词表',''];
  for(const [name,items] of groups)
    lines.push('## '+safe(name)+'（'+items.length+' 句）','',
      '| 序号 | 起始镜 | 入点至出点 | 方式 | 台词 |','|---:|---:|---|---|---|',...items,'');
  return lines.join('\n');
}
