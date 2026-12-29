// Offline checks against the same triangulated Waisi hull used by WebGL.
const assert=require('node:assert/strict');
const {test,before}=require('node:test');
const {readFileSync}=require('node:fs');
const {gunzipSync}=require('node:zlib');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const web=process.env.SMARTPORT_TEST_WEB_ROOT||path.resolve(__dirname,'../omniverse/web');
let buildManifest,vesselLayout;
before(async()=>{
  ({buildManifest}=await import(pathToFileURL(path.join(web,'smartport-hdt-ship-bays.js'))));
  ({vesselLayout}=await import(pathToFileURL(path.join(web,'smartport-hdt-ship-3d.js'))));
});

// Intersect a transverse line at (x,z) with the actual port and starboard
// triangles. This deliberately does not use the viewer's fitted sections.
const bin=gunzipSync(readFileSync(path.join(web,'smartport-hdt-hull.bin')));
const offset=12+bin.readUInt32LE(8);
const hull=JSON.parse(bin.toString('utf8',12,offset));
const [start,count]=hull.groups.Hull;
const xyz=i=>[0,4,8].map(k=>bin.readFloatLE(offset+i*16+k));
const slices=new Map();
for(let i=start;i<start+count;i+=3) {
  const a=xyz(i),b=xyz(i+1),c=xyz(i+2);
  const det=(b[0]-a[0])*(c[2]-a[2])-(b[2]-a[2])*(c[0]-a[0]);
  if(Math.abs(det)<1e-8) continue;
  const lo=Math.floor(Math.min(a[0],b[0],c[0])),hi=Math.floor(Math.max(a[0],b[0],c[0]));
  for(let j=lo;j<=hi;j++) {
    if(!slices.has(j)) slices.set(j,[]);
    slices.get(j).push({a,b,c,det});
  }
}
function clearance(x,z) {
  let left=0,right=0;
  for(const {a,b,c,det} of slices.get(Math.floor(x))||[]) {
    const u=((x-a[0])*(c[2]-a[2])-(z-a[2])*(c[0]-a[0]))/det;
    const v=((z-a[2])*(b[0]-a[0])-(x-a[0])*(b[2]-a[2]))/det;
    if(u< -1e-7||v< -1e-7||u+v>1.0000001) continue;
    const y=a[1]+(b[1]-a[1])*u+(c[1]-a[1])*v;
    left=Math.min(left,y);
    right=Math.max(right,y);
  }
  return Math.min(-left,right);
}

function checkCargo(layout) {
  for(let i=0;i<layout.visible.length;i++) {
    const {b,r,t}=layout.visible[i];
    const [x,y,z,l,,,w,h]=layout.vertices.subarray(8*i,8*i+8);
    assert.ok(l>0 && w>0 && h>0);
    const reach=(Math.abs(y)+w/2)*hull.beam/layout.beam;
    const below=t<80;
    if(below) assert.ok(z+h/2<0);
    else assert.ok(z-h/2>=0);
    for(const end of [x-l/2,x,x+l/2]) {
      const station=end*hull.length/layout.length;
      for(const depth of below?[(z-h/2)/layout.vertical,(z+h/2)/layout.vertical]:[-.2]) {
        const room=clearance(station,depth);
        assert.ok(reach<room,'slot '+[b,r,t]+' outside shell at '+[station,depth]+' · '+reach+' / '+room);
      }
    }
  }
}

test('hold and deck can have different centre rows and highest reported tiers',()=>{
  const info={shipLengthUsed:175,shipWidthUsed:27.4,vslHatchmaxtiers:6,vslDeckmaxrows:11};
  const limits=[5,7].flatMap(b=>Array.from({length:11},(_,r)=>[b,r,r===0?0:6,4]));
  const slots=[[5,0,86,20,'box'],[5,1,86,20,'box'],[5,1,2,20,'box'],[7,2,2,20,'box'],
    [6,1,4,40,'box'],[6,9,14,40,'box'],[6,10,14,40,'box']];
  const manifest=buildManifest({limits,slots,moves:[],geometry:{centers:{5:-55.035,6:-51.875,7:-48.715},
    centered:{5:true,7:true},spacing:27.4/11}});
  const all=vesselLayout(manifest,info,'all'),hold=vesselLayout(manifest,info,'hold');
  checkCargo(all);
  assert.equal(all.visible.length,7);
  assert.equal(hold.visible.length,5);
  assert.deepEqual(hold.vertices,all.vertices.slice(16));
  assert.equal(all.vertices[1],0);
  assert.ok(Math.abs(all.vertices[9]-2*hold.vertices[1])<.001);
  assert.equal(hold.vertices[1],-hold.vertices[9]);
  assert.equal(hold.vertices[1],hold.vertices[17]);
  assert.ok(hold.vertices[2]<hold.vertices[18] && hold.vertices[18]<hold.vertices[26]);
  assert.equal(hold.visible[4].t,14);
});

test('a sparse deck is seated by row and both ends without rewriting slot IDs',()=>{
  const limits=[5,7].flatMap(b=>[0,1,2].map(r=>[b,r,0,6]));
  const slots=[[6,1,82,40,'box'],[5,0,86,20,'box'],[7,0,86,20,'box'],[6,0,90,40,'box']];
  const manifest=buildManifest({limits,slots,moves:[]});
  const result=vesselLayout(manifest,{shipLengthUsed:175,shipWidthUsed:27.4,vslDeckmaxrows:11},'deck');
  const levels=new Map(result.visible.map((box,i)=>[box.b+'-'+box.t,result.vertices[i*8+2]]));
  assert.equal(levels.size,4);
  assert.equal(levels.get('5-86'),levels.get('6-82'));
  assert.equal(levels.get('7-86'),levels.get('6-82'));
  assert.ok(Math.abs(levels.get('6-90')-levels.get('5-86')-2.591)<.001);
});

test('narrow hull, 45-foot end slots, partial calibration and the bilge fit',()=>{
  const info={shipLengthUsed:105.6,shipWidthUsed:10,vslHatchmaxtiers:6,vslDeckmaxrows:6};
  const slots=[2,6,10,14,18,22].flatMap(b=>[1,2,3,4,5,6].flatMap(r=>
    [2,4,6,8,10,12,82].map(t=>[b,r,t,b===2||b===22?45:40,'box'])));
  const geometry={centers:{1:-19.128,2:-15.968,3:-12.808},spacing:2.44};
  const manifest=buildManifest({limits:[],slots,moves:[],geometry});
  assert.ok(manifest.estimated);
  const layout=vesselLayout(manifest,info,'all');
  checkCargo(layout);
  assert.equal(layout.visible.length,slots.length);
  const {vertices}=layout;
  for(let i=1;i<6;i++) {
    const a=vertices[(i-1)*7*8+1],b=vertices[i*7*8+1];
    assert.ok(Math.abs(a-b)>=vertices[6]-.0001);
  }
  let end=-Infinity;
  for(let i=0;i<slots.length;i+=42) {
    const [x,,,span]=vertices.slice(8*i);
    assert.ok(x-span/2>end);
    end=x+span/2;
  }
});
