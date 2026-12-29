// Inline vector artwork for the production console. No network fonts, icon
// services or remote assets are needed inside the isolated WebRTC client.
const marks={
  home:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  yard:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  ships:'M5 12V6h14v6M9 6V3h6v3M4 17l-2-4 10-4 10 4-2 4M12 9v8M2 20q2.5 2 5 0 2.5 2 5 0 2.5 2 5 0 2.5 2 5 0',
  sim:'M8.5 3.5H5A2 2 0 0 0 3 5.5v3m13-5h3a2 2 0 0 1 2 2v3M3 15.5v3a2 2 0 0 0 2 2h3m8 0h3a2 2 0 0 0 2-2v-3M10 7.5l6.5 4.5-6.5 4.5z',
  reports:'M14 2.5H6A1.5 1.5 0 0 0 4.5 4v16A1.5 1.5 0 0 0 6 21.5h12a1.5 1.5 0 0 0 1.5-1.5V8zm0 0V8h5.5M8 12h8M8 16h6',
  analysis:'M3 3v17h18M7 15v-3m5 3V9m5 6v-5M6 8l6-4 5 2 4-4',
  console:'M4 4h16q1.5 0 1.5 1.5v11H2.5v-11Q2.5 4 4 4zM12 17v3m-4 0h8M6 11h3l2-4 2.5 6 2-3H18',
  agent:'M10 3q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9zm9-1v6m-3-3h6m-3 12v4m-2-2h4',
  account:'M20.5 21A8.5 6.6 0 0 0 3.5 21M16.4 7.5a4.4 4.4 0 1 1-8.8 0 4.4 4.4 0 0 1 8.8 0z',
  search:'M17.6 10.2a7.4 7.4 0 1 1-14.8 0 7.4 7.4 0 0 1 14.8 0zM15.7 15.7l5.5 5.5',
  back:'M9 5l-6 6 6 6M3 11h11q7 0 7 7v1',
  tour:'M3 7l18-4-8 18-2-8zM11 13L21 3',
  history:'M3 4v5h5M3.6 8.7A9 9 0 1 1 4 16M12 7v5l3.6 2.3',
  road:'M7 3L2 21M17 3l5 18M12 3v3m0 4v4m0 4v3',
  locate:'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0zM12 2v4m0 12v4M2 12h4m12 0h4M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0z',
  reset:'M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z',
  orbit:'M21 8.5c2 1 2 3-.3 4.6-3.4 2.5-11.2 4.1-16.2 2.6-4-1.2-4.4-4.2-1.1-6.3M1.8 7.5l3.5 1.2-1 3.7M7.5 11a6 6 0 0 1 11-4M17 17a6 6 0 0 1-8.8 2',
  settings:'M3 6h3m4 0h11M3 12h11m4 0h3M3 18h3m4 0h11M10 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0zM18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0zM10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0z',
  more:'M5 12h.1m6.9 0h.1m6.9 0h.1',
  close:'M6 6l12 12m0-12L6 18',
  external:'M10 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5M14 3h7v7M10 14 21 3',
  down:'M5 9l7 7 7-7',up:'M5 15l7-7 7 7',left:'M15 5l-7 7 7 7',right:'M9 5l7 7-7 7',
  audio:'M12 4L6 9H3v6h3l6 5zM16 9q3 3 0 6m3-9q6 6 0 12',
  panel:'M3 4h18v16H3zM3 14h18M9 14v6M15 14v6',
  list:'M4 5h2m4 0h10M4 12h2m4 0h10M4 19h2m4 0h10',
  route:'M5 16a2.5 2.5 0 1 0 .1 0M7.5 18.5H17q4 0 4-3.5t-4-3.5H7q-4 0-4-3.5t4-3.5h9M18.5 2a2.5 2.5 0 1 0 .1 0',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zM12 7v5l3 2',
  replay:'M3 4v5h5M3.5 8.5a9 9 0 1 1 .1 7',
  play:'M7 4l12 8-12 8z',pause:'M8 5v14m8-14v14',
  box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
  map:'M2 5l6-2 8 3 6-2v15l-6 2-8-3-6 2zM8 3v15m8-12v15',
  flag:'M5 22V3m0 1q4-3 8 0t7 0v10q-3 3-7 0t-8 0',
  camera:'M4 6h10v12H3V6h1m10 4 7-4v12l-7-4',
  inbound:'M12 2v12m-5-5 5 5 5-5M4 14l-2 3v4h20v-4l-2-3M2 17h5l1 2h8l1-2h5',
  outbound:'M12 14V2m-5 5 5-5 5 5M4 14l-2 3v4h20v-4l-2-3M2 17h5l1 2h8l1-2h5',
  transit:'M2 8h19m-5-5 5 5-5 5M22 16H3m5-5-5 5 5 5',
  reefer:'M12 2v20M4 7l16 10M4 17L20 7M9 3l3 3 3-3M9 21l3-3 3 3M4 10l3-1-1-3m14 8-3 1 1 3M6 18l1-3-3-1M20 10l-3-1 1-3',
  shared:'M8 6h8v12H8zM5 4H2v16h3M19 4h3v16h-3',
  large:'M2 10V3h7M15 3h7v7M2 14v7h7M15 21h7v-7M6 12h12M9 9l-3 3 3 3M15 9l3 3-3 3',
  danger:'M12 2l10 10-10 10L2 12zM12 7v6m0 3v.2',
  calendar:'M4 5h16v16H4zM4 10h16M8 3v4m8-4v4M8 14h2m4 0h2m-8 3h2'
};
export function hdtIcon(name) {
  return `<svg aria-hidden="true" class="hd-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${name==='more'?3.5:name==='pause'?3:1.75}" stroke-linecap="round" stroke-linejoin="round"><path d="${marks[name]}"/></svg>`;
}

export function aivBattery(value) {
  const known=Number.isFinite(value) && value>=0 && value<=100;
  const label=known?value+'%':'—';
  return `<span class="hv-battery" title="${known?'剩余电量 '+label:'暂无电量数据'}">
    <svg aria-hidden="true" viewBox="0 0 25 14"><rect x="1" y="1" width="20" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/>
      <path fill="currentColor" d="M23 4h2v6h-2z"/><rect x="3" y="3" width="${known?value*.16:0}" height="8" rx=".7" fill="currentColor"/></svg>
    ${label}</span>`;
}

export const portMark=`<svg class="hd-symbol" viewBox="0 0 40 40" aria-hidden="true">
  <path fill="#56e3d0" d="M4 11 22 2v5l-10 5h23v5H4zM10 19h5v11l-5-2zM24 19h5v9l-5 2z"/>
  <path fill="#6bb7ff" d="M20 18h2v4h-2zM17 22h7v5h-7zM3 29l9 3 8-3 8 3 9-3v5l-9 3-8-3-8 3-9-3z"/>
  <path fill="#e0fffa" d="M24 3l10 7h-7l-3-2z"/>
</svg>`;

// Small equipment profiles in an oblique projection. Use flat faces for
// clear silhouettes even at dock scale, and share the art with inspectors.
const sea=['#adfff3','#32b9bd','#20778d'],ice=['#f3fbff','#cbe0ec','#83a7c3'],
      blue=['#96d7ff','#519fec','#3462ab'],gold=['#ffe7aa','#ffb852','#bd692f'],
      steel=['#88aaca','#476480','#2a435d'],glass=['#52778e','#274966','#112e4a'];
function block(x,y,l,w,h,[top,front,side]) {
  const a=+(l*.31).toFixed(1), b=+(w*.48).toFixed(1);
  return `<g transform="translate(${x} ${y})">
    <path fill="${front}" d="M0 0l${w} ${b}v${h}L0 ${h}Z"/>
    <path fill="${side}" d="M${w} ${b}l${l} -${a}v${h}l-${l} ${a}Z"/>
    <path fill="${top}" d="M0 0l${l} -${a} ${w} ${b} -${l} ${a}Z"/></g>`;
}
function tyre(x,y,r=4.3) {
  return `<g transform="translate(${x} ${y}) skewY(-17)">
    <circle r="${r}" fill="#0c1b2d" stroke="#54718d" stroke-width="1.2"/>
    <circle r="${r*.49}" fill="#b3cada"/><circle r="${r*.22}" fill="#506780"/></g>`;
}
function freight(x,y,l,w,h,paint) {
  const ribs=Array.from({length:Math.floor(l/4)},(_,i)=>'M'+(2+i*4)+' 1v'+(h-2)).join('');
  return block(x,y,l,w,h,paint)+
    `<path d="M${x+w*.32} ${y+w*.154}v${h}m${w*.36} -${h-w*.173}v${h}" stroke="${paint[2]}" stroke-width="1.6"/>`+
    `<path transform="translate(${x+w} ${y+w*.48}) skewY(-17)" stroke="${paint[1]}" stroke-width="1.5" d="${ribs}"/>`;
}
function hauler(model) {
  const auto=model==='AIV',body=model==='OTK'?ice:gold;
  let image=block(6,46,70,18,5,steel);
  if(auto) {
    image+=block(4,41,74,19,11,ice)+block(5,44,1,17,5,glass)+block(6,45,1,4,2,sea)+block(18,51,1,4,2,sea)
      +block(24,48,72,1,3,sea)+freight(11,22,58,19,18,blue);
  } else {
    image+=block(25,20,50,18,20,model==='ITK'?sea:blue)+block(5,33,16,18,19,body)
      +block(5,28,15,18,8,glass)+block(5,26,16,18,2,body)+block(16,33,1,1,8,body)+block(32,37,6,3,9,steel)
      +block(5,43,1,18,5,glass)+block(5,49,1,4,2,ice)+block(18,55,1,4,2,ice)+block(6,24,2,3,2,gold);
  }
  const xs=auto?[26,36,50,70,82,91]:[29,43,53,80,89];
  return image+xs.map(x=>tyre(x,61-(x-23)*.31,auto?4:4.5)).join('');
}
function gantry() {
  const leg=(x,y)=>block(x-2,y+31,10,4,4,steel)+tyre(x+2,y+36,3)+tyre(x+9,y+34,3)+block(x,y,5,4,32,blue);
  return leg(6,21)+leg(68,3)+block(6,22,68,4,6,blue)+
    '<path stroke="#bedceb" stroke-width="1.4" fill="none" d="M34 17v18m15-23v18"/>'+
    freight(26,37,29,13,11,gold)+leg(24,30)+leg(85,11)+block(24,31,67,4,7,blue)
    +block(6,22,6,22,6,sea)+block(67,3,6,22,6,sea)+block(31,13,13,20,5,ice)
    +block(60,21,8,6,10,ice)+block(60,24,8,6,4,glass);
}
function quayCrane() {
  return `<g fill="none" stroke-linejoin="round"><path stroke="#a1cee6" stroke-width="1.3" d="M4 26L66 2l27 25M9 30L71 7l22 23M21 32v11m8-11v11"/>
    <path stroke="#328a9e" stroke-width="4" d="M42 57L61 4l10 1 13 46M48 38h35"/>
    <path stroke="#74e1d9" stroke-width="4.5" d="M51 65L67 7h4l20 48M53 46h34"/>
    <path stroke="#276381" stroke-width="2" d="M51 45l36 10M54 62l27-20"/></g>
    <path fill="#34aeb8" d="M2 26h86v6H2z"/><path fill="#a2f3eb" d="M2 26l7-3h85l-6 3z"/>`+
    block(75,23,14,10,10,ice)+block(76,26,14,9,4,glass)+block(49,30,11,9,7,blue)+
    freight(12,44,19,9,9,gold)+block(43,59,13,7,5,steel)+block(82,50,13,6,5,steel);
}
function freighter() {
  let s=`<path fill="#25518c" d="M4 42l69-22 24 11-5 14-56 20-19-3z"/><path fill="#e07d53" d="M14 56l21 4 59-21-2 6-56 20-19-3z"/>
    <path fill="#a8dfff" d="M4 42l69-22 24 11-62 21-16-1z"/><path fill="#4b87bb" d="M4 42l15 9 16 1v8l-22-5z"/>`;
  for(let j=0;j<2;j++)for(let i=0;i<4;i++)s+=block(13+12*i+11*j,32-i*4+j*5,11,10,11,[sea,blue,gold,ice][(i+j*2)%4]);
  return s+block(65,12,12,16,15,ice)+block(63,10,16,18,6,ice)+block(64,12,15,17,2,glass)
    +block(69,6,5,6,4,steel)+block(29,22,11,9,8,blue)+block(41,18,11,9,8,sea)+block(54,20,11,9,8,gold);
}
function loader() {
  return freight(3,23,24,18,13,sea)+block(42,42,35,16,13,gold)+block(48,30,14,13,15,glass)+block(48,28,15,13,3,ice)+
    block(67,39,10,15,6,gold)+tyre(61,58,8)+tyre(84,51,7)+
    `<path fill="#d28528" d="M16 14l4-5 62 26-8 5z"/><path fill="#ffd374" d="M20 9l7-2 60 24-5 4z"/>
      <path fill="#82b0c5" d="M27 15l5 2-7 9-5-2z"/><path stroke="#364b61" stroke-width="3" d="M76 39L44 25M13 24l19-6"/>`;
}
function worker() {
  return `<path fill="#79a3be" d="M25 64v-8q0-9 19-15h13q18 5 18 15v8q-22 10-50 0"/>
    <path fill="#355275" d="M36 45l14 15 14-15 6 3-1 18q-19 6-38-1l1-18z"/>
    <path fill="#ffbc56" d="M35 45l7-3 6 19 4 1 6-20 7 3-3 19v4l-24-1z"/>
    <path fill="none" stroke="#fff3c2" stroke-width="3" d="M39 44l5 21m17-21-5 21M37 61q14 4 26 0"/>
    <path fill="#d9e9f6" d="M34 23l4 15 9 9h7l9-9 3-15z"/>
    <path fill="#90a9c4" d="M54 25v17l-4 5h5l8-9 3-15z"/>
    <path fill="#f6ac42" d="M31 23q0-19 19-19t19 19l4 1v4q-22 5-46 0v-4z"/>
    <path fill="#ffe495" d="M33 20Q36 3 53 5q-9 1-12 17zM45 3h9v18h-9z"/>
    <path fill="#6a8da6" d="M33 30q16 3 34-1l-5 8-8 1-4-4-4 4-8-1z"/>`;
}
const equipmentArt={ITK:hauler('ITK'),AIV:hauler('AIV'),OTK:hauler('OTK'),
  RTG:gantry(),QC:quayCrane(),SHIP:freighter(),WORKER:worker(),ECH:loader()};
export const fleetDefs=`<svg class="hd-defs" width="0" height="0" aria-hidden="true"><defs>
  ${Object.entries(equipmentArt).map(([model,body])=>`<symbol id="hd-art-${model}" viewBox="0 0 100 72" fill="none">${body}</symbol>`).join('')}
</defs></svg>`;
export function fleetArt(model) {
  return Object.hasOwn(equipmentArt,model)?
    `<svg class="hv-art" viewBox="0 0 100 72" aria-hidden="true"><use href="#hd-art-${model}"/></svg>`:'';
}
