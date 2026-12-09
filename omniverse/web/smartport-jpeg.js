// Independent driver picture when the installed NVIDIA SDK rejects a second WebRTC stream.
export function startJpegFrames(role, clientId, targetFps=10) {
  const picture=document.createElement('img');
  picture.setAttribute('aria-label','司机独立画面');
  picture.style.cssText='position:fixed;inset:0;margin:auto;width:100vw;height:100vh;object-fit:contain;background:#070d13;z-index:10010';
  document.body.append(picture);
  const period=1000/Math.max(1,Math.min(30,targetFps));
  const controller=new AbortController();
  let stopped=false,lastFrame=0,timer;
  async function poll(){
    if(stopped)return;
    const start=performance.now();
    let url,received=false;
    try{
      const response=await fetch(`/api/${role}/frame?client_id=${encodeURIComponent(clientId)}`,{cache:'no-store',signal:controller.signal});
      if(response.ok){
        const blob=await response.blob();
        if(stopped)return;
        url=URL.createObjectURL(blob);
        picture.src=url;
        await picture.decode();
        if(!stopped){lastFrame=performance.now();received=true;}
      }
    }catch(error){if(!stopped)console.warn('Driver picture:',error);}
    finally{if(url)URL.revokeObjectURL(url);}
    if(!stopped)timer=setTimeout(poll,received?Math.max(0,period-(performance.now()-start)):100);
  }
  void poll();
  return {
    ready:()=>!stopped&&lastFrame>0&&performance.now()-lastFrame<1200,
    close:()=>{stopped=true;clearTimeout(timer);controller.abort();picture.remove();}
  };
}
