'use strict';
const Geometry = (() => {
  const clamp = (v,a,b) => Math.max(a, Math.min(v,b));
  const mix = (a,b,t) => a+(b-a)*t;
  const dist = (a,b) => Math.hypot(a[0]-b[0],a[1]-b[1]);
  const midpoint = e => e.at || e.a.map((x,i)=>(x+e.b[i])/2);
  const axis = e => Math.abs(e.a[0]-e.b[0]) < .001 ? 0 : 1;
  function bounds(points) {
    const xs=points.map(p=>p[0]), ys=points.map(p=>p[1]);
    const x=Math.min(...xs), y=Math.min(...ys);
    return [x,y,Math.max(...xs)-x,Math.max(...ys)-y];
  }
  function contains([x,y],ring) {
    let inside=false;
    for(let i=0,j=ring.length-1;i<ring.length;j=i++) {
      const [a,b]=ring[i], [c,d]=ring[j];
      if((b>y)!=(d>y) && x<(c-a)*(y-b)/(d-b)+a) inside=!inside;
    }
    return inside;
  }
  function hit(p,elements,rooms,tol) {
    let best=null, score=Infinity;
    for (const e of elements) {
      const k=axis(e), l=1-k;
      const d=Math.hypot(Math.max(0,Math.abs(p[k]-e.a[k])-e.thick/2),
        Math.max(0,e.a[l]-p[l],p[l]-e.b[l]));
      const rank=d+(e.kind==='wall'?tol:0);
      if (d<=tol && rank<score) { best=e; score=rank; }
    }
    return best || rooms.find(r=>contains(p,r.ring)) || null;
  }
  class Spring {
    constructor(x=0,w=32){this.w=w;this.cut(x)}
    cut(x){this.x=this.target=x;this.v=0;return this}
    to(x){this.target=x;return this}
    step(dt,reduce=false,settle=true){
      if (this.x===this.target && !this.v) return false;
      const d=this.x-this.target, c=this.v+this.w*d, k=Math.exp(-this.w*dt);
      this.x=this.target+(d+c*dt)*k;
      this.v=(this.v-this.w*c*dt)*k;
      if(reduce || (settle && Math.abs(this.x-this.target)<.0001 && Math.abs(this.v)<.002)) this.cut(this.target);
      return true;
    }
  }
  // Pixel translation + linear scale keep the pivot fixed throughout a zoom.
  class Camera {
    x=new Spring(0,20); y=new Spring(0,20); s=new Spring(1,20);
    pixel([x,y]) {return [this.x.x+x*this.s.x,this.y.x-y*this.s.x]}
    world([x,y]) {return [(x-this.x.x)/this.s.x,(this.y.x-y)/this.s.x]}
    go(x,y,s,cut=false,w=20){
      [this.x,this.y,this.s].forEach((q,i)=>{q.w=w;q[cut?'cut':'to']([x,y,s][i])});
    }
    zoom([x,y],factor,min,max,cut=false){
      const s=clamp(this.s.target*factor,min,max), f=s/this.s.target;
      this.go(x+(this.x.target-x)*f,y+(this.y.target-y)*f,s,cut,34);
    }
    step(dt,reduce){
      const axes=[this.x,this.y,this.s];
      const moved=axes.map(q=>q.step(dt,reduce,false)).some(Boolean);
      if(moved&&axes.every(q=>Math.abs(q.x-q.target)<.001&&Math.abs(q.v)<.02))
        axes.forEach(q=>q.cut(q.target));
      return moved;
    }
  }
  function model(data,edit) {
    const changed=edit.kitchen?data.command.step.set:[];
    const elements=data.plan.model.elements.filter(e=>e.kind!=='way').map(original=>{
      const e=changed.find(t=>t.id===original.id)||original;
      const delta=edit.moves[e.host||e.id]||0, k=axis(e);
      const move=p=>p.map((x,j)=>j===k?x+delta:x);
      return {...e,a:move(e.a),b:move(e.b),delta};
    });
    const rooms=data.plan.rooms.map(r=>{
      const id=r.names[0];
      return {...(edit.kitchen && data.command.rooms.find(t=>t.names[0]===id)||r),id,kind:'room'};
    });
    return {rooms,elements};
  }
  function fuzzy(query,text){
    text=text.toLowerCase();query=query.trim().toLowerCase();
    if(!query)return 0;
    if(text.includes(query))return 1000-text.indexOf(query);
    let at=-1,score=0;
    for(const ch of query.replace(/\s/g,'')){
      const next=text.indexOf(ch,at+1);
      if(next<0)return -Infinity;
      score+=next===at+1?5:1;at=next;
    }
    return score;
  }
  return {clamp,mix,dist,midpoint,axis,bounds,contains,hit,Spring,Camera,model,fuzzy};
})();
if(typeof module!=='undefined') module.exports=Geometry;
