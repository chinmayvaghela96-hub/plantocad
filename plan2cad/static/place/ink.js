'use strict';
// The pen: everything that is drawn as a line or written as a word, laid over the world by the same camera.
const Ink=(()=>{
  const L=window.PLACE,P=World.P,cam=World.cam;
  const dark={text:'#f7f5ef',sub:'#c1bdb5',dim:'#aaa69f',line:'#ffffff40',wall:'#f4eddd',edge:'#f4eddd',paper:'#2b2926',halo:'#262421',amber:'#f0ab5c',red:'#ff8d6b',ok:'#a9c995',blue:'#9cc3cf',mark:'#e9e3d2'};
  const light={text:'#21201e',sub:'#43413d',dim:'#5c5953',line:'#00000038',wall:'#2b2926',edge:'#2b2926',paper:'#fbfaf5',halo:'#e4e2db',amber:'#a4530f',red:'#b2331a',ok:'#4a6f36',blue:'#2f6575',mark:'#8f8b80'};
  let k=dark,c=null,taken=[],spots=[];
  const step=(v,a,b)=>{const t=Math.max(0,Math.min(1,(v-a)/(b-a)));return t*t*(3-2*t)};
  const SANS='"Studio",system-ui,sans-serif',MONO='"Measure",ui-monospace,monospace';
  function path(pts,close){c.beginPath();pts.forEach((p,i)=>i?c.lineTo(p[0],p[1]):c.moveTo(p[0],p[1]));if(close)c.closePath()}
  const stroke=(pts,col,w=1,close,dash)=>{path(pts,close);c.strokeStyle=col;c.lineWidth=w;c.setLineDash(dash||[]);c.stroke();if(dash)c.setLineDash([])};
  const fill=(pts,col)=>{path(pts,true);c.fillStyle=col;c.fill()};
  function word(s,x,y,o={}){ // o: size, colour, turn, mono, weight, keep (even when it would cover another), halo
    const size=o.size||12;c.font=(o.weight||500)+' '+size+'px '+(o.mono?MONO:SANS);const w=c.measureText(s).width,turn=o.turn||0,C=Math.abs(Math.cos(turn)),N=Math.abs(Math.sin(turn)),hw=(w*C+size*N)/2+4,hh=(w*N+size*C)/2+2;
    const left=o.align==='left',cx=left?x+w/2:x,b=[cx-hw,y-hh,cx+hw,y+hh];
    if(b[2]<0||b[0]>World.W||b[3]<0||b[1]>World.H)return null;
    if(!o.keep&&taken.some(t=>b[0]<t[2]&&b[2]>t[0]&&b[1]<t[3]&&b[3]>t[1]))return null;
    taken.push(b);c.save();c.translate(cx,y);if(turn)c.rotate(turn);c.textAlign='center';c.textBaseline='middle';
    if(o.halo!==false){c.lineJoin='round';c.lineWidth=o.fat||3.5;c.strokeStyle=o.halo||k.halo;c.strokeText(s,0,.5)}
    c.fillStyle=o.colour||k.text;c.fillText(s,0,.5);c.restore();return b;
  }
  const upright=a=>{a=((a%Math.PI)+Math.PI)%Math.PI;return a>Math.PI/2-.02?a-Math.PI:a};
  const mm=v=>String(Math.round(v*1000)).replace('-','−').replace(/(\d)(?=(\d{3})+$)/g,'$1\u2009');

  function city(a,o){
    c.globalAlpha=a;const [x,y]=P(0,0);
    word('Panjrapole',x,y-22,{size:14,weight:600,colour:k.amber,keep:true});
    c.beginPath();c.arc(x,y,7,0,7);c.strokeStyle=k.amber;c.lineWidth=2;c.stroke();c.beginPath();c.arc(x,y,2.2,0,7);c.fillStyle=k.amber;c.fill();
    if(o.names)for(const [n,px,py,small] of L.city.places){if(small&&cam.s<.05)continue;const q=P(px,py);word(n,q[0],q[1],{size:small?11.5:13,colour:small?k.dim:k.sub})}
    c.globalAlpha=1;
  }
  function streets(a,o){
    c.globalAlpha=a;
    if(o.names){
      for(const [n,x,y,deg,w] of L.names){const p=P(x,y),q=P(x+Math.cos(deg*Math.PI/180),y+Math.sin(deg*Math.PI/180));word(n,p[0],p[1],{size:12,turn:upright(Math.atan2(q[1]-p[1],q[0]-p[0])),colour:k.sub})}
      if(cam.s>.6)for(const [n,x,y] of L.big){const p=P(x,y,o.rise*12);word(n,p[0],p[1],{size:11.5,colour:k.text})}
    }
    c.globalAlpha=1;
  }
  const bands=[[400,'amber',3.2],[800,'blue',2.2]];
  function reach(t){ // every street within a walk, measured along the streets
    if(t<=0)return;const r=L.reach,lim=t*800;c.lineCap='round';
    for(let b=1;b>=0;b--){const [to,col,w]=bands[b],from=b?bands[0][0]:0;c.beginPath();
      for(let i=0;i<r.length;i+=5){const d=r[i+4];if(d>lim||d<=from||d>to)continue;const p=P(r[i],r[i+1]),q=P(r[i+2],r[i+3]);c.moveTo(p[0],p[1]);c.lineTo(q[0],q[1])}
      c.strokeStyle=k[col];c.lineWidth=w;c.stroke()}
    c.lineCap='butt';
  }
  function junction(weights,a,o){
    const J=window.DATA.junction_layouts,s=cam.s;if(a<.02||s<1.2)return;const paint=dayNow?'#b9b4a6':'#e9e3d2';
    J.forEach((l,i)=>{const w=weights[i];if(w<.02)return;c.globalAlpha=a*w;
      for(const m of l.marks.lanes)stroke(m.map(p=>P(...p)),paint,Math.max(.6,s*.12),false,[2*s,2*s]);
      for(const m of l.marks.stops)stroke(m.map(p=>P(...p)),paint,Math.max(1,s*.36));
      for(const m of l.marks.zebra)fill(m.map(p=>P(...p)),paint);
      if(l.island&&i===0){const ring=[];for(let q=0;q<40;q++)ring.push(P(l.island*Math.cos(q*Math.PI/20),l.island*Math.sin(q*Math.PI/20)));fill(ring,dayNow?'#c3cda9':'#39452f');stroke(ring,paint,Math.max(1,s*.2),true)}
      if(s>2.6)for(const r of l.marks.arrows){const [ux,uy]=r.way,at=(f,g)=>P(r.at[0]+ux*f-uy*g,r.at[1]+uy*f+ux*g);
        for(const t of r.turns){const e=t==='left'?1:-1,q=t==='straight'?[[1,.38],[1.75,0],[1,-.38]]:[[-.38,.57*e],[0,1.18*e],[.38,.57*e]];stroke([at(-1.6,0),at(0,0),at(...q[1])],paint,s*.2);fill(q.map(p=>at(...p)),paint)}}
    });
    c.globalAlpha=1;
  }
  function queues(result,layout,a){ // the longest queue on each arm, drawn as long as it is
    if(a<.02)return;c.globalAlpha=a;
    result.arms.forEach((arm,i)=>{
      const stop=layout.marks.stops[i],mid=[(stop[0][0]+stop[1][0])/2,(stop[0][1]+stop[1][1])/2];
      let lane=null,best=1e9;for(const l of layout.marks.lanes){const d=Math.hypot(l[0][0]-mid[0],l[0][1]-mid[1]);if(d<best){best=d;lane=l}}
      if(!lane)return;const off=[mid[0]-lane[0][0],mid[1]-lane[0][1]],line=[mid];let left=arm.queue,at=lane[0];
      for(const p of lane.slice(1)){const d=Math.hypot(p[0]-at[0],p[1]-at[1]),f=Math.min(1,left/d);line.push([at[0]+(p[0]-at[0])*f+off[0],at[1]+(p[1]-at[1])*f+off[1]]);left-=d;at=p;if(left<=0)break}
      c.lineCap='round';const col=arm.queue>90?k.red:arm.queue>50?k.amber:k.ok;stroke(line.map(p=>P(...p)),col,5);c.lineCap='butt';
      const e=P(...line[Math.max(1,line.length>>1)]);word(arm.queue+' m',e[0]+26,e[1],{mono:true,size:12,colour:col,keep:true});
      const lab=P(...window.DATA.junction_layouts[0].labels[i]);word(arm.name,lab[0],lab[1]-16,{size:12,colour:k.sub});
    });c.globalAlpha=1;
  }
  // ---- the plot -----------------------------------------------------------------------------------
  const on=(x,y,z=0)=>P(...World.corner(L.plot,x,y),z);
  function dimension(a,b,off,text,o={}){ // a line with its size, between two places of the plot or the plan
    const f=o.at||on,p=f(a[0]+off[0],a[1]+off[1],o.z),q=f(b[0]+off[0],b[1]+off[1],o.z),d=Math.hypot(q[0]-p[0],q[1]-p[1]);if(d<(o.least??30))return null;
    const col=o.colour||k.dim,ux=(q[0]-p[0])/d,uy=(q[1]-p[1])/d;
    stroke([p,q],col,o.wide||1);for(const e of [p,q]){stroke([[e[0]-uy*4,e[1]+ux*4],[e[0]+uy*4,e[1]-ux*4]],col,1);stroke([[e[0]-(ux-uy)*4,e[1]-(uy+ux)*4],[e[0]+(ux-uy)*4,e[1]+(uy+ux)*4]],col,1.5)}
    if(off[0]||off[1])for(const [m,e] of [[a,p],[b,q]]){const g=f(m[0]+off[0]*.12,m[1]+off[1]*.12,o.z);stroke([g,e],k.line,1)}
    return word(text,(p[0]+q[0])/2,(p[1]+q[1])/2,{mono:true,size:o.size||12,turn:upright(Math.atan2(uy,ux)),colour:o.text||o.colour||k.text,keep:o.keep,weight:o.weight});
  }
  function plot(a,o){
    if(a<.02)return;c.globalAlpha=a;const w=L.plot.w/2,h=L.plot.h/2,m=o.margins,b=o.house;
    if(o.sheet>.01){c.globalAlpha=a*o.sheet;stroke([on(-w,-h),on(w,-h),on(w,h),on(-w,h)],k.text,1.6,true);c.globalAlpha=a}
    if(o.rules){
      if(o.sheet>.01)stroke([on(-w+m.side,-h+m.rear),on(w-m.side,-h+m.rear),on(w-m.side,h-m.front),on(-w+m.side,h-m.front)],k.amber,1.2,true,[7,5]);
      const x=b.x+b.w*.32,y=b.y+b.h*.5,gaps=[[[x,b.y+b.h],[x,h],h-b.y-b.h,m.front],[[x,-h],[x,b.y],b.y+h,m.rear],[[-w,y],[b.x,y],b.x+w,m.side],[[b.x+b.w,y],[w,y],w-b.x-b.w,m.side]];
      const away=p=>{const q=World.corner(L.plot,...p);return (q[0]-cam.x)*Math.sin(cam.az)+(q[1]-cam.y)*Math.cos(cam.az)},mid=away([b.x+b.w/2,b.y+b.h/2]);
      for(const [p,q,has,need] of gaps){if(o.sheet<.3&&away([(p[0]+q[0])/2,(p[1]+q[1])/2])>mid)continue;const bad=has<need-.0005;dimension(p,q,[0,0],mm(has),{colour:bad?k.red:k.ok,least:16,keep:true,wide:1.4})}
    }
    dimension([-w,-h],[w,-h],[0,-1.3],mm(2*w));dimension([-w,-h],[-w,h],[-1.3,0],mm(2*h));
    const r=on(0,h+2.4),r2=on(1,h+2.4);if(!o.far&&(o.sheet>.3||World.cam.t<.05))word(o.road+' m road',r[0],r[1],{size:13,colour:k.sub,turn:upright(Math.atan2(r2[1]-r[1],r2[0]-r[0]))});
    if(o.sheet>.02){const q=[on(b.x,b.y),on(b.x+b.w,b.y),on(b.x+b.w,b.y+b.h),on(b.x,b.y+b.h)];if(o.held)stroke(q,k.amber,2,true)}
    c.globalAlpha=1;
  }
  // ---- the plan -----------------------------------------------------------------------------------
  const corners=e=>{const i=Geometry.axis(e),t=e.thick/2,q=[e.a,e.b,e.b,e.a].map(p=>p.slice());q[0][i]-=t;q[1][i]-=t;q[2][i]+=t;q[3][i]+=t;return q};
  function plan(M,o){ // o: sheet (how much it is a drawing), z, names, dims, furniture, sel, hover, was, words, stair, gap
    const b=o.house,z=o.z,at=(x,y,h=0)=>on(b.x+x,b.y+y,z+h),s=cam.s,A=o.sheet,big=step(s,9,20);
    const [x0,y0,x1,y1]=[0,0,M.box[2],M.box[3]];
    if(A>.01){
      c.globalAlpha=A;fill([at(x0,y0),at(x1,y0),at(x1,y1),at(x0,y1)],k.paper);
      if(o.shade)for(const [id,col] of o.shade){const r=M.rooms.find(r=>r.id===id);if(r){c.globalAlpha=A*.2;fill(r.ring.map(p=>at(...p)),k[col]);c.globalAlpha=A}}
      if(o.sel?.kind==='room'){c.globalAlpha=A*.16;fill(o.sel.ring.map(p=>at(...p)),k.amber);c.globalAlpha=A}
      const fine=Math.min(1.4,Math.max(.6,s*.018));
      if(o.furniture&&big>.05){c.globalAlpha=A*big*.8;furniture(M,at,fine);c.globalAlpha=A}
      stairs(M,at,o.stair,fine);
      const walls=M.elements.filter(e=>e.kind==='wall');
      const edge=Math.max(1,s*.02);
      for(const e of walls)stroke(corners(e).map(p=>at(...p)),k.edge,edge*1.5,true);
      for(const e of walls)fill(corners(e).map(p=>at(...p)),k.wall);
      if(o.gap){const q=[[.23,.21],[.26,.21],[.26,.252],[.23,.252]].map(p=>at(...p));fill(q,k.paper)}
      for(const e of M.elements)if(e.kind!=='wall'){
        const q=corners(e).map(p=>at(...p));fill(q,k.paper);
        if(e.kind==='window'){stroke([q[0],q[1]],k.edge,fine);stroke([q[2],q[3]],k.edge,fine);stroke([[(q[0][0]+q[3][0])/2,(q[0][1]+q[3][1])/2],[(q[1][0]+q[2][0])/2,(q[1][1]+q[2][1])/2]],k.blue,fine*1.5);stroke([q[0],q[3]],k.edge,fine);stroke([q[1],q[2]],k.edge,fine)}
        else{const w=swing(e),arc=[];for(let i=0;i<=14;i++){const t=w.start+(w.end-w.start)*i/14;arc.push(at(w.p[0]+Math.cos(t)*w.r,w.p[1]+Math.sin(t)*w.r))}stroke(arc,k.dim,fine);stroke([at(...w.p),at(...w.q)],k.edge,fine*2.2)}
      }
    }
    c.globalAlpha=1;
    if(o.was){ // where things stood before the change
      for(const e of o.was.elements)if(e.kind==='wall'){const n=M.elements.find(t=>t.id===e.id);if(!n||Math.abs(n.a[0]-e.a[0])+Math.abs(n.a[1]-e.a[1])<.002||Geometry.axis(e)!==Geometry.axis(n))continue;const i=Geometry.axis(e);if(Math.abs(n.a[i]-e.a[i])<.002)continue;
        stroke(corners(e).map(p=>at(...p,o.rise*o.top)),k.red,1.3,true,[5,4]);const q=corners(n).map(p=>at(...p,o.rise*o.top));c.globalAlpha=.55;fill(q,k.amber);c.globalAlpha=1;stroke(q,k.amber,1.6,true)}
    }
    const top=o.rise*o.top;
    for(const [e,w,a] of [[o.hover,1.2,.7],[o.sel,2,1]])if(e){c.globalAlpha=a;
      const q=(e.kind==='room'?e.ring:corners(e)).map(p=>at(...p,top));stroke(q,k.amber,w,true);
      if(e.kind==='wall'&&w>1.5){const m=Geometry.midpoint(e),i=Geometry.axis(e);for(const d of [-1,1]){const g=m.slice(),h=m.slice();g[i]+=d*(e.thick/2+9/s);h[i]+=d*(e.thick/2+17/s);const [p,r]=[at(...g,top),at(...h,top)],n=Math.atan2(r[1]-p[1],r[0]-p[0]);fill([r,[p[0]-Math.sin(n)*4,p[1]+Math.cos(n)*4],[p[0]+Math.sin(n)*4,p[1]-Math.cos(n)*4]],k.amber)}}
      c.globalAlpha=1}
    if(o.names&&big>.05){
      for(const r of M.rooms){if(o.only&&r.id!==o.only)continue;const q=at(...r.at,.02),wide=Geometry.bounds(r.ring)[2]*s;c.globalAlpha=big*(o.rise>.5?.95:1);const n=o.words[r.id]||pretty(r.id),ink=o.rise>.4?'#2b2926':k.text,ha=o.rise>.4?'#f3ead9':k.paper;
        if(wide<c.measureText(n).width*.8)continue;
        const y=r.id==='STAIR'?-1.9*s*0:0;word(n,q[0],q[1]-(s>30?8:0)+y,{size:Math.min(15,Math.max(11,s*.24)),weight:600,colour:ink,halo:ha,fat:7,keep:true});
        if(s>30)word(r.area.toFixed(2)+' m²',q[0],q[1]+10,{size:11.5,mono:true,colour:o.rise>.4?'#5a5348':k.sub,halo:ha,fat:7,keep:true})}
      c.globalAlpha=1;
    }
    if(o.dims&&s>16){
      c.globalAlpha=step(s,16,26);const g=id=>Geometry.bounds(M.rooms.find(r=>r.id===id).ring),put=(id,i,a,b,off,wrong)=>{const box=dimension(a,b,off,wrong||mm(b[i]-a[i]),{at:(x,y)=>at(x,y),text:wrong?k.red:undefined,least:26});if(box)spots.push({box,room:id,axis:i,value:b[i]-a[i],wrong:!!wrong})};
      for(const [id,side] of [['LIVING ROOM',0],['KITCHEN',0],['STAIR',0],['BED ROOM 1',1],['TOILET 2',1],['BED ROOM 2',1]]){const [x,y,w]=g(id),Y=side?y1:y0;put(id,0,[x,Y],[x+w,Y],[0,side?.62:-.62],id==='BED ROOM 1'&&o.wrong)}
      for(const id of ['LIVING ROOM','BED ROOM 1']){const [,y,,h]=g(id);put(id,1,[x0,y],[x0,y+h],[-.62,0])}
      for(const id of ['STAIR','BED ROOM 2']){const [,y,,h]=g(id);put(id,1,[x1,y],[x1,y+h],[.62,0])}
      dimension([x0,y0],[x1,y0],[0,-1.2],mm(x1),{at});dimension([x0,y0],[x0,y1],[-1.2,0],mm(y1),{at});c.globalAlpha=1;
    }
  }
  function stairs(M,at,uneven,w){
    const [x,y,W,H]=Geometry.bounds(M.rooms.find(r=>r.id==='STAIR').ring),f=H/4.715;
    for(const d of [0,1])for(let i=0;i<9;i++){const Y=y+(1.15+i*.27+(uneven&&d===0&&i===8?.04:0))*f,X=x+d*.52*W;stroke([at(X,Y),at(X+W*.48,Y)],uneven&&d===0&&i>=7?k.red:k.dim,w)}
    stroke([at(x+W*.48,y+1.15*f),at(x+W*.48,y+3.31*f)],k.dim,w);stroke([at(x+W*.52,y+1.15*f),at(x+W*.52,y+3.31*f)],k.dim,w);
    const u=[at(x+W*.24,y+1*f),at(x+W*.24,y+3.7*f),at(x+W*.76,y+3.7*f),at(x+W*.76,y+1.35*f)];stroke(u,k.dim,w);const e=u[3],q=u[2],n=Math.atan2(e[1]-q[1],e[0]-q[0]);fill([e,[e[0]-Math.cos(n-.4)*8,e[1]-Math.sin(n-.4)*8],[e[0]-Math.cos(n+.4)*8,e[1]-Math.sin(n+.4)*8]],k.dim);
  }
  function furniture(M,at,w){
    const g=id=>Geometry.bounds(M.rooms.find(r=>r.id===id).ring),box=(x,y,W,H)=>stroke([at(x,y),at(x+W,y),at(x+W,y+H),at(x,y+H)],k.dim,w,true),ring=(x,y,r)=>{const q=[];for(let i=0;i<20;i++)q.push(at(x+r*Math.cos(i*Math.PI/10),y+r*Math.sin(i*Math.PI/10)));stroke(q,k.dim,w,true)};
    for(const n of [1,2]){const [x,y,W,H]=g('BED ROOM '+n),cx=x+(n===1?.456:.56)*W,cy=y+H;box(cx-.9,cy-2.2,1.8,2.1);box(cx-.9,cy-2.2,1.8,1.35);for(const d of [-1,1]){box(cx+d*.42-.34,cy-.68,.68,.42);box(cx+d*1.22-.23,cy-.58,.46,.45)}}
    const [a,b,W,H]=g('LIVING ROOM');box(a+.09,b+.49,.94,2.55);for(let i=0;i<3;i++)box(a+.32,b+.71+i*.7,.7,.68);ring(a+1.83,b+1.47,.45);ring(a+2.19,b+2.06,.3);box(a+W-.43,b+.39,.39,2.25);
    const [x,y,w2,h2]=g('KITCHEN');stroke([at(x,y+.58),at(x+w2-.58,y+.58),at(x+w2-.58,y+h2)],k.dim,w);box(x+w2*.35,y+.06,.61,.425);ring(x+w2-.3,y+1.75,.12);ring(x+w2-.3,y+2.1,.12);
    for(const id of ['TOILET 1','TOILET 2']){const [x,y,w,h]=g(id);box(x+w-.46,y+h-.2,.4,.18);ring(x+w-.26,y+h-.42,.2);box(x+w-.45,y+.15,.43,.56);ring(x+w-.23,y+.43,.14)}
  }
  function pins(list,sel){ // open points, where they are
    for(const f of list){const [x,y]=on(...f.at,f.z);if(x<-20||y<-20||x>World.W+20||y>World.H+20)continue;const me=sel===f.id,col=f.level==='high'?k.red:k.amber,r=me?13:10;
      c.beginPath();c.arc(x,y,r,0,7);c.fillStyle=me?col:k.halo;c.fill();c.strokeStyle=col;c.lineWidth=1.8;c.stroke();word(String(f.no),x,y,{mono:true,size:11.5,weight:600,halo:false,colour:me?k.halo:col,keep:true});spots.push({box:[x-22,y-22,x+22,y+22],point:f.id})}
  }
  function tape(list){ for(const t of list){const [p,q]=t.pts.map(p=>P(...p,t.z||0)),d=Math.hypot(t.pts[1][0]-t.pts[0][0],t.pts[1][1]-t.pts[0][1]);stroke([p,q],k.amber,1.8);for(const e of [p,q]){c.beginPath();c.arc(e[0],e[1],3,0,7);c.fillStyle=k.amber;c.fill()}word(d>=1000?(d/1000).toFixed(2)+' km':d>=30?d.toFixed(1)+' m':mm(d)+' mm',(p[0]+q[0])/2,(p[1]+q[1])/2-13,{mono:true,size:13,weight:600,colour:k.amber,keep:true})}}
  function guides(list){for(const [p,q] of list){stroke([p,q],k.amber,1,false,[2,4])}}
  let dayNow=false;
  function begin(ctx,dpr,day){c=ctx;dayNow=day;k=day?light:dark;c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,World.W,World.H);taken=[];spots=[];c.globalAlpha=1;c.lineJoin='round'}
  return {begin,city,streets,reach,junction,queues,plot,plan,pins,tape,guides,dimension,word,stroke,fill,on,step,mm,corners,get spots(){return spots},get k(){return k}};
})();
