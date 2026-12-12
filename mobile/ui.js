"use strict";
const $=id=>document.getElementById(id);
const esc=x=>String(x??"").replace(/[&<>"']/g,k=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[k]));
const el=(tag,cls,txt)=>{const a=document.createElement(tag);a.className=cls;a.textContent=txt;return a};
const num=x=>Number(x.toFixed(6)).toLocaleString("ru-RU",{maximumFractionDigits:6});
let catalog,items,mode="recheck",wh=0,rows={},first={},filter="all",limit=50,busy=false,timer;
const modes={recheck:"Повтор с камерой",spot:"Первый подсчёт",full:"Полная инвентаризация"};
const batches={difference:"Разные остатки",name:"Один ли товар?",pack:"Уточнить фасовку",unpaired:"Без пары в YCLIENTS"};
let matches={};
const answers={same:"Один товар",different:"Разные товары",unsure:"Не уверен"};
const canMatch=p=>resolving()&&["name","pack"].includes(p.category);
const answerFor=p=>matches[p.id]?.answer;
const pairText=p=>answers[answerFor(p)]||"Нет ответа";
const resolving=()=>mode==="resolve";
const view=m=>m==="resolve"?catalog.resolve:catalog;
const held=r=>r.note.startsWith("Сверить:");
const complete=r=>r.done&&!held(r);
const ready=r=>resolving()?complete(r):r.done;
const evQty=p=>p.cards.reduce((s,c)=>s+c.qty,0);
const bothReady=p=>[0,1].every(w=>complete(read(p.id,w)));
function verdict(p){
 if(!bothReady(p))return "Нужны оба склада";
 const a=read(p.id,0),b=read(p.id,1),fact=total(a)+total(b);
 if(canMatch(p)&&answerFor(p)==="different")return "Разные товары";
 if((p.manual&&answerFor(p)!=="same")||a.note||b.note||[...a.scanned,...b.scanned].some(c=>!p.codes.includes(c)))return "Проверить вручную";
 if(p.yc[0]===total(a)&&p.yc[1]===total(b))return "Совпало с YCLIENTS";
 if(p.yc[0]+p.yc[1]===fact)return "Проверить распределение";
 return fact===evQty(p)?"Совпало с Эвотором":"Нужна повторная проверка"
}
const read=(id,w=wh)=>rows[w+":"+id]||{rev:0,marks:0,extra:"0",done:false,note:"",scanned:[]};
const total=r=>Number(r.extra)+r.marks;
const stock=()=>catalog.warehouses[wh];
const scope=()=>resolving()?catalog.resolve.items:mode==="full"?catalog.items:catalog[mode].map(k=>items.get(k));
const initial=(id,w=wh)=>first[w+":"+id];
const needsReview=(p,r)=>r?.note&&(r.note.startsWith("Сверить:")||p.initialLabel&&p.initialLabel!==p.label);
function previousLabel(id){
 const r=initial(id);
 if(!r?.done)return "Первый подсчёт не проводился";
 if(needsReview(items.get(id),r))return "Уточните товар. В первый раз записали «"+r.note+"».";
 return "Первый подсчёт · "+num(total(r))+" "+items.get(id).unit+(r.note?" · "+r.note:"");
}
const name=p=>(mode==="spot"&&p.initialLabel)||p.label||p.name;
const comparable=p=>p.factor===1&&p.unit==="шт"&&p.writeUnit==="шт";
const flag=(p,r)=>r.note||(p.manual&&answerFor(p)!=="same")||p.yc[wh]==null||r.scanned.some(code=>!p.codes.includes(code))||
 (mode==="recheck"&&initial(p.id)?.done&&(initial(p.id).note||r.done&&total(r)!==total(initial(p.id))))||
 (r.done&&comparable(p)&&total(r)!==p.yc[wh]);
const fmt=at=>new Date(at).toLocaleString("ru-RU",{day:"2-digit",month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit",timeZone:"Europe/Moscow"});
function toast(s){
 $("toast").textContent=s;$("toast").hidden=false;clearTimeout(timer);
 timer=setTimeout(()=>$("toast").hidden=true,3600)
}
function gate(){
 $("modal").close();$("gate").hidden=false;$("app").hidden=true;
 catalog=null;items=null;rows={};first={};matches={};$("list").replaceChildren();$("panel").replaceChildren();$("query").value="";
}
async function rpc(op,body={}){
 const res=await fetch("api",{method:"POST",headers:{"Content-Type":"application/json","X-Count":"1"},
   body:JSON.stringify({op,mode,wh,version:catalog?view(body.mode||mode)?.version:undefined,...body}),cache:"no-store"});
 let d;try{d=await res.json()}catch{throw Error("Нет связи с приложением. Обновите список и проверьте результат.")}
 if(res.status===401){
   gate();
   if(op==="catalog")throw Error("");
 }
 if(!res.ok)throw Error(d.error||"Не удалось сохранить. Обновите список.");
 return d
}
function showError(e){
 const s=e instanceof TypeError?"Связь прервалась. Обновите список, прежде чем повторять.":e.message;
 if(!$("gate").hidden)$("loginError").textContent=s;
 else if($("modal").open&&$("err"))$("err").textContent=s;
 else toast(s)
}
async function run(fn){
 if(busy)return;
 busy=true;
 try{await fn()}catch(e){showError(e)}finally{busy=false}
}
function setRows(data){for(const r of data)rows[r.wh+":"+r.id]=r}
async function resync(next=mode){
 const saved=await rpc("state",{mode:next});
 const prior=next==="recheck"?await rpc("state",{mode:"spot"}):[];
 matches=next==="resolve"?await rpc("matches",{mode:next}):{};
 first=Object.fromEntries(prior.map(r=>[r.wh+":"+r.id,r]));
 mode=next;items=new Map(view(mode).items.map(p=>[p.id,p]));
 rows={};setRows(saved);$("modal").close();
 $("app").hidden=false;$("gate").hidden=true;reset();
}
async function boot(){
 catalog=await rpc("catalog");
 if(catalog.resolve)modes.resolve="Сверка остатков";else delete modes.resolve;
 if(catalog.resolve&&sessionStorage.getItem("queue")!==catalog.resolve.version){
   sessionStorage.setItem("queue",catalog.resolve.version);
   sessionStorage.setItem("countMode","resolve");sessionStorage.setItem("warehouse","0")
 }
 wh=Number(sessionStorage.getItem("warehouse")==="1");
 const selected=sessionStorage.getItem("countMode");
 await resync(Object.hasOwn(modes,selected)?selected:catalog.resolve?"resolve":"recheck");
}
$("login").onsubmit=e=>{e.preventDefault();run(async()=>{
 const password=$("password").value;$("password").value="";
 await rpc("login",{password});$("loginError").textContent="";await boot()
})};
function reset(){filter=resolving()?"todo":"all";$("group").value="";$("query").value="";limit=50;render();window.scrollTo(0,0)}
function renderQueue(all){
 $("closeBar").hidden=$("both").hidden=$("tasks").hidden=!resolving();
 if(!resolving())return;
 const both=all.filter(bothReady).length,wait=all.filter(p=>held(read(p.id))).length;
 $("both").textContent="Оба склада · "+both+" из "+all.length+(wait?"   /   Отложено здесь · "+wait:"");
 const select=$("group"),selected=select.value;
 select.replaceChildren();
 for(const [id,title] of Object.entries({"":"Весь список",...batches})){
   const group=all.filter(p=>!id||p.category===id);
   if(group.length)select.add(new Option(title+" · "+group.filter(p=>complete(read(p.id))).length+" из "+group.length,id))
 }
 select.value=selected;
 for(const [id,kind,label] of [["names","name","Пары"],["packs","pack","Фасовка"]]){
   const list=all.filter(p=>p.category===kind),answered=list.filter(p=>answerFor(p)).length;
   $(id).hidden=!list.length;$(id).textContent=label+" · "+answered+" из "+list.length;
   $(id).onclick=()=>openPairs(kind)
 }
 const close=$("finishList"),blocked=$("query").value.trim()||!["all","todo"].includes(filter);
 const left=all.filter(p=>(!selected||p.category===selected)&&!ready(read(p.id))).length;
 close.disabled=!!blocked;
 close.textContent=blocked?"Для завершения сбросьте поиск и откройте «Все»":
  (left?(selected?"Завершить раздел":"Завершить список"):"Проверить заполнение")+" · "+stock();
 const pending=all.some(p=>!complete(read(p.id)));
 $("prompt").textContent=!pending?(both===all.length?"Оба склада пройдены. Результаты сохранены.":"Перейдите на склад «"+catalog.warehouses[1-wh]+"»."):
   "Считайте только "+(wh?"то, что у мастеров.":"витрину и запас на продажу.")+" Нули можно поставить разом при завершении. Сомневаетесь — отложите."
}
function render(){
 const all=scope(),done=all.filter(p=>ready(read(p.id))).length;
 renderQueue(all);
 $("scope").textContent=modes[mode]+" ▾";
 $("whTitle").textContent=stock();$("fraction").textContent=done+" / "+all.length;
 $("progress").max=all.length;$("progress").value=done;
 $("remain").textContent=done===all.length?"Список пройден":"Осталось "+(all.length-done);
 $("done").textContent="Готово "+Math.round(done/all.length*100)+"%";
 $("stamp").textContent="Снимок YC "+fmt(view(mode).at)+" МСК · Эвотор "+fmt(view(mode).evAt)+" МСК";
 for(let j=0;j<2;j++){
   const btn=$("w"+j);btn.textContent=catalog.warehouses[j];
   btn.classList.toggle("active",wh===j);btn.setAttribute("aria-pressed",wh===j)
 }
 for(const f of ["all","todo","finished","review"])$(f).classList.toggle("active",filter===f);
 const words=$("query").value.toLowerCase().trim().split(/\s+/);
 const list=$("list");list.replaceChildren();let n=0;
 all.forEach((p,i)=>{
   const r=read(p.id);
   if(resolving()&&$("group").value&&p.category!==$("group").value)return;
   if(filter==="finished"&&!ready(r)||filter==="todo"&&ready(r)||filter==="review"&&!flag(p,r))return;
   const source=[name(p),p.name,p.category,p.id,p.article,...p.codes,...p.cards.flatMap(q=>[q.name,q.article])].join(" ").toLowerCase();
   if(words.some(w=>!source.includes(w)))return;
   if(++n>limit)return;
   const b=el("button","card"+(ready(r)?" checked":""));
   b.append(el("span","index",ready(r)?"✓":String(i+1).padStart(2,"0")));
   const title=el("span","title",name(p));
   const hint=p.manual?"Проверить название и объём":!p.yc.some(x=>x!=null)?"Только в Эвоторе":p.codes.length?"Код …"+p.codes[0].slice(-6):"Вручную · "+(p.category||"без кода");
   title.append(el("small",held(r)?"issue":"",held(r)?"Отложено · "+r.note.slice(8):r.done?"Готово":r.marks?"Сканирование начато":resolving()?batches[p.category]+(p.article?" · "+p.article:""):hint));
   if(resolving()&&complete(read(p.id,1-wh)))title.append(el("small","lineage",bothReady(p)?verdict(p):"Второй склад проверен"));
   if(canMatch(p))title.append(el("small","prior","Пара · "+pairText(p)));
   if(resolving()&&r.batch)title.append(el("small","lineage",r.marks?"Завершено по маркам":"Ноль при завершении"));
   if(mode==="recheck"&&initial(p.id)?.done)title.append(el("small","prior",previousLabel(p.id)));
   b.append(title);
   if(r.done||r.marks)b.append(el("span","pill"+(flag(p,r)?" warn":""),r.note.startsWith("Сверить:")?"?":num(total(r))+" "+p.unit));
   b.append(el("span","arrow","›"));b.onclick=()=>detail(p);list.append(b)
 });
 if(!n)list.append(el("p","blank",filter==="todo"&&!$("query").value?"В этом списке больше нет непроверенных позиций.":"Нет подходящих позиций. Проверьте фильтр и склад."));
 $("more").hidden=n<=limit
}
for(let j=0;j<2;j++)$("w"+j).onclick=()=>{wh=j;sessionStorage.setItem("warehouse",j);reset()};
for(const f of ["all","todo","finished","review"])$(f).onclick=()=>{filter=f;limit=50;render()};
$("query").oninput=()=>{limit=50;render()};
$("group").onchange=()=>{limit=50;$("query").value="";render()};
$("more").onclick=()=>{limit+=70;render()};
function panel(title,body){
 stopCamera();
 $("panel").innerHTML='<div class="spread"><h2>'+esc(title)+'</h2><button class="close" id="close" aria-label="Закрыть">×</button></div><div class="error" id="err" role="alert"></div>'+body;
 $("close").onclick=()=>{if(!busy)$("modal").close()};
 if(!$("modal").open)$("modal").showModal();$("modal").scrollTop=0
}
$("modal").oncancel=e=>{if(busy)e.preventDefault()};
$("modal").onclose=()=>{if(!$("modal").open){stopCamera();$("panel").replaceChildren()}};
async function change(p,op,body={}){
 const result=await rpc(op,{id:p.id,event:crypto.randomUUID(),rev:read(p.id).rev,...body});
 setRows(result.rows);render()
}
function info(p){
 const ev=p.cards.map(c=>"<li>"+esc(c.name)+" · "+esc(c.qty??"—")+" · "+(c.sell?"в продаже":"продажа выключена")+"</li>").join("");
 const values=p.yc.map((v,i)=>esc(catalog.warehouses[i])+" — "+(v==null?"нет пары":num(v))).join("<br>");
 const sum=comparable(p)&&!p.yc.includes(null)?"<br>Вместе — "+num(p.yc[0]+p.yc[1])+" шт.":"";
 const recap=resolving()?'<div class="combined"><strong>'+esc(verdict(p))+'</strong><small>'+catalog.warehouses.map((w,j)=>esc(w)+" · "+(complete(read(p.id,j))?num(total(read(p.id,j))):"ожидает")).join(" / ")+'</small></div>':"";
 return recap+"<details><summary>Данные для сверки</summary><p>"+esc(p.name)+"</p><p>"+values+sum+"</p>"+
 (p.codes.length?"<p>GTIN · "+p.codes.join(", ")+"</p>":"")+(ev?"<strong>Эвотор</strong><ul>"+ev+"</ul>":"")+"</details>"
}
function detail(p){
 const r=read(p.id);
 const matchBtn=canMatch(p)?'<button id="comparePair" class="soft answer">Сравнить карточки · '+esc(pairText(p))+'</button>':"";
 const intro='<p>'+esc(stock())+' · '+esc(p.unit)+'</p>'+
   matchBtn+
   (mode==="recheck"?'<div class="prior"><strong>'+esc(previousLabel(p.id))+'</strong><br>Повтор считаем с нуля. Первое количество не прибавляется.</div>':'')+
   (resolving()?'<div class="notice'+(p.manual?' warn':'')+'">'+esc(p.hint)+'</div>':p.manual?'<div class="notice">Проверьте название и объём на упаковке. Связь между каталогами предварительная.</div>':'');
 if(r.done){
   panel(name(p),intro+'<div class="tone"><strong>'+(r.note.startsWith("Сверить:")?"На проверке":"Посчитано "+num(total(r))+" "+esc(p.unit))+'</strong><p>'+esc(r.note)+'</p></div><button id="edit" class="soft">Исправить подсчёт</button>'+info(p));
   if(matchBtn)$("comparePair").onclick=()=>openPairs(p.category,p);
   $("edit").onclick=()=>run(async()=>{await change(p,"reopen");detail(p)});return
 }
 const unusual=!comparable(p);
 panel(name(p),intro+
   '<button class="primary" id="scanHere"><svg><use href="#cameraIcon"/></svg>Сканировать камерой</button>'+
   '<div class="tone spread"><div>По маркам<br><strong>'+r.marks+' шт.</strong></div>'+(r.marks?'<button id="undo" class="danger">Убрать последнюю</button>':'')+'</div>'+
   (unusual?'<p class="small">Целая упаковка — 1 '+esc(p.unit)+'. Открытые упаковки опишите в примечании. Коэффициент YC — '+esc(p.factor)+' '+esc(p.writeUnit)+'.</p>':'')+
   '<label>Дополнительно вручную, '+esc(p.unit)+'<input inputmode="decimal" id="extra" value="'+esc(r.extra)+'"></label>'+
   '<small>Только то, что не вошло в число по маркам. Если ничего нет, оставьте 0.</small>'+
   '<label>Примечание<textarea id="note" maxlength="225" placeholder="Например, один флакон открыт">'+esc(r.note.replace(/^Сверить: /,""))+'</textarea></label>'+
   '<button id="finish" class="primary"></button><button id="uncertain" class="soft">Отложить для проверки</button>'+info(p));
 const update=()=>{
   const q=Number($("extra").value.replace(",","."));
   $("finish").textContent=Number.isFinite(q)&&q>=0?"Готово · "+num(r.marks+q)+" "+p.unit:"Проверьте количество"
 };$("extra").oninput=update;update();
 const dirty=()=>$("extra").value!==r.extra||$("note").value!==r.note.replace(/^Сверить: /,"");
 if(matchBtn)$("comparePair").onclick=()=>{if(!dirty()||confirm("Несохранённые поля будут сброшены. Открыть сравнение?"))openPairs(p.category,p)};
 $("scanHere").onclick=()=>{if(!dirty()||confirm("Несохранённые поля будут сброшены. Открыть камеру?"))camera(p)};
 if(r.marks)$("undo").onclick=()=>run(async()=>{
   if(!confirm("Убрать последнюю отсканированную упаковку? Несохранённые поля будут сброшены."))return;
   await change(p,"undo");detail(p)
 });
 const save=review=>run(async()=>{
   const note=$("note").value.trim();
   if(review&&!note)throw Error("Напишите причину в примечании.");
   const extra=$("extra").value;
   if(!review&&!r.marks&&Number(extra.replace(",","."))===0&&!confirm("На складе «"+stock()+"» этой позиции нет?"))return;
   await change(p,"save",{extra,note:(review?"Сверить: ":"")+note});
   $("modal").close();toast((review?"Отложено · ":"Сохранено · ")+stock())
 });
 $("finish").onclick=()=>save(false);$("uncertain").onclick=()=>save(true)
}
async function acceptCode(p,raw,active=()=>$("modal").open){
 const d=await rpc("identify",{raw});
 if(!active())return null;
 const ids=d.candidates;
 if(p&&ids.length&&!ids.includes(p.id))throw Error("Код другого товара. Отложите эту упаковку.");
 const id=p?.id||(ids.length===1?ids[0]:null);
 if(!id)throw Error(ids.length?"Несколько карточек. Выберите нужную по названию.":"Нет в списке. Найдите по названию и сканируйте из карточки.");
 const target=items.get(id);
 if(!d.marked){
   detail(target);$("err").textContent="Линейный штрихкод только нашёл товар. Количество не изменилось.";return null
 }
 if(read(id).done)throw Error("Уже готово. Для изменений откройте позицию в списке.");
 if(Number(read(id).extra)>0&&!confirm("Здесь уже есть ручное количество. Добавить к нему отдельную упаковку?"))return null;
 if(!ids.length&&!confirm("Новый GTIN "+d.code+". На упаковке точно «"+name(target)+"»? Код будет записан для проверки."))return null;
 if(!p&&!confirm("Добавить одну упаковку «"+name(target)+"» на склад «"+stock()+"»?"))return null;
 if(!active())return null;
 await change(target,"scan",{raw,confirm:!ids.length});
 return target
}
function scanner(p,message=""){
 panel(p?name(p):"Сканирование",'<p>'+esc(stock())+' · '+(p?"По маркам <strong>"+read(p.id).marks+"</strong>":"Первая марка откроет карточку")+'</p>'+
   '<label>Сканируйте квадратный код<input autocomplete="off" spellcheck="false" id="scanfield" type="password" inputmode="none" placeholder="Сканер готов"></label>'+
   '<div class="small">Bluetooth · английская раскладка · Enter после кода</div><div class="notice" id="feedback" aria-live="polite">'+esc(message||"Каждая упаковка учитывается один раз.")+'</div>'+
   '<button class="soft" id="send">Прочитать код</button>'+(p?'<button class="primary" id="back">К количеству</button>':''));
 const field=$("scanfield");
 field.focus();
 const send=()=>{
   const raw=field.value;field.value="";
   if(!raw)return;
   if(busy){$("err").textContent="Подождите и повторите последний код.";return}
   run(async()=>{
     $("err").textContent="";$("feedback").textContent="Читаю…";
     try{
       const target=await acceptCode(p,raw);
       if(target)scanner(target,"✓ Учтено +1. Для следующей упаковки сканируйте ещё раз.");
       else if($("feedback"))$("feedback").textContent="Количество не изменилось.";
     }catch(e){if($("feedback"))$("feedback").textContent="Новая упаковка не подтверждена.";field.focus();throw e}
   })
 };
 field.onkeydown=e=>{if(e.key==="Enter"||e.key==="Tab"){e.preventDefault();send()}};
 $("send").onclick=send;if(p)$("back").onclick=()=>{if(!busy)detail(p)}
}
$("scanBtn").onclick=()=>camera();
function openPairs(kind,from){
 const options=scope().filter(p=>p.category===kind);
 const first=from||options.find(p=>!answerFor(p))||options[0];
 if(!first)return;
 const show=p=>{
   const index=options.indexOf(p),current=answerFor(p);
   const block=(source,title,article)=>'<div class="compare"><small>'+esc(source)+'</small>'+esc(title)+
     (article?'<aside>Артикул '+esc(article)+'</aside>':'')+'</div>';
   const help=kind==="pack"?"Сверьте число штук, объём и состав набора.":"Сверьте линейку, средство и объём. Регистр букв не важен. Пометка «проф.» означает использование у мастеров.";
   panel(kind==="pack"?"Одинаковая фасовка?":"Это один товар?",
    '<p class="small">'+help+' Ответ общий для двух складов. Названия и остатки в базах сохранятся без изменений.</p>'+
    block("YCLIENTS",p.name,p.article)+p.cards.map(c=>block("Эвотор",c.name,c.article)).join("")+
    '<div class="prior">'+esc(kind==="pack"?"Если состав упаковки пока неизвестен, выберите «Не уверен».":p.hint.includes("разные штрихкоды")?"Штрихкоды различаются. Сверьте упаковку. При сомнении выберите «Не уверен».":"Выберите, относятся ли обе карточки к одному средству в одной фасовке.")+'</div>'+
    Object.entries(answers).map(([id,title])=>'<button id="answer-'+id+'" class="'+(id==="same"?"primary":"soft")+
    (current===id?" chosen":"")+'" aria-pressed="'+(current===id)+'">'+(current===id?"✓ ":"")+esc(title)+'</button>').join("")+
    '<div class="pairNav"><button id="prevPair">‹ Назад</button><strong>'+(index+1)+' из '+options.length+'</strong><button id="nextPair">Далее ›</button></div>');
   $("prevPair").disabled=index===0;$("nextPair").disabled=index===options.length-1;
   $("prevPair").onclick=()=>{if(!busy)show(options[index-1])};
   $("nextPair").onclick=()=>{if(!busy)show(options[index+1])};
   for(const id of Object.keys(answers))$("answer-"+id).onclick=()=>run(async()=>{
     matches=await rpc("match",{id:p.id,answer:id,rev:matches[p.id]?.rev||0});
     render();
     if(from){detail(from);return}
     const next=options.slice(index+1).concat(options.slice(0,index)).find(x=>!answerFor(x));
     if(next)show(next);
     else{$("modal").close();toast("Ответы сохранены для обоих складов.")}
   })
 };
 show(first)
}
$("finishList").onclick=()=>run(async()=>{
 const group=$("group").value,where=wh;
 const data=await rpc("preview",{group});
 if(where!==wh||group!==$("group").value||$("finishList").disabled)return;
 const explain=(keys,label)=>keys.length?'<details><summary>'+esc(label)+' · '+keys.length+
   '</summary><ol class="batchList">'+keys.map(k=>'<li>'+esc(name(items.get(k)))+'</li>').join("")+'</ol></details>':"";
 panel("Завершить пересчёт?",'<p><strong>'+esc(stock())+' · '+esc(batches[group]||"Весь список")+'</strong> · '+data.size+' поз.</p>'+
   '<div class="notice">После полного обхода склада можно поставить 0 всем нетронутым позициям. Учитывается весь выбранный раздел, включая строки за кнопкой «Показать ещё».</div>'+
   explain(data.zeros,"Получат ноль")+explain(data.scanned,"Есть сканы без подтверждения")+
   (data.scanned.length?'<label class="optIn"><input type="checkbox" id="includeMarks" checked>Завершить и по сканам · '+data.marks+' шт. Их количество сохранится.</label>':'')+
   explain(data.pending,"Останутся на проверке")+
   '<p class="small">Ручные результаты, отложенные позиции и второй склад не изменятся. Ответы по парам остаются отдельными. Данные не отправляются в Эвотор и YCLIENTS.</p>'+
   (data.zeros.length||data.scanned.length?'<button id="applyBatch" class="primary"></button>':'<p>Пустых позиций для заполнения нет.</p>')+
   (data.revert.length?'<button id="undoBatch" class="danger">Отменить последнее заполнение · '+data.revert.length+'</button>':'')+
   '<button id="cancelBatch" class="soft">Вернуться к списку</button>');
 const apply=undo=>run(async()=>{
   if(undo&&!confirm("Открыть заново позиции последнего заполнения на складе «"+stock()+"»? Сканы и последующие правки сохранятся."))return;
   const result=await rpc(undo?"undo_batch":"finish_list",{wh:where,group,stamp:data.stamp,finishScans:!!$("includeMarks")?.checked});
   rows={};setRows(result.rows);$("modal").close();filter="todo";limit=50;render();window.scrollTo(0,0);
   toast((undo?"Открыто заново · ":"Завершено · ")+result.changed+" поз.")
 });
 if($("applyBatch")){
   const update=()=>{
     const n=data.zeros.length+($("includeMarks")?.checked?data.scanned.length:0);
     $("applyBatch").disabled=!n;
     $("applyBatch").textContent="Завершить "+n+" поз. · ноль у "+data.zeros.length
   };
   if($("includeMarks"))$("includeMarks").onchange=update;
   update();$("applyBatch").onclick=()=>apply(false)
 }
 if($("undoBatch"))$("undoBatch").onclick=()=>apply(true);
 $("cancelBatch").onclick=()=>{if(!busy)$("modal").close()}
});
function csv(){
 const heading=["Склад","ID","Название","Статус","По маркам","Вручную","Всего","Ед.","Остаток YC (API)","Эвотор по карточкам","GTIN каталога","GTIN сканов","Комментарий","Изменено (МСК)"];
 const safe=v=>{let s=String(v??"");if(typeof v==="string"&&/^\s*[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'};
 const lines=[heading];
 if(resolving())heading.push("Раздел","Артикул YC","Факт по обоим складам","Эвотор всего","Результат","Ответ по паре","Завершение списком");
 if(mode==="recheck")heading.push("Исходное название","Первый подсчёт","Примечание первого подсчёта","Повтор минус первый");
 for(const p of scope())for(const w of [0,1]){
   const r=read(p.id,w),hold=r.note.startsWith("Сверить:");
   lines.push([catalog.warehouses[w],p.id,name(p),hold?"Проверить":r.done?"Готово":r.rev?"В работе":"Не считали",
     r.marks,r.extra,r.done&&!hold?total(r):"",p.unit,p.yc[w],p.cards.map(c=>c.id+" = "+c.qty).join(" / "),
     p.codes.join(" / "),[...new Set(r.scanned)].join(" / "),r.note,r.changed?fmt(r.changed*1000):""])
   if(resolving())lines.at(-1).push(batches[p.category],p.article,bothReady(p)?total(read(p.id,0))+total(read(p.id,1)):"",evQty(p),verdict(p),canMatch(p)?pairText(p):"",r.batch?"Да":"");
   if(mode==="recheck"){
     const a=initial(p.id,w);
     const compare=a?.done&&!needsReview(p,a)&&r.done&&!hold;
     lines.at(-1).push(a?p.initialLabel||name(p):"",a?.done?total(a):"",a?.note||"",compare?total(r)-total(a):"");
   }
 }
 const url=URL.createObjectURL(new Blob(["\ufeff"+lines.map(row=>row.map(safe).join(";")).join("\r\n")],{type:"text/csv;charset=utf-8"}));
 const a=document.createElement("a");a.href=url;a.download="inventory-"+mode+"-"+new Date().toISOString().slice(0,10)+".csv";a.click();
 setTimeout(()=>URL.revokeObjectURL(url),2000)
}
$("menuBtn").onclick=()=>{
 panel("Пересчёт",'<p>'+catalog.warehouses.map((v,i)=>esc(v)+" · "+scope().filter(p=>ready(read(p.id,i))).length+" из "+scope().length).join("<br>")+'</p>'+
   '<button class="primary" id="refresh">Обновить результаты</button><button id="hardware" class="soft">Внешний сканер</button><button class="soft" id="export">Скачать CSV обоих складов</button>'+
   (resolving()&&catalog.resolve.review.length?'<button class="soft" id="owner">Проверка карточек · '+catalog.resolve.review.length+'</button>':'')+
   '<h3>Выбрать пересчёт</h3>'+Object.entries(modes).map(([id,label])=>'<button class="soft" id="select-'+id+'">'+(mode===id?"✓ ":"")+label+'</button>').join("")+
   '<p class="small">У каждого пересчёта свой список и свои результаты. Смена режима сохраняет введённые данные.</p>'+
   '<button class="danger" id="logout">Выйти</button>');
 $("refresh").onclick=()=>run(()=>resync());
 if($("owner"))$("owner").onclick=()=>panel("Проверка карточек",'<p>Количество совпало. Владельцу нужно проверить настройки или описание. Повторно считать эти позиции не нужно.</p>'+catalog.resolve.review.map(p=>'<div class="reviewItem">'+esc(p.label)+'<small>'+esc(p.note)+'</small></div>').join(""));
 $("hardware").onclick=()=>scanner();
 for(const id of Object.keys(modes))$("select-"+id).onclick=()=>run(async()=>{await resync(id);sessionStorage.setItem("countMode",mode)});
 $("export").onclick=()=>run(async()=>{await resync();csv()});
 $("logout").onclick=()=>run(async()=>{await rpc("logout");sessionStorage.removeItem("countMode");sessionStorage.removeItem("warehouse");gate()})
};
$("scope").onclick=()=>$("menuBtn").click();
$("guideBtn").onclick=()=>{
 panel("Как считать",'<ol><li>Сначала выберите «'+esc(catalog.warehouses[0])+'». Проверьте запас для продажи и витрину.</li>'+
  '<li>Нажмите на товар, сверьте название и объём. Выберите «Сканировать камерой» и разрешите доступ. Наведите рамку на квадратную марку.</li>'+
  '<li>Дождитесь «Учтено +1», затем нажмите «Следующая упаковка». Можно также выбрать фото. Если марка одна на весь набор, отложите его для проверки.</li>'+
  '<li>Нажмите «К количеству». Вручную добавьте только упаковки, которые не попали в число по маркам. Открытые флаконы отметьте в примечании.</li>'+
  '<li>Нажмите «Готово». Сомневаетесь — напишите причину и отложите для проверки.</li>'+
  (resolving()?'<li>Когда проверили весь склад, выберите «Весь список» и нажмите «Завершить список». Разверните список нулей, проверьте его и подтвердите. Для одного раздела выберите его в списке.</li><li>Кнопки «Пары» и «Фасовка» открывают сравнение двух карточек. На каждый вопрос ответьте один раз для обоих складов.</li>':'<li>Если товара нет, подтвердите 0.</li>')+
  '<li>Выберите «'+esc(catalog.warehouses[1])+'» и пройдите тот же список у мастеров. Одну упаковку нельзя посчитать дважды.</li></ol>'+
  '<div class="notice">Записи не меняют склад в учётных системах и не выводят марки из оборота.</div>')
};
window.addEventListener("offline",()=>showError(Error("Нет сети. Остановите подсчёт до восстановления связи.")));
run(boot);
