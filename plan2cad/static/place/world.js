'use strict';
// One place, from the city to a room, seen by one camera. A plan is this place seen from straight above
// without perspective; 3D is the same place with the camera leaned over. Nothing is ever swapped.
const World=(()=>{
  const PROJECT=`
    uniform vec4 V,T,O; uniform vec3 C; uniform vec2 K; uniform float Z;
    vec4 project(vec3 p){
      vec2 q=vec2(p.x*O.x-p.y*O.y,p.x*O.y+p.y*O.x)+O.zw; float z=p.z+Z-C.z;
      float u=q.x*T.x-q.y*T.y,v=q.x*T.y+q.y*T.x,d=v*T.w-z*T.z,w=1.+K.x*d;
      return vec4(V.x*u+V.z*w,V.y*(v*T.z+z*T.w)+V.w*w,K.y*d,w);
    }`;
  const GRAIN='float grain(){return fract(52.982*fract(dot(gl_FragCoord.xy,vec2(.06711,.00584))));}';
  const FOCUS='uniform vec4 room; uniform vec3 desk; uniform float focus; varying vec2 at; vec3 lit(vec3 q){vec2 d=max(max(room.xy-at,at-room.zw),0.);return mix(q,desk,focus*smoothstep(.02,.55,max(d.x,d.y)));}';
  const SHADERS={
    // Land, water, roads: triangles that lie flat, far edges melting into the table.
    flat:[`attribute vec2 p; uniform float fade,far; varying float a;
      void main(){a=fade*(1.-smoothstep(far*.72,far,length(p)));gl_Position=project(vec3(p,0.));}`,
      `uniform vec3 color,desk; varying float a; void main(){gl_FragColor=vec4(color,1.)*a;}`],
    line:[`attribute vec2 p,n; uniform float fade,far,wide,near; varying float a;
      void main(){a=fade*(1.-smoothstep(far*.72,far,length(p)))*(near>0.?smoothstep(near*.8,near,length(p)):1.);gl_Position=project(vec3(p+n*wide,0.));}`,
      `uniform vec3 color; varying float a; void main(){gl_FragColor=vec4(color,1.)*a;}`],
    // Buildings: they rise out of the plan as one comes nearer, and their shadows with them.
    mass:[`attribute vec3 p,n; attribute vec2 k; uniform float rise,far,ghost,shade; uniform vec2 sun; uniform vec3 light; uniform vec3 use[4]; uniform float mark,tint;
      varying vec3 c; varying float a;
      void main(){float z=p.z*rise; a=ghost*(1.-smoothstep(far*.72,far,length(p.xy)));
        if(shade>0.){gl_Position=project(vec3(p.xy+sun*z,0.));c=vec3(0.);return;}
        vec3 tone=k.x<.5?use[0]:k.x<1.5?use[1]:k.x<2.5?use[2]:use[3];
        c=mix(light,tone,tint)*(.72+.28*n.z+.13*n.x-.1*n.y); if(abs(k.y-mark)<.5)c=mix(c,vec3(1.,.83,.55),.75);
        gl_Position=project(vec3(p.xy,z));}`,
      `uniform float shade,dark; uniform vec3 desk; varying vec3 c; varying float a; void main(){if(a<.01)discard; gl_FragColor=shade>0.?vec4(0.,0.,0.,dark*a):vec4(mix(desk,c,a),1.);}`],
    // The flat: every surface of it; what lies above the cut is left away.
    home:[`attribute vec3 p; attribute vec4 k; varying vec3 c; varying vec2 uv,at; varying float z,wood; uniform float dim;
      void main(){at=p.xy;c=k.rgb/255.*dim;wood=k.a;uv=(p.xy+1.)/12.8;z=p.z;gl_Position=project(p);}`,
      `uniform sampler2D board; uniform float cut,seen,dim; varying vec3 c; varying vec2 uv; varying float z,wood; ${GRAIN} ${FOCUS}
      void main(){float g=grain(); if(z>cut||g>seen)discard; vec3 q=wood>.5?texture2D(board,uv).rgb*dim:c; gl_FragColor=vec4(lit(q)+(g-.5)*.016,1.);}`],
    caps:[`attribute vec4 p; attribute vec3 k; uniform float cut,dim; varying vec3 c; varying vec2 at;
      void main(){at=p.xy;c=k/255.*dim;gl_Position=p.z<cut&&p.w>cut?project(vec3(p.xy,cut)):vec4(9.,9.,9.,1.);}`,
      `uniform float seen; varying vec3 c; ${GRAIN} ${FOCUS} void main(){if(grain()>seen)discard;gl_FragColor=vec4(lit(c),1.);}`],
    body:[`attribute vec3 p,n; uniform vec3 grow; varying float l; void main(){l=.8+.2*n.z+.09*n.x-.07*n.y;gl_Position=project(p*grow);}`,`uniform vec4 color; varying float l; void main(){gl_FragColor=vec4(color.rgb*l,1.)*color.a;}`],
  };
  let gl=null,canvas=null,prog={},box={},W=1,H=1,dpr=1,wood=null;
  const cam={x:0,y:0,z:0,s:.05,az:0,t:0,ox:0,oy:0}; // s: points of the screen in one metre; ox, oy: how far the middle is shifted
  const night={desk:[.225,.216,.204],road:[.142,.137,.13],main:[.115,.111,.105],walk:[.27,.255,.235],mass:[.6,.57,.515],water:[.165,.235,.255],green:[.225,.27,.2],home:[.31,.275,.235],shop:[.34,.24,.2],learn:[.235,.27,.31],city:[.74,.69,.6],faint:[.42,.4,.36],use:[[.72,.6,.44],[.47,.58,.68],[.75,.45,.34],[.56,.54,.5]],dark:.42};
  const day={desk:[.875,.868,.845],road:[.985,.98,.965],main:[1,.995,.98],walk:[.92,.912,.885],mass:[.95,.937,.905],water:[.66,.76,.785],green:[.765,.805,.665],home:[.87,.835,.77],shop:[.885,.785,.73],learn:[.775,.815,.855],city:[.36,.335,.3],faint:[.63,.61,.57],use:[[.87,.73,.53],[.56,.69,.8],[.86,.55,.43],[.8,.785,.75]],dark:.2};
  let look=night;

  function view(){ // what both the shader and the pen need
    const F=Math.cos(cam.t),G=Math.sin(cam.t),A=Math.cos(cam.az),B=Math.sin(cam.az),reach=H/cam.s,k=1/(2.4*reach);
    return {F,G,A,B,k:k*G,c:Math.max(k*G*.5,1/(7*reach+300))};
  }
  let now=view();
  function P(x,y,z=0){ // a place in metres to points of the screen
    const dx=x-cam.x,dy=y-cam.y,h=z-cam.z,{A,B,F,G,k}=now,u=dx*A-dy*B,v=dx*B+dy*A,w=1+k*(v*G-h*F);
    return [W/2+cam.ox+cam.s*u/w,H/2+cam.oy-cam.s*(v*F+h*G)/w,w];
  }
  function ground(px,py,z=0){ // and back, onto a level
    const {A,B,F,G,k}=now,a=(px-W/2-cam.ox)/cam.s,b=(H/2+cam.oy-py)/cam.s,h=z-cam.z;
    const v=(b*(1-k*h*F)-h*G)/(F-b*k*G),w=1+k*(v*G-h*F),u=a*w;
    return [cam.x+u*A+v*B,cam.y-u*B+v*A];
  }
  function program([vs,fs]){
    const p=gl.createProgram();
    for(const [type,src] of [[gl.VERTEX_SHADER,'precision highp float;'+PROJECT+vs],[gl.FRAGMENT_SHADER,'precision highp float;'+fs]]){
      const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);
      if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s)+src);gl.attachShader(p,s);
    }
    gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p)+vs);const u={},a={};
    for(let i=0;i<gl.getProgramParameter(p,gl.ACTIVE_UNIFORMS);i++){const n=gl.getActiveUniform(p,i).name;u[n.replace('[0]','')]=gl.getUniformLocation(p,n)}
    for(let i=0;i<gl.getProgramParameter(p,gl.ACTIVE_ATTRIBUTES);i++){const n=gl.getActiveAttrib(p,i).name;a[n]=gl.getAttribLocation(p,n)}
    return {p,u,a};
  }
  function put(name,data,size,changing){const b=box[name]||={b:gl.createBuffer()};b.n=data.length/size;b.size=size;gl.bindBuffer(gl.ARRAY_BUFFER,b.b);gl.bufferData(gl.ARRAY_BUFFER,data,changing?gl.DYNAMIC_DRAW:gl.STATIC_DRAW)}
  let using=null,open=new Set();
  function use(name,o){
    using=prog[name];gl.useProgram(using.p);const u=using.u,{A,B,F,G,k,c}=now;
    gl.uniform4f(u.V,2*cam.s/W,2*cam.s/H,2*cam.ox/W,-2*cam.oy/H);gl.uniform4f(u.T,A,B,F,G);gl.uniform3f(u.C,0,0,cam.z);gl.uniform2f(u.K,k,c);
    seat(o);gl.uniform1f(u.Z,0);
  }
  const seat=(o)=>gl.uniform4f(using.u.O,o?Math.cos(o.turn):1,o?Math.sin(o.turn):0,(o?o.at[0]:0)-cam.x,(o?o.at[1]:0)-cam.y);
  function draw(name,parts){ // parts: attribute, numbers in it, where it starts
    const b=box[name];if(!b||!b.n)return;gl.bindBuffer(gl.ARRAY_BUFFER,b.b);const want=new Set();
    for(const [a,n,o] of parts){const at=using.a[a];if(at===undefined||at<0)continue;want.add(at);if(!open.has(at))gl.enableVertexAttribArray(at);gl.vertexAttribPointer(at,n,gl.FLOAT,false,b.size*4,o*4)}
    for(const at of open)if(!want.has(at))gl.disableVertexAttribArray(at);open=want;
    gl.drawArrays(gl.TRIANGLES,0,b.n);
  }
  const f1=(n,v)=>gl.uniform1f(using.u[n],v),f3=(n,v)=>gl.uniform3f(using.u[n],...v);
  const scaled=(list,k)=>Float32Array.from(list,v=>v/k);

  function start(to,L){
    canvas=to;gl=canvas.getContext('webgl',{alpha:true,antialias:true,stencil:true,premultipliedAlpha:true,powerPreference:'high-performance'});
    if(!gl)return false;
    for(const k in SHADERS)prog[k]=program(SHADERS[k]);
    for(const k in L.roads)put('r_'+k,scaled(L.roads[k],10),2);
    for(const k in L.areas)put('a_'+k,scaled(L.areas[k],10),2);
    put('water',scaled(L.city.water,1),2);
    for(const k in L.city.roads){
      const out=[];for(const l of L.city.roads[k])for(let i=2;i<l.length;i+=2){
        const [a,b,c,d]=l.slice(i-2,i+2),len=Math.hypot(c-a,d-b)||1,nx=-(d-b)/len,ny=(c-a)/len;
        out.push(a,b,nx,ny,c,d,nx,ny,c,d,-nx,-ny,a,b,nx,ny,c,d,-nx,-ny,a,b,-nx,-ny);
      }
      put('c_'+k,new Float32Array(out),4);
    }
    const m=[];
    L.buildings.forEach((b,i)=>{
      const n=b.r.length/2,z=b.h;
      for(let j=0;j<n;j++){
        const q=(j+1)%n,x=b.r[2*j]/10,y=b.r[2*j+1]/10,X=b.r[2*q]/10,Y=b.r[2*q+1]/10,len=Math.hypot(X-x,Y-y)||1,nx=(Y-y)/len,ny=-(X-x)/len;
        for(const [u,v,w] of [[x,y,0],[X,Y,0],[X,Y,z],[x,y,0],[X,Y,z],[x,y,z]])m.push(u,v,w,nx,ny,0,b.u,i);
      }
      for(let j=0;j<b.t.length;j+=2)m.push(b.t[j]/10,b.t[j+1]/10,z,0,0,1,b.u,i);
    });
    put('mass',new Float32Array(m),8);
    L.junction.forEach((j,i)=>{for(const k of ['road','foot','med'])put('j'+i+k,scaled(j[k],100),2)});
    const cube=[];for(const [n,u,v] of [[2,0,1],[0,1,2],[1,2,0]])for(const s of [0,1])for(const [a,b] of [[0,0],[1,0],[1,1],[0,0],[1,1],[0,1]]){const p=[0,0,0];p[n]=s;p[u]=a;p[v]=b;const q=[0,0,0];q[n]=s?1:-1;cube.push(...p,...q)}
    put('cube',new Float32Array(cube),6);
    wood=gl.createTexture();return true;
  }
  function flat(faces,caps,board){ // the example flat, again after every change
    let n=0;for(const f of faces)n+=f.pts.length-2;const d=new Float32Array(n*21);let at=0;
    for(const {pts,col,texture} of faces)for(let i=2;i<pts.length;i++)for(const p of [pts[0],pts[i-1],pts[i]]){d[at++]=p[0];d[at++]=p[1];d[at++]=p[2];d[at++]=Math.min(255,col[0]);d[at++]=Math.min(255,col[1]);d[at++]=Math.min(255,col[2]);d[at++]=texture?1:0}
    put('home',d,7,true);
    const c=[];for(const {pts,lo,hi,col} of caps)for(let i=2;i<pts.length;i++)for(const p of [pts[0],pts[i-1],pts[i]])c.push(p[0],p[1],lo,hi,...col);
    put('caps',new Float32Array(c),7,true);
    if(board){gl.bindTexture(gl.TEXTURE_2D,wood);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,board);for(const [k,v] of [[gl.TEXTURE_MIN_FILTER,gl.LINEAR],[gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE],[gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE]])gl.texParameteri(gl.TEXTURE_2D,k,v)}
  }
  function own(plot,b){ // the shape that throws the shadow of the house
    const m=[],z=b.plinth+b.floors*b.pitch+.7,q=[[0,0],[b.w,0],[b.w,b.h],[0,b.h]].map(([x,y])=>corner(plot,b.x+x,b.y+y));
    const add=(p,z)=>m.push(p[0],p[1],z,0,0,1,0,-1);
    for(let i=0;i<4;i++){const a=q[i],c=q[(i+1)%4];add(a,0);add(c,0);add(c,z);add(a,0);add(c,z);add(a,z)}
    for(const i of [0,1,2,0,2,3])add(q[i],z);put('own',new Float32Array(m),8,true);
  }
  function size(w,h,d){W=w;H=h;dpr=d;const a=Math.round(w*d),b=Math.round(h*d);if(canvas.width!==a||canvas.height!==b){canvas.width=a;canvas.height=b}}
  const step=(v,a,b)=>{const t=Math.max(0,Math.min(1,(v-a)/(b-a)));return t*t*(3-2*t)};
  const blend=(a,b,t)=>a.map((v,i)=>v+(b[i]-v)*t);
  function frame(o){ // o: everything that can be seen, by how much
    now=view();gl.viewport(0,0,canvas.width,canvas.height);gl.clearColor(0,0,0,0);gl.clearStencil(0);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT|gl.STENCIL_BUFFER_BIT);
    gl.disable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
    const m=1/cam.s,near=1-step(m,3.2,7),town=step(m,.35,1.2),quiet=o.quiet; // near: the streets here; town: the city round them; quiet: the surroundings step back
    use('flat');f1('far',14500);
    if(town>.01){f3('color',look.water);f1('fade',town);draw('water',[['p',2,0]])}
    f1('far',980);
    if(near>.01){
      if(o.use>.01)for(const k of ['home','shop','learn']){f3('color',look[k]);f1('fade',near*o.use*(1-quiet));draw('a_'+k,[['p',2,0]])}
      f3('color',look.green);f1('fade',near*(1-quiet*.8));draw('a_green',[['p',2,0]]);
      const thin=1-step(m,1.2,2.6),lay=step(near,.4,.9)*(1-step(m,1.4,2.4));
      for(const [k,c,a] of [['walk',look.walk,thin],['small',look.road,thin],['road',look.road,1],['main',look.main,1],['here',look.main,1-lay]]){f3('color',c);f1('fade',near*a*(1-quiet*.7));draw('r_'+k,[['p',2,0]])}
    }
    if(town>.01){
      use('line');f1('far',14500);f1('near',near>.5?900:0);
      for(const [k,w,c,px] of [['rail',4,look.faint,.55],['secondary',15,look.faint,.6],['primary',20,look.city,.7],['trunk',26,look.city,1],['motorway',30,look.city,1.15]]){f3('color',c);f1('fade',town*(k==='rail'?.6:1)*(near>.5?.5+.5*(1-near):1));f1('wide',Math.max(w/2,px*m));draw('c_'+k,[['p',2,0],['n',2,2]])}
    }
    if(near>.4){ // the junction, in the layouts as they are weighed
      use('flat');f1('far',1e6);const all=step(near,.4,.9)*(1-step(m,1.4,2.4))*(1-quiet*.75);
      if(all>.01)for(const [k,c] of [['foot',look.walk],['road',look.main],['med',look.green]])o.junction.forEach((w,i)=>{if(w>.01){f3('color',c);f1('fade',all*w);draw('j'+i+k,[['p',2,0]])}});
    }
    // The plot, a sheet of ground of its own.
    const lot=o.plot,edge=1-step(m,.5,1.6),bare=edge*(1-step(quiet,.35,1));
    if(bare>.01){use('body',lot);if(o.rise>.02){const t=Math.max(.07,m*1.6),c=look===day?[.13,.13,.12]:[.96,.95,.92];for(const [x,y,w,h] of [[0,0,lot.w,t],[0,lot.h-t,lot.w,t],[0,0,t,lot.h],[lot.w-t,0,t,lot.h]])frameOf.push([x,y,w,h,c]);if(o.margins){const v=o.envelope,X=v.x+lot.w/2,Y=v.y+lot.h/2,a=look===day?[.64,.32,.08]:[.94,.67,.36],q=t*.8;for(const [x,y,w,h] of [[X,Y,v.w,q],[X,Y+v.h-q,v.w,q],[X,Y,q,v.h],[X+v.w-q,Y,q,v.h]])frameOf.push([x,y,w,h,a])}}const b=blend(look.desk,look===day?[1,1,1]:[.46,.42,.36],.34);for(const [grow,color] of [[[lot.w,lot.h,0],[...b,bare]]]){seat({turn:lot.turn,at:corner(lot,-lot.w/2,-lot.h/2)});gl.uniform3f(using.u.grow,...grow);gl.uniform4f(using.u.color,...color);draw('cube',[['p',3,0],['n',3,3]])}
      for(const [x,y,w,h,c] of frameOf){seat({turn:lot.turn,at:corner(lot,x-lot.w/2,y-lot.h/2)});gl.uniform3f(using.u.grow,w,h,0);gl.uniform4f(using.u.color,...c,bare*o.rise);draw('cube',[['p',3,0],['n',3,3]])}frameOf.length=0}
    // Shadows, each place darkened once, then what stands.
    const high=o.rise*near;
    if(near>.02){
      use('mass');f1('far',960);f1('rise',high);f3('light',blend(look.desk,look.mass,.3+.7*o.rise));gl.uniform3fv(using.u.use,look.use.flat());f1('tint',o.use);f1('mark',o.mark??-9);f3('desk',look.desk);f1('ghost',near*(1-quiet*.86));f1('dark',look.dark*(1-quiet*.45)*o.sunny);
      const parts=[['p',3,0],['n',3,3],['k',2,6]];
      if(o.sunny>.01&&high>.02&&!o.plain){gl.enable(gl.STENCIL_TEST);gl.stencilFunc(gl.EQUAL,0,255);gl.stencilOp(gl.KEEP,gl.KEEP,gl.INCR);f1('shade',1);gl.uniform2f(using.u.sun,...o.sun);draw('mass',parts);if(o.own>.01){f1('ghost',o.own);f1('rise',o.rise);draw('own',parts);f1('ghost',near*(1-quiet*.86));f1('rise',high)}gl.disable(gl.STENCIL_TEST)}
      f1('shade',0);gl.enable(gl.DEPTH_TEST);gl.disable(gl.BLEND);gl.enable(gl.POLYGON_OFFSET_FILL);gl.polygonOffset(1,2);draw('mass',parts);gl.disable(gl.POLYGON_OFFSET_FILL);gl.enable(gl.BLEND);
    }
    if(edge>.02)home(o,edge);
    if(o.cars?.length)vehicles(o.cars,near*(1-quiet));
    if(o.volume>.01){ // what may be built, as clear air
      use('body');gl.enable(gl.DEPTH_TEST);gl.depthMask(false);const v=o.envelope;seat({turn:lot.turn,at:corner(lot,v.x,v.y)});gl.uniform3f(using.u.grow,v.w,v.h,v.top*o.volume);gl.uniform4f(using.u.color,...(look===day?[.72,.36,.2]:[1,.78,.5]),.17*o.volume);draw('cube',[['p',3,0],['n',3,3]]);gl.depthMask(true);
    }
    gl.disable(gl.DEPTH_TEST);
  }
  const frameOf=[];
  const corner=(l,x,y)=>[l.at[0]+x*Math.cos(l.turn)-y*Math.sin(l.turn),l.at[1]+x*Math.sin(l.turn)+y*Math.cos(l.turn)];
  function home(o,edge){ // the walls grow out of the drawing as the camera leans over: g goes from the sheet to the model
    const b=o.house,at={turn:o.plot.turn,at:corner(o.plot,b.x,b.y)},g=o.rise,solid=step(g,.02,.3)*edge;if(solid<.01)return;
    const lamp=look===day?1:.97,focus=()=>{gl.uniform4f(using.u.room,...o.room);f1('focus',o.focus);f3('desk',look.desk)},air=f=>g*(3+(f-b.now)*2.2)*o.lift,floors=[];
    for(let f=0;f<b.floors;f++){const seen=f>b.now?1-o.lift:1;if(seen>.02)floors.push({z:g*(b.plinth+f*b.pitch)+(f>b.now?air(f):0),seen:seen*solid,cut:Math.min(f===b.now?o.cut:99,g*3.06),dim:lamp*(o.lone&&f<b.now?.55:1)})}
    gl.enable(gl.DEPTH_TEST);gl.enable(gl.BLEND);
    use('body',at);gl.uniform3f(using.u.grow,b.w,b.h,Math.max(.01,g*(b.plinth-.22)));gl.uniform4f(using.u.color,...blend([.62*lamp,.58*lamp,.52*lamp],look.desk,o.focus),solid);draw('cube',[['p',3,0],['n',3,3]]);
    use('home',at);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,wood);gl.uniform1i(using.u.board,0);focus();
    for(const f of floors){f1('Z',f.z);f1('cut',f.cut);f1('seen',f.seen);f1('dim',f.dim);draw('home',[['p',3,0],['k',4,3]])}
    use('caps',at);focus();for(const f of floors){f1('Z',f.z);f1('cut',f.cut);f1('seen',f.seen);f1('dim',f.dim);draw('caps',[['p',4,0],['k',3,4]])}
    if(o.lift<.985){ // the roof over everything
      use('body',at);const z=g*(b.plinth+b.floors*b.pitch-.2)+air(b.floors);
      for(const [x,y,w,h,d,up,c] of [[0,0,b.w,b.h,.16,0,.86],[0,0,b.w,.12,.9,.16,.95],[0,b.h-.12,b.w,.12,.9,.16,.95],[0,0,.12,b.h,.9,.16,.9],[b.w-.12,0,.12,b.h,.9,.16,.9],[7.75,.1,2.64,4.9,2.3,.16,.93],[8.2,1.6,1.7,1.7,1.1,2.46,.8]]){seat({turn:at.turn,at:corner(o.plot,b.x+x,b.y+y)});f1('Z',z+up*g);gl.uniform3f(using.u.grow,w,h,d*g);gl.uniform4f(using.u.color,c*.97*lamp,c*.94*lamp,c*.87*lamp,(1-o.lift)*solid);draw('cube',[['p',3,0],['n',3,3]])}
    }
  }
  const PAINT=[[.93,.82,.62],[.93,.66,.2],[.93,.93,.9],[.35,.55,.58],[.75,.44,.3]],TALL=[1.3,1.7,1.45,3,2.7];
  function vehicles(list,a){
    if(a<.3)return;use('body');gl.enable(gl.DEPTH_TEST);
    for(const [x,y,turn,l,w,k] of list){const c=Math.cos(turn),s=Math.sin(turn);seat({turn,at:[x-c*l/2+s*w/2,y-s*l/2-c*w/2]});f1('Z',.05);gl.uniform3f(using.u.grow,l,w,TALL[k]*.62);const p=PAINT[k];gl.uniform4f(using.u.color,...p.map(v=>v*.82),1);draw('cube',[['p',3,0],['n',3,3]]);if(k>1){f1('Z',.05+TALL[k]*.6);gl.uniform3f(using.u.grow,l*.62,w*.98,TALL[k]*.4);gl.uniform4f(using.u.color,...p,1);seat({turn,at:[x-c*l*.34+s*w/2,y-s*l*.34-c*w/2]});draw('cube',[['p',3,0],['n',3,3]])}}
  }
  return {start,flat,own,size,frame,P,ground,cam,corner,put,refresh(){now=view()},set light(d){look=d?day:night},get light(){return look},get W(){return W},get H(){return H},get gl(){return gl}};
})();
