"use strict";

let liveReader = null;
function stopCamera(){
  if(liveReader)liveReader.dispose();
  liveReader = null;
}
window.addEventListener("pagehide", stopCamera);
window.addEventListener("pageshow", e=>{
  if(e.persisted && document.getElementById("lens"))$("modal").close();
});
document.addEventListener("visibilitychange",()=>{
  if(document.hidden && liveReader)liveReader.suspend();
});

function camera(product){
  panel(product?name(product):"Сканирование", [
    '<div class="cameraMeta"><span id="cameraStock"></span><strong id="marks"></strong></div>',
    '<div id="lens"><video muted playsinline id="view"></video>',
    '<div class="finder" aria-hidden="true"></div>',
    '<span id="lensHint">Подключаем камеру…</span>',
    '<button id="light" hidden aria-pressed="false">Свет</button></div>',
    '<div id="feedback" aria-live="polite" class="notice">Разрешите доступ к камере. Покажите одну квадратную марку.</div>',
    '<button hidden id="again" class="primary">Следующая упаковка</button>',
    '<button id="toCount" class="soft" hidden>К количеству</button>',
    '<div class="cameraTools"><button id="pick" class="soft">По фото</button>',
    '<button id="scanner" class="soft">Внешний сканер</button></div>',
    '<input id="photo" type="file" accept="image/*" hidden>',
    '<small>Кадры и фото обрабатываются на телефоне.</small>'
  ].join(""));
  const view=$("view"), lens=$("lens"), hint=$("lensHint"), again=$("again");
  const feedback=$("feedback"), file=$("photo"), light=$("light");
  const canvas=document.createElement("canvas");
  const ctx=canvas.getContext("2d",{willReadFrequently:true});
  let stream=null, worker=null, token=0, timer, watchdog, slowHint;
  let step="idle", ready=false, photoPending=false, sent=false;
  const session={dispose,suspend};
  liveReader=session;
  const current=()=>liveReader===session && $("modal").open && lens.isConnected;
  function summary(){
    $("cameraStock").textContent=stock();
    $("panel").querySelector("h2").textContent=product?name(product):"Сканирование";
    $("marks").textContent=product?"По маркам · "+read(product.id).marks+" шт.":"";
    $("toCount").hidden=!product;
  }
  function stopVideo(){
    token++;
    clearTimeout(timer);
    clearTimeout(slowHint);
    if(stream)stream.getTracks().forEach(track=>track.stop());
    stream=null;
    view.srcObject=null;
    light.hidden=true;
    light.setAttribute("aria-pressed","false");
  }
  function endWorker(){
    clearTimeout(watchdog);
    if(worker)worker.terminate();
    worker=null;
    ready=false;
    sent=false;
  }
  function dispose(){
    stopVideo();
    endWorker();
    step="closed";
    canvas.width=canvas.height=1;
  }
  function controls(disabled){
    for(const id of ["toCount","pick","scanner","again","close"])$(id).disabled=disabled;
  }
  function pause(message,success=false){
    if(!current())return;
    stopVideo();
    step="paused";
    sent=false;
    clearTimeout(watchdog);
    controls(false);
    lens.hidden=true;
    feedback.className=success?"notice confirmed":"notice warn";
    feedback.textContent=message;
    again.textContent=success?"Следующая упаковка":"Включить камеру";
    again.hidden=false;
    summary();
  }
  function suspend(){
    if(!current())return;
    stopVideo();
    if(step==="saving"||step==="file"||photoPending)return;
    if(step!=="paused")pause("Камера остановлена. Вернитесь к сканированию, когда будете готовы.");
    endWorker();
  }
  function decoderError(){
    if(!current()||step==="saving")return;
    endWorker();
    pause("Не удалось запустить распознавание. Проверьте интернет или обновите страницу.");
  }
  function armTimeout(){
    clearTimeout(watchdog);
    watchdog=setTimeout(decoderError,20000);
  }
  function prepare(){
    if(worker){
      if(!ready)armTimeout();
      return true;
    }
    try{
      worker=new Worker("datamatrix-worker.js");
      worker.onerror=decoderError;
      worker.onmessage=({data})=>{
        if(!current())return;
        if(data.status==="failure"){decoderError();return}
        if(data.status==="ready"){
          ready=true;
          clearTimeout(watchdog);
          if(step==="live")frame();
          if(step==="file" && photoPending)send();
          return;
        }
        sent=false;
        clearTimeout(watchdog);
        if(step!=="live" && step!=="file")return;
        if(data.status==="ok"){
          submit(data.raw);
          return;
        }
        if(data.status==="multiple"){
          pause("В кадре несколько марок. Оставьте одну и повторите.");
          return;
        }
        if(data.status==="unsupported"){
          pause("Код не похож на марку косметики. Найдите квадратный Data Matrix на упаковке.");
          return;
        }
        if(step==="file"){
          pause("Не нашли марку на фото. Снимите её крупнее, без бликов и с белым полем вокруг кода.");
          return;
        }
        timer=setTimeout(frame,140);
      };
      armTimeout();
      return true;
    }catch{decoderError();return false}
  }
  function send(){
    if(!current()||!ready||sent||!worker)return;
    try{
      const data=ctx.getImageData(0,0,canvas.width,canvas.height);
      if(step==="file")photoPending=false;
      sent=true;
      armTimeout();
      worker.postMessage(data,[data.data.buffer]);
      ctx.clearRect(0,0,canvas.width,canvas.height);
    }catch{decoderError()}
  }
  function frame(){
    if(!current() || step!=="live" || !ready || sent)return;
    if(view.readyState<2||!view.videoWidth){timer=setTimeout(frame,120);return}
    const size=Math.floor(Math.min(view.videoWidth,view.videoHeight)*0.84);
    canvas.width=canvas.height=Math.min(900,size);
    ctx.drawImage(view,(view.videoWidth-size)/2,(view.videoHeight-size)/2,
                  size,size,0,0,canvas.width,canvas.height);
    send();
  }
  async function submit(raw){
    if(!current()||busy||document.hidden){pause("Сканирование прервано. Проверьте количество.");return}
    step="saving";
    stopVideo();
    controls(true);
    lens.hidden=true;
    feedback.textContent="Проверяем марку…";
    await run(async()=>{
      try{
        const target=await acceptCode(product,raw,()=>current()&&!document.hidden);
        if(!current())return;
        if(!target){pause("Количество не изменилось.");return}
        product=target;
        pause("✓ Учтено +1. Для следующей упаковки нажмите кнопку ниже.",true);
        navigator.vibrate?.(70);
      }catch(e){
        if(!current())return;
        pause(e instanceof TypeError?"Связь прервалась. Обновите результаты и проверьте количество.":e.message);
      }
    });
  }
  async function begin(){
    if(!current()||busy)return;
    stopVideo();
    const start=token;
    step="starting";
    lens.hidden=false;
    again.hidden=true;
    hint.textContent="Подключаем камеру…";
    feedback.className="notice";
    feedback.textContent="Наведите на одну марку. Держите телефон ровно, без бликов.";
    if(!navigator.mediaDevices?.getUserMedia){
      pause("Камера недоступна. Откройте страницу в Safari или Chrome либо выберите «По фото».");
      return;
    }
    if(!prepare())return;
    try{
      const media=await navigator.mediaDevices.getUserMedia({audio:false,video:{
        facingMode:{ideal:"environment"},width:{ideal:1920},height:{ideal:1080}
      }});
      if(!current()||token!==start||document.hidden){
        media.getTracks().forEach(t=>t.stop());
        return;
      }
      stream=media;
      const track=stream.getVideoTracks()[0];
      track.onended=()=>{if(current()&&token===start)pause("Камера отключена. Повторите попытку.")};
      view.srcObject=media;
      view.muted=true;
      await view.play();
      if(!current()||token!==start)return;
      const caps=track.getCapabilities?.()||{};
      if(caps.focusMode?.includes("continuous"))
        track.applyConstraints({advanced:[{focusMode:"continuous"}]}).catch(()=>{});
      light.hidden=!caps.torch;
      light.onclick=async()=>{
        const on=light.getAttribute("aria-pressed")!=="true";
        try{
          await track.applyConstraints({advanced:[{torch:on}]});
          light.setAttribute("aria-pressed",String(on));
        }catch{light.hidden=true}
      };
      step="live";
      hint.textContent="Data Matrix";
      slowHint=setTimeout(()=>{
        if(current()&&step==="live")feedback.textContent="Код мелкий или размытый? Отодвиньте телефон до резкости или нажмите «По фото».";
      },6500);
      frame();
    }catch(e){
      if(!current()||token!==start)return;
      pause(e.name==="NotAllowedError"?
        "Нет доступа. Разрешите камеру для сайта в браузере или воспользуйтесь кнопкой «По фото».":
        "Не удалось открыть камеру. Закройте другие приложения камеры или выберите «По фото».");
    }
  }
  $("pick").onclick=()=>{
    if(busy||step==="file")return;
    stopVideo();
    endWorker();
    pause("Выберите снимок с одной маркой. Фото останется на телефоне.");
    file.value="";
    file.click();
  };
  file.onchange=async()=>{
    const photo=file.files[0];
    if(!photo||!current())return;
    const url=URL.createObjectURL(photo);
    step="file";
    photoPending=false;
    again.hidden=true;
    feedback.textContent="Ищем марку на фотографии…";
    const image=new Image();
    try{
      image.src=url;
      await image.decode();
      if(!current()||step!=="file")return;
      const scale=Math.min(1,2050/Math.max(image.naturalWidth,image.naturalHeight));
      canvas.width=Math.max(1,Math.round(image.naturalWidth*scale));
      canvas.height=Math.max(1,Math.round(image.naturalHeight*scale));
      ctx.drawImage(image,0,0,canvas.width,canvas.height);
      photoPending=true;
      if(prepare()&&ready)send();
    }catch{
      pause("Не удалось прочитать файл. Попробуйте снимок в формате JPEG или PNG.");
    }finally{
      URL.revokeObjectURL(url);
      file.value="";
    }
  };
  $("scanner").onclick=()=>{if(!busy)scanner(product)};
  $("toCount").onclick=()=>{if(!busy&&product)detail(product)};
  again.onclick=begin;
  summary();
  begin();
}
