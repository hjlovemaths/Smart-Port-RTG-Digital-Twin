// Interactive rendering of the Waisi USD mesh cache. Sensor data and the
// instrument panel stay at their native sample rate, independently of refresh.
(() => {
  'use strict';

  const add = (a, b) => a.map((v,i) => v + b[i]);
  const sub = (a, b) => a.map((v,i) => v - b[i]);
  const mix = (a,b,f) => a.map((v,i) => v + (b[i]-v)*f);
  const unit = v => v.map(n => n / Math.hypot(...v));
  const cross = ([x,y,z],[a,b,c]) => [y*c-z*b,z*a-x*c,x*b-y*a];
  const zero = [0,0,0];

  // Keep these camera offsets in deck coordinates, as in ShipStage.camera().
  function cameraPose(name, crane, lock, origin) {
    if (name === 'mount') return [add(origin,[.89,-.34,-.49]), add(origin,[-.04,-.045,.075]),46];
    const [x,y] = lock;
    if (name === 'follow') {
      const center = -14 + .13*x;
      return [[center+25,y+(crane === 'STS_11' ? 94 : -94),45],[center,y,26],76];
    }
    return [[72,y+91,87],[-10,y,26],57];
  }

  async function readAsset() {
    const response = await fetch('/static/smartport-ship-usd.bin', {credentials:'same-origin'});
    if (!response.ok) throw Error('无法读取岸桥 USD 网格');
    const stream = response.body.pipeThrough(new DecompressionStream('gzip'));
    const data = await new Response(stream).arrayBuffer();
    const decoder = new TextDecoder();
    if (decoder.decode(new Uint8Array(data,0,8)) !== 'STSUSD01') throw Error('岸桥网格版本不匹配');
    const size = new DataView(data).getUint32(8,true);
    const info = JSON.parse(decoder.decode(new Uint8Array(data,12,size)));
    return {info,vertices:new Uint8Array(data,12+size)};
  }

  const projection = `#version 300 es
    layout(location=0) in vec3 vertex;
    layout(location=1) in vec4 color;
    uniform vec3 shift, eye, forward, rightAxis, upAxis;
    uniform vec2 focus;
    uniform float nearPlane;
    out vec3 world;
    out vec3 paint;
    void main(){
      world=vertex+shift;
      paint=color.rgb;
      vec3 p=world-eye;
      float d=dot(p,forward);
      gl_Position=vec4(vec2(dot(p,rightAxis),dot(p,upAxis))*focus,
                       d*(1.+nearPlane/1000.)-2.*nearPlane,d);
      gl_PointSize=2.6;
    }`;

  const sunlight = `
    const vec3 sun=vec3(-.4319,-.5183,.7381);
    vec3 shadowCoord(vec3 p){
      vec3 v=p-vec3(-12.,101.,10.);
      return vec3(dot(v,vec3(.7682,-.6402,0.))/136.,
                  dot(v,vec3(.4725,.567,.6747))/143.,-dot(v,sun)/190.);
    }`;

  const material = `#version 300 es
    precision highp float;
    precision highp sampler2DShadow;
    in vec3 world;
    in vec3 paint;
    uniform vec3 eye;
    uniform sampler2DShadow depthMap;
    uniform int surface;
    out vec4 pixel;
    ${sunlight}
    float shade(vec3 p, float bias){
      vec3 uv=shadowCoord(p)*.5+.5;
      if(any(greaterThan(abs(uv.xy-.5),vec2(.499))))return 1.;
      uv.z-=bias;
      vec2 d=vec2(.45)/vec2(textureSize(depthMap,0));
      return .25*(texture(depthMap,uv+vec3(d,0.))+texture(depthMap,uv-vec3(d,0.))
                 +texture(depthMap,uv+vec3(-d.x,d.y,0.))+texture(depthMap,uv+vec3(d.x,-d.y,0.)));
    }
    float noise(vec2 p){
      vec2 a=floor(p),f=fract(p);
      f=f*f*(3.-2.*f);
      vec4 h=fract(sin(vec4(0.,1.,37.,38.)+dot(a,vec2(1.,37.)))*4375.853);
      return mix(mix(h.x,h.y,f.x),mix(h.z,h.w,f.x),f.y);
    }
    void main(){
      vec3 delta=eye-world;
      float dist=length(delta);
      vec3 view=delta/dist;
      vec3 n=normalize(cross(dFdx(world),dFdy(world)));
      if(dot(n,view)<0.) n=-n;
      float nl=max(0.,dot(n,sun));
      float lit=shade(world,.00035+.0009*(1.-nl));
      float hemi=.5+.5*n.z;
      vec3 sky=mix(vec3(.21,.24,.28),vec3(.49,.57,.65),hemi);
      vec3 base=paint;
      vec3 c;
      if(surface==1){
        // Estuary surface. A static normal field avoids swimming on pause.
        vec2 p=world.xy;
        float wave=noise(p*vec2(1.35,4.1))*.15+noise(p*vec2(.48,1.6))*.21+noise(p*.19)*.24;
        float fresnel=pow(1.-clamp(view.z+.12*(wave-.3),0.,1.),3.);
        c=mix(vec3(.034,.117,.147),vec3(.43,.61,.72),fresnel);
        c*= (.79+wave*.8)*(.6+.4*lit);
      }else{
        if(surface==2 && n.z>.9)base*=.93+.1*noise(world.xy*1.25);
        c=base*(sky+vec3(1.,.95,.85)*nl*lit*.91);
        c+=.045*lit*pow(max(0.,dot(normalize(view+sun),n)),25.);
      }
      c=mix(c,vec3(.60,.73,.84),smoothstep(100.,570.,dist)*.56);
      pixel=vec4(pow(max(c,vec3(0.)),vec3(.454545)),1.);
    }`;

  const shadowVertex = `#version 300 es
    layout(location=0) in vec3 vertex;
    uniform vec3 shift;
    ${sunlight}
    void main(){ gl_Position=vec4(shadowCoord(vertex+shift),1.); }`;

  function program(gl, vs, fs) {
    const id = gl.createProgram();
    for (const [type,src] of [[gl.VERTEX_SHADER,vs],[gl.FRAGMENT_SHADER,fs]]) {
      const shader=gl.createShader(type);
      gl.shaderSource(shader,src);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(shader));
      gl.attachShader(id,shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(id);
    if (!gl.getProgramParameter(id,gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(id));
    const uniforms={};
    for (let i=0;i<gl.getProgramParameter(id,gl.ACTIVE_UNIFORMS);i++) {
      const {name}=gl.getActiveUniform(id,i);
      uniforms[name]=gl.getUniformLocation(id,name);
    }
    return {id,...uniforms};
  }

  // Choose a few measured first hits in the centre and at both ±10° edges.
  // Never retain the last fan when sampling has stopped.
  function fan(frame) {
    const rows=[[],[],[]], slope=Math.tan(Math.PI/18);
    for (const p of frame.points) {
      const dy=p[1]-frame.origin[1], edge=(frame.origin[2]-p[2])*slope;
      if (Math.abs(dy)<.003) rows[0].push(p);
      else if (Math.abs(dy-edge)<.003) rows[1].push(p);
      else if (Math.abs(dy+edge)<.003) rows[2].push(p);
    }
    return rows.flatMap((points,r)=>{
      const n=Math.min(r?7:13,points.length);
      return Array.from({length:n},(_,i)=>points[Math.floor(i*(points.length-1)/Math.max(n-1,1))]);
    });
  }

  class ShipUsdView {
    constructor(canvas) {
      this.canvas=canvas;
      const gl=this.gl=canvas.getContext('webgl2',{alpha:false,antialias:true,powerPreference:'high-performance'});
      if (!gl) throw Error('WebGL 2 unavailable');
      this.main=program(gl,projection,material);
      this.shadow=program(gl,shadowVertex,'#version 300 es\nvoid main(){}');
      this.lines=program(gl,projection,`#version 300 es
        precision highp float;
        uniform vec4 lineColor;
        out vec4 pixel;
        void main(){ pixel=lineColor; }`);
      this.geometry=gl.createBuffer();
      this.dynamic=gl.createBuffer();
      this.samples=new Float32Array((700+54+8)*3);
      this.map=gl.createTexture();
      this.fbo=gl.createFramebuffer();
      const size=this.mapSize=Math.min(2048,gl.getParameter(gl.MAX_TEXTURE_SIZE));
      gl.bindTexture(gl.TEXTURE_2D,this.map);
      gl.texStorage2D(gl.TEXTURE_2D,1,gl.DEPTH_COMPONENT24,size,size);
      gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_COMPARE_MODE,gl.COMPARE_REF_TO_TEXTURE);
      gl.bindFramebuffer(gl.FRAMEBUFFER,this.fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.TEXTURE_2D,this.map,0);
      gl.drawBuffers([gl.NONE]);
      gl.readBuffer(gl.NONE);
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER)!==gl.FRAMEBUFFER_COMPLETE) throw Error('WebGL depth unavailable');
      gl.bindFramebuffer(gl.FRAMEBUFFER,null);
      gl.enable(gl.DEPTH_TEST);
      gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
      gl.clearColor(.76,.843,.92,1);
    }

    async load(run) {
      if (!this.info) {
        const {info,vertices}=await readAsset();
        const gl=this.gl;
        if (!gl) return;
        gl.bindBuffer(gl.ARRAY_BUFFER,this.geometry);
        gl.bufferData(gl.ARRAY_BUFFER,vertices,gl.STATIC_DRAW);
        if (gl.getError()!==gl.NO_ERROR) throw Error('WebGL mesh upload failed');
        this.info=info;
      }
      if (run.scene.vesselPath!==this.info.vessel || Math.abs(run.scene.deckWorldZ-this.info.deck)>.001) {
        throw Error('USD 场景与当前配载不匹配');
      }
      this.lastFrame=this.lastShadow=null;
    }

    render(run,index,fraction,camera) {
      const gl=this.gl, canvas=this.canvas;
      if (!this.info || !gl || gl.isContextLost()) throw Error('WebGL context lost');
      const w=canvas.clientWidth;
      if (!w) return;
      const width=Math.min(1920,Math.round(w*window.devicePixelRatio));
      const height=Math.round(width*9/16);
      if (canvas.width!==width || canvas.height!==height) {
        canvas.width=width;
        canvas.height=height;
      }

      const {scene,frames,settings}=run;
      const frame=frames[index], next=frames[index+1] || frame;
      const origin=mix(frame.origin,next.origin,fraction);
      const lock=mix(frame.spreader,next.spreader,fraction);
      const z=lock[2]+scene.deckWorldZ-scene.home.hoist;
      const trolley=sub(origin,this.info.origin);
      const head=add(trolley,[0,0,z]);
      const [eye,target,fov]=cameraPose(camera,scene.crane,lock,origin);
      const forward=unit(sub(target,eye)), right=unit(cross([0,0,1],forward));
      const up=cross(forward,right), focal=1/Math.tan(fov*Math.PI/360);
      const useCamera=p=>{
        gl.useProgram(p.id);
        gl.uniform3fv(p.eye,eye);
        gl.uniform3fv(p.forward,forward);
        gl.uniform3fv(p.upAxis,up);
        gl.uniform3fv(p.rightAxis,right);
        gl.uniform2f(p.focus,focal,focal*width/height);
        gl.uniform1f(p.nearPlane,camera==='mount' ? .012 : .5);
      };
      const draw=(p,name,offset=zero)=>{
        const [first,count]=this.info.groups[name];
        gl.uniform3fv(p.shift,offset);
        gl.drawArrays(gl.TRIANGLES,first,count);
      };
      const structures=p=>{
        draw(p,'ship');
        draw(p,'gantry',[0,trolley[1],0]);
        draw(p,'trolley',trolley);
        if (camera==='mount') draw(p,'sensor',trolley);
        draw(p,settings.locked?'locked':'head'+frame.feet,head);
        if (settings.locked) draw(p,'load',add(lock,[0,0,-1.2955]));
      };
      gl.bindBuffer(gl.ARRAY_BUFFER,this.geometry);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0,3,gl.FLOAT,false,16,0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1,4,gl.UNSIGNED_BYTE,true,16,12);

      // Rebuild shadows at sensor times, leaving the camera and rig free to
      // move at the display refresh rate.
      if (this.lastShadow!==frame) {
        gl.bindFramebuffer(gl.FRAMEBUFFER,this.fbo);
        gl.viewport(0,0,this.mapSize,this.mapSize);
        gl.clear(gl.DEPTH_BUFFER_BIT);
        gl.useProgram(this.shadow.id);
        structures(this.shadow);
        gl.bindFramebuffer(gl.FRAMEBUFFER,null);
        this.lastShadow=frame;
      }
      gl.viewport(0,0,width,height);
      gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      useCamera(this.main);
      gl.uniform1i(this.main.depthMap,0);
      gl.uniform1i(this.main.surface,0);
      structures(this.main);
      gl.uniform1i(this.main.surface,1);
      draw(this.main,'water');
      gl.uniform1i(this.main.surface,2);
      draw(this.main,'ground');

      // Depth-tested cables and laser beams share the actual USD camera.
      // Only the moving ends and ray origins are updated between samples.
      const data=this.samples;
      let i=0;
      for (const h of scene.hangers) {
        data.set(add(origin,h.top),i); i+=3;
        data.set(add(add(origin,h.bottom),[0,0,z]),i); i+=3;
      }
      const cables=i/3;
      if (frame!==this.lastFrame) {
        this.ends=frame.scanning ? fan(frame) : [];
        this.hitCount=0;
        if (frame.scanning) {
          const stride=Math.max(1,Math.ceil(frame.points.length/700));
          const offset=i+this.ends.length*6;
          for (let j=0;j<frame.points.length;j+=stride) {
            data.set(frame.points[j],offset+3*this.hitCount++);
          }
        }
        this.lastFrame=frame;
      }
      for (const end of this.ends) {
        data.set(origin,i); data.set(end,i+3); i+=6;
      }
      useCamera(this.lines);
      gl.uniform3fv(this.lines.shift,zero);
      gl.disableVertexAttribArray(1);
      gl.bindBuffer(gl.ARRAY_BUFFER,this.dynamic);
      gl.bufferData(gl.ARRAY_BUFFER,data,gl.STREAM_DRAW);
      gl.vertexAttribPointer(0,3,gl.FLOAT,false,0,0);
      gl.uniform4f(this.lines.lineColor,.095,.129,.153,1);
      gl.drawArrays(gl.LINES,0,cables);
      if (frame.scanning && this.ends.length) {
        gl.enable(gl.BLEND);
        gl.depthMask(false);
        gl.uniform4f(this.lines.lineColor,.075,.945,1,.72);
        gl.drawArrays(gl.LINES,cables,this.ends.length*2);
        gl.uniform4f(this.lines.lineColor,.3,1,1,.92);
        gl.drawArrays(gl.POINTS,i/3,this.hitCount);
        gl.depthMask(true);
        gl.disable(gl.BLEND);
      }
    }

    dispose() {
      const gl=this.gl;
      if (!gl) return;
      gl.deleteBuffer(this.geometry);
      gl.deleteBuffer(this.dynamic);
      gl.deleteFramebuffer(this.fbo);
      gl.deleteTexture(this.map);
      for (const p of [this.shadow,this.main,this.lines]) gl.deleteProgram(p.id);
      this.gl=this.lastFrame=this.lastShadow=null;
    }
  }

  window.ShipUsdView=ShipUsdView;
})();
