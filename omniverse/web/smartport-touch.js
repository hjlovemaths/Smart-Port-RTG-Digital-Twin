// Combine both pointer updates once per frame. The remaining finger of a
// pinch cannot start an orbit or tap until the whole gesture has ended.
export function touchPair(onChange) {
  const points=new Map();
  let paired=false, last=null, frame=null;
  function measure() {
    const [a,b]=points.values();
    return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,span:Math.max(12,Math.hypot(a.x-b.x,a.y-b.y))};
  }
  function flush() {
    frame=null;
    if(!last || points.size!==2) return;
    const now=measure();
    let dx=now.x-last.x, dy=now.y-last.y, scale=now.span/last.span;
    // Keep subpixel motion in the baseline until it is deliberate.
    if(Math.hypot(dx,dy)<1.5) dx=dy=0;
    else {last.x=now.x;last.y=now.y;}
    if(Math.abs(now.span-last.span)<1.5) scale=1;
    else last.span=now.span;
    if(dx || dy || scale!==1) onChange({dx,dy,scale,x:now.x,y:now.y});
  }
  function cancel() {
    if(frame!==null) cancelAnimationFrame(frame);
    frame=null;
  }
  return {
    down(e) {
      if(e.pointerType!=='touch') return false;
      points.set(e.pointerId,{x:e.clientX,y:e.clientY});
      if(points.size>=2) {
        paired=true;
        cancel();
        last=points.size===2?measure():null;
      }
      return paired;
    },
    move(e) {
      const p=points.get(e.pointerId);
      if(!p) return false;
      p.x=e.clientX;p.y=e.clientY;
      if(paired && points.size===2 && frame===null) frame=requestAnimationFrame(flush);
      return paired;
    },
    end(e) {
      if(!points.has(e.pointerId)) return false;
      const handled=paired;
      cancel();
      if(e.type==='pointerup') flush();
      points.delete(e.pointerId);
      last=points.size===2?measure():null;
      if(!points.size) paired=false;
      return handled;
    },
    reset() {
      cancel();points.clear();last=null;paired=false;
    }
  };
}
