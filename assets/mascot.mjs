import {ROLES} from './team.mjs';
const stamp=v=>Date.parse(v);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const fmt=(v,d=2)=>Number.isFinite(v)?v.toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const signed=v=>Number.isFinite(v)?(v>0?'+':'')+fmt(v):'—';
const coinName=s=>String(s??'').replace('-USDT-SWAP','');

// The clock is an input, so identical snapshots always produce identical states.
export function mascotState(snapshot) {
  const at=stamp(snapshot?.updated_at ?? snapshot?.generated_at),now=snapshot?.now ?? at;
  const account=(snapshot?.accounts || []).find(a=>['paper_main','live_main'].includes(a.id));
  if(!Number.isFinite(at) || !Number.isFinite(now) || !account || snapshot.dataDisconnected || now-at>(snapshot.offlineMinutes??15)*60000)
    return {state:'offline',label:'离线',message:'快照过期或数据中断，我在努力重连'};
  const pause=snapshot.pause ?? account.pause;
  if(pause?.paused || account.status==='暂停')return {state:'paused',label:'暂停',message:'交易暂停中'};
  const recent=t=>Number.isFinite(stamp(t)) && now-stamp(t)>=0 && now-stamp(t)<=15*60000;
  const events=snapshot.events || [];
  // Public fills carry no close reason, so stop-loss detection relies on events only.
  if(events.some(e=>recent(e.ts) && (e.type==='trade_closed' || e.type==='liquidated') && /止损|stop|强平/.test(e.reason??e.type)))return {state:'sad',label:'刚止损',message:'刚刚止损，按风控计划休息一下'};
  if(events.some(e=>recent(e.ts) && e.type==='trade_opened') || (account.fills||[]).some(f=>f.kind==='open' && recent(f.timestamp)) || (account.positions||[]).some(p=>recent(p.entry_time)))return {state:'excited',label:'刚开仓',message:'刚开仓，正在关注持仓'};
  const wakes=(snapshot.alerts || events).filter(a=>a.wake===true && recent(a.ts));
  if(wakes.length)return {state:'alert',label:'发现异动',message:`刚发现 ${wakes.length} 条异动`};
  const day=new Date(now+7*3600000).toISOString().slice(0,10);
  const pnl=account.day===day?account.daily_pnl:null;
  if(Number.isFinite(pnl) && pnl>0)return {state:'happy',label:'今日盈利',message:`今日 +${Number(pnl.toFixed(2))}U`};
  return {state:'idle',label:'待命',message:'待命中，等待新的信号'};
}
export const motionEnabled=({reduced=false,hardwareConcurrency=8,deviceMemory=8}={})=>!reduced && hardwareConcurrency>2 && deviceMemory>2;
export const isDrag=(start,current)=>Math.hypot(current.x-start.x,current.y-start.y)>8;

// Each state, and each short-lived reaction, maps to one face: eyes, mouth and accessories.
export const FACES={
  idle:{eyes:'normal',mouth:'smile',acc:[]},
  happy:{eyes:'happy',mouth:'grin',acc:['spark']},
  excited:{eyes:'star',mouth:'grin',acc:['spark']},
  alert:{eyes:'wide',mouth:'o',acc:['alert']},
  sad:{eyes:'sad',mouth:'frown',acc:['tear']},
  paused:{eyes:'closed',mouth:'flat',acc:['zzz']},
  offline:{eyes:'dash',mouth:'wavy',acc:['wifi']},
  squash:{eyes:'happy',mouth:'o',acc:[]},
  wave:{eyes:'happy',mouth:'grin',acc:[]},
  dizzy:{eyes:'dizzy',mouth:'wavy',acc:['sweat']},
  love:{eyes:'happy',mouth:'smile',acc:['heart']},
  report:{eyes:'normal',mouth:'smile',acc:['paper']},
  worried:{eyes:'wide',mouth:'wavy',acc:['sweat']},
  trade:{eyes:'star',mouth:'grin',acc:['spark']},
};
export function faceFor(state,reaction=null){return FACES[reaction] || FACES[state] || FACES.idle;}

// Snap to the nearest side; vertical position is kept as distance from the bottom so
// a mobile URL bar showing or hiding does not push the companion off-screen.
export function snapPosition({x,y},{width,height},size=72,margin=12,top=72){
  const side=x+size/2<width/2?'left':'right';
  const bottom=Math.min(Math.max(margin,height-y-size),Math.max(margin,height-top-size));
  return {side,bottom:Math.round(bottom)};
}
export function fillLine(fill){
  const coin=coinName(fill.symbol),side=fill.side===1?'多':fill.side===-1?'空':'';
  if(fill.kind==='open')return {text:`开仓 ${coin} ${side} @ ${fill.price}`,mood:'excited'};
  const pnl=Number.isFinite(fill.pnl)?` ${signed(fill.pnl)} USDT`:'';
  return {text:`平仓 ${coin} ${side}${pnl}`.trim(),mood:Number.isFinite(fill.pnl)&&fill.pnl<0?'sad':'happy'};
}
export function eventLine(event){
  const coin=event.coin?' '+coinName(event.coin):'';
  if(event.type==='异动' && event.wake===true)return {text:`发现异动${coin}${event.reason?' · '+event.reason:''}，团队开会研判`,mood:'alert'};
  if(event.type==='daily_halt')return {text:'触发日亏停手，今天不再开新仓',mood:'sad'};
  if(event.type==='liquidated')return {text:`强平${coin}，风控复盘中`,mood:'sad'};
  return null;
}
export const reportLine=row=>({text:`${ROLES[row.role] || '团队'}交了报告：${row.title}${row.grade?' · '+row.grade:''}`,mood:'report'});
export function contextTip(c={}){
  if(c.route==='coin')return `你在看 ${coinName(c.coin)}，${c.decision?'会议结论：'+c.decision:'暂无会议结论'}。`;
  if(c.route==='paper')return '这里是账户历史：最大回撤按所选范围从峰值到之后低点计算。';
  if(c.route==='market')return '点任一币种，可以看 K 线、指标和支撑 / 阻力。';
  if(c.route==='sim')return '这里是 OKX 模拟交易账户：跟随策略进化的冠军组合，约每 4 小时检查一次；止损挂在交易所，浮盈按实时价计算。';
  if(c.live && c.paused)return '实盘已暂停开新仓，已有持仓的止损仍挂在交易所；恢复后我会第一时间播报开平仓。';
  if(c.live)return `OKX 实盘账户今日 ${signed(c.live.day)} USDT，持仓 ${c.live.positions} 个；止损挂在交易所，有开平仓我会马上告诉你。`;
  if(c.sim)return `OKX 模拟账户累计 ${signed(c.sim.totals.ret)}%，持仓 ${c.sim.totals.positions} 个；有开平仓我会马上告诉你。`;
  if(c.paused)return '模拟盘暂停中，重新开始后我会第一时间播报开平仓。';
  if(c.positions>0)return `当前 ${c.positions} 个持仓，点持仓行可展开 K 线。`;
  return '暂无持仓，有新信号或成交我会马上告诉你。';
}
// Bounded queue; the same line inside the dedupe window is spoken once.
export function pushMessage(queue,message,{max=5,now=Date.now(),window=10000}={}){
  if(queue.some(m=>m.text===message.text && now-m.at<window))return queue;
  return [...queue,{...message,at:now}].slice(-max);
}
// ---- Grok drawer: three sections — 今日新闻摘要 / 心跳检查 / 我的置顶 (no trade or P&L content; 联网分析 merged into 今日新闻摘要) ----
export const PIN_KEY='modi-grok-pins';
export const DRAWER_SECTIONS=['news','heartbeat','pins'];   // UG-116c: 联网分析 merged into 今日新闻摘要
const GROK_KIND={news:'新闻情绪',web:'联网分析',signal_review:'信号复核',evolution:'策略进化',latency:'开仓延迟实测',other:'分析'};
const GROK_MOOD={bearish:'偏空',bullish:'偏多',warning:'警示',neutral:'中性',info:'信息'};
const dayClock=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Bangkok',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
const dayKey=t=>new Date(Date.parse(t)+7*3600000).toISOString().slice(0,10);
const when=t=>Number.isFinite(Date.parse(t))?dayClock.format(Date.parse(t)):'—';
const dText=d=>`${GROK_KIND[d.kind]||'分析'} · ${when(d.delivered_at)}：${d.summary}`;
const pinBtn=(id,label='置顶')=>`<button type="button" class="grok-pin" data-pin="${esc(id)}" aria-label="${esc(label)}">📌</button>`;
export function addPin(pins,{id,text,note=false},now=Date.now()){
  if(!id || !text || pins.some(p=>p.id===id))return pins;
  return [{id,text:String(text).slice(0,200),note,at:now},...pins].slice(0,30);
}
export const removePin=(pins,id)=>pins.filter(p=>p.id!==id);
export function movePin(pins,id,dir){
  const i=pins.findIndex(p=>p.id===id),j=i+dir;if(i<0 || j<0 || j>=pins.length)return pins;
  const out=[...pins];[out[i],out[j]]=[out[j],out[i]];return out;
}
// Text kept with a pin (so it stays readable after the item scrolls out of Grok's history).
export function pinTextFor(info,id){
  if(!info)return null;
  if(id.startsWith('d:')){const d=(info.deliveries||[]).concat(info.news?[info.news]:[]).find(x=>x.id===id.slice(2));return d?dText(d):null;}
  if(id==='card:heartbeat')return heartbeatLine(info);
  if(id==='card:news'){
    if(info.feed?.summary)return '今日新闻摘要 · '+info.feed.summary;
    return info.news?'今日新闻摘要 · '+dText(info.news):null;
  }
  if(id.startsWith('n:')){const it=(info.feed?.items||[]).find(x=>x && x.id===id.slice(2));return it?newsItemText(it):null;}
  return null;
}
const heartbeatLine=info=>{const h=info.heartbeat||{};return `Grok 心跳 ${h.ok?'正常':'异常'} · 最近交付 ${when(h.delivered)} · 联网${h.web_ok===true?'正常':h.web_ok===false?'异常':'未知'}`;};
const moodTag=m=>m&&GROK_MOOD[m]?`<span class="grok-mood" data-mood="${esc(m)}">${GROK_MOOD[m]}</span>`:'';
// AI 节点状态 (moved from 01 / 账户中枢): compact row at the top of the drawer, one chip per node; tap a chip to expand its details.
export function aiNodeRowMarkup(nodes=[],open=[]){
  if(!Array.isArray(nodes) || !nodes.length)return '<div class="grok-nodes" data-empty><p class="empty">AI 节点状态：等待数据</p></div>';
  const order={grok:0,rt:1};
  // UG-158: DeepSeek was retired on the server; never show its (now stale "异常") chip in 团队伙伴.
  const list=nodes.filter(n=>n && n.id!=='deepseek' && !/deepseek/i.test(String(n.name||''))).sort((a,b)=>(order[a.id]??9)-(order[b.id]??9));
  return '<div class="grok-nodes" aria-label="AI 节点状态">'+list.map(n=>{
    const short=n.id==='grok'?'Grok':n.id==='rt'?'盯盘':n.name, isOpen=open.includes(n.id);
    const meta=Array.isArray(n.meta)?n.meta:[];
    return `<details class="grok-node" data-node="${esc(n.id)}" data-state="${n.ok?'ok':'bad'}"${isOpen?' open':''}>
      <summary aria-label="${esc(n.name)}：${n.ok?'正常':'异常'}，点按展开详情"><i class="ai-dot" aria-hidden="true"></i><b>${esc(short)}</b><span class="grok-node-state">${n.ok?'正常':'异常'}</span></summary>
      <div class="grok-node-detail"><b class="grok-node-name">${esc(n.name)}</b><small class="muted">${esc(n.role)} · 检查 ${n.checked?esc(when(n.checked)):'—'}</small>
      <p class="grok-node-line">${esc(n.line)}</p>${n.reason?`<p class="grok-node-reason">${esc(n.reason)}</p>`:''}${meta.length?`<p class="muted">${meta.map(esc).join(' · ')}</p>`:''}</div></details>`;
  }).join('')+'</div>';
}

// ---- 今日新闻摘要: hourly server news feed (snapshot.news_feed from okx_live/news.json) ----
export const NEWS_TOP = 12;
const NEWS_SENT = {bearish:'偏空', bullish:'偏多', neutral:'中性'};
const hmClock = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Bangkok',hour:'2-digit',minute:'2-digit',hour12:false});
export function relTime(t, now=Date.now()){
  const ms=Date.parse(t); if(!Number.isFinite(ms)) return '';
  const m=Math.round((now-ms)/60000);
  if(m<1) return '刚刚';
  if(m<60) return m+' 分钟前';
  const h=Math.floor(m/60);
  return h<24 ? h+' 小时前' : Math.floor(h/24)+' 天前';
}
const safeLink=u=>typeof u==='string' && /^https?:\/\/[^\s<>"']+$/.test(u) ? u : null;
export function newsItemText(it){
  const t=Date.parse(it.published);
  return '新闻 · '+(Number.isFinite(t)?dayClock.format(t):'—')+'：'+(it.title_zh || it.title)+(it.source?'（'+it.source+'）':'');
}
function newsRow(it, now){
  const url=safeLink(it.url), head=esc(it.title_zh || it.title || '');
  const t=Date.parse(it.published), sent=NEWS_SENT[it.sentiment] ? it.sentiment : 'unknown';
  const coins=(Array.isArray(it.coins)?it.coins:[]).filter(c=>typeof c==='string').slice(0,4).map(c=>'<span class="news-coin">'+esc(c)+'</span>').join('');
  const title=url?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+head+'</a>':head;
  const orig=it.title_zh && it.title && it.title_zh!==it.title ? '<span class="news-orig">'+esc(it.title)+'</span>' : '';
  const label=NEWS_SENT[sent]||'未评估';
  return '<li class="news-item" data-sentiment="'+esc(sent)+'"><i class="news-dot" title="'+esc(label)+'" aria-label="'+esc(label)+'"></i><div class="news-body"><p class="news-title">'+title+'</p>'+orig+'<p class="news-meta"><span>'+esc(it.source||'')+'</span>'+(Number.isFinite(t)?'<time datetime="'+esc(it.published)+'" title="'+esc(dayClock.format(t))+'（UTC+7）">'+esc(hmClock.format(t))+' · '+esc(relTime(it.published,now))+'</time>':'')+coins+'</p></div>'+(it.id?pinBtn('n:'+it.id,'置顶这条新闻'):'')+'</li>';
}
// ---- UG-116: trading-judgment summary — 重大冲击 → 新闻条数统计与多空概率 → 判断句 → 新闻列表 ----
const pct1 = v => (v > 0 ? '+' : '') + (Math.round(v * 10) / 10).toFixed(1) + '%';
export function newsStatsOf(items){
  const rows=(Array.isArray(items)?items:[]).filter(it=>it && (it.title || it.title_zh));
  const bear=rows.filter(it=>it.sentiment==='bearish').length, bull=rows.filter(it=>it.sentiment==='bullish').length;
  const neu=rows.filter(it=>it.sentiment==='neutral').length, unk=rows.length-bear-bull-neu, d=bear+bull;
  const short=d?Math.floor(bear/d*100+0.5):null;
  return {total:rows.length,bearish:bear,bullish:bull,neutral:neu,unrated:unk,short_pct:short,long_pct:d?100-short:null,ratio:d?bear+':'+bull:null};
}
// UG-116b: one horizontal stacked bar — red 利空 / yellow 中性 / green 利多, widths = share of all counted items.
// Labels are integer percentages rounded by largest remainder so they sum to 100.
// UG-158: every segment starts with its full label (利多 23% used to drop out at the old 24% cut-off). After layout,
// fitNewsProbBar() measures each segment: full label "利多 23%" if it fits, else the bare percentage "23%", else the
// label moves to a legend line under the bar (each legend entry repeats the name, so colour is never the only cue).
export function largestRemainder(counts,total=counts.reduce((a,b)=>a+b,0)){
  if(!total) return counts.map(()=>0);
  const out=counts.map(c=>Math.floor(c*100/total));   // integer arithmetic: equal shares tie exactly
  let left=Math.round(100*counts.reduce((a,b)=>a+b,0)/total)-out.reduce((a,b)=>a+b,0);
  const order=counts.map((c,i)=>({i,f:(c*100)%total,c})).sort((a,b)=>b.f-a.f||b.c-a.c||a.i-b.i);
  for(let k=0;k<left&&k<order.length;k++) out[order[k].i]++;
  return out;
}
export function newsProbBarMarkup(items){
  const s=newsStatsOf(items), counts=[s.bearish,s.neutral,s.bullish], sum=counts.reduce((a,b)=>a+b,0);
  if(!s.total||!sum) return '<div class="news-prob-bar empty" role="img" aria-label="新闻情绪占比暂无"><div class="news-prob-track"><span class="news-prob-none">暂无</span></div></div>';
  const pct=largestRemainder(counts,s.total);
  const kinds=[['bear','利空'],['neutral','中性'],['bull','利多']];
  const width=counts.map(c=>c/s.total*100);
  const segs=kinds.map(([k,n],i)=>counts[i]?'<span class="news-prob-seg '+k+'" data-name="'+n+'" data-pct="'+pct[i]+'" style="width:'+width[i].toFixed(2)+'%"><span class="news-prob-lbl">'+n+' '+pct[i]+'%</span></span>':'').join('');
  const legend='<p class="news-prob-legend" hidden></p>';   // filled by fitNewsProbBar only for labels that cannot fit
  const aria=kinds.map(([,n],i)=>n+' '+s[["bearish","neutral","bullish"][i]]+' 条，'+pct[i]+'%').join('；')+'；共 '+s.total+' 条';
  return '<div class="news-prob-bar"><div class="news-prob-track" role="img" aria-label="'+aria+'">'+segs+'</div>'+legend+'</div>';
}
// UG-158: pick the richest label that fits inside each coloured segment.
const fitsIn=(lbl,seg)=>lbl.scrollWidth<=seg.clientWidth-2;
export function fitNewsProbBar(root=document){
  for(const bar of root.querySelectorAll('.news-prob-bar:not(.empty)')){
    const legend=bar.querySelector('.news-prob-legend'), out=[];
    for(const seg of bar.querySelectorAll('.news-prob-seg')){
      const lbl=seg.querySelector('.news-prob-lbl'); if(!lbl||!seg.clientWidth) continue;
      const name=seg.dataset.name, pct=seg.dataset.pct, kind=['bear','neutral','bull'].find(k=>seg.classList.contains(k));
      lbl.hidden=false; lbl.classList.remove('compact'); lbl.textContent=name+' '+pct+'%';
      if(!fitsIn(lbl,seg)){ lbl.classList.add('compact'); lbl.textContent=pct+'%'; }
      if(!fitsIn(lbl,seg)){
        lbl.hidden=true; lbl.classList.remove('compact'); lbl.textContent=name+' '+pct+'%';
        out.push('<span class="news-prob-key '+kind+'"><i aria-hidden="true"></i>'+name+' '+pct+'%</span>');
      }
    }
    if(legend){ const html=out.join(''); if(legend.innerHTML!==html) legend.innerHTML=html; legend.hidden=!out.length; }
  }
}
export function newsStatsMarkup(items){
  const s=newsStatsOf(items), pc=v=>v===null?'暂无':v+'%';
  return '<p class="news-counts">过去 24 小时新闻 <b>'+s.total+'</b> 条 · 利空 <b class="down">'+s.bearish+'</b> · 利多 <b class="up">'+s.bullish+'</b> · 中性 <b>'+s.neutral+'</b>'+(s.unrated?' · 未评估 <b>'+s.unrated+'</b>':'')+'</p>'
    +'<p class="news-probs">市场情绪偏空的概率 <b>'+pc(s.short_pct)+'</b> · 做多的概率 <b class="up">'+pc(s.long_pct)+'</b> · 做空的概率 <b class="down">'+pc(s.short_pct)+'</b> · 利空:利多 <b>'+(s.ratio||'暂无')+'</b></p>'
    +'<p class="news-method muted">概率按条数计算：做空 = 利空 ÷（利空 + 利多），做多 = 利多 ÷（利空 + 利多）；偏空概率 = 做空概率；中性不计入</p>';
}
export function newsShocksMarkup(feed, items){
  if(feed?.ai_ok===false || feed?.summary_stale===true){
    const msg=feed?.ai_error || (feed?.summary_stale ? '摘要已过时，未完成最新重大冲击检查' : 'AI 摘要暂不可用，无法评估今日重大冲击');
    return '<p class="news-shock-none news-warn" role="status">⚠ 重大冲击未检查：'+esc(msg)+'</p>';
  }
  const ids=new Set(items.map(it=>it.id));
  const shocks=(Array.isArray(feed?.shocks)?feed.shocks:[]).filter(x=>x && typeof x.event==='string' && x.event && ids.has(x.id) && (x.direction==='up'||x.direction==='down'));
  if(!shocks.length) return feed?.shocks_checked ? '<p class="news-shock-none muted">今日无重大冲击</p>' : '';
  const byId=new Map(items.map(it=>[it.id,it]));
  return '<div class="news-shock" role="alert"><p class="news-shock-head"><b>⚠ 重大冲击</b><span>可能让主流币单日波动约 20% 的新闻</span></p>'+shocks.map(x=>{
    const it=byId.get(x.id)||{}, url=safeLink(it.url), coins=(Array.isArray(x.coins)?x.coins:[]).filter(c=>typeof c==='string');
    const est=Number.isFinite(x.est_move_pct)?'AI 预估 '+(x.direction==='down'?'-':'+')+Math.abs(x.est_move_pct)+'%':'AI 预估 暂无';
    const act=coins.map(c=>{const v=x.actual_24h&&x.actual_24h[c];return c+' '+(Number.isFinite(v)?pct1(v):'暂无');}).join('、');
    const ev=url?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(x.event)+'</a>':esc(x.event);
    return '<div class="news-shock-item" data-direction="'+x.direction+'"><p class="news-shock-event">'+ev+'</p><p class="news-shock-meta">币种 '+esc(coins.join('、')||'—')+' · 方向 '+(x.direction==='down'?'下跌':'上涨')+' · '+esc(est)+(coins.length?' · 实际 24h '+esc(act):'')+'</p></div>';
  }).join('')+'</div>';
}
// ---- UG-116c: the former 联网分析 list moves into 今日新闻摘要 ----
// news-kind deliveries = the earlier hourly judgment lines (newest first); the one identical to the current judgment is skipped.
const EARLIER_SHOWN=3;
const judgmentKey=t=>String(t||'').replace(/^\s*新闻摘要\s*[:：]\s*/,'').replace(/\s+/g,' ').trim();
const isOpen=(open,k)=>Boolean(open && typeof open==='object' && open[k]);
function deliveryLine(d){
  return '<li class="news-earlier-item" data-kind="'+esc(d.kind)+'"><p class="grok-meta"><time>'+esc(when(d.delivered_at))+'</time>'+moodTag(d.mood)+(d.kind!=='news'?'<b class="news-earlier-kind">'+esc(GROK_KIND[d.kind]||'分析')+'</b>':'')+pinBtn('d:'+d.id)+'</p><p class="news-earlier-text">'+esc(d.summary)+'</p></li>';
}
export function newsEarlierMarkup(info, current, open=false){
  const cur=judgmentKey(current);
  // UG-145: hourly "新闻已更新 N 条（AI 摘要暂不可用）" rows are fetch-failure placeholders, not judgments.
  // There is no local Chinese summary for those hours, so they are not shown under 此前的判断.
  const failedPlaceholder=t=>/AI\s*摘要暂不可用/.test(String(t||''));
  const rows=(Array.isArray(info?.web)?info.web:[]).filter(d=>d && d.kind==='news' && d.summary && !failedPlaceholder(d.summary) && !(cur && judgmentKey(d.summary)===cur));
  if(!rows.length) return '';
  const shown=rows.slice(0,EARLIER_SHOWN), rest=rows.slice(EARLIER_SHOWN);
  return '<div class="news-earlier"><p class="news-earlier-head muted">此前的判断</p><ol class="news-earlier-list">'+shown.map(deliveryLine).join('')+'</ol>'
    +(rest.length?'<details class="news-earlier-more"'+(isOpen(open,'earlier')?' open':'')+'><summary>更早的判断（'+rest.length+'）</summary><ol class="news-earlier-list">'+rest.map(deliveryLine).join('')+'</ol></details>':'')+'</div>';
}
export function newsOtherDeliveriesMarkup(info, open=false){
  const rows=(Array.isArray(info?.web)?info.web:[]).filter(d=>d && d.kind!=='news' && d.summary);
  if(!rows.length) return '';
  return '<details class="news-other"'+(isOpen(open,'other')?' open':'')+'><summary>其他 AI 交付（'+rows.length+'）</summary><ol class="news-earlier-list">'+rows.map(deliveryLine).join('')+'</ol></details>';
}
export function newsFeedMarkup(feed, info, now=Date.now(), moreOpen=false){
  const items=(Array.isArray(feed?.items)?feed.items:[]).filter(it=>it && (it.title || it.title_zh));
  const mood=feed?.mood;
  const at=feed?.summary_at || feed?.generated_at;
  const srcOk=Array.isArray(feed?.sources_ok)?feed.sources_ok:[], srcBad=Array.isArray(feed?.sources_failed)?feed.sources_failed:[];
  const shockIds=new Set((Array.isArray(feed?.shocks)?feed.shocks:[]).filter(x=>x&&x.id).map(x=>x.id));
  const listed=items.filter(it=>!shockIds.has(it.id));   // shock items are shown once, in the 重大冲击 section
  // UG-116c: one combined block — bar → counts → probabilities → current judgment → earlier hourly judgments
  const unavailable=feed?.ai_ok===false || feed?.summary_stale===true;
  const warnText=feed?.ai_error || (feed?.summary_stale ? '新闻摘要已过时，以下仅保留上次摘要' : 'AI 摘要暂不可用，以下为原始标题');
  const warnBanner=unavailable ? '<p class="news-warn" role="status">⚠ '+esc(warnText)+'</p>' : '';
  const judge=feed?.summary
    ? warnBanner+'<p class="grok-meta"><time>'+esc(when(at))+'</time>'+moodTag(mood)+(feed.summary_stale?'<span class="news-note">上次摘要（已过时）</span>':'')+'</p><p class="grok-sum">'+esc(feed.summary)+'</p>'
    : '<p class="grok-meta"><time>'+esc(when(feed?.generated_at))+'</time><span class="news-note">AI 摘要暂不可用，以下为原始标题</span></p>'+warnBanner;
  const head='<div class="news-summary news-combined">'+newsProbBarMarkup(items)+newsStatsMarkup(items)+'<div class="news-judgment">'+judge+'</div>'+newsEarlierMarkup(info, feed?.summary, moreOpen)+'</div>';
  const top=listed.slice(0,NEWS_TOP).map(it=>newsRow(it,now)).join('');
  const rest=listed.slice(NEWS_TOP);
  const more=rest.length?'<details class="news-more"'+(moreOpen===true||isOpen(moreOpen,'more')?' open':'')+'><summary>更多（过去 24 小时共 '+items.length+' 条）</summary><ol class="news-list">'+rest.map(it=>newsRow(it,now)).join('')+'</ol></details>':'';
  const foot='<p class="news-foot muted">每小时更新 · 更新于 '+esc(when(feed?.generated_at))+'（UTC+7）'+(srcOk.length?' · 来源 '+esc(srcOk.join('、')):'')+(srcBad.length?' · 暂不可用 '+esc(srcBad.join('、')):'')+'</p>';
  return newsShocksMarkup(feed, items)+head+(listed.length?'<ol class="news-list">'+top+'</ol>'+more:'<p class="empty">过去 24 小时暂无新闻</p>')+foot+newsOtherDeliveriesMarkup(info, moreOpen);
}
export function grokDrawerMarkup(info,pins=[],now=Date.now(),openNodes=[],moreOpen=false){
  const sec=(id,title,body,extra='')=>`<section class="grok-card" data-section="${id}" aria-labelledby="grok-${id}-h"><div class="grok-card-head"><h3 id="grok-${id}-h">${title}</h3>${extra}</div>${body}</section>`;
  // 1 今日新闻摘要
  const n=info?.news,today=Boolean(n) && dayKey(n.delivered_at)===dayKey(new Date(now).toISOString());
  const feed=info?.feed && Array.isArray(info.feed.items) && info.feed.items.length ? info.feed : null;
  const newsFeed=feed ? newsFeedMarkup(feed,info,now,moreOpen) : null;
  const news=today?`<p class="grok-meta"><time>${when(n.delivered_at)}</time>${moodTag(n.mood)}</p><p class="grok-sum">${esc(n.summary)}</p>${n.points?.length?`<ul class="grok-points">${n.points.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}`
    :`<p class="empty">暂无今日新闻摘要${n?`（上一次：${esc(when(n.delivered_at))}）`:''}</p>`;
  const newsBody=(newsFeed ?? news)+(newsFeed?'':newsEarlierMarkup(info, n?.summary, moreOpen)+newsOtherDeliveriesMarkup(info, moreOpen));
  // 3 心跳检查 (Grok-focused; DeepSeek now lives in the AI node row above)
  const h=info?.heartbeat;
  const beat=h?`<p class="grok-beat" data-state="${h.ok?'ok':'bad'}"><i aria-hidden="true"></i><b>${h.ok?'正常':'异常'}</b>${h.reason?` · ${esc(h.reason)}`:''}</p><ul class="grok-facts"><li>最近交付 ${esc(when(h.delivered))}${Number.isFinite(h.age_h)?`（${h.age_h<1?'1 小时内':Math.floor(h.age_h)+' 小时前'}）`:''}</li><li>最近心跳 ${esc(when(h.checked))}</li><li>联网 ${h.web_ok===true?'正常':h.web_ok===false?'异常':'未知'}</li><li>${h.stale?'超过 24 小时未交付（变红）':'24 小时内有交付'}</li><li class="muted">心跳 = 实际分析交付，时间为 UTC+7</li></ul>`
    :'<p class="empty">暂无 Grok 心跳数据</p>';
  // 4 我的置顶 (Grok's server pins + this browser's pins with ↑ ↓ ✕, and a free-text note)
  const server=(info?.pins||[]).map(p=>`<li data-source="grok"><span class="grok-tag">Grok 置顶</span><p>${esc(p.text)}</p></li>`).join('');
  const mine=pins.map((p,i)=>`<li data-pin-id="${esc(p.id)}"><p>${p.note?'📝 ':''}${esc(p.text)}</p><div class="grok-pin-tools"><button type="button" data-up="${esc(p.id)}" aria-label="上移" ${i===0?'disabled':''}>↑</button><button type="button" data-down="${esc(p.id)}" aria-label="下移" ${i===pins.length-1?'disabled':''}>↓</button><button type="button" data-unpin="${esc(p.id)}" aria-label="取消置顶">✕</button></div></li>`).join('');
  const pinsBody=(server||mine?`<ol class="grok-pins">${server}${mine}</ol>`:'<p class="empty">还没有置顶：点卡片或分析上的 📌 置顶，或在下面写一条备注</p>')+
    '<form class="grok-note" data-note><input type="text" maxlength="120" placeholder="写一条备注置顶" aria-label="置顶备注"><button type="submit">添加</button></form>';
  return aiNodeRowMarkup(info?.nodes || [],openNodes)+sec('news','今日新闻摘要',newsBody,(newsFeed||today)?pinBtn('card:news','置顶今日新闻摘要'):'')+sec('heartbeat','心跳检查',beat,h?pinBtn('card:heartbeat','置顶心跳状态'):'')+sec('pins','我的置顶',pinsBody);
}
const GREETINGS=['嗨！我是 Grok，MODI 团队的新闻与联网分析员','有新的新闻情绪或分析结论，我第一时间告诉你','点我看今日新闻摘要、联网分析和你的置顶','戳我两下我会挥手～'];

const svg=(id)=>`<svg viewBox="0 0 120 120" aria-hidden="true" focusable="false"><defs><clipPath id="m-clip-${id}"><rect x="26" y="30" width="68" height="36" rx="16"/></clipPath></defs><ellipse class="m-shadow" cx="60" cy="114" rx="24" ry="3.5"/><g class="m-float"><g class="m-body"><path class="m-line" d="M60 23V13"/><circle class="m-antenna" cx="60" cy="9" r="5"/><path class="m-arm m-arm-l" d="M38 78q-12 4-15 15"/><path class="m-arm m-arm-r" d="M82 78q12 4 15 15"/><g class="m-feet"><path class="m-leg" d="M50 99v8"/><path class="m-leg" d="M70 99v8"/></g><rect class="m-shell" x="38" y="70" width="44" height="31" rx="14"/><circle class="m-core" cx="60" cy="85" r="4.5"/><g class="m-head"><rect class="m-shell" x="18" y="22" width="84" height="52" rx="24"/><rect class="m-screen" x="26" y="30" width="68" height="36" rx="16"/><g clip-path="url(#m-clip-${id})"><path class="m-shine" d="M30 26h10L22 70H12Z"/></g><circle class="m-cheek" cx="35" cy="59" r="4"/><circle class="m-cheek" cx="85" cy="59" r="4"/><g class="m-eyes"><g class="m-blink"><g class="f f-normal m-ink"><rect x="40" y="40" width="9" height="14" rx="4.5"/><rect x="71" y="40" width="9" height="14" rx="4.5"/></g><g class="f f-happy m-stroke"><path d="M39 50q5.5-8 11 0M70 50q5.5-8 11 0"/></g><g class="f f-closed m-stroke"><path d="M39 48q5.5 4 11 0M70 48q5.5 4 11 0"/></g><g class="f f-dash m-stroke"><path d="M40 47h9M71 47h9"/></g><g class="f f-star m-ink"><path d="M44.5 38.5l2.2 4.7 5.1.6-3.8 3.5 1 5.1-4.5-2.6-4.5 2.6 1-5.1-3.8-3.5 5.1-.6z"/><path d="M75.5 38.5l2.2 4.7 5.1.6-3.8 3.5 1 5.1-4.5-2.6-4.5 2.6 1-5.1-3.8-3.5 5.1-.6z"/></g><g class="f f-wide m-ink"><circle cx="44.5" cy="47" r="6.5"/><circle cx="75.5" cy="47" r="6.5"/></g><g class="f f-sad"><path class="m-stroke" d="M38 41l10 3M82 41l-10 3"/><g class="m-ink"><rect x="41" y="45" width="7" height="9" rx="3.5"/><rect x="72" y="45" width="7" height="9" rx="3.5"/></g></g><g class="f f-dizzy m-stroke"><path d="M44.5 47m-5 0a5 5 0 1 0 5-5a3 3 0 1 0 3 3M75.5 47m-5 0a5 5 0 1 0 5-5a3 3 0 1 0 3 3"/></g></g></g><g class="m-mouth"><path class="f f-smile m-stroke" d="M54 58q6 5 12 0"/><path class="f f-grin m-ink" d="M52 56.5q8 9.5 16 0z"/><path class="f f-flat m-stroke" d="M55 59.5h10"/><path class="f f-frown m-stroke" d="M54 62q6-5 12 0"/><ellipse class="f f-o m-ink" cx="60" cy="59.5" rx="3.4" ry="4"/><path class="f f-wavy m-stroke" d="M53 60q2.3-2.5 4.7 0t4.6 0 4.7 0"/></g></g></g><g class="acc acc-zzz"><text x="86" y="20">Z</text><text x="97" y="11" font-size="9">z</text></g><g class="acc acc-alert"><path d="M104 4v13"/><circle cx="104" cy="23" r="2.6"/></g><path class="acc acc-tear" d="M83 62q3.4 5.5 0 8.6q-3.4-3.1 0-8.6z"/><g class="acc acc-wifi"><path d="M85 14q10-8 20 0M89 18q6-4.5 12 0"/><circle cx="95" cy="22" r="1.8"/><path d="M86 8l18 18"/></g><g class="acc acc-spark"><path d="M14 22l1.6 4 4 1.6-4 1.6-1.6 4-1.6-4-4-1.6 4-1.6z"/><path d="M104 30l1.2 3 3 1.2-3 1.2-1.2 3-1.2-3-3-1.2 3-1.2z"/></g><g class="acc acc-heart"><path d="M96 20c-3-4-9-1-6 4l6 5 6-5c3-5-3-8-6-4z"/><path d="M20 28c-2-2.6-6-.7-4 2.6l4 3.3 4-3.3c2-3.3-2-5.2-4-2.6z"/></g><g class="acc acc-sweat"><path d="M100 26q3.4 5 0 8q-3.4-3 0-8z"/></g><g class="acc acc-paper"><rect x="92" y="78" width="16" height="20" rx="2.5"/><path d="M95 84h10M95 88h10M95 92h7"/></g><g class="work work-monitor"><rect class="w-screen" x="84" y="74" width="32" height="24" rx="4"/><path class="w-stand" d="M100 98v5M94 104h12"/><g class="w-candles"><rect class="w-c w-c1" x="88" y="85" width="4" height="8" rx="1"/><rect class="w-c w-c2" x="95" y="81" width="4" height="12" rx="1"/><rect class="w-c w-c3" x="102" y="84" width="4" height="9" rx="1"/><rect class="w-c w-c4" x="109" y="79" width="4" height="14" rx="1"/></g></g><g class="work work-scan"><circle cx="102" cy="84" r="8"/><path d="M108 90l7 7"/></g></g></svg>`;


export class Mascot {
  constructor(host,panel,{size=72}={}) {
    // The companion is the Grok agent's news-and-web-analysis interface: Grok is its only content source and personality.
    this.host=host;this.panel=panel;this.size=size;this.value={state:'offline',label:'等待 Grok',message:'等待 Grok 交付数据'};
    this.queue=[];this.feed=[];this.reaction=null;this.aiNodes=[];this.openNodes=[];this.speaking=false;this.greeted=false;this.taps=0;this.grok=null;this.pins=this.loadPins();
    host.classList.add('m-host');
    host.innerHTML=`<p id="mascot-bubble" class="companion-bubble" aria-hidden="true" hidden></p><button id="mascot-touch" class="companion-bot" type="button" aria-label="MODI 团队伙伴 · Grok：点按打开面板，可拖动" aria-haspopup="dialog" aria-expanded="false">${svg('bot')}<span id="mascot-status" class="companion-chip">—</span></button>`;
    panel.innerHTML=`<header class="companion-head"><div class="companion-face m-host" aria-hidden="true">${svg('panel')}</div><div><h2 id="mascot-drawer-title">MODI 团队伙伴 · Grok</h2><p id="companion-mood">—</p></div><button data-close type="button" aria-label="关闭面板">关闭</button></header><div id="grok-drawer" class="grok-drawer"></div><div class="companion-foot"><button id="companion-dock" type="button">收进边缘</button><button id="companion-float" type="button" hidden>桌面悬浮窗</button></div>`;
    addEventListener('resize',()=>{if(this.panel.open)fitNewsProbBar(this.panel);},{passive:true});   // UG-158: re-fit news bar labels
    this.button=host.querySelector('#mascot-touch');this.bubble=host.querySelector('#mascot-bubble');this.face=panel.querySelector('.companion-face');
    this.eyes=host.querySelector('.m-eyes');
    this.restore();this.bindPointer();this.bindPanel();this.bindEyes();
    const media=matchMedia('(prefers-reduced-motion: reduce)');
    const motion=()=>{this.still=!motionEnabled({reduced:media.matches,hardwareConcurrency:navigator.hardwareConcurrency??8,deviceMemory:navigator.deviceMemory??8});host.classList.toggle('still',this.still);this.face.classList.toggle('still',this.still);};
    media.addEventListener('change',motion);motion();
    addEventListener('resize',()=>this.place());
    document.documentElement.classList.add('has-companion');
    // Focus is returned to the robot for keyboard and screen-reader users, but touch input
    // (native gestures are blocked on the robot) makes browsers draw the keyboard ring.
    // Companion focus rings are off by default and only shown once a key is pressed,
    // so a stale cached script can never bring the ring back on phones.
    const root=document.documentElement;
    addEventListener('keydown',()=>root.classList.add('companion-keyboard'),{capture:true});
    addEventListener('pointerdown',()=>root.classList.remove('companion-keyboard'),{capture:true,passive:true});
    this.applyFace();
  }
  // ---- position -----------------------------------------------------------
  restore(){
    let saved=null;try{saved=JSON.parse(localStorage.getItem('modi-companion-position'));}catch{}
    this.pos={side:saved?.side==='left'?'left':'right',bottom:Number.isFinite(saved?.bottom)?saved.bottom:20};
    // First visit on a phone: start tucked at the edge so it does not cover the account; tap to bring it out.
    this.docked=saved?saved.docked===true:true;this.place();  // default docked so the bubble never covers cards
  }
  save(){try{localStorage.setItem('modi-companion-position',JSON.stringify({...this.pos,docked:this.docked}));}catch{}}
  place(){
    if(this.floating)return;
    const w=innerWidth,h=innerHeight,s=this.size,m=12;
    const bottom=Math.min(Math.max(m,this.pos.bottom),Math.max(m,h-72-s));
    this.moveTo(this.pos.side==='left'?m:w-s-m,h-bottom-s);
    this.host.dataset.side=this.pos.side;this.host.classList.toggle('docked',this.docked);
    this.host.classList.toggle('bubble-below',h-bottom-s<150);
  }
  // Position with a compositor-only transform: no layout work while dragging or snapping.
  moveTo(x,y){this.xy={x,y};this.host.style.transform=`translate3d(${x}px,${y}px,0)`;}
  dock(value){this.docked=value;this.place();this.save();}
  // ---- pointer: tap / double tap / triple tap / long press / drag ---------
  bindPointer(){
    const b=this.button;
    b.addEventListener('pointerdown',e=>{
      if(e.button!==0)return;
      const r=this.host.getBoundingClientRect();
      this.drag={start:{x:e.clientX,y:e.clientY},offset:{x:e.clientX-r.left,y:e.clientY-r.top},moved:false};
      b.setPointerCapture?.(e.pointerId);
      clearTimeout(this.pressTimer);
      this.pressTimer=setTimeout(()=>{if(this.drag && !this.drag.moved){this.drag.longPress=true;this.say('被你发现啦，比心 ♥','love',2400,{interrupt:true});}},550);
    });
    b.addEventListener('pointermove',e=>{
      const d=this.drag;if(!d)return;
      d.moved ||= isDrag(d.start,{x:e.clientX,y:e.clientY});
      if(!d.moved || this.floating)return;   // the mini window itself is what the user drags
      clearTimeout(this.pressTimer);
      if(!this.host.classList.contains('dragging')){this.host.classList.add('dragging');this.host.classList.remove('snapping','docked');this.docked=false;}
      const s=this.size;
      d.last={x:Math.min(innerWidth-s,Math.max(0,e.clientX-d.offset.x)),y:Math.min(innerHeight-s,Math.max(0,e.clientY-d.offset.y))};
      // Several pointermove events can arrive per frame; paint only the latest once per frame.
      if(!d.frame)d.frame=requestAnimationFrame(()=>{d.frame=0;if(this.drag===d)this.moveTo(d.last.x,d.last.y);});
    });
    const end=cancel=>{
      const d=this.drag;this.drag=null;clearTimeout(this.pressTimer);if(!d)return;
      if(d.frame)cancelAnimationFrame(d.frame);
      this.host.classList.remove('dragging');
      // A cancelled drag (e.g. the OS took the gesture) still snaps instead of leaving the robot mid-screen.
      if(d.moved && d.last){
        this.pos=snapPosition(d.last,{width:innerWidth,height:innerHeight},this.size);
        this.host.classList.add('snapping');this.place();this.save();
        setTimeout(()=>this.host.classList.remove('snapping'),320);
      }
      if(!cancel && !d.moved && !d.longPress)this.tap();
    };
    b.addEventListener('pointerup',()=>end(false));
    b.addEventListener('pointercancel',()=>end(true));
    b.addEventListener('lostpointercapture',()=>{if(this.drag)end(true);});
    // iOS Safari otherwise claims a held touch for its callout / selection / zoom and cancels the drag.
    // Taps are recognised on pointerup, so blocking native touch handling loses nothing.
    for(const type of ['touchstart','touchmove'])b.addEventListener(type,e=>{if(e.cancelable)e.preventDefault();},{passive:false});
    b.addEventListener('contextmenu',e=>e.preventDefault());
    b.addEventListener('click',e=>{if(e.detail===0)this.tap(true);}); // keyboard activation only
  }
  tap(keyboard=false){
    const latest=()=>this.grok?.latest?.text || this.value.message;
    if(this.floating){this.react('squash',450);this.say(latest(),'report',5500,{interrupt:true});return;}
    if(this.docked){this.dock(false);this.react('wave',1200);return;}
    if(keyboard){this.open();return;}
    this.taps++;clearTimeout(this.tapTimer);
    this.tapTimer=setTimeout(()=>{
      const n=this.taps;this.taps=0;
      if(n>=3)this.say('别戳啦，Grok 的头好晕～','dizzy',2400,{interrupt:true});
      else if(n===2)this.say(this.grok?.latest?latest():GREETINGS[Math.floor(Math.random()*GREETINGS.length)],this.grok?.latest?'report':'wave',this.grok?.latest?5500:3000,{interrupt:true});
      else {this.react('squash',450);this.open();}
    },260);
  }
  // ---- eyes follow the pointer; idle glances when nothing moves -------------
  bindEyes(){
    let frame=0,last=0;
    const look=(dx,dy)=>{this.eyes.style.transform=`translate(${dx}px,${dy}px)`;};
    document.addEventListener('pointermove',e=>{
      last=Date.now();if(this.still || frame || this.drag?.moved)return; // no layout reads mid-drag
      frame=requestAnimationFrame(()=>{
        frame=0;const p=this.xy || {x:0,y:0},cx=p.x+this.size/2,cy=p.y+this.size*.4;
        const dx=e.clientX-cx,dy=e.clientY-cy,len=Math.hypot(dx,dy)||1,k=Math.min(1,len/160);
        look(+(dx/len*3.2*k).toFixed(2),+(dy/len*2.4*k).toFixed(2));
      });
    },{passive:true});
    document.addEventListener('pointerleave',()=>look(0,0));
    const glance=()=>{
      this.glanceTimer=setTimeout(()=>{
        if(!this.still && !document.hidden && Date.now()-last>3000 && !['paused','offline'].includes(this.value.state)){
          const dir=Math.random()<.5?-1:1;look(dir*3,Math.random()*2-1);setTimeout(()=>{if(Date.now()-last>3000)look(0,0);},900);
        }
        glance();
      },4000+Math.random()*5000);
    };
    glance();
  }
  // ---- face, reactions and speech ------------------------------------------
  applyFace(){
    const f=faceFor(this.value.state,this.reaction);
    for(const el of [this.host,this.face]){el.dataset.state=this.value.state;el.dataset.eyes=f.eyes;el.dataset.mouth=f.mouth;el.dataset.acc=f.acc.join(' ');el.dataset.reaction=this.reaction || '';}
  }
  react(name,ms=1200){
    clearTimeout(this.reactTimer);this.reaction=name;this.applyFace();
    this.reactTimer=setTimeout(()=>{this.reaction=null;this.applyFace();},ms);
  }
  // Direct interaction interrupts whatever is being said; data narration waits its turn.
  say(text,mood='idle',duration=4500,{interrupt=false}={}){
    if(interrupt){clearTimeout(this.speakTimer);this.queue=[{text,mood,duration,at:Date.now()},...this.queue];this.speaking=false;}
    else this.queue=pushMessage(this.queue,{text,mood,duration});
    this.feed=[{ts:Date.now(),text,mood},...this.feed].slice(0,30);
    if(!this.speaking)this.next();
  }
  next(){
    const m=this.queue.shift();
    if(!m){this.speaking=false;this.bubble.hidden=true;return;}
    this.speaking=true;this.bubble.textContent=m.text;this.bubble.dataset.mood=m.mood;this.bubble.hidden=false;
    // Re-trigger the entrance animation for consecutive lines.
    this.bubble.style.animation='none';void this.bubble.offsetWidth;this.bubble.style.animation='';
    if(FACES[m.mood])this.react(m.mood,Math.min(m.duration,2400));
    clearTimeout(this.speakTimer);this.speakTimer=setTimeout(()=>this.next(),m.duration);
  }
  // ---- chip: Grok's status and last delivery time (UTC+7) ---------------------------------------------------------
  renderChip(){
    const c=this.grok?.chip,t=c?c.text:this.value.label;
    const chip=this.host.querySelector('#mascot-status');if(chip.textContent!==t)chip.textContent=t;
    chip.dataset.state=c?(c.ok?'ok':'bad'):'none';chip.title=c?.title || '';
  }
  // Move the live robot into an always-on-top mini window; it keeps its state, animations and tickets.
  async float(request=()=>window.documentPictureInPicture.requestWindow({width:260,height:300})){
    if(this.floating)return this.floating;
    const win=await request(),doc=win.document;
    // Copy the page's CSS rules in directly (applies at once, nothing to load); fall back to a link if unreadable.
    for(const sheet of document.styleSheets){
      try{const style=doc.createElement('style');style.textContent=[...sheet.cssRules].map(r=>r.cssText).join('\n');doc.head.append(style);}
      catch{if(sheet.href){const link=doc.createElement('link');link.rel='stylesheet';link.href=sheet.href;doc.head.append(link);}}
    }
    doc.title='MODI · Grok 伙伴';doc.documentElement.lang='zh-CN';doc.body.className='pip-body';
    const info=doc.createElement('div');info.className='pip-info';info.innerHTML='<strong data-pip-equity>—</strong><span data-pip-line>—</span>';
    this.floating=win;this.pipInfo=info;
    doc.body.append(this.host,info);this.host.classList.add('in-pip');this.host.style.transform='';
    win.addEventListener('pagehide',()=>this.unfloat(),{once:true});
    this.renderPipInfo();this.say('我是 Grok，在这儿盯着新闻和联网分析，有新结论马上告诉你','wave',3500,{interrupt:true});
    return win;
  }
  unfloat(){
    if(!this.floating)return;
    const win=this.floating;this.floating=null;this.pipInfo=null;
    document.body.append(this.host);this.host.classList.remove('in-pip');this.place();
    try{if(!win.closed)win.close();}catch{}
  }
  setPipInfo(info){this.pipText=info;this.renderPipInfo();}
  renderPipInfo(){
    if(!this.pipInfo || !this.pipText)return;
    const e=this.pipInfo.querySelector('[data-pip-equity]'),l=this.pipInfo.querySelector('[data-pip-line]');
    if(e.textContent!==this.pipText.equity)e.textContent=this.pipText.equity;
    if(l.textContent!==this.pipText.line)l.textContent=this.pipText.line;
    this.pipInfo.dataset.tone=this.pipText.tone || '';
  }
  // ---- Grok: the only content source and personality (info = live.mjs grokMascot(snapshot)) ----------------------
  setGrok(info,nodes){
    const previous=this.value;this.grok=info || null;if(Array.isArray(nodes))this.aiNodes=nodes;
    this.value=info?.face || {state:'offline',label:'等待 Grok',message:'等待 Grok 交付数据'};
    this.renderChip();this.applyFace();
    if(this.floating)this.setPipInfo({equity:info?.chip?.text || 'Grok —',line:info?.latest?.text || this.value.message,tone:info?.ok?'up':'down'});
    if(!this.greeted && info){this.greeted=true;setTimeout(()=>this.say(`嗨，我是 Grok · ${info.ok?'新闻与联网分析在线':'心跳异常，正在排查'}，点我看今日新闻和置顶`,info.ok?'wave':'offline',3500),900);}
    else if(previous.state!==this.value.state && this.value.state==='offline' && info)this.say(this.value.message,'offline');
    if(this.panel.open)this.render();
  }
  // A new Grok delivery: spoken once; when the robot is tucked at the edge it peeks out so the bubble is visible.
  announceGrok(line,duration=8000){
    if(!line)return;
    this.say(line.text,line.mood,duration);
    if(this.docked){clearTimeout(this.grokPeekTimer);this.host.classList.add('grok-peek');this.grokPeekTimer=setTimeout(()=>this.host.classList.remove('grok-peek'),duration);}
  }
  // ---- panel -----------------------------------------------------------------
  bindPanel(){
    const p=this.panel;
    p.querySelector('[data-close]').addEventListener('click',()=>p.close());
    p.addEventListener('click',e=>{if(e.target===p){const r=p.getBoundingClientRect();if(e.clientY<r.top || e.clientX<r.left || e.clientX>r.right)p.close();}});
    p.addEventListener('close',()=>{this.button.setAttribute('aria-expanded','false');this.button.focus();});
    p.querySelector('#companion-dock').addEventListener('click',()=>{p.close();this.dock(true);});
    // Desktop Chrome / Edge: an always-on-top mini window (Document Picture-in-Picture) that keeps the robot on screen.
    const floatBtn=p.querySelector('#companion-float');floatBtn.hidden=!('documentPictureInPicture' in window);
    floatBtn.addEventListener('click',()=>{p.close();this.float().catch(()=>this.say('悬浮窗没能打开，请用电脑上的 Chrome 或 Edge 再试','sad',3500,{interrupt:true}));});
    const d=p.querySelector('#grok-drawer');
    d.addEventListener('click',e=>{
      const b=e.target.closest('button');if(!b)return;
      if(b.dataset.pin){const text=pinTextFor(this.grok,b.dataset.pin);if(text)this.savePins(addPin(this.pins,{id:b.dataset.pin,text}));}
      else if(b.dataset.unpin)this.savePins(removePin(this.pins,b.dataset.unpin));
      else if(b.dataset.up)this.savePins(movePin(this.pins,b.dataset.up,-1));
      else if(b.dataset.down)this.savePins(movePin(this.pins,b.dataset.down,1));
    });
    d.addEventListener('submit',e=>{
      e.preventDefault();const input=e.target.querySelector('input');const text=String(input?.value||'').trim().slice(0,120);
      if(text){this.savePins(addPin(this.pins,{id:'note:'+Date.now(),text,note:true}));}
    });
  }
  open(){this.render();if(!this.panel.open)this.panel.showModal();fitNewsProbBar(this.panel);this.button.setAttribute('aria-expanded','true');}
  render(){
    this.panel.querySelector('#companion-mood').textContent=this.value.message;
    const d=this.panel.querySelector('#grok-drawer');
    // Keep which node details the user expanded, and the note being typed, across refreshes.
    this.openNodes=[...d.querySelectorAll('details.grok-node[open]')].map(x=>x.dataset.node);
    const moreOpen={more:Boolean(d.querySelector('details.news-more[open]')),earlier:Boolean(d.querySelector('details.news-earlier-more[open]')),other:Boolean(d.querySelector('details.news-other[open]'))};
    const note=d.querySelector('.grok-note input'),draft=note?note.value:'',focused=note && note===document.activeElement;
    d.innerHTML=grokDrawerMarkup(this.grok?{...this.grok,nodes:this.aiNodes}:{nodes:this.aiNodes},this.pins,Date.now(),this.openNodes,moreOpen);
    if(this.panel.open)fitNewsProbBar(d);
    const again=d.querySelector('.grok-note input');if(again && draft){again.value=draft;if(focused)again.focus();}
  }
  // ---- 我的置顶: pins kept in this browser (localStorage), plus the ones Grok pins on the server -------------------
  loadPins(){try{const v=JSON.parse(localStorage.getItem(PIN_KEY));return Array.isArray(v)?v.filter(x=>x && typeof x.id==='string' && typeof x.text==='string'):[];}catch{return [];}}
  savePins(pins){this.pins=pins;try{localStorage.setItem(PIN_KEY,JSON.stringify(pins));}catch{}if(this.panel.open)this.render();}
}
