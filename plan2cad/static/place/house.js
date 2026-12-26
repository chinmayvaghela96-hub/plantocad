'use strict';
// The example flat: walls that carry their openings along, its furniture, its stairs and its floor.
// Grown from the earlier study “Model”. All sizes in metres.
const {clamp,mix,dist,midpoint,axis,bounds,hit,Spring,Camera,fuzzy}=Geometry;
const D=window.DATA, results=D.junction_results.results, options=D.junction_input.options, findings=D.audit.findings;
const base=D.plan.model.elements.filter(e=>e.kind!=='way'), walls=base.filter(e=>e.kind==='wall');
const findBase=id=>base.find(e=>e.id===id);
const mm=v=>String(Math.round(v*1000)).replace('-','−').replace(/(\d)(?=(\d{3})+$)/g,'$1\u2009');
const pretty=s=>s.toLowerCase().replace('bed room','bedroom').replace(/^./,c=>c.toUpperCase());
const empty=()=>({moves:{},thick:{},width:{},height:{},sill:{}});
const wider=()=>({...empty(),moves:{W11:.5}});
const keyFor=e=>{if(e.kind!=='wall')return e.id;const b=findBase(e.id),k=axis(b);return walls.find(w=>axis(w)===k&&w.a[k]===b.a[k]).id};
function between(a,b,t){
  const out=empty();
  for(const field of Object.keys(out)){
    for(const id of new Set([...Object.keys(a[field]),...Object.keys(b[field])])){
      const v=initial(findBase(id),field);
      out[field][id]=mix(a[field][id]??v,b[field][id]??v,t);
    }
  }
  return out;
}
const glass=D.view3d.parts.find(p=>p.material==='glass').points;
const initial=(e,k)=>({moves:0,thick:e.thick,width:dist(e.a,e.b),height:e.kind==='wall'?D.view3d.parts[0].points[5]:glass[5]-(e.kind==='window'?glass[2]:0),sill:glass[2]})[k];
// A centre line and its two faces form a constraint. Adjacent faces share the same displacement.
function build(edit){
  const shifts=[[],[]];
  for(const w of walls){
    const id=keyFor(w),k=axis(w),d=edit.moves[id]||0,h=((edit.thick[id]??w.thick)-w.thick)/2;
    for(const side of [-1,0,1])shifts[k].push([w.a[k]+side*w.thick/2,d+side*h]);
  }
  const map=(n,i)=>n+(shifts[i].find(([v])=>Math.abs(v-n)<.0011)?.[1]||0);
  const warp=p=>p.map(map);
  const elements=base.map(e=>{
    const w=findBase(e.host)||e,id=keyFor(w),k=axis(e),j=1-k;
    const a=warp(e.a),b=warp(e.b),thick=edit.thick[id]??e.thick;
    const height=edit.height[e.id]??initial(e,'height'),sill=e.kind==='window'?(edit.sill[e.id]??initial(e,'sill')):0;
    if(e.host){
      const lo=map(w.a[j],j),hi=map(w.b[j],j),width=Math.min(hi-lo-.02,edit.width[e.id]??initial(e,'width'));
      a[j]=clamp(e.a[j],lo+.01,hi-width-.01);b[j]=a[j]+width;
    }
    return {...e,a,b,thick,height,sill,delta:edit.moves[id]||0};
  });
  const rooms=D.plan.rooms.map(r=>{
    const ring=r.ring.map(warp),[x,y,w,h]=bounds(ring);
    return {...r,ring,id:r.names[0],kind:'room',at:[x+w/2,y+h/2],area:w*h};
  });
  return {elements,rooms,warp,box:[...warp([0,0]),...warp([10.49,9.29])]};
}
function limits(e,k,m){
  if(k==='moves'){
    const j=axis(e),a=findBase(e.id).a[j],id=keyFor(e);
    let lo=-.8,hi=.8;
    const line=walls.filter(w=>axis(w)===j&&keyFor(w)===id),n=1-j;
    for(const wall of walls.filter(w=>axis(w)===j&&keyFor(w)!==id&&line.some(l=>w.a[n]<l.b[n]-.05&&w.b[n]>l.a[n]+.05))){
      const v=wall.a[j]+(m.moves[keyFor(wall)]||0)-a;
      if(v<0)lo=Math.max(lo,v+.46);else hi=Math.min(hi,v-.46);
    }
    return [Math.min(lo,0),Math.max(hi,0)];
  }
  if(k==='width'){
    const w=build(m).elements.find(w=>w.id===e.host),j=1-axis(w);
    return [.2,Math.min(3,w.b[j]-w.a[j]-.02)];
  }
  if(k==='height')return [.3,e.kind==='wall'?4:3-(e.kind==='window'?(m.sill[e.id]??.9):0)];
  if(k==='sill')return [0,3-(m.height[e.id]??1.2)];
  return [.06,.45];
}
const doorArcs=D.plan.items.filter(i=>i.kind==='arc');
function swing(e){
  const arc=doorArcs[+e.id.slice(1)-33],k=axis(e),j=1-k,start=Math.round(arc.a0/90)*Math.PI/2,end=start+Math.PI/2;
  const ang=Math.abs(k===0?Math.sin(start):Math.cos(start))<.5?start:end;
  const src=findBase(e.id),fromA=Math.abs((arc.c[j]-D.plan.model.origin[j])/D.plan.model.per-src.a[j])<.05;
  const p=(fromA?e.a:e.b).slice(),r=dist(e.a,e.b);
  p[k]+=Math.sign(k?Math.sin(ang):Math.cos(ang))*e.thick/2;
  return {p,q:[p[0]+Math.cos(ang)*r,p[1]+Math.sin(ang)*r],r,start,end};
}

// All surfaces, from the plan cut to the orbit, share one orthographic mesh.
const rgb=hex=>[0,2,4].map(i=>parseInt(hex.slice(i,i+2),16));
const tone=(c,t)=>c.map(v=>Math.min(255,v*t));
function scene(m,cut,furnished=true){
  const faces=[],casts=[],caps=[];
  let seed=8;
  const rand=()=>((seed=seed*16807%2147483647)/2147483647);
  function face(pts,col,light=1,texture=false){
    const base=tone(typeof col==='string'?rgb(col):col,light);
    faces.push({pts,col:base,texture});
  }
  function extrude(lo,hi,c,shadow=true){
    const b=typeof c==='string'?rgb(c):c;
    if(shadow&&hi[0][2]>.03)casts.push([...bounds(hi),hi[0][2]]);
    for(let i=0;i<lo.length;i++){
      const j=(i+1)%lo.length,dx=lo[j][0]-lo[i][0],dy=lo[j][1]-lo[i][1];
      const light=.755+(.13*dx-.19*dy)/(Math.hypot(dx,dy)||1);
      face([lo[i],lo[j],hi[j],hi[i]],b,light);
    }
    face(hi,b);
    if(hi[0][2]-lo[0][2]>.2)caps.push({pts:hi,lo:lo[0][2],hi:hi[0][2],col:b});
  }
  function box(x,y,w,h,z,top,c,r=0,shadow=true){
    top=Math.min(top,cut);
    if(z>=top||w<=0||h<=0)return;
    const poly=[];
    if(!r)poly.push([x,y],[x+w,y],[x+w,y+h],[x,y+h]);
    else{
      r=Math.min(w/2,h/2,r);
      for(let a=0;a<4;a++){
        const u=x+([0,3].includes(a)?w-r:r),v=y+(a<2?h-r:r);
        for(let b=0;b<=4;b++){
          const t=(a+b/4)*Math.PI/2;
          poly.push([u+r*Math.cos(t),v+r*Math.sin(t)]);
        }
      }
    }
    const layer=(z,pad=0)=>poly.map(([u,v])=>[u+(x+w/2-u)*pad/w,v+(y+h/2-v)*pad/h,z]);
    const bevel=Math.min(.032,r*.3,(top-z)/2);
    extrude(layer(z),layer(top-bevel),c,shadow);
    if(bevel)extrude(layer(top-bevel),layer(top,bevel*1.6),c,false);
  }
  function beam(a,b,w,z,h,c,shadow=true){
    const d=dist(a,b)||1,dx=(b[1]-a[1])*w/(2*d),dy=(a[0]-b[0])*w/(2*d);
    const layer=t=>[[a[0]+dx,a[1]+dy,t],[b[0]+dx,b[1]+dy,t],[b[0]-dx,b[1]-dy,t],[a[0]-dx,a[1]-dy,t]];
    if(h>z&&cut>z)extrude(layer(z),layer(Math.min(cut,h)),c,shadow);
  }
  const [x,y,X,Y]=m.box;
  box(x,y,X-x,Y-y,-.21,-.015,'a29a8d');
  box(x,y,X-x,Y-y,-.018,0,'c3b8a4');
  faces.at(-1).texture=true;
  const wall='fff9eb',oak='ae764a',metal='47433c';
  for(const e of m.elements.filter(e=>e.kind==='wall')){
    const k=axis(e),j=1-k,h=e.height,t=e.thick;
    const part=(l,r,z,H,col=wall,thick=t,off=0,shade=true)=>{
      const a=e.a.slice(),b=e.a.slice();a[j]=l;b[j]=r;a[k]+=off;b[k]+=off;
      if(r>l)beam(a,b,thick,z,H,col,shade);
    };
    let from=e.a[j];
    for(const o of m.elements.filter(o=>o.host===e.id)){
      const l=o.a[j],r=o.b[j],top=o.sill+o.height;
      part(from,l,0,h);part(l,r,top,h);
      if(o.kind==='window'){
        part(l,r,0,o.sill,'e5dcc9');
        part(l,r,o.sill,top,'82a6ad',.035,0,false);
        const n=Math.ceil((r-l)/.69);
        for(let i=0;i<=n;i++){
          const u=mix(l+.02,r-.02,i/n);
          part(u-.02,u+.02,o.sill,top,'494b45',.095);
        }
        for(const z of [o.sill,Math.min(cut,top)-.04])part(l,r,z,z+.04,'565b57',.09);
        part(l,r,o.sill-.03,o.sill+.015,'e4dfd0',t+.055);
        for(let i=0;i<n;i++){
          const a=mix(l,r,i/n),b=mix(l,r,(i+1)/n);
          part(a+.035,b-.035,o.sill+.02,Math.min(top,cut)-.05,i%2?'74929a':'90aab0',.044,0,false);
        }
      }else{
        part(l,l+.027,0,top,oak,t+.025);part(r-.027,r,0,top,oak,t+.025);
        const {p,q}=swing(o);
        beam(p,q,.053,0,top,'aa7045');
        const u=mix(p[0],q[0],.88),v=mix(p[1],q[1],.88);
        box(u-.05,v-.05,.1,.1,.97,1.03,'c09959',.04,false);
      }
      from=r;
    }
    part(from,e.b[j],0,h);
  }
  const room=id=>bounds(m.rooms.find(r=>r.id===id).ring);
  const [sx,sy,sw,sh]=room('STAIR');
  for(const tri of trianglesFor(D.view3d.parts.filter(p=>['rail','stair'].includes(p.material)),cut)){
    const {a,b,c,n,material}=tri;
    const pts=[a,b,c].map(([x,y,z])=>[sx+(x-7.86)*sw/2.4,sy+(y-.23)*sh/4.715,z]);
    face(pts,material==='rail'?'534c40':'d3c4af',.68+.32*Math.abs(n[2])+.1*n[1]);
  }
  for(let i=0;i<8;i++)for(const side of [0,1]){
    const z=(side?1.722:.172)+i*.1722;
    if(z+.01<cut)box(sx+side*.52*sw,sy+(1.15+(side?7-i:i)*.27)*sh/4.715,sw*.48,.019,z+.004,z+.012,'8a7863',0,false);
  }
  function plant(x,y,s,z=0){
    box(x-s*.43,y-s*.43,s*.86,s*.86,z,z+s*.87,'ad8060',s);
    box(x-s*.37,y-s*.37,s*.74,s*.74,z+s*.87,z+s*.9,'524133',s);
    const leaf=['57734b','788744','7d905b','455836','9a9d67','475f45'];
    for(let i=0;i<36;i++){
      const a=i*2.39,d=s*(.25+rand()*.87),h=z+s*(.94+rand()*1.18);
      const pt=(l,b,u)=>[x+d*l*Math.cos(a)-s*b*Math.sin(a),y+d*l*Math.sin(a)+s*b*Math.cos(a),Math.min(cut,u)];
      const p=pt(0,0,z+s*.8),q=pt(1,0,h),r=pt(.57,0,h+s*.19);
      const col=leaf[i%leaf.length];
      if(h>cut+.2)continue;
      for(const b of [-.19,.19])face([p,pt(.54,b,h),q,r],col,b>0?1:.76);
    }
  }
  if(furnished){
    // Loose furniture is illustrative. Keep it out of the measured room schedule.
    for(const side of [1,2]){
      const [x,y,w,h]=room('BED ROOM '+side),cx=x+(side===1?.456:.56)*w,cy=y+h;
      box(cx-1.24,cy-2.64,2.48,2.27,.003,.02,side===1?'c5ad90':'a5a69c',.04);
      box(cx-.9,cy-2.22,1.8,2.18,.05,.36,'885f43',.08);
      box(cx-.94,cy-.14,1.88,.13,.25,.94,'966944',.04);
      box(cx-.86,cy-2.2,1.72,2.04,.36,.54,'e7dfd1',.12);
      box(cx-.884,cy-2.24,1.768,1.47,.52,.64,'f8efe0',.09);
      box(cx-.89,cy-1.02,1.78,.24,.61,.685,'ded5c6',.055);
      box(cx-.9,cy-2.13,1.8,.54,.619,.68,side===1?'a57758':'78817a',.045);
      for(const dir of [-1,1]){
        box(cx+dir*.405-.373,cy-.714,.746,.478,.52,.7,'fff8ec',.14);
        const tx=cx+dir*1.22;
        box(tx-.23,cy-.58,.46,.45,.02,.49,'956844',.025);
        box(tx-.068,cy-.42,.136,.136,.49,.65,metal,.06);
        box(tx-.128,cy-.48,.256,.256,.65,.83,'f5e2bf',.14);
      }
      if(side===2)plant(x+w-.43,y+.48,.38);
      else plant(x+.4,y+.48,.32);
    }
    const [a,b,w,h]=room('LIVING ROOM');
    box(a+.37,b+.47,2.81,2.53,.002,.024,'c6bcaa',.04);
    for(let i=0;i<21;i++)box(a+.4,b+.52+i*.12,2.75,.009,.024,.026,'b4a895',0,false);
    box(a+.09,b+.49,.94,2.55,.06,.39,'aa9880',.1);
    box(a+.08,b+.48,.24,2.58,.3,.84,'ded3bc',.09);
    for(const off of [.49,2.83])box(a+.1,b+off,.95,.22,.32,.66,'d1c5af',.07);
    for(let i=0;i<3;i++){
      box(a+.32,b+.713+i*.7,.728,.683,.34,.51,'e4d8c2',.085);
      box(a+.29,b+.72+i*.7,.23,.67,.49,.8,i===1?'c8bca9':'dcd2bf',.1);
    }
    for(const off of [.79,2.37])box(a+.47,b+off,.32,.37,.48,.69,'a96e4c',.09);
    for(const [u,v,r] of [[1.83,1.47,.45],[2.19,2.06,.296]]){
      box(a+u-r*.72,b+v-r*.72,r*1.44,r*1.44,.03,r*.88,'65432d',r);
      box(a+u-r,b+v-r,r*2,r*2,r*.88,r*.88+.052,'996640',r);
    }
    box(a+1.64,b+1.37,.28,.2,.45,.48,'dfcfb6');plant(a+2.2,b+2.04,.115,.32);
    plant(a+.41,b+h-.29,.29);
    box(a+w-.43,b+.39,.39,2.25,.03,.48,'865e40',.04);
    box(a+w-.22,b+.69,.075,1.65,.48,1.32,'393632',.02);
    const [kx,ky,kw,kh]=room('KITCHEN');
    for(const [x,y,w,h] of [[kx,ky,kw,.58],[kx+kw-.58,ky+.58,.58,kh-.59]]){
      box(x,y,w,h,.04,.86,'ab825c');box(x-.012,y-.012,w+.024,h+.024,.86,.91,'ece6d8',.03);
    }
    box(kx+kw*.35,ky+.06,.61,.425,.91,.92,'817f74',.07);
    box(kx+kw*.35+.05,ky+.105,.51,.335,.92,.93,'b4b1a7',.04);
    box(kx+kw-.528,ky+1.45,.47,.72,.91,.94,'484641',.03);
    for(const y of [1.63,1.98])box(kx+kw-.42,ky+y-.12,.24,.24,.94,.95,'65615b',.12);
    plant(kx+kw-.25,ky+.26,.168,.91);
    for(const id of ['TOILET 1','TOILET 2']){
      const [x,y,w,h]=room(id);
      box(x+w-.46,y+h-.68,.4,.64,.01,.43,'f7f5ec',.19);
      box(x+w-.4,y+h-.6,.28,.36,.43,.445,'c2c2ba',.14);
      box(x+w-.47,y+h-.2,.42,.2,.43,.77,'f6f4ec',.05);
      box(x+w-.445,y+.15,.43,.56,.02,.82,'e6dfd2',.04);
      box(x+w-.39,y+.21,.33,.44,.82,.83,'bbb9ae',.12);
    }
  }
  return {faces,casts,caps};
}

function trianglesFor(parts,cut) {
  const mesh=[];
  for(const {material,points,triangles} of parts){
    if(!points.some((p,i)=>i%3===2 && p<cut))continue;
    const vertices=[];
    for(let i=0;i<points.length;i+=3)vertices.push([points[i],points[i+1],Math.min(points[i+2],cut)]);
    for(let i=0;i<triangles.length;i+=3){
      const [a,b,c]=triangles.slice(i,i+3).map(j=>vertices[j]);
      const u=b.map((p,k)=>p-a[k]),v=c.map((p,k)=>p-a[k]);
      let n=[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]];
      const len=Math.hypot(...n);
      if(len<1e-8)continue;
      n=n.map(x=>x/len);
      mesh.push({a,b,c,n,material});
    }
  }
  return mesh;
}

const wide=document.createElement('canvas');wide.width=wide.height=1024;
function floorMap(m,casts){
  const s=wide.width/12.8,c=wide.getContext('2d');
  let n=40;
  const random=()=>((n=n*16807%2147483647)/2147483647);
  c.setTransform(s,0,0,s,s,s);c.fillStyle='#c1a888';c.fillRect(-1,-1,13,13);
  for(let y=-1;y<11;y+=.166){
    for(let x=-3+random()*2;x<12;x+=2){
      const a=random();
      c.fillStyle='rgb('+(205+a*28)+','+(172+a*30)+','+(132+a*37)+')';
      c.fillRect(x,y,1.993,.158);
      for(let i=0;i<10;i++){
        c.fillStyle=i%2?'#fff9de24':'#55351e0e';c.fillRect(x+random(),y+random()*.15,random(),.01);
      }
    }
  }
  for(const r of m.rooms.filter(o=>/TOILET|KITCHEN|STAIR/.test(o.id))){
    const [x,y,w,h]=bounds(r.ring);c.save();c.beginPath();c.rect(x,y,w,h);c.clip();
    c.fillStyle='#b7ae9e';c.fillRect(x,y,w,h);
    for(let i=x;i<x+w;i+=.55)for(let j=y;j<y+h;j+=.55){
      c.fillStyle=random()>.5?'#ded6c8':'#e1dacc';c.fillRect(i,j,.54,.54);
    }
    c.restore();
  }
  // Two penumbras baked in object space. No shadow pass during orbit.
  c.setTransform(1,0,0,1,0,0);
  c.fillStyle='#332413';
  for(const [blur,dx,dy,alpha] of [[s*.19,.18,-.19,.25],[s*.0625,.036,-.04,.38]]){
    c.shadowBlur=blur;c.shadowColor='rgba(51,33,17,'+alpha+')';
    for(const [x,y,w,h,z] of casts){
      if(z<.05)continue;
      c.shadowOffsetX=2600+s*dx*z;c.shadowOffsetY=s*dy*z;
      c.fillRect(s*(1+x)-2600,s*(1+y),w*s,h*s);
    }
  }
  c.shadowBlur=c.shadowOffsetX=c.shadowOffsetY=0;
}
