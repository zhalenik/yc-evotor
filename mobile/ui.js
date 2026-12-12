"use strict";
const $=id=>document.getElementById(id);
const esc=x=>String(x??"").replace(/[&<>"']/g,k=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[k]));
const el=(tag,cls,txt)=>{const a=document.createElement(tag);a.className=cls;a.textContent=txt;return a};
const num=x=>Number(x.toFixed(6)).toLocaleString("ru-RU",{maximumFractionDigits:6});
let catalog,items,mode="spot",wh=0,rows={},filter="all",limit=50,busy=false,timer;
const read=(id,w=wh)=>rows[w+":"+id]||{rev:0,marks:0,extra:"0",done:false,note:"",scanned:[]};
const total=r=>Number(r.extra)+r.marks;
const stock=()=>catalog.warehouses[wh];
const scope=()=>mode==="spot"?catalog.spot.map(k=>items.get(k)):catalog.items;
const name=p=>p.label||p.name;
const comparable=p=>p.factor===1&&p.unit==="шт"&&p.writeUnit==="шт";
const flag=(p,r)=>r.note||p.manual||p.yc[wh]==null||r.scanned.some(code=>!p.codes.includes(code))||(r.done&&comparable(p)&&total(r)!==p.yc[wh]);
const fmt=at=>new Date(at).toLocaleString("ru-RU",{day:"2-digit",month:"2-digit",year:"numeric",hour:"2-digit",minute:"2-digit",timeZone:"Europe/Moscow"});
function toast(s){
 $("toast").textContent=s;$("toast").hidden=false;clearTimeout(timer);
 timer=setTimeout(()=>$("toast").hidden=true,3600)
}
function gate(){
 $("modal").close();$("gate").hidden=false;$("app").hidden=true;
 catalog=null;items=null;rows={};$("list").replaceChildren();$("panel").replaceChildren();$("query").value="";
}
async function rpc(op,body={}){
 const res=await fetch("api",{method:"POST",headers:{"Content-Type":"application/json","X-Count":"1"},
   body:JSON.stringify({op,mode,wh,version:catalog?.version,...body}),cache:"no-store"});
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
 mode=next;rows={};setRows(saved);$("modal").close();
 $("app").hidden=false;$("gate").hidden=true;reset();
}
async function boot(){
 catalog=await rpc("catalog");items=new Map(catalog.items.map(p=>[p.id,p]));
 wh=Number(sessionStorage.getItem("warehouse")==="1");
 await resync(sessionStorage.getItem("mode")==="full"?"full":"spot");
}
$("login").onsubmit=e=>{e.preventDefault();run(async()=>{
 const password=$("password").value;$("password").value="";
 await rpc("login",{password});$("loginError").textContent="";await boot()
})};
function reset(){filter="all";$("query").value="";limit=50;render();window.scrollTo(0,0)}
function render(){
 const all=scope(),done=all.filter(p=>read(p.id).done).length;
 $("scope").textContent=mode==="spot"?"Выборочная проверка":"Полная инвентаризация";
 $("whTitle").textContent=stock();$("fraction").textContent=done+" / "+all.length;
 $("progress").max=all.length;$("progress").value=done;
 $("remain").textContent=done===all.length?"Список пройден":"Осталось "+(all.length-done);
 $("done").textContent="Готово "+Math.round(done/all.length*100)+"%";
 $("stamp").textContent="Снимок YC "+fmt(catalog.at)+" МСК · Эвотор "+fmt(catalog.evAt)+" МСК";
 for(let j=0;j<2;j++){
   const btn=$("w"+j);btn.textContent=catalog.warehouses[j];
   btn.classList.toggle("active",wh===j);btn.setAttribute("aria-pressed",wh===j)
 }
 for(const f of ["all","todo","finished","review"])$(f).classList.toggle("active",filter===f);
 const words=$("query").value.toLowerCase().trim().split(/\s+/);
 const list=$("list");list.replaceChildren();let n=0;
 all.forEach((p,i)=>{
   const r=read(p.id);
   if(filter==="finished"&&!r.done||filter==="todo"&&r.done||filter==="review"&&!flag(p,r))return;
   const source=[name(p),p.name,p.category,p.id,...p.codes,...p.cards.map(q=>q.name)].join(" ").toLowerCase();
   if(words.some(w=>!source.includes(w)))return;
   if(++n>limit)return;
   const b=el("button","card"+(r.done?" checked":""));
   b.append(el("span","index",r.done?"✓":String(i+1).padStart(2,"0")));
   const title=el("span","title",name(p));
   const hint=p.manual?"Проверить название и объём":!p.yc.some(x=>x!=null)?"Только в Эвоторе":p.codes.length?"Код …"+p.codes[0].slice(-6):"Вручную · "+(p.category||"без кода");
   title.append(el("small","",r.note.startsWith("Сверить:")?"На проверке":r.done?"Готово":r.marks?"Сканирование начато":hint));
   b.append(title);
   if(r.done||r.marks)b.append(el("span","pill"+(flag(p,r)?" warn":""),r.note.startsWith("Сверить:")?"?":num(total(r))+" "+p.unit));
   b.append(el("span","arrow","›"));b.onclick=()=>detail(p);list.append(b)
 });
 if(!n)list.append(el("p","blank",filter==="todo"?"Здесь пока нет непроверенных позиций.":"Нет подходящих позиций. Проверьте фильтр и склад."));
 $("more").hidden=n<=limit
}
for(let j=0;j<2;j++)$("w"+j).onclick=()=>{wh=j;sessionStorage.setItem("warehouse",j);reset()};
for(const f of ["all","todo","finished","review"])$(f).onclick=()=>{filter=f;limit=50;render()};
$("query").oninput=()=>{limit=50;render()};
$("more").onclick=()=>{limit+=70;render()};
function panel(title,body){
 $("panel").innerHTML='<div class="spread"><h2>'+esc(title)+'</h2><button class="close" id="close" aria-label="Закрыть">×</button></div><div class="error" id="err" role="alert"></div>'+body;
 $("close").onclick=()=>{if(!busy)$("modal").close()};
 if(!$("modal").open)$("modal").showModal();$("modal").scrollTop=0
}
$("modal").oncancel=e=>{if(busy)e.preventDefault()};
$("modal").onclose=()=>{if(!$("modal").open)$("panel").replaceChildren()};
async function change(p,op,body={}){
 const result=await rpc(op,{id:p.id,event:crypto.randomUUID(),rev:read(p.id).rev,...body});
 setRows(result.rows);render()
}
function info(p){
 const ev=p.cards.map(c=>"<li>"+esc(c.name)+" · "+esc(c.qty??"—")+" · "+(c.sell?"в продаже":"продажа выключена")+"</li>").join("");
 const values=p.yc.map((v,i)=>esc(catalog.warehouses[i])+" — "+(v==null?"нет пары":num(v))).join("<br>");
 const sum=comparable(p)&&!p.yc.includes(null)?"<br>Вместе — "+num(p.yc[0]+p.yc[1])+" шт.":"";
 return "<details><summary>Данные для сверки</summary><p>"+esc(p.name)+"</p><p>"+values+sum+"</p>"+
 (p.codes.length?"<p>GTIN · "+p.codes.join(", ")+"</p>":"")+(ev?"<strong>Эвотор</strong><ul>"+ev+"</ul>":"")+"</details>"
}
function detail(p){
 const r=read(p.id);
 const intro='<p>'+esc(stock())+' · '+esc(p.unit)+'</p>'+(p.manual?'<div class="notice">Проверьте название и объём на упаковке. Связь между каталогами предварительная.</div>':'');
 if(r.done){
   panel(name(p),intro+'<div class="tone"><strong>'+(r.note.startsWith("Сверить:")?"На проверке":"Посчитано "+num(total(r))+" "+esc(p.unit))+'</strong><p>'+esc(r.note)+'</p></div><button id="edit" class="soft">Исправить подсчёт</button>'+info(p));
   $("edit").onclick=()=>run(async()=>{await change(p,"reopen");detail(p)});return
 }
 const unusual=!comparable(p);
 panel(name(p),intro+
   '<button class="primary" id="scanHere">Сканировать марку</button>'+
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
 $("scanHere").onclick=()=>{if(!dirty()||confirm("Несохранённые поля будут сброшены. Открыть сканер?"))scanner(p)};
 if(r.marks)$("undo").onclick=()=>run(async()=>{
   if(!confirm("Убрать последнюю отсканированную упаковку? Ручной ввод будет сброшен."))return;
   await change(p,"undo");detail(p)
 });
 const save=review=>run(async()=>{
   const note=$("note").value.trim();
   if(review&&!note)throw Error("Напишите причину в примечании.");
   const extra=$("extra").value;
   if(!review&&!r.marks&&Number(extra.replace(",","."))===0&&!confirm("На складе «"+stock()+"» этой позиции нет?"))return;
   await change(p,"save",{extra,note:(review?"Сверить: ":"")+note});
   $("modal").close();toast("Сохранено · "+stock())
 });
 $("finish").onclick=()=>save(false);$("uncertain").onclick=()=>save(true)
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
       const d=await rpc("identify",{raw});
       if(!$("modal").open)return;
       const ids=d.candidates;
       if(p&&ids.length&&!ids.includes(p.id))throw Error("Код другого товара. Отложите эту упаковку.");
       const id=p?.id||(ids.length===1?ids[0]:null);
       if(!id)throw Error(ids.length?"Несколько карточек. Выберите нужную по названию.":"Нет в списке. Найдите по названию и сканируйте из карточки.");
       const target=items.get(id);
       if(!d.marked){
         detail(target);$("err").textContent="Линейный штрихкод только нашёл товар. Количество не изменилось.";return
       }
       if(!ids.length&&!confirm("Новый GTIN "+d.code+". На упаковке точно «"+name(target)+"»? Код будет записан для проверки."))return scanner(p);
       if(!p&&!confirm("Добавить одну упаковку «"+name(target)+"» на склад «"+stock()+"»?"))return scanner(p);
       if(read(id).done)throw Error("Уже готово. Для изменений откройте позицию в списке.");
       await change(target,"scan",{raw,confirm:!ids.length});
       scanner(target,"✓ Учтено +1. Для следующей упаковки сканируйте ещё раз.");
     }catch(e){if($("feedback"))$("feedback").textContent="Новая упаковка не подтверждена.";field.focus();throw e}
   })
 };
 field.onkeydown=e=>{if(e.key==="Enter"||e.key==="Tab"){e.preventDefault();send()}};
 $("send").onclick=send;if(p)$("back").onclick=()=>{if(!busy)detail(p)}
}
$("scanBtn").onclick=()=>scanner();
function csv(){
 const heading=["Склад","ID","Название","Статус","По маркам","Вручную","Всего","Ед.","Остаток YC (API)","Эвотор по карточкам","GTIN каталога","GTIN сканов","Комментарий","Изменено (МСК)"];
 const safe=v=>{let s=String(v??"");if(typeof v==="string"&&/^\s*[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"'};
 const lines=[heading];
 for(const p of scope())for(const w of [0,1]){
   const r=read(p.id,w),hold=r.note.startsWith("Сверить:");
   lines.push([catalog.warehouses[w],p.id,name(p),hold?"Проверить":r.done?"Готово":r.rev?"В работе":"Не считали",
     r.marks,r.extra,r.done&&!hold?total(r):"",p.unit,p.yc[w],p.cards.map(c=>c.id+" = "+c.qty).join(" / "),
     p.codes.join(" / "),[...new Set(r.scanned)].join(" / "),r.note,r.changed?fmt(r.changed*1000):""])
 }
 const url=URL.createObjectURL(new Blob(["\ufeff"+lines.map(row=>row.map(safe).join(";")).join("\r\n")],{type:"text/csv;charset=utf-8"}));
 const a=document.createElement("a");a.href=url;a.download="inventory-"+mode+"-"+new Date().toISOString().slice(0,10)+".csv";a.click();
 setTimeout(()=>URL.revokeObjectURL(url),2000)
}
$("menuBtn").onclick=()=>{
 panel("Пересчёт",'<p>'+catalog.warehouses.map((v,i)=>esc(v)+" · "+scope().filter(p=>read(p.id,i).done).length+" из "+scope().length).join("<br>")+'</p>'+
   '<button class="primary" id="refresh">Обновить результаты</button><button class="soft" id="export">Скачать CSV обоих складов</button>'+
   '<button class="soft" id="swap">'+(mode==="spot"?"Перейти к полной инвентаризации":"Вернуться к выборочной проверке")+'</button>'+
   '<p class="small">Результаты двух режимов независимы. В полной проверке есть несопоставленные карточки Эвотора. Для возможного дубля выберите «Отложить для проверки».</p>'+
   '<button class="danger" id="logout">Выйти</button>');
 $("refresh").onclick=()=>run(()=>resync());
 $("swap").onclick=()=>run(async()=>{await resync(mode==="spot"?"full":"spot");sessionStorage.setItem("mode",mode)});
 $("export").onclick=()=>run(async()=>{await resync();csv()});
 $("logout").onclick=()=>run(async()=>{await rpc("logout");sessionStorage.removeItem("mode");sessionStorage.removeItem("warehouse");gate()})
};
$("guideBtn").onclick=()=>{
 panel("Как считать",'<ol><li>Сначала выберите «'+esc(catalog.warehouses[0])+'». Проверьте запас для продажи и витрину.</li>'+
  '<li>Нажмите на товар, сверьте название и объём. Сканируйте квадратную марку каждой упаковки. Дождитесь «Учтено +1».</li>'+
  '<li>Нажмите «К количеству». Вручную добавьте только упаковки, которые не попали в число по маркам. Открытые флаконы отметьте в примечании.</li>'+
  '<li>Нажмите «Готово». Нет товара — подтвердите 0. Сомневаетесь — напишите причину и отложите для проверки.</li>'+
  '<li>Выберите «'+esc(catalog.warehouses[1])+'» и пройдите тот же список у мастеров. Одну упаковку нельзя посчитать дважды.</li></ol>'+
  '<div class="notice">Записи не меняют склад в учётных системах и не выводят марки из оборота.</div>')
};
window.addEventListener("offline",()=>showError(Error("Нет сети. Остановите подсчёт до восстановления связи.")));
run(boot);
