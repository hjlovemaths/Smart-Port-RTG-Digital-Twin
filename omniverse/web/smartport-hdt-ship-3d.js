import {touchPair} from './smartport-touch.js?v=1';
// Isolated inspection camera. All lengths are metres, positive X towards the
// stern, positive Y to starboard, Z relative to the hatch covers.
let hullAsset;
async function loadHull() {
  const response=await fetch('/static/smartport-hdt-hull.bin?v=1');
  if(!response.ok) throw Error('无法读取船体模型');
  const data=await new Response(response.body.pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  const decode=bytes=>new TextDecoder().decode(bytes);
  if(decode(new Uint8Array(data,0,8))!=='STSUSD01') throw Error('船模格式不匹配');
  const length=new DataView(data).getUint32(8,true);
  return {meta:JSON.parse(decode(new Uint8Array(data,12,length))),vertices:new Uint8Array(data,12+length)};
}

const vesselVertex=`#version 300 es
layout(location=0) in vec3 vertex;
layout(location=1) in vec3 paint;
layout(location=2) in vec4 placement;
layout(location=3) in vec4 attributes;
uniform vec3 eye, rightAxis, upAxis, forward, scale;
uniform vec2 lens;
uniform float dx;
uniform bool cargo, ghost, single;
uniform int slot, bay;
out vec3 pos, base, local;
flat out vec4 detail;
flat out int id;
void main(){
  local=vertex;
  detail=attributes;
  if(cargo){
    // Both passes use the same instance indices, including for picking.
    bool inBay=int(attributes.x)==bay;
    if(slot>0 && (ghost ? inBay : !inBay)){
      gl_Position=vec4(2.,2.,2.,1.);
      return;
    }
    vec3 size=vec3(placement.w,attributes.zw);
    if(ghost) size*=vec3(.986,.966,.958);
    pos=placement.xyz+vertex*size;
    base=vec3(.073,.258,.607)*(1.+.15*fract(placement.x*8.12+placement.z*1.74));
    id=single?slot:gl_InstanceID+1;
  } else {
    pos=vertex*scale+vec3(dx,0.,0.);
    base=paint;
    id=0;
  }
  vec3 v=pos-eye;
  float d=dot(v,forward);
  gl_Position=vec4(vec2(dot(v,rightAxis),dot(v,upAxis))*lens,d*1.00002-.10,d);
}`;

const vesselFragment=`#version 300 es
precision highp float;
precision highp int;
in vec3 pos,base,local;
flat in vec4 detail;
flat in int id;
uniform vec3 eye;
uniform bool picking, cutaway, ghost;
uniform float shipLength,selectedX,halfBay;
uniform int bay,slot,filterMask;
out vec4 pixel;
void main(){
  // The cutaway hull supplies context only. It never receives a pick.
  if(cutaway && id==0 && picking) discard;
  if(picking){
    int key=id>0?id:8388608+int(clamp(pos.x/shipLength+.5,0.,1.)*65535.);
    pixel=vec4(float(key&255),float((key>>8)&255),float(key>>16),255.)/255.;
    return;
  }

  vec3 n=normalize(cross(dFdx(pos),dFdy(pos)));
  vec3 dir=normalize(eye-pos);
  if(dot(n,dir)<0.) n=-n;
  vec3 color=base;
  bool band=abs(pos.x-selectedX)<halfBay;
  if(id!=0){
    vec3 p=abs(local);
    // Frame rails, end doors and twistlock castings remain visible up close.
    bool end=p.x>.4999;
    if(ghost){
      // Muted steel with a folded skin. Filter the ribs at a distance.
      float phase=local.x*18.;
      float ribs=1.-smoothstep(.2,.65,fwidth(phase));
      color=mix(base,vec3(.078,.158,.222),.74);
      if(!end && (p.z>.499 || p.y>.499)) color*=1.+.32*ribs*cos(6.283185*phase);
    }
    bool edge=(p.x>.486 && (p.y>.46||p.z>.46))||(p.y>.475 && p.z>.46);
    if(edge) color*=.59;
    if(end){
      float bar=abs(p.y-.295);
      if(p.y<.009 || abs(p.z-.42)<.015) color*=.35;
      if(bar<.012 || abs(p.y-.114)<.012) color=vec3(.4,.51,.62);
      if((int(detail.y)&4)!=0 && local.x<0. && p.y<.43 && p.z<.41)
        color=vec3(.58,.66,.72)*(.8+.2*step(.5,fract(local.z*24.)));
    }
    if(p.x>.478 && p.y>.445 && p.z>.455) color=vec3(.16,.22,.26);
    if(filterMask!=0 && slot==0) {
      if((int(detail.y)&filterMask)!=0) color=vec3(1.,.47,.055);
      else color=mix(vec3(.16,.22,.27),color,.19);
    } else if(int(detail.x)==bay) color=mix(color,vec3(.02,.86,.75),.67);
    if(id==slot) color=vec3(1.,.58,.04);
  } else if(band) color=mix(color,vec3(.04,.64,.57),.65);
  vec3 sun=normalize(vec3(-.34,-.53,.88));
  float direct=max(dot(n,sun),0.);
  float rim=pow(1.-max(dot(n,dir),0.),3.);
  vec3 light=vec3(.48,.56,.64)*(.75+.25*n.z)+vec3(1.,.95,.86)*direct*.82;
  vec3 lit=color*light + .045*rim + .10*pow(max(dot(reflect(-sun,n),dir),0.),28.);
  vec3 rgb=pow(max(lit,vec3(0.)),vec3(.4545));
  float opacity=ghost ? .37 : cutaway && id==0 ? .23 : 1.;
  pixel=vec4(rgb*opacity,opacity);
}`;

function vesselProgram(gl) {
  const program=gl.createProgram();
  for(const [type,code] of [[gl.VERTEX_SHADER,vesselVertex],[gl.FRAGMENT_SHADER,vesselFragment]]) {
    const shader=gl.createShader(type);
    gl.shaderSource(shader,code);
    gl.compileShader(shader);
    if(!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program,shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if(!gl.getProgramParameter(program,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  const u={program};
  for(let i=0;i<gl.getProgramParameter(program,gl.ACTIVE_UNIFORMS);i++) {
    const {name}=gl.getActiveUniform(program,i);
    u[name]=gl.getUniformLocation(program,name);
  }
  return u;
}

// A single folded steel shell is instanced for every occupied cell.
function containerShell(ribCount=14) {
  const vertices=[];
  const quad=(a,b,c,d)=>vertices.push(...a,...b,...c,...a,...c,...d);
  const section=(x,k)=>[[x,k-.5,-.5],[x,k-.5,.5-k],[x,.5-k,.5-k],[x,.5-k,-.5]];
  const first=section(-.5,0),last=section(.5,0);
  let prev=first;
  function extend(next) {
    for(let j=0;j<3;j++) quad(prev[j],prev[j+1],next[j+1],next[j]);
    prev=next;
  }
  for(let rib=0;rib<ribCount;rib++) for(const [offset,inset] of [[0,0],[.12,.013],[.52,.013],[.64,0]]) {
    extend(section(-.477+(rib+offset)*.954/ribCount,inset));
  }
  extend(last);
  quad(...first);quad(...last);quad(first[0],first[3],last[3],last[0]);
  return new Float32Array(vertices);
}

export const shipTraits=['danger','tank','cold','frame','empty'];

// Inner half-breadths in metres on the 248 × 40.6 m Waisi template.
// Columns are longitudinal station, hold at the turn of the bilge, deck.
// The cargo envelope stops at the liner ends and above the rounded keel.
// Tests compare these inset sections with the actual triangles in the asset.
const vesselSections=[
  [-108,12.9,14.5],[-104,16.4,17.5],[-100,18,19],[-92,18.9,19.6],
  [85,18.9,19.6],[103,18.7,19.6],[107,18.5,19.4],[112,17.9,18.6]
];
function innerBreadth(x,hold) {
  const j=hold?1:2;
  for(let i=1;i<vesselSections.length;i++) {
    const a=vesselSections[i-1],b=vesselSections[i];
    if(x<=b[0]) return a[j]+(b[j]-a[j])*(x-a[0])/(b[0]-a[0]);
  }
  return vesselSections.at(-1)[j];
}

// A 40/45 ft slot spans two short bays. Keep all tiers and both halves
// on the same transverse grid, independently above and below the hatches.
function cargoGrids(list,boxes,geometry,rows,hold) {
  const joined=new Set(boxes.filter(s=>(s.t<80)===hold && !(s.b%2)).map(s=>s.b));
  const runs=new Map(),grids=new Map();
  for(const item of list) {
    let first=item.n%2?item.n:item.n-1;
    while(joined.has(first-1)) first-=2;
    if(!runs.has(first)) runs.set(first,{centered:false,known:false,scale:1});
    const grid=runs.get(first);
    grids.set(item.n,grid);
    const area=hold?'hold':'deck';
    for(const [r,limits] of item.limits) if(limits[area]>0) {
      grid.known=true;
      if(r===0) grid.centered=true;
    }
    if(item.n%2) grid.fallback??=geometry?.centered?.[item.n];
  }
  for(const box of boxes) if((box.t<80)===hold && box.r===0) grids.get(box.b).centered=true;
  for(const grid of runs.values()) if(!grid.known) grid.centered||=grid.fallback??(rows%2===1);
  return grids;
}

// Some calls have coordinates for only the first few bays. Mixing these
// with individually estimated positions can put two bays on top of each
// other. In that case use one diagram grid, with a gap for the deckhouse.
function vesselStations({list,boxes,geometry:g,estimated},info,sx,last) {
  const gap=20*sx;
  const pitch=Math.min(3.16,199*sx/(last+1));
  const start=-108*sx+(199*sx-pitch*(last+1))*.5;
  const house=g?.bridge??(info.bridgeBetween?.length?
    start+(Number(info.bridgeBetween[0])+1)*pitch+gap*.5:42.8*sx);
  const occupied=new Set(boxes.map(box=>box.b));
  let split=last+1;
  for(let i=2;i<=last;i+=2) {
    if(occupied.has(i)) continue;
    const middle=start+gap*.5;
    if(Math.abs(middle+i*pitch-house)<Math.abs(middle+split*pitch-house)) split=i;
  }
  const stations=new Map();
  for(const {n} of list) {
    const x=start+n*pitch+(n>split?gap:0);
    stations.set(n,estimated?x:g?.centers?.[n]??x);
  }
  return {stations,estimated,pitch,bridge:estimated?start+split*pitch+gap*.5:house};
}

export function vesselLayout(manifest,info,zone) {
  const {geometry:g,list,boxes}=manifest;
  const last=Math.max(1,...list.map(item=>item.n+(item.n%2?0:1)));
  const rows=Math.max(1,Number(info.vslDeckmaxrows)||0,...list.map(b=>Math.max(b.rows.length,...b.rows)));
  const length=Number(info.shipLengthUsed||info.shipLength)||Math.max(60,last*3.5);
  const beam=Number(info.shipWidthUsed||info.shipWidth)||Math.max(12,rows*2.5);
  const sx=length/248,sy=beam/40.6;
  const spacing=Math.max(2.438,g?.spacing||Math.min(2.53,beam/rows));
  const vertical=Math.max(.48,Math.min(1.3,sy));
  const {stations,estimated,pitch,bridge}=vesselStations(manifest,info,sx,last);
  // Fit a complete run rather than clipping or discarding its end boxes.
  // Most measured grids need no adjustment. A missing station or a 45 ft
  // end slot can extend beyond the available cargo length.
  function boxSpan({b,size}) {
    const metres=({20:6.058,40:12.192,45:13.716})[size];
    return estimated?Math.min(metres,pitch*(b%2?1.96:3.96)):metres;
  }
  let fore=0,aft=0;
  for(const box of boxes) {
    const x=stations.get(box.b),half=boxSpan(box)/2;
    fore=Math.min(fore,x-half);
    aft=Math.max(aft,x+half);
  }
  const xScale=Math.min(1,fore?vesselSections[0][0]*sx/fore:1,aft?vesselSections.at(-1)[0]*sx/aft:1);
  if(xScale<1) for(const [b,x] of stations) stations.set(b,x*xScale);
  const levels=Math.max(1,Number(info.vslHatchmaxtiers)||0,...list.flatMap(b=>[...b.limits.values()].map(l=>l.hold)),
    boxes.reduce((n,b)=>b.t<80?Math.max(n,b.t/2):n,0));
  // Keep the real hull unchanged. Fit the entire tier stack including the
  // bottom half-box, leaving hatch clearance even on a narrow feeder.
  const hatchGap=.48;
  const tierHeight=Math.min(2.591,(18.7*vertical-hatchGap)/levels);
  const holdDepth=hatchGap+levels*tierHeight;
  const holds=cargoGrids(list,boxes,g,rows,true),deck=cargoGrids(list,boxes,g,rows,false);
  // The first available tier can vary by row. Same short-cell support
  // rule as the Kit deck, keeping the original slot for picks and reports.
  const tops=new Map(),seats=new Map();
  for(const box of boxes.filter(s=>s.t>=82).sort((a,b)=>a.t-b.t)) {
    const {b,r}=box;
    const cells=(b%2?[b]:[b-1,b+1]).map(n=>n*100+r);
    const level=tops.get(cells[0])??0;
    const supported=Number.isFinite(level) && cells.every(k=>(tops.get(k)??0)===level);
    if(supported) seats.set(box,level);
    for(const cell of cells) tops.set(cell,supported?level+1:NaN);
  }
  const instances=[],visible=[];
  let top=0;
  for(const box of boxes) {
    const {b,r,t,traits}=box;
    const hold=t<80;
    const grid=(hold?holds:deck).get(b);
    const y=r?(r%2?1:-1)*(Math.ceil(r/2)-(grid.centered?0:.5))*spacing:0;
    const height=hold?tierHeight:2.591;
    if(!hold && !seats.has(box)) continue;
    const z=hold?-hatchGap-(levels-t/2+.5)*height:.02+(seats.get(box)+.5)*height;
    // A temporary cutaway must not reframe the camera on every pick.
    top=Math.max(top,z+height*.5);
    if(zone==='deck' && hold || zone==='hold' && !hold) continue;
    const mask=shipTraits.reduce((v,key,i)=>traits?.[key]?v|(1<<i):v,0);
    const x=stations.get(b),half=boxSpan(box)*xScale/2;
    // Test both ends, not just the middle of a long container at the bow.
    const room=sy*Math.min(innerBreadth((x-half)/sx,hold),innerBreadth((x+half)/sx,hold));
    grid.scale=Math.min(grid.scale,room/(Math.abs(y)+1.219));
    instances.push(x,y,z,half*2,b,mask,2.438,height);
    visible.push(box);
  }
  // Scale the gaps and the boxes together. Clamping individual outside
  // rows would stack two independently pickable boxes on the same spot.
  for(let i=0;i<visible.length;i++) {
    const box=visible[i],scale=(box.t<80?holds:deck).get(box.b).scale;
    instances[i*8+1]*=scale;
    instances[i*8+6]*=scale;
  }
  return {length,beam,vertical,bridge,stations,visible,vertices:new Float32Array(instances),top,holdDepth,
    pitch:estimated?pitch:3.16};
}

// Orbit about the point under inspection. Translation moves both the eye
// and that pivot, so switching from keyboard to mouse never snaps the view.
export function installVessel3D(canvas,signal,onPick,onPose,onFail) {
  const gl=canvas.getContext('webgl2',{alpha:true,antialias:true,stencil:true,powerPreference:'high-performance'});
  if(!gl) return null;
  const u=vesselProgram(gl), buffers=[], arrays=[];
  const vao=()=>{
    const a=gl.createVertexArray();arrays.push(a);gl.bindVertexArray(a);return a;
  };
  function buffer(data) {
    const b=gl.createBuffer();buffers.push(b);gl.bindBuffer(gl.ARRAY_BUFFER,b);
    if(data) gl.bufferData(gl.ARRAY_BUFFER,data,gl.STATIC_DRAW);
    return b;
  }
  function attribute(index,size,stride,offset,byte=false) {
    gl.enableVertexAttribArray(index);
    gl.vertexAttribPointer(index,size,byte?gl.UNSIGNED_BYTE:gl.FLOAT,byte,stride,offset);
  }
  const boxBuffer=buffer(null);
  function cargoArray(geometry,instanced=true) {
    const array=vao();
    gl.bindBuffer(gl.ARRAY_BUFFER,geometry);
    attribute(0,3,12,0);
    if(!instanced) return array;
    gl.bindBuffer(gl.ARRAY_BUFFER,boxBuffer);
    attribute(2,4,32,0);attribute(3,4,32,16);
    gl.vertexAttribDivisor(2,1);gl.vertexAttribDivisor(3,1);
    return array;
  }
  const mesh=containerShell(),proxy=containerShell(0);
  const shell=buffer(mesh);
  const boxVAO=cargoArray(shell),ghostVAO=cargoArray(buffer(proxy));
  const selectedVAO=cargoArray(shell,false);
  const hullVAO=vao();
  gl.enable(gl.DEPTH_TEST);
  gl.disable(gl.DITHER);
  let asset,layout,manifest,zone,selected,mask=0,slot=0;
  let pivot=[0,0,0],yaw=0,pitch=Math.PI/2,distance=100,home=100,preset='top';
  let frame=0,lastTime=0,drag=null;
  const keys=new Set();
  const limit=(v,lo,hi)=>Math.max(lo,Math.min(v,hi));
  const events={signal};
  const size=()=>{
    const scale=Math.min(2,devicePixelRatio||1);
    const w=Math.max(1,Math.round(canvas.clientWidth*scale)),h=Math.max(1,Math.round(canvas.clientHeight*scale));
    if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
    gl.viewport(0,0,w,h);
  };
  const basis=()=>{
    const c=Math.cos(yaw),s=Math.sin(yaw),a=Math.cos(pitch),z=Math.sin(pitch);
    return {right:[c,s,0],up:[-s*z,c*z,a],forward:[-s*a,c*a,-z]};
  };
  function fit(name) {
    release();
    preset=name;
    yaw=0;pitch=name==='side' ? .43 : Math.PI/2;
    if(layout){
      const {length,beam,vertical,top}=layout;
      const high=Math.max(20*vertical,top);
      const low=22.325*vertical;
      const height=beam*Math.sin(pitch)+(high+low)*Math.cos(pitch);
      pivot=[0,0,(high-low)/2];
      home=distance=Math.max(length*1.09,height*canvas.width/canvas.height*1.13)/.65+
        (Math.sin(pitch)*(high+low)+Math.cos(pitch)*beam)/2;
      if(name==='fly'){
        // In fly mode the pivot is the eye. Look around without orbiting.
        pivot=[-.84*length,-1.95*beam,top+.147*length];
        yaw=-Math.atan2(length*.66,beam*1.95);
        pitch=Math.atan2(pivot[2]+low*.2,Math.hypot(.66*length,1.95*beam));
        distance=0;
      }
    }
    onPose(name);
    schedule();
  }
  function draw(picking=false) {
    if(!layout || signal.aborted) return;
    const {length,beam,vertical,visible,stations,bridge}=layout;
    const {right,up,forward}=basis();
    const eye=pivot.map((v,i)=>v-forward[i]*distance);
    gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT|gl.STENCIL_BUFFER_BIT);
    gl.uniform3fv(u.eye,eye);gl.uniform3fv(u.rightAxis,right);gl.uniform3fv(u.upAxis,up);gl.uniform3fv(u.forward,forward);
    const lens=preset==='fly'?1.13:2/.65;
    gl.uniform2f(u.lens,lens,lens*canvas.width/canvas.height);
    gl.uniform1i(u.picking,picking);gl.uniform1i(u.bay,selected);gl.uniform1i(u.slot,slot);
    gl.uniform1i(u.filterMask,mask);
    gl.uniform1f(u.shipLength,length);
    gl.uniform1f(u.selectedX,stations.get(selected)??-1000);
    gl.uniform1f(u.halfBay,layout.pitch*(selected%2?1:2));
    if(asset){
      gl.bindVertexArray(hullVAO);
      gl.uniform1i(u.cargo,false);
      gl.uniform1i(u.cutaway,zone==='hold');
      gl.uniform3f(u.scale,length/asset.length,beam/asset.beam,vertical);
      for(const [name,[start,count]] of Object.entries(asset.groups)){
        if(zone==='hold' && ['Bridge','Deck','Hatches'].includes(name)) continue;
        gl.uniform1f(u.dx,name==='Bridge'?bridge-asset.bridge*length/asset.length:0);
        gl.drawArrays(gl.TRIANGLES,start,count);
      }
    }
    // Clear hull depth, including the bottom and end walls. Shallow side
    // views and bow views must expose the same cargo as a top-down pick.
    if(zone==='hold') gl.clear(gl.DEPTH_BUFFER_BIT);
    gl.uniform1i(u.cutaway,zone==='hold');
    gl.uniform1i(u.cargo,true);
    if(slot>0) {
      // Reserve only the pixels of the chosen box that pass the hull depth
      // test. Other tiers cannot bury it, even on deck. The ship itself
      // still occludes the box when viewed from underneath.
      const k=(slot-1)*8;
      gl.enable(gl.STENCIL_TEST);
      gl.stencilFunc(gl.ALWAYS,2,0xff);
      gl.stencilOp(gl.KEEP,gl.KEEP,gl.REPLACE);
      gl.bindVertexArray(selectedVAO);
      gl.vertexAttrib4fv(2,layout.vertices.subarray(k,k+4));
      gl.vertexAttrib4fv(3,layout.vertices.subarray(k+4,k+8));
      gl.uniform1i(u.single,true);
      gl.drawArrays(gl.TRIANGLES,0,mesh.length/3);
      gl.uniform1i(u.single,false);
      // Stencil values 2 and 1 identify the selected box and the rest of
      // its bay. Both stay in front of the context cargo at any view angle.
      gl.stencilFunc(gl.GEQUAL,1,0xff);
    }
    gl.bindVertexArray(boxVAO);
    gl.drawArraysInstanced(gl.TRIANGLES,0,mesh.length/3,visible.length);
    if(slot>0) {
      gl.stencilFunc(gl.EQUAL,0,0xff);
      gl.stencilOp(gl.KEEP,gl.KEEP,gl.KEEP);
      gl.bindVertexArray(ghostVAO);
      gl.uniform1i(u.ghost,true);
      if(!picking) {
        // Blend only the nearest occupied surface. Otherwise overlapping
        // translucent tiers accumulate into a solid wall in a full hold.
        gl.colorMask(false,false,false,false);
        gl.drawArraysInstanced(gl.TRIANGLES,0,proxy.length/3,visible.length);
        gl.colorMask(true,true,true,true);
        gl.depthFunc(gl.EQUAL);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
      }
      gl.drawArraysInstanced(gl.TRIANGLES,0,proxy.length/3,visible.length);
      gl.disable(gl.BLEND);
      gl.depthFunc(gl.LESS);
      gl.disable(gl.STENCIL_TEST);
      gl.uniform1i(u.ghost,false);
    }
    gl.bindVertexArray(null);
  }
  function update(data,info,n,region,trait,address) {
    if(manifest!==data || zone!==region){
      const reset=!layout || (manifest!==data && !['free','fly'].includes(preset));
      manifest=data;zone=region;
      layout=vesselLayout(data,info,region);
      gl.bindBuffer(gl.ARRAY_BUFFER,boxBuffer);
      gl.bufferData(gl.ARRAY_BUFFER,layout.vertices,gl.DYNAMIC_DRAW);
      canvas.dataset.instances=String(layout.visible.length);
      canvas.dataset.renderZone=region;
      if(reset) fit(preset==='free'?'top':preset);
    }
    selected=n;mask=trait?1<<shipTraits.indexOf(trait):0;
    slot=address?1+layout.visible.findIndex(b=>b.b===n&&b.r===address.r&&b.t===address.t):0;
    schedule();
  }
  function pick(e) {
    if(!layout || !asset) return;
    const rect=canvas.getBoundingClientRect();
    const x=Math.floor((e.clientX-rect.left)*canvas.width/rect.width);
    const y=canvas.height-1-Math.floor((e.clientY-rect.top)*canvas.height/rect.height);
    const pixel=new Uint8Array(4);
    gl.enable(gl.SCISSOR_TEST);gl.scissor(x,y,1,1);draw(true);
    gl.readPixels(x,y,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
    gl.disable(gl.SCISSOR_TEST);draw();
    const id=pixel[0]+pixel[1]*256+pixel[2]*65536;
    if(!id) return;
    if(id>=8388608) {
      const pos=((id-8388608)/65535-.5)*layout.length;
      let best,span=Infinity;
      for(const [b,v] of layout.stations) if(Math.abs(pos-v)<span){best=b;span=Math.abs(pos-v);}
      if(best) onPick(best);
    } else {
      const box=layout.visible[id-1];
      if(box) onPick(box.b,slot && box.b!==selected?null:box);
    }
  }
  function manual() {
    if(preset!=='free' && preset!=='fly') {preset='free';onPose('free');}
    schedule();
  }
  function move(vector,amount) {
    if(amount) pivot=pivot.map((v,i)=>limit(v+vector[i]*amount,-home*3,home*3));
  }
  function rotate(dx,dy){
    yaw+=dx;pitch=limit(pitch+dy,-1.45,Math.PI/2);
  }
  // Use the same screen-normalised angular scale as the port camera.
  // Looking turns around the current eye. Orbiting turns around the pivot.
  function look(dx,dy) {
    const before=basis().forward;
    rotate(dx,dy);
    const after=basis().forward;
    pivot=pivot.map((v,i)=>v+(after[i]-before[i])*distance);
  }
  function focusSelection() {
    if(!layout) return;
    release();
    const {stations,beam,vertices,holdDepth}=layout;
    if(slot) {
      const k=(slot-1)*8;
      pivot=Array.from(vertices.subarray(k,k+3));
      distance=Math.max(16,vertices[k+3]*2.25,6*canvas.width/canvas.height/.65);
    } else {
      pivot=[stations.get(selected)??0,0,zone==='hold'?-(holdDepth+.48)*.5:layout.top*.5];
      distance=Math.max(36,(beam+6)*canvas.width/canvas.height/.65);
    }
    preset='free';
    onPose(preset);
    schedule();
  }
  function zoom(delta) {
    if(preset==='fly') move(basis().forward,-delta*Math.max(6,layout.length*.1));
    else distance=limit(distance*Math.exp(delta),1.2,home*3);
  }
  function schedule() {
    if(!frame&&!signal.aborted) frame=requestAnimationFrame(tick);
  }
  function tick(now) {
    frame=0;
    if(controls.some(k=>keys.has(k)) && layout){
      const dt=lastTime?limit((now-lastTime)/1000,0,.05):.016;
      const step=(keys.has('ShiftLeft')||keys.has('ShiftRight')?1.25:.36)*(preset==='fly'?36:Math.max(6,distance))*dt;
      const axis=(a,b)=>Number(keys.has(a))-Number(keys.has(b));
      const walking=drag?.looking||preset==='fly';
      if(!walking) rotate(axis('ArrowLeft','ArrowRight')*dt*1.35,axis('ArrowDown','ArrowUp')*dt*1.1);
      const {right,forward,up}=basis();
      move(right,(axis('KeyD','KeyA')+(walking?axis('ArrowRight','ArrowLeft'):0))*step);
      move(!walking && pitch>1.32?up:forward,(axis('KeyW','KeyS')+(walking?axis('ArrowUp','ArrowDown'):0))*step);
      move([0,0,1],(axis('KeyE','KeyQ')+axis('PageDown','PageUp'))*step);
      zoom(axis('Minus','Equal')*dt);
      lastTime=now;schedule();
    } else lastTime=0;
    draw();
  }
  const controls=['KeyW','KeyA','KeyS','KeyD','KeyQ','KeyE','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','PageUp','PageDown','Minus','Equal'];
  const panel=canvas.closest('.hd-manifest');
  panel.addEventListener('keydown',e=>{
    if(e.ctrlKey||e.altKey||e.metaKey||e.target.closest('input,select,textarea,[contenteditable]')) return;
    if(e.code==='Home'){e.preventDefault();fit('top');return;}
    if(e.code==='KeyF'){e.preventDefault();if(!e.repeat) focusSelection();return;}
    if(e.code.startsWith('Shift')) {keys.add(e.code);return;}
    if(!controls.includes(e.code)) return;
    e.preventDefault();
    keys.add(e.code);manual();
  },events);
  window.addEventListener('keyup',e=>keys.delete(e.code),{capture:true,signal});
  function pan(x,y) {
    const {right,up}=basis(),k=(preset==='fly'?36:.65*distance)/Math.max(1,canvas.clientWidth);
    move(right,-x*k);move(up,y*k);
  }
  const fingers=touchPair(({dx,dy,scale})=>{
    if(scale!==1) zoom(-Math.log(scale));
    if(dx||dy) pan(dx,dy);
    manual();
  });
  function release(){keys.clear();fingers.reset();drag=null;lastTime=0;}
  window.addEventListener('blur',release,events);
  document.addEventListener('visibilitychange',release,events);
  panel.addEventListener('focusout',e=>{if(!panel.contains(e.relatedTarget)) release();},events);
  canvas.addEventListener('pointerdown',e=>{
    if(!layout || e.button>2 || (drag && e.pointerType!=='touch')) return;
    e.preventDefault();canvas.focus({preventScroll:true});canvas.setPointerCapture(e.pointerId);
    if(fingers.down(e)){drag=null;return;}
    if(e.altKey && e.button===0 && preset==='fly') {
      // Hand a free-flight eye back to an orbit without snapping to a preset.
      distance=Math.max(2,Math.hypot(...pivot));
      const forward=basis().forward;
      pivot=pivot.map((v,i)=>v+distance*forward[i]);
      preset='free';onPose(preset);
    }
    const pan=e.button===1 || (e.button===0&&e.shiftKey);
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,pan,moved:false,
      looking:e.button===2&&!e.altKey,dolly:e.button===2&&e.altKey,
      pick:e.button===0&&!pan&&!e.altKey};
  },events);
  canvas.addEventListener('pointermove',e=>{
    if(fingers.move(e)) return;
    if(drag?.id!==e.pointerId) return;
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    if(!drag.moved&&Math.hypot(x,y)<(e.pointerType==='touch'?9:4)) return;
    drag.moved=true;drag.x=e.clientX;drag.y=e.clientY;
    const scale=Math.PI/180*1000/Math.max(400,canvas.clientWidth);
    if(drag.pan) pan(x,y);
    else if(drag.dolly) zoom((y-x)*.007);
    else if(drag.looking || preset==='fly') look(-x*.22*scale,y*.18*scale);
    else rotate(-x*.22*scale,y*.18*scale);
    manual();
  },events);
  canvas.addEventListener('pointerup',e=>{
    if(fingers.end(e)) return;
    if(drag?.id!==e.pointerId) return;
    const click=!drag.moved&&drag.pick;drag=null;
    if(click) pick(e);
  },events);
  for(const type of ['pointercancel','lostpointercapture']) canvas.addEventListener(type,e=>{
    fingers.end(e);
    if(drag?.id===e.pointerId) drag=null;
  },events);
  canvas.addEventListener('contextmenu',e=>e.preventDefault(),events);
  canvas.addEventListener('wheel',e=>{
    e.preventDefault();
    if(!layout) return;
    const px=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?canvas.clientHeight:1);
    zoom(limit(px*.001,-.3,.3));manual();
  },{passive:false,signal});
  canvas.addEventListener('webglcontextlost',()=>{if(!signal.aborted) onFail();},events);
  const observer=new ResizeObserver(()=>{size();if(['free','fly'].includes(preset)) schedule();else fit(preset);});
  size();observer.observe(canvas);
  signal.addEventListener('abort',()=>{
    observer.disconnect();cancelAnimationFrame(frame);release();
    for(const b of buffers) gl.deleteBuffer(b);
    for(const a of arrays) gl.deleteVertexArray(a);
    gl.deleteProgram(u.program);
    gl.getExtension('WEBGL_lose_context')?.loseContext();
  },{once:true});
  (hullAsset??=loadHull()).then(({meta,vertices})=>{
    if(signal.aborted) return;
    asset=meta;
    gl.bindVertexArray(hullVAO);buffer(vertices);
    attribute(0,3,16,0);attribute(1,3,16,12,true);
    gl.bindVertexArray(null);
    canvas.dataset.renderer='webgl2';schedule();
  }).catch(error=>{
    hullAsset=null;
    if(!signal.aborted){console.warn(error);onFail();}
  });
  return {update,fit,clear(){layout=null;manifest=null;gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);}};
}
