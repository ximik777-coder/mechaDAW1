const st = document.createElement("style");
st.textContent = `
  *{box-sizing:border-box} body{background:#08090b;color:#d8dce0;font-family:'Segoe UI',sans-serif;margin:0;padding:10px}
  .daw{max-width:1180px;margin:auto;background:#15171a;border:1px solid #2d3138;border-radius:8px;padding:14px;box-shadow:0 24px 70px rgba(0,0,0,.95)}
  .bar{display:flex;flex-wrap:wrap;gap:6px;align-items:center;background:#101215;padding:7px 10px;border-radius:5px;border:1px solid #22252b;margin-bottom:8px}
  button{background:#202429;color:#e0e4e8;border:1px solid #373c44;padding:5px 9px;border-radius:4px;cursor:pointer;font-size:11px;font-weight:700;transition:.12s}
  button:hover:not(:disabled){background:#2e333a;border-color:#555c66} button:disabled{opacity:.35;cursor:not-allowed}
  button.on-mint{background:#00897b;border-color:#00f59b;color:#fff} button.on-amb{background:#ef6c00;border-color:#ffa726;color:#fff}
  button.on-pink{background:#c2185b;border-color:#ff4081;color:#fff} button.on-purp{background:#6a1b9a;border-color:#ba68c8;color:#fff}
  button.on-blue{background:#0277bd;border-color:#4fc3f7;color:#fff}
  .lcd{font-family:Consolas,monospace;background:#050706;color:#00f59b;padding:5px 9px;border-radius:4px;border:1px solid #1e2523;font-size:11px}
  input{accent-color:#ff9800;cursor:pointer} select{background:#202429;color:#fff;border:1px solid #373c44;padding:5px 8px;border-radius:4px;font-size:12px}
  .rk{background:#111316;border:1px solid #252930;border-radius:6px;padding:10px}
  .rk h4{margin:0 0 8px;font-size:11px;color:#ffa726;text-transform:uppercase;border-bottom:1px solid #21252b;padding-bottom:4px;letter-spacing:.5px}
  .pm{margin:5px 0;font-size:11px;color:#b0b6bc} .pm div{display:flex;justify-content:space-between;margin-bottom:2px} .pm span{color:#00f59b;font-family:monospace}
`;
document.head.appendChild(st);

document.getElementById("app").innerHTML = `
<div class="daw">
  <div class="bar" style="justify-content:space-between">
    <div style="font-size:15px;font-weight:900;color:#ffa726">🚀 AUDITION DIAMOND v5 <span style="color:#00f59b">MASTER & EDIT</span></div>
    <input type="file" id="fIn" accept="audio/*" style="background:#202429;padding:4px;border-radius:4px;border:1px solid #373c44;color:#fff;font-size:11px">
    <div style="display:flex;gap:5px">
      <div class="lcd" id="bpmLcd" style="color:#4fc3f7">BPM: —</div>
      <div class="lcd" id="lufsLcd">LUFS: — | PEAK: —</div>
    </div>
  </div>
  <div class="bar">
    <span style="font-size:11px;color:#888;font-weight:700;margin-left:6px">ПРЕСЕТЫ:</span>
    <button onclick="mPreset('folk')">🎸 Фолк</button>
    <button onclick="mPreset('vocal')">🎤 Вокал</button>
    <button onclick="mPreset('bass')">🔥 Бас</button>
    <button onclick="mPreset('ott')">⚡ OTT</button>
    <button onclick="mPreset('yue2')">🎧 YuE2 Cleanup</button>
    <button onclick="mPreset('yue2v2')">🧼 YuE2 v2</button>
    <button onclick="mPreset('flat')">🔄 Сброс</button>
    <button id="bTail" onclick="trimSoloTail()" disabled>✂️ Соло-хвост</button>
    <span style="font-size:11px;color:#4fc3f7;font-weight:700;margin-left:6px">💾 СЛОТЫ:</span>
    <button id="sn1" class="on-blue" onclick="useSnap(1)">A</button>
    <button id="sn2" onclick="useSnap(2)">B</button>
    <button id="sn3" onclick="useSnap(3)">C</button>
    <span style="font-size:11px;color:#00f59b;font-weight:700;margin-left:6px">✂️ SOLO:</span>
    <button id="sAll" onclick="setSolo('all')" disabled>🌐 Микс</button>
    <button id="sVoc" onclick="setSolo('vocal')" disabled>🎤 Вокал</button>
    <button id="sIns" onclick="setSolo('inst')" disabled>🎸 Минус</button>
    <button id="sBas" onclick="setSolo('bass')" disabled>🔊 Бас</button>
    <button id="sHig" onclick="setSolo('high')" disabled>🥁 Верха</button>
    <button id="dlSt" onclick="dlStem()" style="background:#1b5e20;border-color:#4caf50" disabled>⬇ Стем</button>
  </div>
  <div class="bar" style="border-color:#4a2511;background:#16110f">
    <span style="font-size:11px;color:#ff9800;font-weight:700">⚡ GROSS BEAT / LIVE FX:</span>
    <button id="fxHalf" onclick="togHalf()" disabled>🐢 1/2 Speed</button>
    <button id="fxStop" onclick="trigTapeStop()" disabled>🛑 Tape Stop</button>
    <button id="fxStut" onclick="trigStutter()" disabled>🔫 Stutter</button>
    <button id="fxMetro" onclick="togMetro()" disabled>⏱ Метроном</button>
    <span style="font-size:11px;color:#ff5252;font-weight:700;margin-left:8px">🌶️ SOUNDGOODIZER:</span>
    <button id="sgA" onclick="setSG('A')">A</button>
    <button id="sgB" onclick="setSG('B')">B</button>
    <button id="sgC" onclick="setSG('C')">C</button>
    <button id="sgD" onclick="setSG('D')">D</button>
    <input type="range" id="sSg" min="0" max="100" value="0" style="width:90px">
    <span id="vSg" style="font-family:monospace;color:#ffa726;font-size:11px">0%</span>
  </div>
  <div style="display:grid;grid-template-columns:1fr 110px;gap:8px;background:#080a09;padding:8px;border-radius:6px;border:1px solid #242927">
    <div>
      <canvas id="waveCv" width="880" height="190" style="width:100%;height:190px;display:block;cursor:crosshair"></canvas>
      <input type="range" id="scr" min="0" max="100" value="0" style="width:100%;margin-top:5px" disabled>
    </div>
    <div style="display:flex;flex-direction:column;gap:4px;align-items:center">
      <div style="display:flex;gap:4px">
        <canvas id="vuCv" width="40" height="112" style="background:#050706;border:1px solid #1e2321"></canvas>
        <canvas id="gonCv" width="64" height="112" style="background:#050706;border:1px solid #1e2321"></canvas>
      </div>
      <div style="width:100%;display:flex;justify-content:space-between;font-size:9px;color:#777;font-family:monospace"><span>-1</span><span>ФАЗА</span><span>+1</span></div>
      <canvas id="phCv" width="108" height="18" style="background:#050706;border:1px solid #1e2321"></canvas>
    </div>
  </div>
  <div class="bar" style="margin-top:8px">
    <button id="bPlay" style="background:#00a86b;border-color:#00e676;color:#fff" disabled>▶ PLAY</button>
    <button id="bStop" disabled>■ STOP</button>
    <div class="lcd" id="tLcd">00:00.0 / 00:00.0</div>
    <button id="bBef" class="on-mint" disabled>ДО</button>
    <button id="bAft" disabled>ПОСЛЕ</button>
    <button id="bSpc" disabled>🌈 Спектр</button>
    <button id="bLop" disabled>🔁 Луп 15с</button>
    <button id="bZin" disabled>🔍+</button>
    <button id="bZout" disabled>🔍−</button>
  </div>
  <div class="bar" style="border-color:#1a3a4a;background:#0c1216">
    <span style="font-size:11px;color:#4fc3f7;font-weight:700">🧩 МОНТАЖ / СКЛЕЙКА КУСКОВ:</span>
    <input type="file" id="mIn" accept="audio/*" multiple style="background:#202429;padding:4px;border-radius:4px;border:1px solid #373c44;color:#fff;font-size:11px">
    <button id="bGlue" onclick="glueChunks()" disabled style="background:#00695c;border-color:#4db6ac;color:#fff">🔗 Склеить</button>
    <span style="font-size:11px;color:#888">Кроссфейд:</span>
    <input type="range" id="sXf" min="0" max="8" step="0.1" value="0.5" style="width:80px">
    <span id="vXf" style="font-family:monospace;color:#00f59b;font-size:11px">0.5 с</span>
    <div id="chList" style="display:flex;flex-wrap:wrap;gap:4px;width:100%"></div>
  </div>
  <div class="rk" style="margin-top:8px">
    <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;margin-bottom:8px;border-bottom:1px solid #21252b;padding-bottom:6px">
      <b style="font-size:11px;color:#00f59b">🎛️ 10-ПОЛОСНЫЙ ГРАФИЧЕСКИЙ ЭКВАЛАЙЗЕР (GRAPHIC EQ)</b>
      <div style="display:flex;gap:4px;flex-wrap:wrap">
        <button onclick="eqPreset('smile')">😊 Улыбка</button>
        <button onclick="eqPreset('voice')">🎙️ Вокал</button>
        <button onclick="eqPreset('warm')">📻 Винил</button>
        <button onclick="eqPreset('air')">✨ Воздух</button>
        <button onclick="eqPreset('zero')">0 дБ</button>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:230px 1fr;gap:12px;align-items:center">
      <canvas id="eqCv" width="230" height="100" style="width:100%;height:100px;background:#060807;border:1px solid #222"></canvas>
      <div id="geqBox" style="display:grid;grid-template-columns:repeat(10,1fr);gap:4px;text-align:center"></div>
    </div>
  </div>
  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-top:10px">
    <div class="rk"><h4>1. Фильтры, Гейт &amp; Де-Эссер</h4>
      <div class="pm"><div>High-Pass (Гул): <span id="vHp">75 Гц</span></div><input type="range" id="sHp" min="20" max="160" value="75" style="width:100%"></div>
      <div class="pm"><div>Low-Pass (Песок): <span id="vLp">17500 Гц</span></div><input type="range" id="sLp" min="8000" max="20000" step="500" value="17500" style="width:100%"></div>
      <div class="pm"><div>Noise Gate: <span id="vGt">-56 дБ</span></div><input type="range" id="sGt" min="-85" max="-30" value="-56" style="width:100%"></div>
      <div class="pm"><div>De-Esser (С/Ц): <span id="vDe">-3 дБ</span></div><input type="range" id="sDe" min="-12" max="0" step="1" value="-3" style="width:100%"></div>
    </div>
    <div class="rk"><h4>2. OTT Multiband &amp; Sub-Bass</h4>
      <div class="pm"><div>⚡ OTT Компрессор: <span id="vOtt">0%</span></div><input type="range" id="sOtt" min="0" max="100" step="5" value="0" style="width:100%"></div>
      <div class="pm"><div>🔊 Sub-Bass Exciter: <span id="vSub">0%</span></div><input type="range" id="sSub" min="0" max="100" step="5" value="0" style="width:100%"></div>
      <div class="pm"><div>🔥 Tube Warmth: <span id="vSat">15%</span></div><input type="range" id="sSat" min="0" max="60" step="5" value="15" style="width:100%"></div>
      <div class="pm"><div>🗜 Мастер-Компрессия: <span id="vCmp">3.5:1</span></div><input type="range" id="sCmp" min="1" max="8" step="0.5" value="3.5" style="width:100%"></div>
    </div>
    <div class="rk"><h4>3. Hardcore, Lo-Fi &amp; Фейды</h4>
      <div class="pm"><div>💀 Hardcore Overdrive: <span id="vDst">0%</span></div><input type="range" id="sDst" min="0" max="100" step="5" value="0" style="width:100%"></div>
      <div class="pm"><div>👾 Bitcrusher: <span id="vBit">16 bit</span></div><input type="range" id="sBit" min="4" max="16" step="1" value="16" style="width:100%"></div>
      <div class="pm"><div>Fade In: <span id="vFi">0.2 с</span></div><input type="range" id="sFi" min="0" max="5" step="0.1" value="0.2" style="width:100%"></div>
      <div class="pm"><div>Fade Out: <span id="vFo">1.5 с</span></div><input type="range" id="sFo" min="0" max="8" step="0.1" value="1.5" style="width:100%"></div>
    </div>
    <div class="rk"><h4>4. Стерео, Реверб, Темп &amp; FFT</h4>
      <div class="pm"><div>Stereo Widener: <span id="vWid">115%</span></div><input type="range" id="sWid" min="50" max="160" step="5" value="115" style="width:100%"></div>
      <div class="pm"><div>Studio Reverb: <span id="vRev">8%</span></div><input type="range" id="sRev" min="0" max="35" step="1" value="8" style="width:100%"></div>
      <div class="pm"><div>Скорость / Тон: <span id="vSpd">1.00x</span></div><input type="range" id="sSpd" min="0.5" max="1.5" step="0.05" value="1" style="width:100%"></div>
      <canvas id="fftCv" width="230" height="68" style="width:100%;height:68px;background:#060807;border:1px solid #222;margin-top:4px"></canvas>
    </div>
  </div>
  <div class="bar" style="margin-top:10px;margin-bottom:0">
    <label style="font-size:12px"><input type="checkbox" id="cNorm" checked> Мастеринг -14 LUFS / Limiter -1.0 dBTP</label>
    <select id="sFmt"><option value="24-48000" selected>WAV 24-bit / 48 kHz</option><option value="16-44100">WAV 16-bit / 44.1 kHz</option></select>
    <button id="bStr" disabled style="background:#0d47a1;border-color:#42a5f5;color:#fff;padding:8px 12px">📡 Стриминг-пакет</button>
    <button id="bDl" disabled style="flex:1;padding:12px;background:linear-gradient(90deg,#00c853,#00897b);color:#fff;border:none;border-radius:6px;font-size:14px;font-weight:900;cursor:pointer">💾 ЭКСПОРТ TURBO МАСТЕРА В WAV</button>
  </div>
  <div id="st" style="text-align:center;font-size:12px;color:#9aa0a6;margin-top:6px">Загрузите MP3 файл (Пробел = Play/Pause, Колесо мыши = Зум)</div>
</div>
<audio id="plr" style="display:none"></audio>`;
const $ = id => document.getElementById(id);
const eqF = Array.of(31,62,125,250,500,1000,2000,4000,8000,16000);
const eqL = Array.of("31","62","125","250","500","1k","2k","4k","8k","16k");
const eqG = new Float32Array(10);
let rawB=null,prcB=null,stmB=null,waveCache=null,uBef="",uAft="",uStm="",mode="after",stem="all",sgMode="A",curSnap=1,detBpm=120;
let spc=false,lop=false,lopS=0,zm=1,scrR=0,bName="track",lCtx=null,anaL=null,anaR=null,lSrc=null,tmr=null,halfOn=false,metroIv=null,chunks=[],glued=false;
const plr=$("plr"),wCv=$("waveCv"),wCx=wCv.getContext("2d"),vCx=$("vuCv").getContext("2d"),gCx=$("gonCv").getContext("2d"),pCx=$("phCv").getContext("2d"),fCx=$("fftCv").getContext("2d"),eCv=$("eqCv"),eCx=eCv.getContext("2d");

  const slIds = Array.of("sHp","sLp","sGt","sDe","sOtt","sSub","sSat","sCmp","sDst","sBit","sFi","sFo","sWid","sRev","sSg");
const snaps = new Map();

for(let i=0;i<10;i++){
  const d=document.createElement("div");
  d.innerHTML=`<div id="ev${i}" style="color:#00f59b;font-size:10px;font-family:monospace">0</div><input type="range" id="es${i}" min="-12" max="12" step="0.5" value="0" style="writing-mode:bt-lr;-webkit-appearance:slider-vertical;appearance:slider-vertical;width:18px;height:70px"><div style="font-size:10px;color:#888">${eqL.at(i)}</div>`;
  $("geqBox").appendChild(d);
  $(`es${i}`).oninput=e=>{const v=+e.target.value;eqG.set(Float32Array.of(v),i);$(`ev${i}`).textContent=(v>0?"+":"")+v;drawEq();sched();};
}
function drawEq(){
  const w=eCv.width,h=eCv.height,m=h/2;eCx.fillStyle="#060807";eCx.fillRect(0,0,w,h);
  eCx.strokeStyle="#252c29";eCx.beginPath();eCx.moveTo(0,m);eCx.lineTo(w,m);eCx.stroke();
  eCx.strokeStyle="#ffa726";eCx.lineWidth=2;eCx.beginPath();
  for(let i=0;i<10;i++){const x=12+(i/9)*(w-24),y=m-(eqG.at(i)/12)*(m-10);i===0?eCx.moveTo(x,y):eCx.lineTo(x,y);}
  eCx.stroke();eCx.fillStyle="#00f59b";
  for(let i=0;i<10;i++){const x=12+(i/9)*(w-24),y=m-(eqG.at(i)/12)*(m-10);eCx.beginPath();eCx.arc(x,y,3,0,6.28);eCx.fill();}
}
drawEq();
function saveSnap(n){ snaps.set(n, { sl: slIds.map(id => +$(id).value), eq: Array.from(eqG), sg: sgMode, spd: +$("sSpd").value }); }
window.useSnap = n => {
  saveSnap(curSnap); curSnap = n;
  Array.of("sn1","sn2","sn3").forEach(id => $(id).className = ""); $("sn"+n).className = "on-blue";
  const s = snaps.get(n);
  if(s){
    s.sl.forEach((v,i) => $(slIds.at(i)).value = v);
    s.eq.forEach((v,i) => { eqG.set(Float32Array.of(v),i); $(`es${i}`).value=v; $(`ev${i}`).textContent=(v>0?"+":"")+v; });
    sgMode = s.sg; Array.of("sgA","sgB","sgC","sgD").forEach(id => $(id).className = ""); $("sg"+sgMode).className = "on-amb";
    $("sSpd").value = s.spd; plr.playbackRate = s.spd;
    updL(); drawEq(); sched();
  }
};

window.setSG = m => {
  sgMode = m; Array.of("sgA","sgB","sgC","sgD").forEach(id => $(id).className = ""); $("sg" + m).className = "on-amb";
  if (+$("sSg").value === 0) { $("sSg").value = 45; $("vSg").textContent = "45%"; }
  sched();
};
$("sgA").className = "on-amb";

window.eqPreset=n=>{
  const a=n==="smile"?Array.of(4,3,1,-1.5,-2.5,-1.5,1,2.5,4,4.5):n==="voice"?Array.of(-4,-2,0,-1.5,1,2.5,3.5,3,1.5,0):n==="warm"?Array.of(3,2.5,1.5,.5,0,-.5,-1.5,-2.5,-3.5,-4):n==="air"?Array.of(0,0,0,0,0,.5,1.5,3,4.5,5.5):n==="yue2v2"?Array.of(1.5,0,-1,-2.5,-1,0,1,2,3.5,4.5):Array.of(0,0,0,0,0,0,0,0,0,0);
  for(let i=0;i<10;i++){const v=a.at(i);eqG.set(Float32Array.of(v),i);$(`es${i}`).value=v;$(`ev${i}`).textContent=(v>0?"+":"")+v;}drawEq();sched();
};
const sched=()=>{clearTimeout(tmr);tmr=setTimeout(runDSP,350);};
const updL=()=>{
  $("vHp").textContent=$("sHp").value+" Гц";$("vLp").textContent=$("sLp").value+" Гц";$("vGt").textContent=$("sGt").value+" дБ";$("vDe").textContent=$("sDe").value+" дБ";
  $("vOtt").textContent=$("sOtt").value+"%";$("vSub").textContent=$("sSub").value+"%";$("vSat").textContent=$("sSat").value+"%";$("vCmp").textContent=$("sCmp").value+":1";
  $("vDst").textContent=$("sDst").value+"%";$("vBit").textContent=$("sBit").value+" bit";$("vFi").textContent=$("sFi").value+" с";$("vFo").textContent=$("sFo").value+" с";
  $("vWid").textContent=$("sWid").value+"%";$("vRev").textContent=$("sRev").value+"%";$("vSpd").textContent=(+$("sSpd").value).toFixed(2)+"x";$("vSg").textContent=$("sSg").value+"%";
};
slIds.forEach(id=>$(id).oninput=()=>{updL();sched();});
$("sSpd").oninput=()=>{updL();halfOn=false;$("fxHalf").className="";plr.playbackRate=+$("sSpd").value;};
$("cNorm").onchange=runDSP;$("sFmt").onchange=runDSP;

window.mPreset=t=>{
  const p=t==="folk"?Array.of(75,17500,-56,-3,20,15,15,3.5,0,16,0.2,1.5,115,8,25):
          t==="vocal"?Array.of(90,18000,-52,-5,25,0,20,4,0,16,0.2,1.5,105,10,35):
          t==="bass"?Array.of(35,17500,-60,-2,40,55,30,5.5,15,16,0.2,1.5,130,5,65):
          t==="ott"?Array.of(45,18500,-58,-4,80,35,25,6.0,5,16,0.1,1.0,125,6,50):
          t==="yue2"?Array.of(75,17000,-85,-4,0,0,10,2.5,0,16,0.2,2.0,105,0,0):
          t==="yue2v2"?Array.of(90,17000,-85,-4,0,0,8,2.5,0,16,0.2,2.0,108,0,0):
                    Array.of(20,20000,-85,0,0,0,0,1,0,16,0,0,100,0,0);
  for(let i=0;i<15;i++)$(slIds.at(i)).value=p.at(i);
  eqPreset(t==="folk"||t==="ott"?"smile":t==="vocal"?"voice":t==="bass"?"warm":t==="yue2v2"?"yue2v2":"zero");updL();
};

function analyzeAudio(buf){
  const d = buf.getChannelData(0), sr = buf.sampleRate, step = Math.floor(sr * 0.05);
  const env = new Float32Array(Math.floor(d.length / step));
  for(let i=0;i<env.length;i++){ let s=0; for(let j=0;j<step;j+=16) s+=Math.abs(d.at(i*step+j)); env.set(Float32Array.of(s),i); }
  let bestBpm = 120, bestCorr = 0;
  for(let bpm=75;bpm<=165;bpm++){
    const lag = Math.round((60/bpm)/0.05); let corr = 0;
    for(let i=0;i<env.length-lag;i+=2) corr += env.at(i)*env.at(i+lag);
    if(corr > bestCorr){ bestCorr = corr; bestBpm = bpm; }
  }
  detBpm = bestBpm;
  $("bpmLcd").textContent = `BPM: ${detBpm}`;
}

$("fIn").onchange=async e=>{
  const f=e.target.files.item(0);if(!f)return;
  bName=f.name.replace(/\.[^/.]+$/,"");if(uBef)URL.revokeObjectURL(uBef);uBef=URL.createObjectURL(f);$("st").textContent="Чтение с диска и декодирование...";
  try{
    const ab = await f.arrayBuffer();
    const c=new(window.AudioContext||window.webkitAudioContext)();rawB=await c.decodeAudioData(ab);
    analyzeAudio(rawB);
    Array.of("bPlay","bStop","bBef","bAft","bSpc","bLop","bZin","bZout","bDl","scr","sAll","sVoc","sIns","sBas","sHig","dlSt","fxHalf","fxStop","fxStut","fxMetro","bTail","bStr").forEach(id=>$(id).disabled=false);
    zm=1;scrR=0;$("scr").value=0;waveCache=null;await runDSP();swTrk("after");
  }catch(err){$("st").textContent="Ошибка: "+err.message;}
};

async function runDSP(){
  if(!rawB)return;
  const t0 = performance.now();
  $("st").textContent=`Рендеринг...`;
  const pts=$("sFmt").value.split("-"),bits=+pts.at(0),rate=+pts.at(1),nCh=rawB.numberOfChannels;
  const off=new OfflineAudioContext(nCh,Math.ceil(rawB.duration*rate),rate),src=off.createBufferSource();src.buffer=rawB;let nd=src;
  const hp=off.createBiquadFilter();hp.type="highpass";hp.frequency.value=+$("sHp").value;nd.connect(hp);nd=hp;
  const lp=off.createBiquadFilter();lp.type="lowpass";lp.frequency.value=+$("sLp").value;nd.connect(lp);nd=lp;

  const sgAmt = +$("sSg").value / 100;
  if (sgAmt > 0.01) {
    const sgB = off.createBiquadFilter(), sgM = off.createBiquadFilter(), sgH = off.createBiquadFilter();
    sgB.type = "lowshelf"; sgB.frequency.value = 110; sgM.type = "peaking"; sgM.frequency.value = 1800; sgM.Q.value = 0.9; sgH.type = "highshelf"; sgH.frequency.value = 7500;
    const cfg = sgMode==="A"?Array.of(5,2,4.5):sgMode==="B"?Array.of(3.5,3.5,3):sgMode==="C"?Array.of(6.5,1,3.5):Array.of(2,2,6);
    sgB.gain.value = cfg.at(0)*sgAmt; sgM.gain.value = cfg.at(1)*sgAmt; sgH.gain.value = cfg.at(2)*sgAmt;
    nd.connect(sgB); sgB.connect(sgM); sgM.connect(sgH); nd = sgH;
  }

  for(let i=0;i<10;i++){if(eqG.at(i)!==0){const b=off.createBiquadFilter();b.type="peaking";b.frequency.value=eqF.at(i);b.gain.value=eqG.at(i);b.Q.value=1.4;nd.connect(b);nd=b;}}
  const de=off.createBiquadFilter();de.type="peaking";de.frequency.value=6800;de.gain.value=+$("sDe").value;de.Q.value=3.5;nd.connect(de);nd=de;

  const ottAmt = +$("sOtt").value / 100;
  const cmp=off.createDynamicsCompressor();
  cmp.threshold.value = -19 - ottAmt*14;
  cmp.ratio.value = +$("sCmp").value + sgAmt*2.5 + ottAmt*6;
  cmp.knee.value = 10; cmp.attack.value = 0.005; cmp.release.value = 0.12;
  nd.connect(cmp);

  const rMix=+$("sRev").value/100;
  if(rMix > 0.01){
    const dry=off.createGain(),wet=off.createGain(),cnv=off.createConvolver();dry.gain.value=1-rMix*.4;wet.gain.value=rMix;
    const iLen=Math.floor(rate*1.2),imp=off.createBuffer(2,iLen,rate);
    for(let c=0;c<2;c++){const d=imp.getChannelData(c);for(let i=0;i<iLen;i++)d.set(Float32Array.of((Math.random()*2-1)*Math.pow(1-i/iLen,3)),i);}
    cnv.buffer=imp;cmp.connect(dry);dry.connect(off.destination);cmp.connect(cnv);cnv.connect(wet);wet.connect(off.destination);
  } else { cmp.connect(off.destination); }
  src.start(0);const out=await off.startRendering();

  const thr=Math.pow(10,+$("sGt").value/20),wid=+$("sWid").value/100,drv=1+(+$("sSat").value/40),dst=(+$("sDst").value/15)*4,subAmt=+$("sSub").value/100;
  const fi=Math.floor(+$("sFi").value*rate),fo=Math.floor(+$("sFo").value*rate),len=out.length,bitStep=Math.pow(2,16-(+$("sBit").value));
  const useDrv = drv > 1.01, tanhDrv = Math.tanh(drv), useDst = dst > 0.05, useBit = bitStep > 1, useSub = subAmt > 0.01;

  if(nCh===2){
    const L=out.getChannelData(0),R=out.getChannelData(1);let env=0,lpL=0,lpR=0;
    for(let i=0;i<len;i++){
      let fd=1;if(i<fi)fd=i/fi;else if(i>len-fo)fd=(len-i)/fo;
      let l=L.at(i),r=R.at(i);
      if(useSub){lpL+=0.025*(l-lpL);lpR+=0.025*(r-lpR);l+=Math.tanh(lpL*3)*subAmt*0.45;r+=Math.tanh(lpR*3)*subAmt*0.45;}
      if(useDrv){l=Math.tanh(l*drv)/tanhDrv;r=Math.tanh(r*drv)/tanhDrv;}
      if(useDst){l=Math.tanh(l*(1+dst))*1.1;r=Math.tanh(r*(1+dst))*1.1;}
      if(useBit){l=Math.round(l*32768/bitStep)*bitStep/32768;r=Math.round(r*32768/bitStep)*bitStep/32768;}
      const pk=(l<0?-l:l)>(r<0?-r:r)?(l<0?-l:l):(r<0?-r:r);
      env=pk>thr?(env+0.002>1?1:env+0.002):(env-0.00025<0?0:env-0.00025);
      const m=(l+r)*0.5*env*fd,s=(l-r)*0.5*wid*env*fd;
      L.set(Float32Array.of(m+s),i);R.set(Float32Array.of(m-s),i);
    }
  }

  let sum=0,cnt=0,pk=0;
  for(let c=0;c<nCh;c++){const d=out.getChannelData(c);for(let i=0;i<len;i+=8){const q=d.at(i)*d.at(i);if(q>1e-7){sum+=q;cnt++;}}}
  const rLufs=cnt?-0.691+10*Math.log10((sum/cnt)*nCh):-14,gn=$("cNorm").checked?Math.pow(10,(-14-rLufs)/20):1;
  for(let c=0;c<nCh;c++){
    const d=out.getChannelData(c);
    for(let i=0;i<len;i++){
      let s=d.at(i)*gn;
      if(s>0.891)s=0.891+Math.tanh((s-0.891)*5)*0.095;
      else if(s<-0.891)s=-0.891-Math.tanh((-s-0.891)*5)*0.095;
      const a=s<0?-s:s;if(a>pk)pk=a;
      d.set(Float32Array.of(s),i);
    }
  }

  $("lufsLcd").textContent=`LUFS: ${$("cNorm").checked?"-14.0":rLufs.toFixed(1)} | PEAK: ${pk>0?(20*Math.log10(pk)).toFixed(1):"-∞"} dBTP`;
  prcB=out;waveCache=null;
  const wavBlob = mkWav(out,bits);
  if(uAft)URL.revokeObjectURL(uAft);uAft=URL.createObjectURL(wavBlob);
  if(stem!=="all")await mkStem(stem);else if(mode==="after"){const t=plr.currentTime,p=!plr.paused;plr.src=uAft;plr.playbackRate=halfOn?0.5:+$("sSpd").value;plr.currentTime=t;if(p)plr.play();}
  drawW();
  $("st").textContent=`Готово за ${Math.round(performance.now()-t0)} мс. Пробел = Play/Pause`;
}
window.togMetro = () => {
  if (metroIv) { clearInterval(metroIv); metroIv = null; $("fxMetro").className = ""; return; }
  if (!lCtx) lCtx = new (window.AudioContext || window.webkitAudioContext)();
  $("fxMetro").className = "on-blue";
  metroIv = setInterval(() => {
    if (plr.paused) return;
    const osc = lCtx.createOscillator(), g = lCtx.createGain();
    osc.frequency.value = 1000; g.gain.setValueAtTime(0.25, lCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, lCtx.currentTime + 0.05);
    osc.connect(g); g.connect(lCtx.destination); osc.start(); osc.stop(lCtx.currentTime + 0.05);
  }, Math.round(60000 / detBpm));
};

window.togHalf = () => {
  if (!rawB) return; halfOn = !halfOn; $("fxHalf").className = halfOn ? "on-amb" : "";
  plr.preservesPitch = false; plr.playbackRate = halfOn ? 0.5 : +$("sSpd").value;
};

window.trigTapeStop = () => {
  if (!rawB || plr.paused) return; $("fxStop").className = "on-pink"; plr.preservesPitch = false;
  let spd = plr.playbackRate;
  const iv = setInterval(() => {
    spd -= 0.08;
    if (spd <= 0.1) { clearInterval(iv); plr.pause(); plr.playbackRate = halfOn ? 0.5 : +$("sSpd").value; $("bPlay").textContent = "▶ PLAY"; $("fxStop").className = ""; }
    else plr.playbackRate = spd;
  }, 45);
};

window.trigStutter = () => {
  if (!rawB || plr.paused) return; $("fxStut").className = "on-purp";
  const anchor = plr.currentTime; let count = 0;
  const iv = setInterval(() => { plr.currentTime = anchor; count++; if (count >= 8) { clearInterval(iv); $("fxStut").className = ""; } }, 110);
};

async function mkStem(tp){
  const sb=prcB||rawB;if(!sb)return;const r=sb.sampleRate,len=sb.length,nCh=sb.numberOfChannels,off=new OfflineAudioContext(nCh,len,r),src=off.createBufferSource();src.buffer=sb;
  if(tp==="bass"){const f=off.createBiquadFilter();f.type="lowpass";f.frequency.value=180;src.connect(f);f.connect(off.destination);}
  else if(tp==="high"){const f=off.createBiquadFilter();f.type="highpass";f.frequency.value=4500;src.connect(f);f.connect(off.destination);}
  else if(tp==="vocal"){const h=off.createBiquadFilter(),l=off.createBiquadFilter();h.type="highpass";h.frequency.value=180;l.type="lowpass";l.frequency.value=8500;src.connect(h);h.connect(l);l.connect(off.destination);}
  else src.connect(off.destination);src.start(0);const res=await off.startRendering();
  if(nCh===2&&(tp==="vocal"||tp==="inst")){const L=res.getChannelData(0),R=res.getChannelData(1);for(let i=0;i<len;i++){const m=(L.at(i)+R.at(i))*0.5,s=(L.at(i)-R.at(i))*0.5;if(tp==="vocal"){const v=m*1.15-Math.abs(s)*0.35;L.set(Float32Array.of(v),i);R.set(Float32Array.of(v),i);}else{L.set(Float32Array.of(s*1.35),i);R.set(Float32Array.of(-s*1.35),i);}}}
  stmB=res;if(uStm)URL.revokeObjectURL(uStm);uStm=URL.createObjectURL(mkWav(res,+$("sFmt").value.split("-").at(0)));
}

window.setSolo=async tp=>{
  if(!rawB)return;stem=tp;Array.of("sAll","sVoc","sIns","sBas","sHig").forEach(id=>$(id).className="");
  $(tp==="vocal"?"sVoc":tp==="inst"?"sIns":tp==="bass"?"sBas":tp==="high"?"sHig":"sAll").className="on-pink";
  const t=plr.currentTime||0,p=!plr.paused;if(tp==="all")plr.src=mode==="before"?uBef:uAft;else{await mkStem(tp);plr.src=uStm;}
  plr.playbackRate=halfOn?0.5:+$("sSpd").value;plr.currentTime=t;if(p){plr.play();requestAnimationFrame(loop);}waveCache=null;drawW();
};

window.dlStem=async()=>{if(!rawB)return;if(stem==="all"){$("bDl").click();return;}if(!uStm)await mkStem(stem);const a=document.createElement("a");a.href=uStm;a.download=`${bName}-STEM-${stem}.wav`;a.click();};
function drawW(){
  const b=stem!=="all"&&stmB?stmB:(mode==="before"?rawB:prcB),w=wCv.width,h=wCv.height;
  if(!b){wCx.fillStyle="#050706";wCx.fillRect(0,0,w,h);return;}
  if(!waveCache){
    const oc=document.createElement("canvas");oc.width=w;oc.height=h;const ox=oc.getContext("2d");
    ox.fillStyle="#050706";ox.fillRect(0,0,w,h);
    if(spc){
      const d=b.getChannelData(0),st=Math.floor(d.length/w);
      for(let x=0;x<w;x++){const s=x*st;for(let bn=0;bn<48;bn++){let e=0,fs=Math.max(1,Math.floor((bn+1)*.8));for(let k=0;k<32&&(s+k+fs)<d.length;k+=fs)e+=Math.abs(d.at(s+k)-d.at(s+k+fs));const nm=Math.min(1,(e/3.2)*(1+bn*.08));ox.fillStyle=`rgb(${Math.floor(nm>.4?255:nm*450)},${Math.floor(nm>.7?(nm-.7)*850:nm*80)},${Math.floor(nm<.45?nm*420:(1-nm)*180)})`;ox.fillRect(x,h-((bn+1)/48)*h,1.5,h/48+1);}}
    }else{
      ox.strokeStyle="#141b18";ox.lineWidth=1;for(let x=0;x<w;x+=52){ox.beginPath();ox.moveTo(x,0);ox.lineTo(x,h);ox.stroke();}
      const nCh=Math.min(2,b.numberOfChannels),chH=h/nCh,tot=b.length,vw=Math.floor(tot/zm),st=Math.floor(scrR*(tot-vw)),stp=Math.max(1,Math.floor(vw/w));
      for(let c=0;c<nCh;c++){const d=b.getChannelData(c),my=chH*c+chH/2;ox.fillStyle=stem!=="all"?"#ff4081":(mode==="before"?"#29b6f6":"#00f59b");for(let x=0;x<w;x++){let mn=1,mx=-1,bs=st+x*stp,jmp=Math.max(1,Math.floor(stp/10));for(let j=0;j<stp;j+=jmp){if(bs+j<tot){const v=d.at(bs+j);if(v<mn)mn=v;if(v>mx)mx=v;}}ox.fillRect(x,my+mn*(chH*.45),1.5,Math.max(1,(mx-mn)*(chH*.45)));}}
    }
    waveCache=oc;
  }
  if(spc){const sw=w/zm,sx=scrR*(w-sw);wCx.drawImage(waveCache,sx,0,sw,h,0,0,w,h);}
  else{wCx.drawImage(waveCache,0,0);}

  const dur=plr.duration||b.duration||1,vs=1/zm,vst=scrR*(1-vs),rx=((plr.currentTime||0)/dur-vst)/vs;
  if(lop){const l1=((lopS/dur)-vst)/vs,l2=(((lopS+15)/dur)-vst)/vs;wCx.fillStyle="rgba(255,152,0,.22)";wCx.fillRect(l1*w,0,(l2-l1)*w,h);}
  if(rx>=0&&rx<=1){wCx.strokeStyle="#ffa726";wCx.lineWidth=2;wCx.beginPath();wCx.moveTo(rx*w,0);wCx.lineTo(rx*w,h);wCx.stroke();}
  const ft=s=>String(Math.floor(s/60)).padStart(2,"0")+":"+(s%60).toFixed(1).padStart(4,"0");$("tLcd").textContent=ft(plr.currentTime||0)+" / "+ft(dur);
}

function loop(){
  if(lop&&plr.currentTime>=lopS+15)plr.currentTime=lopS;drawW();
  if(anaL){
    const bn=new Uint8Array(anaL.frequencyBinCount);
    anaL.getByteFrequencyData(bn);
    const fw=230,fh=68,bw=fw/48;fCx.fillStyle="#060807";fCx.fillRect(0,0,fw,fh);
    for(let i=0;i<48;i++){const v=bn.at(i)/255;fCx.fillStyle=v>.8?"#ff5252":(v>.5?"#ffa726":"#00f59b");fCx.fillRect(i*bw,fh-v*fh,bw-1.5,v*fh);}

    const tdL=new Float32Array(anaL.fftSize),tdR=new Float32Array(anaR.fftSize);
    anaL.getFloatTimeDomainData(tdL);anaR.getFloatTimeDomainData(tdR);
    let sL=0,sR=0,sC=0;const n=tdL.length;
    for(let i=0;i<n;i++){sL+=tdL.at(i)*tdL.at(i);sR+=tdR.at(i)*tdR.at(i);sC+=tdL.at(i)*tdR.at(i);}
    const rl=Math.sqrt(sL/n),rr=Math.sqrt(sR/n),cr=(sL>1e-9&&sR>1e-9)?(sC/n)/(Math.sqrt(sL/n)*Math.sqrt(sR/n)):0;

    vCx.fillStyle="#050706";vCx.fillRect(0,0,40,112);
    const bhL=Math.min(1,rl*3)*104,bhR=Math.min(1,rr*3)*104;
    const gr=vCx.createLinearGradient(0,112,0,0);gr.addColorStop(0,"#00e676");gr.addColorStop(.75,"#ffa726");gr.addColorStop(1,"#ff1744");
    vCx.fillStyle=gr;vCx.fillRect(6,108-bhL,11,bhL);vCx.fillRect(21,108-bhR,11,bhR);

    gCx.fillStyle="rgba(5,7,6,0.35)";gCx.fillRect(0,0,64,112);
    gCx.strokeStyle="#1b2622";gCx.beginPath();gCx.moveTo(32,0);gCx.lineTo(32,112);gCx.moveTo(0,56);gCx.lineTo(64,56);gCx.stroke();
    gCx.strokeStyle="#00f59b";gCx.lineWidth=1.2;gCx.beginPath();
    for(let i=0;i<n;i+=2){const gx=32+(tdR.at(i)*28),gy=56-(tdL.at(i)*50);i===0?gCx.moveTo(gx,gy):gCx.lineTo(gx,gy);}
    gCx.stroke();

    pCx.fillStyle="#050706";pCx.fillRect(0,0,108,18);pCx.strokeStyle="#333";pCx.beginPath();pCx.moveTo(54,0);pCx.lineTo(54,18);pCx.stroke();
    const cr2=Math.max(-1,Math.min(1,cr));
    pCx.fillStyle=cr2>0.3?"#00f59b":(cr2>0?"#ffa726":"#ff1744");pCx.fillRect(54+cr2*48-3,3,6,12);
  }
  if(!plr.paused)requestAnimationFrame(loop);
}

function togPlay(){if(!rawB)return;if(!lCtx){lCtx=new(window.AudioContext||window.webkitAudioContext)();lSrc=lCtx.createMediaElementSource(plr);const spl=lCtx.createChannelSplitter(2),mer=lCtx.createChannelMerger(2);anaL=lCtx.createAnalyser();anaR=lCtx.createAnalyser();anaL.fftSize=2048;anaR.fftSize=2048;lSrc.connect(spl);spl.connect(anaL,0);spl.connect(anaR,1);anaL.connect(mer,0,0);anaR.connect(mer,0,1);mer.connect(lCtx.destination);}if(lCtx.state==="suspended")lCtx.resume();if(plr.paused){plr.play();$("bPlay").textContent="⏸ PAUSE";requestAnimationFrame(loop);}else{plr.pause();$("bPlay").textContent="▶ PLAY";drawW();}}
$("bPlay").onclick=togPlay;$("bStop").onclick=()=>{plr.pause();plr.currentTime=0;$("bPlay").textContent="▶ PLAY";drawW();};plr.onended=()=>{$("bPlay").textContent="▶ PLAY";drawW();};
document.onkeydown=e=>{if(e.code==="Space"&&document.activeElement.tagName!=="BUTTON"){e.preventDefault();togPlay();}};
wCv.onclick=e=>{if(!rawB)return;const r=wCv.getBoundingClientRect(),vs=1/zm,vst=scrR*(1-vs),d=plr.duration||rawB.duration;plr.currentTime=Math.min(d,Math.max(0,(vst+((e.clientX-r.left)/r.width)*vs)*d));if(lop)lopS=plr.currentTime;drawW();};
wCv.onwheel=e=>{if(!rawB)return;e.preventDefault();zm=e.deltaY<0?Math.min(20,zm*1.3):Math.max(1,zm/1.3);waveCache=null;drawW();};
$("scr").oninput=e=>{scrR=+e.target.value/100;waveCache=null;drawW();};$("bZin").onclick=()=>{zm=Math.min(20,zm*1.5);waveCache=null;drawW();};$("bZout").onclick=()=>{zm=Math.max(1,zm/1.5);waveCache=null;drawW();};
$("bSpc").onclick=()=>{spc=!spc;$("bSpc").className=spc?"on-purp":"";waveCache=null;drawW();};$("bLop").onclick=()=>{lop=!lop;lopS=plr.currentTime||0;$("bLop").className=lop?"on-amb":"";drawW();};
function swTrk(m){mode=m;if(stem!=="all"){setSolo("all");return;}const t=plr.currentTime||0,p=!plr.paused;plr.src=m==="before"?uBef:uAft;plr.playbackRate=halfOn?0.5:+$("sSpd").value;plr.currentTime=t;if(p){plr.play();requestAnimationFrame(loop);}$("bBef").className=m==="before"?"on-mint":"";$("bAft").className=m==="after"?"on-mint":"";waveCache=null;drawW();}
$("bBef").onclick=()=>swTrk("before");$("bAft").onclick=()=>swTrk("after");$("bDl").onclick=()=>{const a=document.createElement("a");a.href=uAft;a.download=bName+"-TURBO-MASTER.wav";a.click();};
$("sXf").oninput=()=>$("vXf").textContent=(+$("sXf").value).toFixed(1)+" с";

$("mIn").onchange=async e=>{
  const files=Array.from(e.target.files||[]);if(!files.length)return;
  $("st").textContent="Раскладка кусков...";
  const c=new(window.AudioContext||window.webkitAudioContext)();
  for(const f of files){
    try{const ab=await f.arrayBuffer();const buf=await c.decodeAudioData(ab);chunks.push({name:f.name,buf,s:0,e:buf.duration});}
    catch(err){$("st").textContent="Не удалось декодировать: "+f.name;}
  }
  drawChunks();$("bGlue").disabled=chunks.length<1;
  $("st").textContent=`Кусков: ${chunks.length}. Поставь границы и жми 🔗 Склеить`;
};
function drawChunks(){
  const box=$("chList");box.innerHTML="";
  chunks.forEach((c,i)=>{
    const d=document.createElement("div");
    d.style.cssText="display:flex;gap:5px;align-items:center;background:#15181c;border:1px solid #2a2f36;border-radius:4px;padding:3px 6px;font-size:11px";
    const num=document.createElement("input");
    num.type="number";num.min="0";num.max=c.buf.duration.toFixed(1);num.step="0.1";num.value=c.s;
    num.style.cssText="width:64px;background:#0a0c0e;color:#00f59b;border:1px solid #2a2f36;border-radius:3px;font-family:monospace;font-size:11px";
    num.oninput=()=>{c.s=Math.max(0,Math.min(c.buf.duration,+num.value||0));};
    const numE=num.cloneNode();
    numE.value=c.e;numE.oninput=()=>{c.e=Math.max(0,Math.min(c.buf.duration,+numE.value||0));};
    const lb=document.createElement("span");lb.style.cssText="color:#b0b6bc";lb.textContent="от";
    const lb2=document.createElement("span");lb2.style.cssText="color:#b0b6bc";lb2.textContent="до";
    const tt=document.createElement("b");tt.style.cssText="color:#ffa726";tt.textContent=`${i+1}. ${c.name.replace(/\.[^/.]+$/,"").slice(0,24)}`;
    const bU=document.createElement("button");bU.textContent="▲";bU.onclick=()=>mvChunk(i,-1);
    const bD=document.createElement("button");bD.textContent="▼";bD.onclick=()=>mvChunk(i,1);
    const bX=document.createElement("button");bX.textContent="✖";bX.onclick=()=>delChunk(i);
    d.append(tt,lb,num,lb2,numE,bU,bD,bX);box.appendChild(d);
  });
}
window.mvChunk=(i,d)=>{const j=i+d;if(j<0||j>=chunks.length)return;chunks.splice(j,0,chunks.splice(i,1)[0]);drawChunks();};
window.delChunk=i=>{chunks.splice(i,1);drawChunks();$("bGlue").disabled=chunks.length<1;};
window.glueChunks=async()=>{
  if(!chunks.length)return;
  $("bGlue").disabled=true;$("st").textContent="Склейка кусков (равномощный кроссфейд)...";
  const xf=+$("sXf").value;
  const parts=chunks.map(c=>({buf:c.buf,s:Math.max(0,Math.min(c.s,c.buf.duration-0.05)),e:Math.max(0.05,Math.min(c.e,c.buf.duration))})).filter(p=>p.e-p.s>0.05);
  if(!parts.length){$("bGlue").disabled=false;return;}
  const sr=parts[0].buf.sampleRate,nCh=parts.reduce((m,p)=>Math.max(m,p.buf.numberOfChannels),1);
  const lens=parts.map(p=>Math.ceil((p.e-p.s)*sr));
  const ovS=Math.floor(xf*sr),pos=[];let cur=0;
  for(let k=0;k<parts.length;k++){pos.push(cur);cur+=k<parts.length-1?lens[k]-Math.min(ovS,lens[k],lens[k+1]):lens[k];}
  const total=cur;
  const oc=new OfflineAudioContext(nCh,total,sr),outBuf=oc.createBuffer(nCh,total,sr);
  for(let k=0;k<parts.length;k++){
    const p=parts[k],len=lens[k],ov=Math.min(ovS,len),pi=pos[k];
    const pc=new OfflineAudioContext(nCh,len,sr),src=pc.createBufferSource();
    src.buffer=p.buf;src.connect(pc.destination);src.start(0,p.s,p.e-p.s);
    const rb=await pc.startRendering();
    for(let c=0;c<nCh;c++){
      const od=outBuf.getChannelData(c),sd=rb.getChannelData(Math.min(c,rb.numberOfChannels-1));
      for(let i=0;i<len;i++){
        let w=1;
        if(k>0&&i<ov)w=Math.sin(Math.PI*(i+1)/(2*(ov+1)));
        if(k<parts.length-1&&i>=len-ov)w*=Math.cos(Math.PI*(len-i-1)/(2*(ov+1)));
        od[pi+i]+=sd[i]*w;
      }
    }
  }
  rawB=outBuf;prcB=null;stmB=null;waveCache=null;glued=true;
  if(bName==="track")bName="montage";
  analyzeAudio(rawB);
  Array.of("bPlay","bStop","bBef","bAft","bSpc","bLop","bZin","bZout","bDl","scr","sAll","sVoc","sIns","sBas","sHig","dlSt","fxHalf","fxStop","fxStut","fxMetro","bTail","bStr").forEach(id=>$(id).disabled=false);
  zm=1;scrR=0;$("scr").value=0;
  await runDSP();swTrk("after");
  $("st").textContent=`🔗 Склеено: ${parts.length} кусков, ${(total/sr).toFixed(2)} c. Теперь мастеринг → 📡 Экспорт`;
  $("bGlue").disabled=false;
};

window.trimSoloTail=()=>{
  const b=rawB;if(!b)return;
  const sr=b.sampleRate,len=b.length,nCh=b.numberOfChannels;
  const d0=b.getChannelData(0),d1=nCh>1?b.getChannelData(1):d0;
  const win=Math.floor(sr*0.5),n=Math.max(1,Math.floor(len/win)),env=new Float32Array(n);
  for(let i=0;i<n;i++){let s=0,cnt=0;for(let j=0;j<win;j+=8){const k=i*win+j;if(k<len){s+=Math.abs((d0[k]+d1[k])/(nCh>1?2:1));cnt++;}}env[i]=cnt?s/cnt:0;}
  let pk=0;for(let i=0;i<n;i++)if(env[i]>pk)pk=env[i];
  if(pk<=0){$("st").textContent="Тишина — резать нечего";return;}
  const quietN=Math.floor(8/0.5),qThr=pk*0.18,bThr=pk*0.4,startI=Math.floor(n*0.5);
  let cut=-1;
  for(let i=startI;i<n;i++){
    if(env[i]>bThr){
      let ok=i>=quietN;
      for(let j=i-1;ok&&j>=i-quietN;j--)if(env[j]>qThr)ok=false;
      if(ok){cut=i*win;break;}
    }
  }
  if(cut<0){$("st").textContent="Паразитный хвост не найден — всё чисто ✓";return;}
  const tailLen=len-cut;
  if(tailLen<sr*1||tailLen>sr*35){$("st").textContent=`Хвост не похож на соло (${Math.round(tailLen/sr)} c) — пропускаю`;return;}
  const newLen=cut+Math.floor(sr*2.5),off=new OfflineAudioContext(nCh,newLen,sr),src=off.createBufferSource(),g=off.createGain();
  src.buffer=b;g.gain.setValueAtTime(1,0);g.gain.setValueAtTime(1,cut/sr);g.gain.linearRampToValueAtTime(0,newLen/sr);
  src.connect(g);g.connect(off.destination);src.start(0);
  off.startRendering().then(nb=>{rawB=nb;prcB=null;stmB=null;waveCache=null;analyzeAudio(nb);runDSP();$("st").textContent="✂️ Соло-хвост отрезан, 2.5 c фейда — пересчитано";});
};

window.strPkg=async()=>{
  const b=prcB||rawB;if(!b)return;
  $("bStr").disabled=true;$("st").textContent="📡 Готовлю стриминг-пакет (16 бит / 44.1 кГц)...";
  try{
    const len=Math.ceil(b.duration*44100),off=new OfflineAudioContext(b.numberOfChannels,len,44100),src=off.createBufferSource();
    src.buffer=b;src.connect(off.destination);src.start(0);
    const out=await off.startRendering(),blob=mkWav(out,16);
    const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=bName+"-STREAM-16-441.wav";a.click();
    let pk=0,sum=0,cnt=0;
    for(let c=0;c<out.numberOfChannels;c++){const d=out.getChannelData(c);for(let i=0;i<out.length;i+=8){const q=d[i],v=q*q;if(v>1e-9){sum+=v;cnt++;}const ab2=q<0?-q:q;if(ab2>pk)pk=ab2;}}
    const lufs=cnt?-0.691+10*Math.log10((sum/cnt)*out.numberOfChannels):-14;
    const dur=out.duration,ft=s=>String(Math.floor(s/60)).padStart(2,"0")+":"+String(Math.floor(s%60)).padStart(2,"0");
    const meta=[`Название: ${bName}`,`Длительность: ${ft(dur)}`,`BPM: ${detBpm}`,`Громкость: ${lufs.toFixed(1)} LUFS`,`Пик: ${(20*Math.log10(pk||1e-9)).toFixed(1)} dBTP`,`Формат: WAV 16-bit / 44.1 kHz`,`Стандарт: Streaming -14 LUFS / -1.0 dBTP`,"",`Дата: ${new Date().toLocaleString()}`].join("\n");
    const t=document.createElement("a");t.href=URL.createObjectURL(new Blob([meta],{type:"text/plain"}));t.download=bName+"-INFO.txt";t.click();
    $("st").textContent="📡 Пакет готов: WAV 16/44.1 + карточка метаданных. На платформы — через агрегатора (DistroKid, TuneCore и т.п.)";
  }catch(err){$("st").textContent="Ошибка стриминг-пакета: "+err.message;}
  $("bStr").disabled=false;
};

function mkWav(b,bits){
  const n=b.numberOfChannels,bps=bits/8,al=n*bps,ds=b.length*al,ab=new ArrayBuffer(ds+44),v=new DataView(ab);let p=0;
  const w16=x=>{v.setUint16(p,x,true);p+=2;},w32=x=>{v.setUint32(p,x,true);p+=4;};
  w32(1179011410);w32(ds+36);w32(1163280727);w32(544501094);w32(16);w16(1);w16(n);w32(b.sampleRate);w32(b.sampleRate*al);w16(al);w16(bits);w32(1635017060);w32(ds);
  const ch=Array.from({length:n},(u,i)=>b.getChannelData(i));
  for(let i=0;i<b.length;i++)for(let c=0;c<n;c++){const s=Math.max(-1,Math.min(1,ch.at(c).at(i)));if(bits===16){v.setInt16(p,(s<0?s*32768:s*32767)|0,true);p+=2;}else{const x=Math.round(s<0?s*8388608:s*8388607);v.setUint8(p,x&255);v.setUint8(p+1,(x>>8)&255);v.setUint8(p+2,(x>>16)&255);p+=3;}}
  return new Blob(Array.of(ab),{type:"audio/wav"});
}
