
  const nativeFetch=window.fetch.bind(window);
  window.fetch=(input,options={})=>{
    const url=new URL(typeof input==='string'?input:input.url,location.href);
    const same=url.origin===location.origin;
    if(same){
      const headers=new Headers(options.headers||(input instanceof Request?input.headers:undefined));
      headers.set('X-Jarvis-Token','{{API_TOKEN}}');
      options={...options,headers};
    }
    const p=nativeFetch(input,options);
    if(!same)return p;
    // The API token is per server process. If the server was restarted this tab's token
    // goes stale and same-origin calls 403 — reload once to pick up a fresh token rather
    // than dead-ending. A 5s guard prevents a reload loop if the 403 is something else.
    // A 401 means the sign-in is gone (signed out elsewhere, or accounts just switched on):
    // reloading lets the server answer with its sign-in page. A 403 marked X-Jarvis-Denied
    // is a final answer (a role, a wrong password), and reloading would only repeat it.
    return p.then(r=>{
      if(r.status===401||(r.status===403&&!r.headers.get('X-Jarvis-Denied'))){
        let last=0; try{last=+sessionStorage.getItem('jarvisTokReload')||0;}catch(e){}
        if(Date.now()-last>5000){try{sessionStorage.setItem('jarvisTokReload',String(Date.now()));}catch(e){}location.reload();}
      }
      return r;
    });
  };
  const chat=document.getElementById('chat'), ta=document.getElementById('ta'), sendBtn=document.getElementById('sendBtn'),
        attachBtn=document.getElementById('attachBtn'), fileIn=document.getElementById('file'), chips=document.getElementById('chips'),
        micBtn=document.getElementById('micBtn'), reactor=document.getElementById('reactor'), drop=document.getElementById('drop'),
        voiceBtn=document.getElementById('voiceBtn'), orbVoiceBtn=document.getElementById('orbVoiceBtn'),
        voice=document.getElementById('voice'), vstate=document.getElementById('vstate'),
        vtrans=document.getElementById('vtrans'), vend=document.getElementById('vend'), vint=document.getElementById('vint'),
        sessionsEl=document.getElementById('sessions'), agentBtn=document.getElementById('agentBtn'),
        hint=document.getElementById('hint');
  const chatSearchEl=document.getElementById('chatSearch');
  let attachments=[], busy=false, wakeBusyEpoch=0, voiceActive=false, currentAbort=null, agentMode=false;
  const SEND_ICON=sendBtn.innerHTML, STOP_ICON='<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>';

  /* ---- AI core animation (Iron-Man / Jarvis style) ---- */
  const coreCanvas=document.getElementById('core'), cctx=coreCanvas.getContext('2d'), corestate=document.getElementById('corestate');
  let coreState='idle', activeTier='fast';
  const cssVar=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const TIER_COLORS={fast:cssVar('--accent'),smart:cssVar('--violet'),ultra:cssVar('--violet-2')};   // cyan -> indigo -> violet, from the CSS palette
  const VOICE_COLOR=cssVar('--voice');                                  // violet shift in voice mode
  // planner.model can also be 'openrouter' / 'unavailable' (cross-provider fallback, nothing reachable)
  const TIER_NAME={fast:'fast model',smart:'smart model',ultra:'reasoning model',openrouter:'backup model',unavailable:'no model reachable'};
// One line of the Route block for a step the server reports. Steps carry labels and timings only.
function routeLine(st){
  const secs=ms=>typeof ms==='number'?(ms<1000?ms+' ms':(ms/1000).toFixed(1)+' s'):'';
  const tier=l=>['fast model','smart model','reasoning model'][Math.max(0,Math.min(2,l|0))];
  const why={cue:'you asked for it',explicit_cue:'you asked for it',laya:'the tier picker judged it',heuristic:'judged by its length and wording'};
  const verb=String(st.verb||'the tool');
  switch(st.kind){
    case 'route':
      if(st.source==='direct')return 'Recognised an exact command';
      return (st.source==='llm'?'The model router read the request':'Matched instantly by the everyday router')+(st.ms!=null?' · '+secs(st.ms):'');
    case 'tool':
      return st.status==='running'?'Running '+verb+'…':(st.status==='failed'?verb+' failed':'Ran '+verb)+(st.ms?' · '+secs(st.ms):'');
    case 'web':
      return st.status==='running'?'Time-sensitive: searching the web…':st.status==='done'?'Answered from live web results':'No useful web results; answering from the model';
    case 'tier':
      return 'Chose the '+tier(st.level)+' — '+(why[st.source]||String(st.source||''));
    case 'model':
      if(st.used==='unavailable')return 'No model could be reached';
      return st.degraded?(TIER_NAME[st.requested]||st.requested)+' was busy, so the '+(TIER_NAME[st.used]||st.used)+' answered':'The '+(TIER_NAME[st.used]||st.used)+' answered';
    case 'first_token':
      return 'First words after '+secs(st.ms);
  }
  return '';
}
  const tierName=t=>TIER_NAME[t]||t||'';
  function coreColor(){
    if(coreState==='listening')return VOICE_COLOR;
    if(coreState==='thinking'||coreState==='speaking')return TIER_COLORS[activeTier]||TIER_COLORS.fast;
    return voiceActive?VOICE_COLOR:TIER_COLORS.fast;
  }
  // the server's AgentOrchestrator._complexity, cue for cue, to colour the wait by predicted tier
  // (test_page_integrity fails when these lists differ from the server's)
  const ULTRA_CUES=['in depth','in-depth','step by step','step-by-step','comprehensive','thorough','rigorous',
    'deep dive','detailed analysis','full implementation','design a system',
    'from scratch','think hard','deeply','use the big model','ultra',
    'puzzle','riddle','brain teaser','logic puzzle','logic problem',
    'measure exactly','show your reasoning','show your work','show the steps',
    'find the flaw','fallacy','how many ways','solve for'];
  const SMART_CUES=['why','debug','refactor','optimi','write code','implement','algorithm'];
  function estimateTier(text){
    const s=(text||'').toLowerCase(), w=(text||'').split(/\s+/).length;
    if(w>70||ULTRA_CUES.some(c=>s.includes(c)))return 'ultra';
    if(w>35||SMART_CUES.some(c=>s.includes(c)))return 'smart';
    return 'fast';
  }
  function setCore(s,tier){
    coreState=s; if(tier)activeTier=tier;
    const col=coreColor();
    let label;
    if(s==='thinking')label= activeTier==='ultra' ? '<b>Reasoning</b> · this can take a moment' : '<b>Thinking</b> · '+tierName(activeTier);
    else if(s==='speaking')label='<b>Speaking</b> · '+tierName(activeTier);
    else if(s==='listening')label='<b>Listening</b>';
    else label='<b>Ready</b>';
    document.body.dataset.core=s;   // drives the ambient glow behind the orb
    document.body.style.setProperty('--core-color',col);   // .corestate and the voice overlay both read it
    corestate.className='corestate';corestate.innerHTML='<span class="blip"></span>'+label;
    pulseCore();            // ripple the particle sphere on every state change
  }
  /* ---- 3D particle sphere: a cloud of light points that rotates, breathes,
        energises while J.A.R.V.I.S works, and scatters under the cursor ---- */
  // One even spiral of points, the same set docked and in focus. Focus once tripled the points
  // and every one twinkled on its own clock, which at full-window size read as static; it now
  // magnifies these, calms each point's flicker and jitter as it grows, and lets the glow come
  // from the core and the bloom instead of a crowd of overlapping dots.
  const NP=760, pts=[];
  (function(){const gold=Math.PI*(3-Math.sqrt(5));for(let i=0;i<NP;i++){const y=1-(i/(NP-1))*2,rr=Math.sqrt(1-y*y),th=gold*i;
    pts.push({x:Math.cos(th)*rr,y:y,z:Math.sin(th)*rr,ph:Math.random()*6.283,dx:0,dy:0});}})();
  const MAG=[208,74,255], CYAN=[95,208,230];      // two-tone gradient like the reference orb
  const VOICE_RGB=hex2rgb(VOICE_COLOR), ACCENT_RGB=hex2rgb(TIER_COLORS.fast);
  const ORB_R=0.40, ORB_R_FOCUS=0.46;             // sphere radius as a fraction of the short side
  let energy=0.14, rot=0, rotX=-0.32, shock=0, mx=-999, my=-999, hover=false, expand=0;
  function pulseCore(){shock=Math.min(1.6,shock+1);}
  /* ---- the orb talks: it swells with the loudness of the voice ----
     Server speech arrives as WAV bytes before it plays, so its loudness envelope is read
     from the bytes (RMS per 20ms) and looked up against the audio's playback time. The audio
     itself is never routed through Web Audio, so playback and barge-in are untouched. The
     browser's own voice exposes no audio, so there each spoken word gives the orb a kick. */
  let talk=0, talkKick=0, talkEnv=null, talkAudio=null;
  function wavEnvelope(buf){
    try{
      const dv=new DataView(buf);
      if(dv.getUint32(0)!==0x52494646||dv.getUint32(8)!==0x57415645)return null;   // RIFF....WAVE
      let p=12,fmt=null,data=null;
      while(p+8<=dv.byteLength){const id=dv.getUint32(p),size=dv.getUint32(p+4,true);
        if(id===0x666d7420)fmt={format:dv.getUint16(p+8,true),ch:dv.getUint16(p+10,true),rate:dv.getUint32(p+12,true),bits:dv.getUint16(p+22,true)};
        else if(id===0x64617461){data={at:p+8,size:Math.min(size,dv.byteLength-p-8)};break;}
        p+=8+size+(size&1);}
      if(!fmt||!data||fmt.format!==1||fmt.bits!==16||!fmt.rate)return null;   // 16-bit PCM only
      const frame=2*fmt.ch, win=Math.max(1,Math.round(fmt.rate*0.02)), n=Math.floor(data.size/frame/win), v=new Float32Array(n);
      let peak=1e-6;
      for(let w=0;w<n;w++){let sum=0;for(let k=0;k<win;k++){const x=dv.getInt16(data.at+(w*win+k)*frame,true)/32768;sum+=x*x;}v[w]=Math.sqrt(sum/win);if(v[w]>peak)peak=v[w];}
      for(let w=0;w<n;w++)v[w]=Math.min(1,v[w]/peak);
      return {step:0.02,v:v};
    }catch(e){return null;}
  }
  function talkLevel(t){
    let target=0;
    if(coreState==='speaking'){
      if(talkAudio&&talkEnv&&!talkAudio.paused){target=talkEnv.v[Math.floor(talkAudio.currentTime/talkEnv.step)]||0;}
      else{talkKick*=0.9;target=Math.min(1,0.22+0.3*Math.abs(Math.sin(t*8.3)*Math.sin(t*3.1))+0.55*talkKick);}
    }
    talk+=(target-talk)*(target>talk?0.45:0.16);      // quick attack, slower release, like a voice
    return talk;
  }   // hoisted; called by setCore + send
  function targetEnergy(){
    if(busy||coreState==='thinking')return 1.0;
    if(coreState==='speaking')return 0.74;
    if(coreState==='listening')return 0.6;
    if(voiceActive)return 0.42;
    return hover?0.36:0.15;
  }
  function hex2rgb(h){h=h.replace('#','');return [parseInt(h.slice(0,2),16),parseInt(h.slice(2,4),16),parseInt(h.slice(4,6),16)];}
  function fitCanvas(){const r=coreCanvas.getBoundingClientRect(),dpr=Math.min(window.devicePixelRatio||1,2);coreCanvas.width=Math.max(1,r.width*dpr);coreCanvas.height=Math.max(1,r.height*dpr);cctx.setTransform(dpr,0,0,dpr,0,0);if(matchMedia('(prefers-reduced-motion: reduce)').matches)drawSphere(0);}
  window.addEventListener('resize',()=>{if(orbFocus)dock=dockRect();fitCanvas();});
  // The stage changes height on its own (a full-size orb over an empty chat, docked small
  // once a conversation starts), and a window resize does not see that.
  // ResizeObserver runs after the frame's requestAnimationFrame has drawn, and resizing a
  // canvas clears it, so without the redraw every frame of the docking was painted blank.
  if(window.ResizeObserver)new ResizeObserver(()=>{fitCanvas();drawSphere(performance.now()/1000);}).observe(coreCanvas);
  // The backdrop's drift is decoration: a hidden tab must not spend the GPU on it.
  document.addEventListener('visibilitychange',()=>document.documentElement.classList.toggle('bg-paused',document.hidden));
  coreCanvas.addEventListener('mousemove',e=>{const r=coreCanvas.getBoundingClientRect();mx=e.clientX-r.left;my=e.clientY-r.top;hover=true;});
  coreCanvas.addEventListener('mouseleave',()=>{hover=false;mx=my=-999;});

  /* ---- orb focus: the chat goes away and the sphere grows into the window ----
     Only the sphere animates. The layout snap is instant because Chromium will not
     interpolate grid-template-columns here (measured: 374px -> 1440px in one frame,
     with a 500ms transition sitting on it), so the canvas covers the window straight
     away and `focus` eases the sphere's CENTRE and RADIUS from where it was docked to
     the middle of the window. The rail and chat only fade, which does animate. */
  const FOCUS_MS=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--focus-ms'))||520;
  let orbFocus=false, focus=0, focusFrom=0, focusT0=0, focusTimer=0, dock=null;
  // The canvas rect as it would be with the chat showing. While focused the stage is a
  // fixed overlay, so the class comes off for the measurement and goes straight back on
  // within the same frame — nothing is painted in between.
  function dockRect(){
    const on=document.body.classList.contains('orbstage');
    if(on)document.body.classList.remove('orbstage');
    const r=coreCanvas.getBoundingClientRect();
    if(on)document.body.classList.add('orbstage');
    return r;
  }
  function easeInOut(k){return k<0.5?4*k*k*k:1-Math.pow(-2*k+2,3)/2;}
  // Landing the layout must NOT depend on a frame being drawn. requestAnimationFrame is
  // throttled to nothing when the window is occluded or backgrounded (measured: 0 frames
  // in 300ms with document.visibilityState still 'visible'), and without this the class
  // would stay on with the chat faded to zero and no way back.
  function endFocus(){
    focusT0=0; focus=orbFocus?1:0;
    if(focusTimer){clearTimeout(focusTimer);focusTimer=0;}
    if(!orbFocus){document.body.classList.remove('orbstage');dock=null;}
    fitCanvas();
  }
  function stepFocus(){
    if(!focusT0)return;
    const k=Math.min(1,(performance.now()-focusT0)/FOCUS_MS);
    focus=focusFrom+((orbFocus?1:0)-focusFrom)*easeInOut(k);
    if(k>=1)endFocus();
  }
  // `now` skips the animation. Required whenever the sphere will not be drawn again —
  // leaving the chat view hides the stage, so the rAF loop stops, `stepFocus` never runs
  // and the chat would stay faded to nothing with the class still on.
  function setOrbFocus(on,persist,now){
    on=!!on;
    if(on===orbFocus&&!focusT0)return;
    if(on&&document.body.classList.contains('compact'))setCompact(false);   // they are opposites
    orbFocus=on; dock=dockRect(); focusFrom=focus;
    // The intent flips now, in both directions, so the chat and the ambient glow move
    // with the orb rather than waiting for it to land. The overlay only goes ON here;
    // endFocus takes it off, once there is nothing left to draw over the chat.
    document.body.classList.toggle('orbfocus',on);
    if(on)document.body.classList.add('orbstage');
    const btn=document.getElementById('orbBtn'),sw=document.getElementById('orbFocusSw');
    if(btn){btn.classList.toggle('on',on);btn.setAttribute('aria-pressed',String(on));}
    if(sw){sw.classList.toggle('on',on);sw.setAttribute('aria-checked',String(on));}
    if(persist)try{localStorage.setItem('hudOrbFocus',on?'1':'0');}catch(e){}
    if(now||reducedMotion.matches){endFocus();return;}
    focusT0=performance.now(); fitCanvas();
    if(focusTimer)clearTimeout(focusTimer);
    focusTimer=setTimeout(endFocus,FOCUS_MS+80);
  }
  function drawSphere(t){
    const r=coreCanvas.getBoundingClientRect(),w=r.width,h=r.height; if(!w)return;
    cctx.clearRect(0,0,w,h);
    stepFocus();
    // Docked, the canvas IS the dock rect and these collapse to the plain centre.
    let cx=w/2,cy=h/2,span=Math.min(w,h),dockSpan=0;
    if(focus>0&&dock){
      const dx=dock.left+dock.width/2-r.left, dy=dock.top+dock.height/2-r.top;
      dockSpan=Math.min(dock.width,dock.height);
      cx=dx+(cx-dx)*focus; cy=dy+(cy-dy)*focus; span=dockSpan+(span-dockSpan)*focus;
    }
    const R=span*(ORB_R+(ORB_R_FOCUS-ORB_R)*focus);
    // How much bigger the sphere is than its docked self. Point size follows it, so
    // focusing magnifies the orb instead of spreading the same dots thinner: 760 points
    // over 6.7x the area at a fixed size is dust, and adding points instead just made it
    // a duller, banded sphere (the golden-angle spiral aliases when you subsample it).
    const magnify=(focus>0&&dockSpan)?R/(dockSpan*ORB_R):1;
    energy+=(targetEnergy()-energy)*0.06; shock*=0.92;
    const e=Math.min(1.8,energy+shock*0.7);
    // "searching the internet": while the agent works, the globe expands, spins up,
    // and a bright scan band sweeps across it. expand eases in/out so it's smooth.
    const searching = busy || coreState==='thinking' || coreState==='listening';
    expand += ((searching?1:0)-expand)*0.05;
    rot+=0.0015+e*0.011+expand*0.013;
    const scanLat = searching ? Math.sin(t*1.6) : 99;
    // voice mode shifts the whole core to violet so the theme reads as "listening"
    const VRGB=VOICE_RGB, acc=voiceActive?VRGB:ACCENT_RGB;
    const tint=voiceActive?VRGB:((coreState==='thinking'||coreState==='speaking')?hex2rgb(coreColor()):null);
    const cosY=Math.cos(rot),sinY=Math.sin(rot),cosX=Math.cos(rotX),sinX=Math.sin(rotX);
    const tl=talkLevel(t);
    const breathe=R*(1+Math.sin(t*1.5)*0.018*(1+e))*(1+0.22*expand)*(1+0.2*tl);   // puff outward while searching, swell with the voice
    // soft ambient bloom
    const amb=cctx.createRadialGradient(cx,cy,0,cx,cy,R*1.8);
    amb.addColorStop(0,'rgba('+acc[0]+','+acc[1]+','+acc[2]+','+(0.05+e*0.09).toFixed(3)+')');amb.addColorStop(.55,'rgba(120,80,220,0.025)');amb.addColorStop(1,'transparent');
    cctx.fillStyle=amb;cctx.fillRect(0,0,w,h);
    cctx.globalCompositeOperation='lighter';
    const calm=1-0.75*focus;                       // 1 docked, 0.25 at full focus
    const grow=1+(magnify-1)*0.7;
    for(let i=0;i<NP;i++){const p=pts[i];
      const jit=e*0.05*calm*Math.sin(t*3+p.ph), s=1+jit;
      const bx=p.x*s,by=p.y*s,bz=p.z*s;
      const x1=bx*cosY+bz*sinY, z1=-bx*sinY+bz*cosY;
      const y2=by*cosX-z1*sinX, z2=by*sinX+z1*cosX;
      const persp=1/(1.85-z2*0.6);
      let sx=cx+x1*breathe*persp+p.dx, sy=cy+y2*breathe*persp+p.dy;
      if(hover){const ax=sx-mx,ay=sy-my,d2=ax*ax+ay*ay; if(d2<10000){const d=Math.sqrt(d2)||1,f=(1-d/100)*2.6;p.dx+=ax/d*f;p.dy+=ay/d*f;}}
      p.dx*=0.85;p.dy*=0.85;
      sx=cx+x1*breathe*persp+p.dx; sy=cy+y2*breathe*persp+p.dy;
      const mix=(x1+1)/2; let cr=MAG[0]+(CYAN[0]-MAG[0])*mix,cg=MAG[1]+(CYAN[1]-MAG[1])*mix,cb=MAG[2]+(CYAN[2]-MAG[2])*mix;
      if(tint){cr=(cr+tint[0])/2;cg=(cg+tint[1])/2;cb=(cb+tint[2])/2;}
      const depth=(z2+1)/2, tw=1-0.38*calm+0.38*calm*Math.sin(t*2.2+p.ph);
      let a=Math.min(1,(0.1+depth*0.8)*(0.55+e*0.55)*tw), sz=(0.5+depth*1.8)*persp*(1+e*0.35)*grow;
      // scan band: particles the sweep crosses flare brighter and whiter
      const near=expand*(0.4+0.6*calm)*Math.max(0,1-Math.abs(by-scanLat)/0.16);
      if(near>0){a=Math.min(1,a+near*0.55);sz*=1+near*1.3;cr=cr+(235-cr)*near;cg=cg+(248-cg)*near;cb=cb+(255-cb)*near;}
      cctx.fillStyle='rgba('+(cr|0)+','+(cg|0)+','+(cb|0)+','+a.toFixed(3)+')';
      cctx.beginPath();cctx.arc(sx,sy,sz,0,6.283);cctx.fill();
    }
    const ccr=R*0.12*(0.8+e*0.45+Math.sin(t*3)*0.06+tl*0.6)*(1-focus*0.38);
    const cg2=cctx.createRadialGradient(cx,cy,0,cx,cy,ccr*3.2);
    cg2.addColorStop(0,'rgba(255,255,255,'+(0.45+e*0.4).toFixed(3)+')');cg2.addColorStop(.4,'rgba('+acc[0]+','+acc[1]+','+acc[2]+',0.45)');cg2.addColorStop(1,'transparent');
    cctx.fillStyle=cg2;cctx.beginPath();cctx.arc(cx,cy,ccr*3.2,0,6.283);cctx.fill();
    cctx.globalCompositeOperation='source-over';
  }
  const reducedMotion=matchMedia('(prefers-reduced-motion: reduce)');
  function coreLoop(){if(coreCanvas.offsetParent!==null&&!document.hidden)drawSphere(performance.now()/1000);if(!reducedMotion.matches)requestAnimationFrame(coreLoop);}
  reducedMotion.addEventListener('change',()=>{if(reducedMotion.matches)fitCanvas();else coreLoop();});
  fitCanvas();setTimeout(fitCanvas,60);coreLoop();

  /* markdown */
  function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
  /* ---- Maths ----------------------------------------------------------------------
     Models write arithmetic in LaTeX, and the renderer showed it raw: a division came out
     as "\[ \frac{754}{86982} \approx 0.008668 \]". No KaTeX or MathJax — the CSP is
     script-src 'nonce-...' with no 'self', so nothing extra can load, the same reason the
     diagrams are drawn by hand. This covers what chat arithmetic actually uses and leaves
     anything else as plain text rather than backslashes. */
  const MATH_SYMBOLS = {
    approx:'≈', times:'×', div:'÷', cdot:'·', pm:'±', mp:'∓',
    le:'≤', leq:'≤', ge:'≥', geq:'≥', ne:'≠', neq:'≠',
    equiv:'≡', sim:'∼', propto:'∝', infty:'∞', sum:'∑',
    prod:'∏', int:'∫', partial:'∂', nabla:'∇', deg:'°',
    alpha:'α', beta:'β', gamma:'γ', delta:'δ', epsilon:'ε',
    theta:'θ', lambda:'λ', mu:'μ', pi:'π', rho:'ρ', sigma:'σ',
    tau:'τ', phi:'φ', omega:'ω', Delta:'Δ', Sigma:'Σ',
    Omega:'Ω', rightarrow:'→', leftarrow:'←', Rightarrow:'⇒',
    leftrightarrow:'↔', in:'∈', notin:'∉', subset:'⊂', cup:'∪',
    cap:'∩', forall:'∀', exists:'∃', ldots:'…', cdots:'⋯',
  };
  const SUPERS = {'0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵',
    '6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','n':'ⁿ'};
  const SUBS = {'0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅',
    '6':'₆','7':'₇','8':'₈','9':'₉','+':'₊','-':'₋'};

  // Take {...} after an index, honouring nesting, so \frac{a{b}}{c} does not split early.
  function mathGroup(src, at){
    if (src[at] !== '{') return null;
    let depth = 0;
    for (let i = at; i < src.length; i++){
      if (src[i] === '{') depth++;
      else if (src[i] === '}' && --depth === 0) return {body: src.slice(at + 1, i), end: i + 1};
    }
    return null;
  }

  function mathScript(body, table){
    const mapped = [...body].map(ch => table[ch]);
    return mapped.every(Boolean) ? mapped.join('') : null;   // fall back to a real tag
  }

  // `tex` arrives already HTML-escaped, and every tag below is one we add ourselves.
  function mathToHtml(tex){
    let out = '', i = 0;
    const src = String(tex || '');
    while (i < src.length){
      const ch = src[i];
      if (ch === '\\'){
        const name = /^[a-zA-Z]+/.exec(src.slice(i + 1));
        if (name){
          const word = name[0];
          if (word === 'frac' || word === 'dfrac' || word === 'tfrac'){
            const a = mathGroup(src, i + 1 + word.length);
            const b = a && mathGroup(src, a.end);
            if (b){
              out += '<span class="frac"><span class="num">' + mathToHtml(a.body)
                   + '</span><span class="den">' + mathToHtml(b.body) + '</span></span>';
              i = b.end;
              continue;
            }
          }
          if (word === 'sqrt'){
            const a = mathGroup(src, i + 1 + word.length);
            if (a){ out += '√(' + mathToHtml(a.body) + ')'; i = a.end; continue; }
          }
          if (word === 'text' || word === 'mathrm' || word === 'operatorname'){
            const a = mathGroup(src, i + 1 + word.length);
            if (a){ out += mathToHtml(a.body); i = a.end; continue; }
          }
          if (MATH_SYMBOLS[word]){ out += MATH_SYMBOLS[word]; i += 1 + word.length; continue; }
          if (word === 'left' || word === 'right' || word === 'displaystyle'){ i += 1 + word.length; continue; }
          out += word; i += 1 + word.length; continue;          // unknown macro: its name is closer than a backslash
        }
        if (src[i + 1] === '\\'){ out += '<br>'; i += 2; continue; }
        i += 1; continue;                                        // a lone escape adds nothing
      }
      if (ch === '^' || ch === '_'){
        const table = ch === '^' ? SUPERS : SUBS;
        const tag = ch === '^' ? 'sup' : 'sub';
        const group = mathGroup(src, i + 1);
        const body = group ? group.body : (src[i + 1] || '');
        const next = group ? group.end : i + 2;
        const unicode = mathScript(body, table);
        out += unicode !== null ? unicode : ('<' + tag + '>' + mathToHtml(body) + '</' + tag + '>');
        i = next;
        continue;
      }
      if (ch === '{' || ch === '}' || ch === '$'){ i += 1; continue; }
      if (ch === '&'){                                           // keep &amp; and friends whole
        const entity = /^&[a-z]+;|^&#\d+;/i.exec(src.slice(i));
        if (entity){ out += entity[0]; i += entity[0].length; continue; }
      }
      out += ch; i += 1;
    }
    return out;
  }

  function inline(s){s=esc(s);
    // before the emphasis rules, whose braces and underscores would chew up TeX
    s=s.replace(/\\\(([\s\S]*?)\\\)/g,(m,tex)=>'<span class="math">'+mathToHtml(tex)+'</span>');
    s=s.replace(/`([^`]+)`/g,'<code>$1</code>');
    s=s.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
    s=s.replace(/(^|[^\w])\*([^*]+)\*/g,'$1<em>$2</em>');
    // Same-origin paths only. A model that invents a data:image/...;base64 blob is
    // fabricating a picture, and one arrived as a 40KB blob of noise.
    s=s.replace(/!\[([^\]]*)\]\((\/(?![\/\\])[^)\s"]+)\)/g,'<img src="$2" alt="$1" loading="lazy" />');
    s=s.replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g,'<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    // Our own routes are links too — a generated document is handed back as one, and
    // without this it rendered as literal "[Title](/api/document?name=…)" text.
    // Not "//host/…", which is another site written to look like one of ours.
    s=s.replace(/\[([^\]]+)\]\((\/(?![\/\\])[^)\s"]*)\)/g,'<a href="$2">$1</a>');
    return s;}
  /* Actions on rendered output: save a generated picture, copy or export a table.
     Added as DOM nodes rather than markup so nothing user- or model-authored is ever
     interpolated into HTML. Idempotent — a re-render decorates only what is new. */
  function download(name,type,body){
    const url=URL.createObjectURL(new Blob([body],{type}));
    const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();
    a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function tableToRows(table){
    return [...table.rows].map(r=>[...r.cells].map(c=>c.innerText.trim()));
  }
  function toCSV(rows){
    // Excel opens this directly; a field is quoted when it holds a comma, quote or newline.
    return rows.map(r=>r.map(v=>/[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v).join(',')).join('\r\n');
  }
  function actionBtn(label,title,fn){
    const b=document.createElement('button');b.type='button';b.className='oact';
    b.textContent=label;b.title=title;b.setAttribute('aria-label',title);
    b.onclick=ev=>{ev.preventDefault();fn(b);};return b;
  }
  function flash(btn,text){const was=btn.textContent;btn.textContent=text;setTimeout(()=>{btn.textContent=was;},1200);}
  function decorate(root){
    root.querySelectorAll('.webpic:not([data-dec])').forEach(slot=>{slot.dataset.dec='1';fillPicture(slot);});
    root.querySelectorAll('img:not([data-dec])').forEach(img=>{
      img.dataset.dec='1';
      // A model sometimes writes its own ![...](/api/image?name=...) pointing at a file that
      // was never generated. That rendered as a zero-height image with a Save control and
      // nothing to save, which reads as a broken feature — drop the whole figure instead.
      img.addEventListener('error',()=>{const fig=img.closest('.figure');(fig||img).remove();});
      const src=img.getAttribute('src')||'';
      const name=(/[?&]name=([^&]+)/.exec(src)||[])[1]||'image.png';
      const wrap=document.createElement('div');wrap.className='figure';
      img.parentNode.insertBefore(wrap,img);wrap.appendChild(img);
      const bar=document.createElement('div');bar.className='oactions';
      img.classList.add('zoomable');img.title='Click for a closer look';
      img.addEventListener('click',()=>quickLook({name:decodeURIComponent(name),kind:'image',url:src,download:src}));
      bar.appendChild(actionBtn('Save','Download this picture',async b=>{
        try{const r=await fetch(src);download(decodeURIComponent(name),r.headers.get('Content-Type')||'image/png',await r.blob());flash(b,'Saved');}
        catch(e){flash(b,'Failed');}
      }));
      wrap.appendChild(bar);
    });
    root.querySelectorAll('a[href^="/api/document"]:not([data-dec])').forEach(a=>{
      a.dataset.dec='1';
      // Name the saved file after the document, not "document", and mark it as a download.
      const name=(/[?&]name=([^&]+)/.exec(a.getAttribute('href')||'')||[])[1];
      if(name)a.setAttribute('download',decodeURIComponent(name));
      a.classList.add('doclink');
      const kind=(name||'').split('.').pop().toUpperCase();
      if(kind&&!a.querySelector('.dockind')){
        const tag=document.createElement('span');tag.className='dockind';tag.textContent=kind;
        a.appendChild(tag);
      }
      const href=a.getAttribute('href')||'';
      a.after(actionBtn('Quick look','Preview this file without downloading it',()=>quickLook(documentItem(href))));
    });
    root.querySelectorAll('table:not([data-dec])').forEach(table=>{
      table.dataset.dec='1';
      const bar=document.createElement('div');bar.className='oactions tableacts';
      const stamp=()=>new Date().toISOString().slice(0,10);
      bar.appendChild(actionBtn('Copy','Copy the table as tab-separated text',async b=>{
        const text=tableToRows(table).map(r=>r.join('\t')).join('\n');
        flash(b, (await copyText(text)) ? 'Copied' : 'Blocked');
      }));
      bar.appendChild(actionBtn('CSV','Download the table as a CSV file, ready for Excel',b=>{
        download('table-'+stamp()+'.csv','text/csv;charset=utf-8',toCSV(tableToRows(table)));flash(b,'Saved');
      }));
      const holder=table.closest('.tw')||table;
      holder.parentNode.insertBefore(bar,holder.nextSibling);
    });
    // A JavaScript block in a reply opens in the code playground, ready to run.
    if(root.closest&&root.closest('.msg'))root.querySelectorAll('pre>code:not([data-dec])').forEach(code=>{
      code.dataset.dec='1';
      if(!ideRunnable(code.dataset.lang||'',code.textContent))return;
      const bar=document.createElement('div');bar.className='oactions codeacts';
      bar.appendChild(actionBtn('Open in IDE','Open this code in the code playground',()=>openInIde(code.textContent)));
      code.parentNode.after(bar);
    });
  }
  function setMd(el,text){el.innerHTML=mdToHtml(text);decorate(el);return el;}
  /* ---- Diagrams -------------------------------------------------------------------
     A ```mermaid block is drawn as real inline SVG. Not the Mermaid library: the CSP is
     script-src 'nonce-...' with no 'self', so no extra script can load, and vendoring 3MB
     for this would fight the "no chart CDN, offline-friendly" rule the charts already
     follow. This covers the two shapes that actually come up in conversation — entity
     relationships and node/edge flows — and falls back to the code block for anything else,
     so an unsupported diagram is still readable rather than broken. */
  const MM_FONT = 12, MM_PAD = 10, MM_GAPX = 54, MM_GAPY = 34;

  function mmText(s){return String(s||'').replace(/^["'`]|["'`]$/g,'').trim();}
  function mmWidth(s,size){return Math.ceil(String(s).length*size*0.62);}

  // Split "A --|label|--> B" style edges without a real parser: good enough for the
  // flowchart/state syntax models actually emit.
  const MM_EDGE = /^\s*([A-Za-z0-9_.-]+)\s*(?:\[([^\]]*)\]|\(([^)]*)\)|\{([^}]*)\})?\s*(-{1,3}>|-{2,3}|==>|\.\.>|-->)\s*(?:\|([^|]*)\|)?\s*([A-Za-z0-9_.-]+)\s*(?:\[([^\]]*)\]|\(([^)]*)\)|\{([^}]*)\})?\s*$/;
  const MM_NODE = /^\s*([A-Za-z0-9_.-]+)\s*(?:\[([^\]]*)\]|\(([^)]*)\)|\{([^}]*)\})\s*$/;

  function mmParseFlow(lines){
    const nodes = new Map(), edges = [];
    const label = (id, ...alts) => {
      const text = alts.find(a => a != null);
      if (text != null && text !== '') nodes.set(id, mmText(text));
      else if (!nodes.has(id)) nodes.set(id, id);
    };
    for (const raw of lines){
      const line = raw.trim();
      if (!line || /^(flowchart|graph|stateDiagram(-v2)?|direction|classDef|class |click |%%)/i.test(line)) continue;
      let m = MM_EDGE.exec(line);
      if (m){
        const [, a, a1, a2, a3, , elabel, b, b1, b2, b3] = m;
        label(a, a1, a2, a3); label(b, b1, b2, b3);
        edges.push({from: a, to: b, label: mmText(elabel || '')});
        continue;
      }
      m = MM_NODE.exec(line);
      if (m) label(m[1], m[2], m[3], m[4]);
    }
    return {nodes, edges};
  }

  // Breadth-first from the entry point, ignoring edges that lead back to a node already
  // placed. Longest-path layering looks right until the flow has a cycle: TCP's timeout
  // edge back to Slow Start pushed the entry state to the bottom of the picture.
  function mmLayers(nodes, edges){
    const order = [...nodes.keys()];
    const indegree = new Map(order.map(id => [id, 0]));
    edges.forEach(e => { if (indegree.has(e.to)) indegree.set(e.to, indegree.get(e.to) + 1); });
    const depth = new Map(), queue = [];
    order.forEach(id => { if (indegree.get(id) === 0){ depth.set(id, 0); queue.push(id); } });
    // Every node in a cycle has an incoming edge, so start from the one declared first —
    // which is how whoever wrote the diagram reads it.
    if (!queue.length){ depth.set(order[0], 0); queue.push(order[0]); }
    while (queue.length){
      const id = queue.shift();
      edges.forEach(e => {
        if (e.from === id && !depth.has(e.to)){ depth.set(e.to, depth.get(id) + 1); queue.push(e.to); }
      });
    }
    order.forEach(id => { if (!depth.has(id)) depth.set(id, 0); });   // unreachable: top row
    const rows = [];
    order.forEach(id => { const d = depth.get(id); (rows[d] = rows[d] || []).push(id); });
    return rows.filter(Boolean);
  }

  function mmFlowSvg(code, horizontal){
    const {nodes, edges} = mmParseFlow(code.split('\n'));
    if (!nodes.size) return null;
    const rows = mmLayers(nodes, edges);
    const box = new Map();
    let y = MM_PAD, maxX = 0;
    rows.forEach(row => {
      const h = 30;
      let x = MM_PAD;
      row.forEach(id => {
        const w = Math.max(64, mmWidth(nodes.get(id), MM_FONT) + 26);
        box.set(id, {x, y, w, h, label: nodes.get(id)});
        x += w + MM_GAPX;
      });
      maxX = Math.max(maxX, x - MM_GAPX);
      y += h + MM_GAPY;
    });
    // centre each row so the drawing reads as a column rather than a left-aligned ragged list
    rows.forEach(row => {
      const width = row.reduce((t, id) => t + box.get(id).w, 0) + MM_GAPX * (row.length - 1);
      const shift = (maxX - MM_PAD - width) / 2;
      row.forEach(id => { box.get(id).x += shift; });
    });
    const W = maxX + MM_PAD, H = y - MM_GAPY + MM_PAD;
    let out = '';
    edges.forEach(e => {
      const a = box.get(e.from), b = box.get(e.to);
      if (!a || !b) return;
      const x1 = a.x + a.w / 2, y1 = a.y + a.h, x2 = b.x + b.w / 2, y2 = b.y;
      const mid = (y1 + y2) / 2;
      const path = (y2 > y1)
        ? 'M' + x1 + ' ' + y1 + ' C' + x1 + ' ' + mid + ' ' + x2 + ' ' + mid + ' ' + x2 + ' ' + y2
        : 'M' + (a.x + a.w) + ' ' + (a.y + a.h / 2) + ' C' + (a.x + a.w + 30) + ' ' + (a.y + a.h / 2)
          + ' ' + (b.x + b.w + 30) + ' ' + (b.y + b.h / 2) + ' ' + (b.x + b.w) + ' ' + (b.y + b.h / 2);
      out += '<path d="' + path + '" fill="none" stroke="var(--hair-3)" stroke-width="1.2" marker-end="url(#mmArrow)"/>';
      if (e.label){
        const lx = (x1 + x2) / 2, ly = (y2 > y1) ? mid : a.y - 6;
        out += '<text x="' + lx + '" y="' + ly + '" text-anchor="middle" font-size="10.5" fill="var(--muted)">' + esc(e.label) + '</text>';
      }
    });
    box.forEach(b => {
      out += '<rect x="' + b.x + '" y="' + b.y + '" width="' + b.w + '" height="' + b.h + '" rx="8" '
           + 'fill="var(--surface-2)" stroke="var(--hair-2)"/>'
           + '<text x="' + (b.x + b.w / 2) + '" y="' + (b.y + b.h / 2 + 4) + '" text-anchor="middle" '
           + 'font-size="' + MM_FONT + '" fill="var(--text)">' + esc(b.label) + '</text>';
    });
    return mmWrap(out, W, H);
  }

  // erDiagram: USERS { int id PK } and USERS ||--o{ ORDERS : places
  function mmErSvg(code){
    const lines = code.split('\n');
    const entities = new Map(), rels = [];
    let current = null;
    for (const raw of lines){
      const line = raw.trim();
      if (!line || /^erDiagram/i.test(line) || line.startsWith('%%')) continue;
      if (current){
        if (line === '}'){ current = null; continue; }
        const parts = line.replace(/"[^"]*"/g, '').split(/\s+/).filter(Boolean);
        if (parts.length >= 2) entities.get(current).push(parts[1] + ' : ' + parts[0] + (parts[2] ? ' ' + parts[2] : ''));
        else if (parts.length === 1) entities.get(current).push(parts[0]);
        continue;
      }
      const open = /^([A-Za-z0-9_.-]+)\s*\{$/.exec(line);
      if (open){ current = open[1]; if (!entities.has(current)) entities.set(current, []); continue; }
      const rel = /^([A-Za-z0-9_.-]+)\s*([|{}o<>-]{2,})[-.]*([|{}o<>-]{2,})?\s*([A-Za-z0-9_.-]+)\s*:\s*(.*)$/.exec(line);
      if (rel){
        if (!entities.has(rel[1])) entities.set(rel[1], []);
        if (!entities.has(rel[4])) entities.set(rel[4], []);
        rels.push({from: rel[1], to: rel[4], label: mmText(rel[5])});
      }
    }
    if (!entities.size) return null;
    const ids = [...entities.keys()];
    const perRow = Math.min(3, Math.max(1, Math.ceil(Math.sqrt(ids.length))));
    const box = new Map();
    let x = MM_PAD, y = MM_PAD, rowH = 0, maxX = 0, col = 0;
    ids.forEach(id => {
      const rowsText = entities.get(id);
      const w = Math.max(140, mmWidth(id, MM_FONT + 1) + 30,
                         ...rowsText.map(r => mmWidth(r, MM_FONT - 1) + 24));
      const h = 26 + rowsText.length * 17 + 8;
      box.set(id, {x, y, w, h, rows: rowsText});
      x += w + MM_GAPX; rowH = Math.max(rowH, h); maxX = Math.max(maxX, x - MM_GAPX);
      if (++col % perRow === 0){ x = MM_PAD; y += rowH + MM_GAPY; rowH = 0; }
    });
    const H = (rowH ? y + rowH : y - MM_GAPY) + MM_PAD, W = maxX + MM_PAD;
    let out = '';
    rels.forEach(r => {
      const a = box.get(r.from), b = box.get(r.to);
      if (!a || !b) return;
      const x1 = a.x + a.w / 2, y1 = a.y + a.h / 2, x2 = b.x + b.w / 2, y2 = b.y + b.h / 2;
      out += '<path d="M' + x1 + ' ' + y1 + ' L' + x2 + ' ' + y2 + '" stroke="var(--accent-line)" '
           + 'stroke-width="1.2" fill="none" marker-end="url(#mmArrow)"/>';
      if (r.label){
        out += '<text x="' + ((x1 + x2) / 2) + '" y="' + ((y1 + y2) / 2 - 4) + '" text-anchor="middle" '
             + 'font-size="10" fill="var(--muted)">' + esc(r.label) + '</text>';
      }
    });
    box.forEach((b, id) => {
      out += '<rect x="' + b.x + '" y="' + b.y + '" width="' + b.w + '" height="' + b.h + '" rx="9" '
           + 'fill="var(--surface-2)" stroke="var(--hair-2)"/>'
           + '<rect x="' + b.x + '" y="' + b.y + '" width="' + b.w + '" height="26" rx="9" fill="var(--surface-3)"/>'
           + '<text x="' + (b.x + 11) + '" y="' + (b.y + 17) + '" font-size="' + (MM_FONT + 1) + '" '
           + 'font-weight="600" fill="var(--accent-2)">' + esc(id) + '</text>';
      b.rows.forEach((r, i) => {
        out += '<text x="' + (b.x + 11) + '" y="' + (b.y + 26 + 16 + i * 17) + '" font-size="'
             + (MM_FONT - 1) + '" fill="var(--text-2)" font-family="var(--mono)">' + esc(r) + '</text>';
      });
    });
    return mmWrap(out, W, H);
  }

  function mmWrap(body, w, h){
    return '<div class="dgm"><svg viewBox="0 0 ' + Math.ceil(w) + ' ' + Math.ceil(h) + '" '
         + 'width="100%" preserveAspectRatio="xMidYMid meet" role="img" '
         + 'style="font-family:var(--sans);max-height:' + Math.ceil(h) + 'px">'
         + '<defs><marker id="mmArrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" '
         + 'markerHeight="7" orient="auto-start-reverse">'
         + '<path d="M0 0 L8 4 L0 8 z" fill="var(--hair-3)"/></marker></defs>'
         + body + '</svg></div>';
  }

  function mermaidSvg(code){
    try{
      const head = (code || '').trim().split('\n')[0] || '';
      if (/^erDiagram/i.test(head)) return mmErSvg(code);
      if (/^(flowchart|graph|stateDiagram)/i.test(head)) return mmFlowSvg(code, /\bLR\b|\bRL\b/i.test(head));
      if (/^sequenceDiagram/i.test(head)) return mmSeqSvg(code);
      if (/^pie\b/i.test(head)) return mmPie(code);
      return null;
    }catch(e){ return null; }      // a diagram we cannot draw must not break the message
  }

  // Participants across the top, one row per message or note, read top to bottom. Blocks
  // (loop, alt, opt, end) and activations are skipped: the messages still read in order.
  function mmSeqSvg(code){
    const ids = [], names = new Map(), rows = [];
    const meet = (id, name) => { id = id.trim(); if (!names.has(id)){ ids.push(id); names.set(id, id); } if (name) names.set(id, name); return id; };
    for (const raw of code.split('\n').slice(1)){
      const line = raw.trim();
      if (!line || line.startsWith('%%')) continue;
      let m = /^(?:participant|actor)\s+(.+?)(?:\s+as\s+(.+))?$/i.exec(line);
      if (m){ meet(m[1], m[2] && mmText(m[2])); continue; }
      m = /^note\s+(?:over|left of|right of)\s+([^:]+):\s*(.*)$/i.exec(line);
      if (m){ rows.push({note: m[1].split(',').map(id => meet(id)), text: mmText(m[2])}); continue; }
      m = /^([^\s:][^:]*?)\s*(-->>|->>|-->|->|--x|-x|--\)|-\))\s*[+-]?\s*([^:]+?)\s*:\s*(.*)$/.exec(line);
      if (m) rows.push({from: meet(m[1]), to: meet(m[3]), dashed: m[2].startsWith('--'), text: mmText(m[4])});
    }
    if (!ids.length || !rows.length || ids.length > 8 || rows.length > 80) return null;
    const span = r => Math.max(1, Math.abs(ids.indexOf(r.from) - ids.indexOf(r.to)));
    const col = Math.min(240, Math.max(140, ...ids.map(id => mmWidth(names.get(id), MM_FONT) + 32),
      ...rows.filter(r => !r.note).map(r => (mmWidth(r.text, MM_FONT - 1) + 24) / span(r))));
    const cx = id => 12 + col * (ids.indexOf(id) + .5), top = 50, rowH = 34;
    const W = 24 + col * ids.length, H = top + rows.length * rowH + 14;
    const fit = (s, room) => { const n = Math.max(4, Math.floor(room / (MM_FONT * 0.62))); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
    let out = '';
    ids.forEach(id => {
      const x = cx(id), w = col - 24, name = fit(names.get(id), w - 12);
      out += '<line x1="' + x + '" x2="' + x + '" y1="40" y2="' + (H - 6) + '" stroke="var(--hair-2)" stroke-dasharray="4 4"/>'
           + '<rect x="' + (x - w / 2) + '" y="8" width="' + w + '" height="32" rx="9" fill="var(--surface-2)" stroke="var(--hair-2)"/>'
           + '<text x="' + x + '" y="28" text-anchor="middle" font-size="' + (MM_FONT + 1) + '" font-weight="600" fill="var(--accent-2)">' + esc(name) + '</text>';
    });
    rows.forEach((r, k) => {
      const y = top + k * rowH + 22;
      if (r.note){
        const xs = r.note.map(cx), x0 = Math.min(...xs) - col * .4, x1 = Math.max(...xs) + col * .4;
        out += '<rect x="' + x0 + '" y="' + (y - 17) + '" width="' + (x1 - x0) + '" height="24" rx="6" fill="var(--surface-3)" stroke="var(--hair-2)"/>'
             + '<text x="' + ((x0 + x1) / 2) + '" y="' + (y - 1) + '" text-anchor="middle" font-size="' + (MM_FONT - 1) + '" fill="var(--text-2)">' + esc(fit(r.text, x1 - x0 - 12)) + '</text>';
        return;
      }
      const a = cx(r.from), b = cx(r.to), dash = r.dashed ? ' stroke-dasharray="5 4"' : '';
      if (a === b){
        out += '<path d="M' + a + ' ' + (y - 8) + ' h30 v12 h-28" fill="none" stroke="var(--hair-3)" stroke-width="1.2"' + dash + ' marker-end="url(#mmArrow)"/>'
             + '<text x="' + (a + 36) + '" y="' + (y + 2) + '" font-size="' + (MM_FONT - 1) + '" fill="var(--text-2)">' + esc(fit(r.text, col - 44)) + '</text>';
        return;
      }
      out += '<line x1="' + a + '" x2="' + (b + (b > a ? -2 : 2)) + '" y1="' + y + '" y2="' + y + '" stroke="var(--hair-3)" stroke-width="1.2"' + dash + ' marker-end="url(#mmArrow)"/>'
           + '<text x="' + ((a + b) / 2) + '" y="' + (y - 6) + '" text-anchor="middle" font-size="' + (MM_FONT - 1) + '" fill="var(--text-2)">' + esc(fit(r.text, Math.abs(b - a) - 12)) + '</text>';
    });
    return mmWrap(out, W, H);
  }

  // `pie title Pets` then `"Dogs" : 386` lines: the same donut a ```chart pie draws.
  function mmPie(code){
    const lines = code.split('\n'), labels = [], values = [];
    let title = (/\btitle\s+(.+)$/i.exec(lines[0]) || [])[1] || '';
    for (const raw of lines.slice(1)){
      const line = raw.trim(), t = /^title\s+(.+)$/i.exec(line);
      if (t){ title = t[1]; continue; }
      const m = /^"([^"]*)"\s*:\s*(-?[\d.]+)\s*$/.exec(line);
      if (m){ labels.push(m[1]); values.push(Number(m[2])); }
    }
    return chartCard(mmText(title), labels.length ? pieChart(labels, values) : null);
  }

  /* ---- Charts the model draws -----------------------------------------------------
     A ```chart block is JSON the chat model writes when an answer has numbers that rank,
     trend or split a whole: {"type":"bar"|"line"|"pie","title":"...","labels":[...],
     "values":[...]}, or for a line "series":[{"name":"...","values":[...]}]. Drawn as DOM
     nodes like the tool charts, so a label is never read as markup; a block that does not
     parse or does not add up stays a readable code block. */
  // The dark categorical slots in fixed order, checked against --surface (#0c1017) for
  // colour-blind separation and 3:1 contrast. One series keeps the page's accent.
  const SERIES_COLORS = ['#338ced','#e76624','#00a888','#d28e05','#e24d8b','#0aac23','#9887ef','#eb6263'];
  const CHART_LIMITS = {bar: 30, line: 120, pie: 24};
  function chartNum(v){
    if (typeof v === 'number') return v;
    if (typeof v === 'string' && /\d/.test(v)) return Number(v.replace(/[,\s$€£%]/g, ''));
    return NaN;   // null, a blank or a word is missing data, never zero
  }
  function chartFmt(v){return Math.abs(v)>=100?Math.round(v).toLocaleString():Math.abs(v)>=1||v===0?String(+v.toFixed(2)):String(+v.toPrecision(3));}
  function chartSpec(code){
    let s; try{ s = JSON.parse(code); }catch(e){ return null; }
    if (!s || typeof s !== 'object') return null;
    const type = String(s.type || s.kind || '').toLowerCase(), labels = Array.isArray(s.labels) ? s.labels.map(String) : [];
    const raw = Array.isArray(s.series) ? s.series : Array.isArray(s.values) ? [{name: '', values: s.values}] : [];
    const series = raw.filter(x => x && Array.isArray(x.values)).map(x => ({name: String(x.name || ''), values: x.values.map(chartNum)}));
    const n = labels.length;
    if (!CHART_LIMITS[type] || !n || n > CHART_LIMITS[type] || !series.length || series.length > SERIES_COLORS.length) return null;
    if (series.some(x => x.values.length !== n || !x.values.every(Number.isFinite))) return null;
    return {type, title: String(s.title || ''), labels, series};
  }
  function chartBlock(code){
    const s = chartSpec(code);
    if (!s) return null;
    const one = s.series.length === 1 ? s.series[0].values : null;
    const svg = s.type === 'line' ? lineChart(s.labels, s.series)
              : !one ? null
              : s.type === 'bar' ? barChart({title: '', labels: s.labels, values: one})
              : pieChart(s.labels, one);
    return chartCard(s.title, svg);
  }
  /* ---- Pictures from the web ------------------------------------------------------
     A ```picture block names a real thing ("Eiffel Tower"). The server finds a photo on
     Wikimedia Commons and keeps it with its credit, and the reply shows it from /api/image,
     so the CSP stays img-src 'self'. Asked once per phrase: a streaming reply re-renders on
     every chunk, and a reopened chat is answered from the server's copy. A phrase with no
     picture leaves nothing behind rather than a broken frame. */
  const pictureLookups = new Map();
  function pictureSlot(code){
    const q = String(code || '').trim().split('\n')[0].trim().slice(0, 120);
    return q ? '<div class="webpic" data-q="' + esc(q) + '"></div>' : null;
  }
  function lookupPicture(q){
    const key = q.toLowerCase();
    if (!pictureLookups.has(key)) pictureLookups.set(key, fetch('/api/picture', {method: 'POST',
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({query: q})})
      .then(r => r.json()).catch(() => ({ok: false})));
    return pictureLookups.get(key);
  }
  async function fillPicture(slot){
    const d = await lookupPicture(slot.dataset.q);
    if (!slot.isConnected) return;
    if (!d || !d.ok || !d.name){ slot.remove(); return; }
    const img = document.createElement('img');
    img.src = '/api/image?name=' + encodeURIComponent(d.name); img.alt = d.title || slot.dataset.q;
    img.addEventListener('error', () => slot.remove());
    const cap = document.createElement('div'); cap.className = 'credit';
    cap.textContent = [d.title, d.credit && 'Photo: ' + d.credit, d.license].filter(Boolean).join(' · ');
    if (d.source){
      const a = document.createElement('a'); a.href = d.source; a.target = '_blank'; a.rel = 'noopener noreferrer';
      a.textContent = 'Wikimedia Commons'; cap.append(cap.textContent ? ' · ' : '', a);
    }
    slot.replaceChildren(img); decorate(slot); slot.appendChild(cap);
  }
  function chartCard(title, svg){
    if (!svg) return null;
    if (title) svg.setAttribute('aria-label', title + ' - ' + svg.getAttribute('aria-label'));
    return '<div class="dgm chart">' + (title ? '<div class="ctitle">' + esc(title) + '</div>' : '') + svg.outerHTML + '</div>';
  }
  function chartSvg(W, H, kind, label){
    const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H); svg.setAttribute('class', 'fchart ' + kind);
    svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label);
    const add = (tag, attrs, text, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; (parent || svg).appendChild(e); return e; };
    return {svg, add};
  }
  // A legend row (two or more series), wrapping onto a second line when the names run long.
  function chartLegend(add, names, x0, y0, right){
    let x = x0, y = y0;
    names.forEach((name, k) => {
      const w = 22 + mmWidth(name, 11);
      if (x + w > right && x > x0){ x = x0; y += 18; }
      add('rect', {x, y: y - 8, width: 12, height: 4, rx: 2, style: 'fill:' + SERIES_COLORS[k]});
      add('text', {x: x + 17, y: y - 2, 'font-size': 11, style: 'fill:var(--text-2);font-family:var(--sans)'}, name);
      x += w + 14;
    });
    return y;
  }
  function lineChart(labels, series){
    const n = labels.length, multi = series.length > 1;
    if (n < 2) return null;
    const names = series.map((s, k) => s.name || 'Series ' + (k + 1));
    const all = [].concat(...series.map(s => s.values));
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi === lo){ const d = Math.max(Math.abs(hi) * .05, 1); hi += d; lo -= d; }
    const pad = (hi - lo) * .08, top = hi + pad, bottom = lo - pad, W = 600, L = 52, R = 14, B = 24;
    const {svg, add} = chartSvg(W, 1, 'lchart', 'Line chart: ' + names.join(', ') + ' across ' + n + ' points');
    const T = multi ? chartLegend(add, names, L, 14, W - R) + 14 : 12, H = T + 170 + B;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    const x = i => L + (W - L - R) * i / (n - 1), y = v => T + (H - T - B) * (1 - (v - bottom) / (top - bottom));
    [lo, (lo + hi) / 2, hi].forEach(v => {
      add('line', {x1: L, x2: W - R, y1: y(v), y2: y(v), style: 'stroke:var(--hair);stroke-width:1'});
      add('text', {x: L - 6, y: y(v) + 3, 'text-anchor': 'end', 'font-size': 10, style: 'fill:var(--muted);font-family:var(--sans)'}, chartFmt(v));
    });
    const step = Math.max(1, Math.ceil(n / 7));
    for (let i = 0; i < n; i += step){
      if (i && n - 1 - i < step * .6) continue;   // too close to the last label, which always shows
      add('text', {x: x(i), y: H - 7, 'text-anchor': i ? 'middle' : 'start', 'font-size': 10, style: 'fill:var(--muted);font-family:var(--sans)'}, labels[i].slice(0, 14));
    }
    add('text', {x: x(n - 1), y: H - 7, 'text-anchor': 'end', 'font-size': 10, style: 'fill:var(--muted);font-family:var(--sans)'}, labels[n - 1].slice(0, 14));
    series.forEach((s, k) => {
      const color = multi ? SERIES_COLORS[k] : 'var(--accent)';
      add('polyline', {points: s.values.map((v, i) => x(i) + ',' + y(v)).join(' '), style: 'fill:none;stroke:' + color + ';stroke-width:2;stroke-linejoin:round;stroke-linecap:round'});
      if (n <= 40) s.values.forEach((v, i) => {
        const dot = add('circle', {cx: x(i), cy: y(v), r: 3.2, style: 'fill:' + color + ';stroke:var(--surface);stroke-width:1.5'});
        add('title', {}, (multi ? names[k] + ' · ' : '') + labels[i] + ': ' + chartFmt(v), dot);
      });
    });
    return svg;
  }
  // A donut, largest slice first; past eight slices the smallest fold into "Other".
  function pieChart(labels, values){
    if (values.some(v => !Number.isFinite(v) || v < 0)) return null;
    let items = labels.map((l, i) => ({l, v: values[i]})).filter(it => it.v > 0).sort((a, b) => b.v - a.v);
    const total = items.reduce((t, it) => t + it.v, 0);
    if (!items.length || !total) return null;
    if (items.length > 8) items = items.slice(0, 7).concat({l: 'Other', v: items.slice(7).reduce((t, it) => t + it.v, 0)});
    const R0 = 88, R1 = 52, C = 100, W = 600, H = Math.max(2 * C, items.length * 24 + 24);
    const {svg, add} = chartSvg(W, H, 'pchart', 'Pie chart: ' + items.length + ' slices');
    const pct = v => { const p = v / total * 100; return p < 1 ? '<1%' : Math.round(p) + '%'; };
    const pt = (a, r) => (C + r * Math.sin(a)).toFixed(2) + ' ' + (C - r * Math.cos(a)).toFixed(2);
    let a = 0;
    items.forEach((it, k) => {
      const b = a + it.v / total * 2 * Math.PI, big = b - a > Math.PI ? 1 : 0, color = SERIES_COLORS[k];
      const slice = items.length === 1
        ? add('circle', {cx: C, cy: C, r: (R0 + R1) / 2, style: 'fill:none;stroke:' + color + ';stroke-width:' + (R0 - R1)})
        : add('path', {d: 'M' + pt(a, R0) + ' A' + R0 + ' ' + R0 + ' 0 ' + big + ' 1 ' + pt(b, R0) + ' L' + pt(b, R1) + ' A' + R1 + ' ' + R1 + ' 0 ' + big + ' 0 ' + pt(a, R1) + ' Z',
                       style: 'fill:' + color + ';stroke:var(--surface);stroke-width:2'});
      add('title', {}, it.l + ': ' + chartFmt(it.v) + ' (' + pct(it.v) + ')', slice);
      const ly = (H - items.length * 24) / 2 + k * 24 + 16, name = it.l.length > 30 ? it.l.slice(0, 29) + '…' : it.l;
      add('rect', {x: 2 * C + 40, y: ly - 9, width: 10, height: 10, rx: 2, style: 'fill:' + color});
      add('text', {x: 2 * C + 58, y: ly, 'font-size': 12, style: 'fill:var(--text-2);font-family:var(--sans)'}, name);
      add('text', {x: W - 8, y: ly, 'text-anchor': 'end', 'font-size': 12, style: 'fill:var(--muted);font-family:var(--sans)'}, chartFmt(it.v) + ' · ' + pct(it.v));
      a = b;
    });
    return svg;
  }

  function mdToHtml(src){
    // Display maths is lifted out first for the same reason as a fence: it spans lines.
    const maths=[]; src=String(src)
      .replace(/\\\[([\s\S]*?)\\\]/g,(m,x)=>{maths.push(x);return '@@M'+(maths.length-1)+'@@';})
      .replace(/\$\$([\s\S]*?)\$\$/g,(m,x)=>{maths.push(x);return '@@M'+(maths.length-1)+'@@';});
    const fences=[]; src=String(src).replace(/```(\w*)\n?([\s\S]*?)```/g,(m,l,c)=>{fences.push({lang:(l||'').toLowerCase(),code:c});return '@@F'+(fences.length-1)+'@@';});
    let html='',list=null; const close=()=>{if(list){html+='</'+list+'>';list=null;}};
    const rows=src.split('\n');
    const cells=r=>r.trim().replace(/^\||\|$/g,'').split('|').map(c=>c.trim());
    for(let i=0;i<rows.length;i++){
      const raw=rows[i], t=raw.trim();
      let m;
      // | a | b | over |---|---| becomes a real table, so data stops arriving as prose
      if(t.startsWith('|')&&/^\|[\s:|-]+\|?$/.test((rows[i+1]||'').trim())){
        close();
        const head=cells(t); i++;
        let body='';
        while(i+1<rows.length&&rows[i+1].trim().startsWith('|')){
          body+='<tr>'+cells(rows[++i]).map(c=>'<td>'+inline(c)+'</td>').join('')+'</tr>';
        }
        html+='<div class="tw"><table><thead><tr>'+head.map(c=>'<th>'+inline(c)+'</th>').join('')+'</tr></thead><tbody>'+body+'</tbody></table></div>';
        continue;
      }
      if(/^@@M\d+@@$/.test(t)){close();html+='<div class="mathblock">'+mathToHtml(esc(maths[+t.slice(3,-2)]))+'</div>';continue;}
      if(/^@@F\d+@@$/.test(t)){close();const f=fences[+t.slice(3,-2)];
        const drawn=f.lang==='mermaid'?mermaidSvg(f.code):f.lang==='chart'?chartBlock(f.code):f.lang==='picture'?pictureSlot(f.code):null;
        // An unsupported diagram stays a readable code block rather than vanishing.
        html+=drawn||('<pre><code'+(f.lang?' data-lang="'+esc(f.lang)+'"':'')+'>'+esc(f.code)+'</code></pre>');continue;}
      if((m=raw.match(/^(#{1,3})\s+(.*)$/))){close();const lv=Math.min(m[1].length+2,4);html+='<h'+lv+'>'+inline(m[2])+'</h'+lv+'>';continue;}
      if((m=raw.match(/^\s*[-*]\s+(.*)$/))){if(list!=='ul'){close();html+='<ul>';list='ul';}html+='<li>'+inline(m[1])+'</li>';continue;}
      if((m=raw.match(/^\s*\d+\.\s+(.*)$/))){if(list!=='ol'){close();html+='<ol>';list='ol';}html+='<li>'+inline(m[1])+'</li>';continue;}
      if(t===''){close();continue;}
      close();html+='<p>'+inline(raw)+'</p>';
    }
    close();return html;
  }

  /* suggestions */
  const SUG=[["Get oriented","What can you do?"],["Summarize","Summarize the README",1],["Research","Research local-first AI agents"],["Memory","What do you remember about me?"]];
  const suggest=document.getElementById('suggest');
  SUG.forEach(([t,q,dev])=>{const c=document.createElement('button');c.type='button';c.className='scard'+(dev?' devonly':'');c.title=t;c.textContent=q;c.onclick=()=>send(q);suggest.appendChild(c);});

  /* sessions (localStorage), one set per account. Nothing is read or written until /api/me
     says who is signed in (loadChats): one origin-wide key let a personal account reopen the
     owner's chats in the same browser. */
  let sessions=[], current=null, chatKey=null;
  function readChats(key){
    try{const saved=JSON.parse(localStorage.getItem(key)||'[]');
      return Array.isArray(saved)?saved.filter(s=>s&&typeof s.id==='string'&&Array.isArray(s.msgs)).slice(0,40):[];}
    catch(e){hint.textContent='Saved chat history could not be read. You can still start a new chat.';return [];}
  }
  // Keyed by account id, not name: a deleted account's name can be given to someone new. With
  // sign-in off there is one set, under the original key. Chats from before sign-in was set up
  // were the owner's, so the first developer to open the app adopts them and a personal account
  // never sees them. Separation, not secrecy: anyone using the same browser profile can read
  // its storage, so separate people need separate profiles or devices.
  function loadChats(accountId,developer){
    const key=accountId?'jarvis_sessions:'+accountId:'jarvis_sessions';
    let saved=readChats(key),adopted=false;
    if(accountId&&developer&&!saved.length){saved=readChats('jarvis_sessions');adopted=saved.length>0;}
    // A chat begun before we knew who is signed in is theirs: keep it on top.
    sessions=sessions.filter(s=>!saved.some(o=>o.id===s.id)).concat(saved).slice(0,40);
    chatKey=key;saveSessions();renderSessions();
    if(adopted){try{if(localStorage.getItem(key))localStorage.removeItem('jarvis_sessions');}catch(e){}}
  }
  function saveSessions(){sessions=sessions.slice(0,40);
    if(!chatKey)return;   // not known yet whose they are: memory only until it is
    // Incognito sessions stay in memory: they are filtered out of everything written to disk.
    const keep=sessions.filter(s=>!s.ghost);
    try{localStorage.setItem(chatKey,JSON.stringify(keep));}
    catch(e){
      // Over quota: the tool-data digests and saved charts are the expendable part — drop them and retry once.
      sessions.forEach(s=>s.msgs.forEach(m=>{delete m.extra;delete m.chart;if(m.atts)m.atts.forEach(a=>{if(a&&typeof a==='object')a.thumb='';});}));
      try{localStorage.setItem(chatKey,JSON.stringify(keep));}
      catch(e2){hint.textContent='Chat could not be saved: browser storage is full or unavailable.';}
    }}
  function renderSessions(){
    sessionsEl.innerHTML='';
    const q=(chatSearchEl&&chatSearchEl.value||'').trim().toLowerCase();
    const shown=q?sessions.filter(s=>(s.title||'').toLowerCase().includes(q)||(s.msgs||[]).some(m=>String(m.text||'').toLowerCase().includes(q))):sessions;
    if(q&&!shown.length){const none=document.createElement('div');none.className='sessnone';none.textContent='No chats match “'+q+'”';sessionsEl.appendChild(none);}
    shown.forEach(s=>{
      const row=document.createElement('div');row.className='sessrow'+(s.id===current?' active':'');
      const b=document.createElement('button');b.className='sess';
      b.innerHTML=(s.ghost?'<span class="ghosttag">incognito</span>':'')+esc(s.title||'New chat');
      b.title=s.title||'New chat';
      b.onclick=()=>{loadSession(s.id);closeChats();};
      const del=document.createElement('button');del.className='sessdel';del.type='button';
      del.setAttribute('aria-label','Delete this chat');del.title='Delete this chat';
      del.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';
      del.onclick=ev=>{ev.stopPropagation();deleteSession(s.id);};
      row.appendChild(b);row.appendChild(del);sessionsEl.appendChild(row);
    });
  }
  function deleteSession(id){
    const i=sessions.findIndex(s=>s.id===id); if(i<0)return;
    const wasCurrent=sessions[i].id===current;
    sessions.splice(i,1); saveSessions();
    // Deleting the open chat leaves nothing on screen, so open the next one or start fresh.
    if(wasCurrent){ if(sessions.length){loadSession(sessions[0].id);} else {newSession();} }
    else renderSessions();
  }
  // Incognito: the session lives in memory only. saveSessions() never writes it, so it is
  // gone on reload and never reaches localStorage.
  function newSession(ghost){
    const s={id:uuid(),title:'',msgs:[]};
    if(ghost)s.ghost=true;
    sessions.unshift(s);current=s.id;
    document.body.classList.toggle('ghosting',!!ghost);
    saveSessions();renderSessions();chat.innerHTML='';chat.appendChild(emptyEl());
  }
  function curSession(){return sessions.find(s=>s.id===current);}
  // The whole session goes to the server (it chunks and budgets the context), capped at
  // the API's 100-turn limit and a sane per-message size so a pasted document can't
  // balloon the request.
  // A reply's `extra` is a bounded digest of the tool data behind it (the "details" pane),
  // so "summarize this" after `read file …` has the file text, not just the status line.
  function sessionHistory(s){return s?s.msgs.slice(-80).map(m=>({role:m.role==='bot'?'assistant':'user',text:(String(m.text||'')+(m.extra?'\n'+m.extra:'')).slice(0,40000)})):[];}
  function dataDigest(data){try{const d=Object.assign({},data||{});['planner','messages','sources','fields','fill_preview','field_mappings','results'].forEach(k=>delete d[k]);return Object.keys(d).length?('[tool result data, context only - not a format to imitate] '+JSON.stringify(d).slice(0,2000)):'';}catch(e){return '';}}
  function loadSession(id){current=id;const s=curSession();document.body.classList.toggle('ghosting',!!(s&&s.ghost));chat.innerHTML='';if(!s||!s.msgs.length){chat.appendChild(emptyEl());}else{s.msgs.forEach(m=>{const node=renderMsg(m.role,m.text,m.atts,m.at);if(m.recording)renderRecording(node,s,m);const chart=m.chart&&drawChart(m.chart);if(chart)node.querySelector('.md').after(chart);});}renderSessions();}
  let emptyNode=document.getElementById('empty');
  function emptyEl(){const el=emptyNode.cloneNode(true);el.querySelectorAll('.scard').forEach((b,i)=>b.onclick=()=>send(SUG[i][1]));return el;}
  function closeChats(){document.body.classList.remove('showChats');document.getElementById('mobileChats').setAttribute('aria-expanded','false');}
  document.getElementById('mobileChats').onclick=()=>{const open=document.body.classList.toggle('showChats');document.getElementById('mobileChats').setAttribute('aria-expanded',String(open));document.querySelector('.left').style.top=document.querySelector('header').getBoundingClientRect().bottom+'px';if(open)document.getElementById('newChat').focus();};
  document.getElementById('newChat').onclick=()=>{newSession();closeChats();};
  document.getElementById('newGhost').onclick=()=>{newSession(true);closeChats();hint.textContent='Incognito chat — this conversation is not saved in this browser.';};

  // --- things that only exist in a SECURE context --------------------------------------
  // Reached over http on a LAN address — which is how a phone reaches it — the page is not
  // a secure context: `crypto.randomUUID`, `navigator.clipboard` and `navigator.mediaDevices`
  // are all undefined. send() called crypto.randomUUID() on its first line, threw, and the
  // send button did nothing at all: no request, no error, no clue. Only localhost and https
  // qualify, so this cannot be fixed by configuration.
  function uuid(){
    if(typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    const b = new Uint8Array(16);
    if(typeof crypto !== 'undefined' && crypto.getRandomValues) crypto.getRandomValues(b);  // fine on http
    else for(let i=0;i<16;i++) b[i] = Math.floor(Math.random()*256);
    b[6]=(b[6]&0x0f)|0x40; b[8]=(b[8]&0x3f)|0x80;                       // shape it as a v4
    const h=Array.from(b, x => x.toString(16).padStart(2,'0')).join('');
    return h.slice(0,8)+'-'+h.slice(8,12)+'-'+h.slice(12,16)+'-'+h.slice(16,20)+'-'+h.slice(20);
  }
  function copyText(text){
    if(navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text).then(()=>true,()=>false);
    try{  // the old selection trick still works without a secure context
      const t=document.createElement('textarea');t.value=text;t.style.cssText='position:fixed;opacity:0';
      document.body.appendChild(t);t.select();document.execCommand('copy');t.remove();
      return Promise.resolve(true);
    }catch(e){ return Promise.resolve(false); }
  }

  /* messages */
  function clearEmpty(){const e=chat.querySelector('.empty');if(e)e.remove();}
  // A replayed message must show when it was sent, not when the page was reloaded, so
  // the moment is stored with the message and passed back in here.
  function stampText(at){
    const d=at?new Date(at):new Date();
    if(isNaN(d.getTime()))return '';
    const today=new Date(); const sameDay=d.toDateString()===today.toDateString();
    const clock=d.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
    return sameDay?clock:d.toLocaleDateString([],{month:'short',day:'numeric'})+' · '+clock;
  }
  function renderMsg(role,text,atts,at){
    clearEmpty();
    const m=document.createElement('div');m.className='msg '+role;
    m.innerHTML=(role==='user'?'':'<div class="av">J</div>')+'<div class="content"><div class="who">'+(role==='user'?'You':'J.A.R.V.I.S')+'</div><div class="md"></div></div>';
    if(role==='user')m.querySelector('.md').innerHTML=esc(text).replace(/\n/g,'<br>');else setMd(m.querySelector('.md'),text);
    if(atts&&atts.length){const box=node('div','atts');atts.forEach(a=>box.appendChild(attachmentTile(a,'att')));m.querySelector('.content').appendChild(box);}
    m.querySelector('.content').appendChild(msgActions(m,role,text));
    const stamp=document.createElement('div');stamp.className='stamp';
    const when=at?new Date(at):new Date();
    stamp.textContent=stampText(at);
    if(!isNaN(when.getTime()))stamp.title=when.toLocaleString();
    m.querySelector('.content').appendChild(stamp);
    chat.appendChild(m);chat.scrollTop=chat.scrollHeight;return m;
  }
  function thinking(tier){clearEmpty();const m=document.createElement('div');m.className='msg bot';const note=tier==='ultra'?'<span class="tiernote">reasoning model — this can take a moment</span>':tier==='smart'?'<span class="tiernote">smart model</span>':'';m.innerHTML='<div class="av">J</div><div class="content"><div class="who">J.A.R.V.I.S</div><div class="md"><span class="think" role="status" aria-label="Working"><i></i></span>'+note+'</div></div>';chat.appendChild(m);chat.scrollTop=chat.scrollHeight;return m;}
  function setBusy(b,tier){if(b&&!busy)wakeBusyEpoch++;busy=b;reactor.classList.toggle('busy',b);setCore(b?'thinking':(voiceActive?'listening':'idle'),tier);
    sendBtn.innerHTML=b?STOP_ICON:SEND_ICON; sendBtn.title=b?'Stop':'Send';sendBtn.setAttribute('aria-label',sendBtn.title); sendBtn.classList.toggle('stop',b);}
  let currentRequest=null;
  function stopGen(){twCancel=true;if(currentRequest){fetch('/api/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:currentRequest})}).catch(()=>{hint.textContent='Could not reach the server to confirm stopping.';});}if(currentAbort){currentAbort.abort();}}
  // Typewriter reveal for instant (non-streamed) results — local command output
  // arrives as one block, so animate it like a streamed reply for a consistent feel.
  let twCancel=false;

  // A risky action asks before it runs. The server is already blocking a worker thread on
  // the answer, and no answer means no — so this must not be dismissable by accident.
  function showApproval(req){
    if(!req||!req.id)return;
    let host=document.getElementById('approvals');
    if(!host){host=document.createElement('div');host.id='approvals';document.body.appendChild(host);}
    if(host.querySelector('[data-ap="'+req.id+'"]'))return;
    const card=document.createElement('div');
    card.className='apcard';card.setAttribute('data-ap',req.id);
    card.setAttribute('role','alertdialog');card.setAttribute('aria-live','assertive');
    const head=document.createElement('h4');
    head.textContent=(req.risk||'high')+' risk — approve?';
    const act=document.createElement('div');act.className='apact';act.textContent=req.action||'';
    card.appendChild(head);card.appendChild(act);
    if(req.reason){const why=document.createElement('div');why.className='apwhy';why.textContent=req.reason;card.appendChild(why);}
    if(req.preview){const pre=document.createElement('div');pre.className='appre';pre.textContent=req.preview;card.appendChild(pre);}
    const row=document.createElement('div');row.className='aprow';
    const no=document.createElement('button');no.className='apbtn';no.textContent='Deny';
    const yes=document.createElement('button');yes.className='apbtn yes';yes.textContent='Approve';
    let answered=false;
    async function answer(ok){
      if(answered)return; answered=true;
      yes.disabled=no.disabled=true;
      try{await fetch('/api/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:req.id,approved:ok})});}catch(e){}
      card.remove();
    }
    no.onclick=()=>answer(false); yes.onclick=()=>answer(true);
    row.appendChild(no);row.appendChild(yes);card.appendChild(row);
    host.appendChild(card);
    // Deny, not Approve: the card arrives while you may be typing, and the next Enter pressed
    // the focused button - a CRITICAL "run command" was approved by a keystroke meant for chat.
    no.focus();
  }

  /* ---- reminders: deliver what is due ----
     Reminders used to be stored, confirmed and never delivered - nothing read the due list
     on its own. This asks /api/reminders and raises, for each newly due one, a card, a
     chime, a browser notification and, in voice mode, speech. The server's `next_in` sets
     the next look, so a 30-second timer goes off on time without polling every second. A
     setTimeout rather than pollWhenVisible: a reminder matters most in a background tab. */
  const REM_KEY='jarvisAnnouncedReminders';
  let remAnnounced=new Set(), remTimer=null;
  try{remAnnounced=new Set(JSON.parse(localStorage.getItem(REM_KEY)||'[]'));}catch(e){}
  function remSave(){try{localStorage.setItem(REM_KEY,JSON.stringify([...remAnnounced].slice(-200)));}catch(e){}}
  function remPermission(){try{if('Notification' in window&&Notification.permission==='default')Notification.requestPermission();}catch(e){}}
  function chime(){
    try{
      const C=window.AudioContext||window.webkitAudioContext;if(!C)return;
      const ac=chime.ctx||(chime.ctx=new C());if(ac.state==='suspended')ac.resume();
      [[0,784],[0.22,1046.5]].forEach(([at,hz])=>{
        const o=ac.createOscillator(),g=ac.createGain(),t=ac.currentTime+at;
        o.type='sine';o.frequency.value=hz;g.gain.setValueAtTime(0.0001,t);
        g.gain.exponentialRampToValueAtTime(0.18,t+0.02);g.gain.exponentialRampToValueAtTime(0.0001,t+0.35);
        o.connect(g).connect(ac.destination);o.start(t);o.stop(t+0.4);
      });
    }catch(e){}
  }
  async function remAct(r,action,card){
    card.querySelectorAll('button').forEach(b=>b.disabled=true);
    try{await fetch('/api/reminders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id:r.id,minutes:10})});}catch(e){}
    card.remove();remLayout();checkReminders();
  }
  // Every due reminder had its own card and nothing limited the stack: five due at once, as a
  // phone opened after a while away gets them, covered the whole chat - and the settings
  // popover - and each had to be dismissed alone. A few show; the rest are counted on one card
  // that can show them all or dismiss them all. Dismissing stays what it was: the card only.
  const REM_SHOWN = 3, REM_SHOWN_NARROW = 1, remNarrow = matchMedia('(max-width: 700px)');
  function remLayout(){
    const host=document.getElementById('remtray'); if(!host)return;
    const cards=[...host.querySelectorAll('[data-rem]')], all=host.classList.contains('remall');
    const cap=remNarrow.matches?REM_SHOWN_NARROW:REM_SHOWN;
    cards.forEach((card,i)=>card.classList.toggle('remhide',!all&&i>=cap));
    let more=host.querySelector('[data-rem-more]');
    if(cards.length<=cap){if(more)more.remove();host.classList.remove('remall');return;}
    if(!more){
      more=document.createElement('div');more.className='remcard';more.setAttribute('data-rem-more','');
      const msg=document.createElement('div');msg.className='remmsg';
      const row=document.createElement('div');row.className='aprow';
      const toggle=document.createElement('button');toggle.className='apbtn';
      const clear=document.createElement('button');clear.className='apbtn';clear.textContent='Dismiss all';
      toggle.onclick=()=>{host.classList.toggle('remall');remLayout();};
      clear.onclick=()=>{host.querySelectorAll('[data-rem]').forEach(c=>c.remove());remLayout();};
      row.append(toggle,clear);more.append(msg,row);
    }
    host.appendChild(more);
    const hidden=cards.length-cap;
    more.querySelector('.remmsg').textContent=all?cards.length+' reminders':'+'+hidden+' more reminder'+(hidden===1?'':'s');
    more.querySelector('.apbtn').textContent=all?'Show fewer':'Show all';
  }
  try{remNarrow.addEventListener('change',remLayout);}catch(e){}
  function remTray(){
    let host=document.getElementById('remtray');
    if(!host){host=document.createElement('div');host.id='remtray';document.body.appendChild(host);}
    return host;
  }
  // Voice notices used to be written to #vtrans, inside the #voice panel that has been
  // display:none since f6a145d - so "voice interruption is off", a blocked microphone and a
  // broken speech engine all told nobody. The tray is fixed to the window, so it shows in
  // every layout and on a phone. One at a time, and never chimed or spoken: the microphone
  // may be listening. voiceNotice('') clears it.
  function voiceNotice(text){
    const old=document.querySelector('#remtray [data-voice-notice]');
    if(old&&old.dataset.voiceNotice===text)return;          // the same notice again: leave it be
    if(old)old.remove();
    if(!text)return;
    const card=document.createElement('div');card.className='remcard';card.dataset.voiceNotice=text;card.setAttribute('role','alert');
    const head=document.createElement('h4');head.textContent='Voice';
    const msg=document.createElement('div');msg.className='remmsg';msg.textContent=text;
    const row=document.createElement('div');row.className='aprow';
    const dismiss=document.createElement('button');dismiss.className='apbtn';dismiss.textContent='Dismiss';
    dismiss.onclick=()=>card.remove();
    row.append(dismiss);card.append(head,msg,row);remTray().appendChild(card);
  }
  // A reminders file that could not be read answered nothing, the poll swallowed that, and
  // due reminders silently stopped. The server's reason shows until a poll reads it again.
  function remNotice(text){
    const old=document.querySelector('#remtray [data-rem-notice]');
    if(old&&old.dataset.remNotice===text)return;
    if(old)old.remove();
    if(!text)return;
    const card=document.createElement('div');card.className='remcard';card.dataset.remNotice=text;card.setAttribute('role','alert');
    const head=document.createElement('h4');head.textContent='Reminders';
    const msg=document.createElement('div');msg.className='remmsg';msg.textContent=text;
    card.append(head,msg);remTray().appendChild(card);
  }
  function showReminder(r){
    const host=remTray();
    if(host.querySelector('[data-rem="'+r.id+'"]'))return false;
    const card=document.createElement('div');card.className='remcard';card.setAttribute('data-rem',String(r.id));card.setAttribute('role','alert');
    const head=document.createElement('h4');head.textContent='Reminder'+(r.due_spoken?' · '+r.due_spoken:'');
    const msg=document.createElement('div');msg.className='remmsg';msg.textContent=r.message||'';
    const row=document.createElement('div');row.className='aprow';
    const dismiss=document.createElement('button');dismiss.className='apbtn';dismiss.textContent='Dismiss';
    const snooze=document.createElement('button');snooze.className='apbtn';snooze.textContent='Snooze 10 min';
    const done=document.createElement('button');done.className='apbtn remdone';done.textContent='Done';
    dismiss.onclick=()=>{card.remove();remLayout();}; snooze.onclick=()=>remAct(r,'snooze',card); done.onclick=()=>remAct(r,'done',card);
    row.append(dismiss,snooze,done);card.append(head,msg,row);host.appendChild(card);remLayout();
    if(voiceActive)enqueueTTS('Reminder: '+(r.message||''));
    return true;
  }
  // One chime and one notification for everything that fell due together. Each card chimed
  // at the same instant, so five due at once - a phone opened after a while away - played
  // five copies of one tone on top of each other, at 0.9 of full scale, and raised five
  // system notifications.
  function announceReminders(fresh){
    const shown=fresh.filter(showReminder);
    if(!shown.length)return;
    chime();
    try{if('Notification' in window&&Notification.permission==='granted'){
      const one=shown.length===1;
      new Notification(one?'J.A.R.V.I.S reminder':shown.length+' J.A.R.V.I.S reminders',
        {body:shown.map(r=>r.message||'').join(' · ').slice(0,240),tag:one?'jarvis-rem-'+shown[0].id:'jarvis-rem-batch'});
    }}catch(e){}
  }
  async function checkReminders(){
    clearTimeout(remTimer);
    let d=null;
    try{d=await (await fetch('/api/reminders')).json();}catch(e){}
    if(d)remNotice(d.ok?'':(d.message||'Your reminders could not be read.'));
    const fresh=[];
    if(d&&d.ok)(d.due||[]).forEach(r=>{
      const key=r.id+'@'+r.due_at;
      if(remAnnounced.has(key))return;
      remAnnounced.add(key);fresh.push(r);
    });
    if(fresh.length){remSave();announceReminders(fresh);}
    const next=d&&d.next_in!=null?Math.min(30,Math.max(1,d.next_in+0.3)):30;
    remTimer=setTimeout(checkReminders,next*1000);
  }
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkReminders();});
  checkReminders();

  function typewriter(el,text){
    twCancel=false;
    const total=text.length;
    if(total>4000||reducedMotion.matches||!typeAnim){setMd(el,text);return;}   // long output, reduced motion, or turned off
    // 160 ticks at 16ms was ~2.5s of deliberate delay on every local result, which is
    // most of what a fast command costs. ~28 ticks reads as alive without being a wait.
    const step=Math.max(2,Math.ceil(total/28));
    let i=0;
    (function tick(){
      if(twCancel){setMd(el,text);return;}
      i=Math.min(total,i+step);
      el.innerHTML=mdToHtml(text.slice(0,i));
      chat.scrollTop=chat.scrollHeight;
      if(i<total)setTimeout(tick,16); else setMd(el,text);
    })();
  }

  /* composer */
  function auto(){ta.style.height='auto';ta.style.height=Math.min(ta.scrollHeight,150)+'px';}
  ta.addEventListener('input',auto);
  ta.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send(ta.value);}});
  sendBtn.onclick=()=>{ if(busy){stopGen();} else {send(ta.value);} };
  // agent-mode toggle
  // `team`: a planner on the strongest model hands parts of the goal to helper agents (/team).
  let teamMode=false;
  function setAgentMode(on,team){agentMode=on;teamMode=!!(on&&team);agentBtn.classList.toggle('on',on);agentBtn.classList.toggle('team',teamMode);
    ta.placeholder=on?(teamMode?'Give the team a goal — a planner splits it between helper agents…':'Give J.A.R.V.I.S a goal — it will plan and act over multiple steps…'):'Message J.A.R.V.I.S…  ( / for commands )';
    hint.textContent=on?(teamMode?'Team mode — a planner hands parts of the goal to helper agents, and each step shows which agent took it. High-risk steps still ask you first.':'Agent mode — plans, runs tools, and observes step by step. High-risk steps still ask you first.'):'Guarded mode — high-risk actions ask before they run. Enter to send · Shift+Enter newline · Esc to stop · Ctrl+K new chat · Ctrl+Space to talk.';}
  agentBtn.onclick=()=>setAgentMode(!agentMode);
  // keyboard shortcuts
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'){closeChats();
      const nv=document.getElementById('noteViewer'); if(nv.classList.contains('open')){nv.classList.remove('open');return;}
      if(sysDrawer.classList.contains('open')){setDrawer(false);return;}
      if(orbFocus&&!busy&&!voiceActive){setOrbFocus(false,true);return;}   // the chat is hidden; this is the way back
      if(busy)stopGen(); else if(voiceActive)endVoice(); }
    if(e.key===' '&&voiceActive&&document.activeElement!==ta&&document.activeElement.tagName!=='INPUT'){e.preventDefault();interruptNow();}  // Space: stop speaking, listen
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){ e.preventDefault(); newSession(); ta.focus(); }
  });

  /* Quick look: a small window over the chat showing an upload (before or after it is sent) or a
     generated document or picture before it is downloaded. Built from DOM nodes and textContent:
     a file name, a document's text or an uploaded page's markup is never interpolated as HTML.
     An upload previews from the browser's own copy of the file (a blob: URL); nothing extra is
     sent to the server, and a reload keeps only the small thumbnail saved with the chat. */
  const QL_TEXT_BYTES=200*1024, QL_TABLE_ROWS=200;
  function fileKind(name){
    const n=String(name||'').toLowerCase();
    if(/\.(png|jpe?g|gif|webp|bmp|svg)$/.test(n))return 'image';
    if(/\.(mp4|webm|mov|m4v)$/.test(n))return 'video';
    if(/\.(mp3|wav|ogg|m4a|flac)$/.test(n))return 'audio';
    if(/\.pdf$/.test(n))return 'pdf';
    if(/\.(docx|pptx)$/.test(n))return 'office';
    if(/\.(md|markdown)$/.test(n))return 'markdown';
    if(/\.(csv|tsv)$/.test(n))return 'table';
    if(/\.(txt|log|json|ya?ml|xml|ini|toml|py|js|ts|html?|css|sql|sh|ps1|bat|java|c|cpp|h|go|rs|rb)$/.test(n))return 'text';
    return 'file';
  }
  const KIND_ICON={image:'\u{1F5BC}',video:'\u{1F39E}',audio:'\u{1F3B5}',pdf:'\u{1F4D5}',office:'\u{1F4C4}',markdown:'\u{1F4DD}',table:'\u{1F4CA}',text:'\u{1F4C3}',file:'\u{1F4CE}'};
  function fileSize(n){if(!(n>0))return '';const u=['B','KB','MB','GB'];let i=0;while(n>=1024&&i<3){n/=1024;i++;}return (i?n.toFixed(n<10?1:0):n)+' '+u[i];}
  function node(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;}
  // A small JPEG of a picture, kept with the chat so it still shows after a reload (~5-10 KB).
  function thumbnail(url){return new Promise(res=>{const img=new Image();img.onload=()=>{try{
      const s=Math.min(1,160/Math.max(img.naturalWidth,img.naturalHeight)),c=document.createElement('canvas');
      c.width=Math.max(1,Math.round(img.naturalWidth*s));c.height=Math.max(1,Math.round(img.naturalHeight*s));
      c.getContext('2d').drawImage(img,0,0,c.width,c.height);res(c.toDataURL('image/jpeg',0.72));}catch(e){res('');}};
    img.onerror=()=>res('');img.src=url;});}
  function parseDelimited(text,sep){
    const rows=[];let row=[],cell='',quoted=false;
    for(let i=0;i<text.length&&rows.length<QL_TABLE_ROWS;i++){const ch=text[i];
      if(quoted){if(ch==='"'){if(text[i+1]==='"'){cell+='"';i++;}else quoted=false;}else cell+=ch;}
      else if(ch==='"')quoted=true;else if(ch===sep){row.push(cell);cell='';}
      else if(ch==='\n'||ch==='\r'){if(ch==='\r'&&text[i+1]==='\n')i++;row.push(cell);rows.push(row);row=[];cell='';}
      else cell+=ch;}
    if((cell||row.length)&&rows.length<QL_TABLE_ROWS){row.push(cell);rows.push(row);}
    return rows;
  }
  async function readText(item){
    if(item.file)return await item.file.slice(0,QL_TEXT_BYTES).text();
    const r=await fetch(item.url);if(!r.ok)throw new Error('HTTP '+r.status);
    return (await r.text()).slice(0,QL_TEXT_BYTES);
  }
  async function fillQuickLook(body,item){
    const k=item.kind;
    if(k==='image'){const img=new Image();img.alt=item.name;img.src=item.url||item.thumb;body.replaceChildren(img);return;}
    if(k==='video'||k==='audio'){const m=document.createElement(k);m.controls=true;m.src=item.url;body.replaceChildren(m);return;}
    if(k==='pdf'){const f=document.createElement('iframe');f.title=item.name;f.src=item.url;body.replaceChildren(f);return;}
    if(k==='office'){
      const d=await (await fetch(item.preview)).json();
      const doc=node('div','qldoc');
      if(d.kind==='paragraphs')d.paragraphs.forEach(p=>doc.appendChild(node('p','',p)));
      else if(d.kind==='slides')d.slides.forEach((lines,i)=>{const s=node('section','qlslide');s.appendChild(node('h5','','Slide '+(i+1)));lines.forEach(l=>s.appendChild(node('p','',l)));doc.appendChild(s);});
      else doc.appendChild(node('p','qlnote',d.reason||d.message||'No preview for this file.'));
      if(d.more)doc.appendChild(node('p','qlnote','The preview stops here; download the file for the rest.'));
      body.replaceChildren(doc);return;}
    if(k==='markdown'||k==='text'||k==='table'){
      const text=await readText(item);
      if(k==='markdown'){const md=node('div','md');setMd(md,text);body.replaceChildren(md);return;}
      if(k==='table'){
        const rows=parseDelimited(text,/\.tsv$/i.test(item.name)?'\t':',');
        const t=document.createElement('table');t.dataset.dec='1';
        rows.forEach((r,i)=>{const tr=t.insertRow();r.forEach(c=>{const cell=document.createElement(i?'td':'th');cell.textContent=c;tr.appendChild(cell);});});
        const wrap=node('div','qltable');wrap.appendChild(t);body.replaceChildren(wrap);
        if(rows.length>=QL_TABLE_ROWS)body.appendChild(node('p','qlnote','Showing the first '+QL_TABLE_ROWS+' rows.'));return;}
      body.replaceChildren(node('pre','qltext',text));return;}
    body.replaceChildren(node('p','qlnote','No preview for this kind of file; download it to open it.'));
  }
  let qlDialog=null;
  function quickLook(item){
    if(!qlDialog){
      qlDialog=document.createElement('dialog');qlDialog.className='quicklook';qlDialog.id='quickLook';
      qlDialog.addEventListener('click',e=>{if(e.target===qlDialog)qlDialog.close();});
      qlDialog.addEventListener('close',()=>qlDialog.replaceChildren());
      document.body.appendChild(qlDialog);
    }
    const head=node('div','qlhead');
    head.appendChild(node('span','qlicon',KIND_ICON[item.kind]||KIND_ICON.file));
    head.appendChild(node('span','qlname',item.name));
    if(item.size)head.appendChild(node('span','qlsize',fileSize(item.size)));
    if(item.download){const a=node('a','qlbtn','Download');a.href=item.download;a.download=item.name;head.appendChild(a);}
    const close=node('button','qlbtn qlclose','Close');close.type='button';close.onclick=()=>qlDialog.close();head.appendChild(close);
    const body=node('div','qlbody','Loading preview…');
    qlDialog.setAttribute('aria-label','Quick look: '+item.name);
    qlDialog.replaceChildren(head,body);
    if(!qlDialog.open)qlDialog.showModal();
    close.focus();
    fillQuickLook(body,item).catch(()=>body.replaceChildren(node('p','qlnote','This file could not be previewed; download it to open it.')));
  }
  // A generated document's Quick look: a PDF in the browser's own viewer, Word and PowerPoint as
  // their text, Markdown rendered. The download link stays the one the reply gave.
  function documentItem(href){
    const name=decodeURIComponent((/[?&]name=([^&]+)/.exec(href)||[])[1]||'document');
    const kind=fileKind(name),q=encodeURIComponent(name);
    return {name,kind,download:href,url:kind==='pdf'?'/api/document?name='+q+'&view=1':href,preview:'/api/document/preview?name='+q};
  }
  // An upload's chip or message tile: a thumbnail for a picture, the kind and size otherwise, and
  // a click opens it in Quick look while the page still holds the file.
  function attachmentTile(a,cls){
    const att=typeof a==='string'?{name:a}:a, kind=att.kind||fileKind(att.name);
    const tile=node('div',cls);
    if(att.thumb||(kind==='image'&&att.url)){const img=new Image();img.className='thumb';img.alt='';img.src=att.thumb||att.url;tile.appendChild(img);}
    else tile.appendChild(node('span','ic',KIND_ICON[kind]||KIND_ICON.file));
    tile.appendChild(node('span','attname',att.name));
    if(att.size)tile.appendChild(node('span','attsize',fileSize(att.size)));
    if(att.file||att.url){
      tile.classList.add('previewable');tile.tabIndex=0;tile.setAttribute('role','button');
      tile.setAttribute('aria-label','Preview '+att.name);tile.title='Preview';
      const open=()=>quickLook({...att,kind});
      tile.addEventListener('click',e=>{if(!e.target.closest('.rm'))open();});
      tile.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&!e.target.closest('.rm')){e.preventDefault();open();}});
    }
    return tile;
  }

  async function uploadFile(file){
    const data=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result);fr.onerror=()=>r('');fr.readAsDataURL(file);});
    const res=await fetch('/api/upload',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:file.name,data})});
    // One file at a time for a personal account: several run as `multi`, which is a developer's.
    const d=await res.json();
    if(!d.ok){hint.textContent=d.message||'Upload failed';return;}
    d.kind=fileKind(d.name);d.file=file;d.url=URL.createObjectURL(file);
    if(d.kind==='image')d.thumb=await thumbnail(d.url);
    if(document.body.dataset.role==='personal')attachments=[];attachments.push(d);renderChips();
  }
  function renderChips(){chips.replaceChildren();attachments.forEach((a,i)=>{
    const c=attachmentTile(a,'chip');
    const rm=node('button','rm','×');rm.type='button';rm.setAttribute('aria-label','Remove attachment');
    rm.onclick=e=>{e.stopPropagation();attachments.splice(i,1);renderChips();};
    c.appendChild(rm);chips.appendChild(c);});}
  attachBtn.onclick=()=>fileIn.click();
  fileIn.onchange=()=>{[...fileIn.files].forEach(uploadFile);fileIn.value='';};
  ['dragenter','dragover'].forEach(e=>document.addEventListener(e,ev=>{ev.preventDefault();drop.classList.add('on');}));
  document.addEventListener('dragleave',ev=>{if(ev.clientX===0&&ev.clientY===0)drop.classList.remove('on');});
  document.addEventListener('drop',ev=>{ev.preventDefault();drop.classList.remove('on');if(ev.dataTransfer&&ev.dataTransfer.files)[...ev.dataTransfer.files].forEach(uploadFile);});
  // Paste images straight from the clipboard (e.g. a screenshot) into the composer;
  // typed/copied text still pastes normally because we only intercept image items.
  ta.addEventListener('paste',ev=>{
    const items=(ev.clipboardData&&ev.clipboardData.items)||[]; const imgs=[];
    for(const it of items){if(it.kind==='file'&&it.type.indexOf('image/')===0){const f=it.getAsFile();if(f)imgs.push(f);}}
    if(!imgs.length)return;
    ev.preventDefault();
    imgs.forEach((f,n)=>{const ext=(f.type.split('/')[1]||'png').replace('jpeg','jpg');
      const nm=(f.name&&f.name!=='image.png')?f.name:('pasted-'+Date.now()+(n?'-'+n:'')+'.'+ext);
      uploadFile(new File([f],nm,{type:f.type}));});
  });

  async function send(text){
    text=(text||'').trim(); if((!text&&!attachments.length)||busy)return;
    const waked=wakeCommand(text);
    if(voiceActive)lastVoiceActivity=performance.now();
    if(waked!==null){renderMsg('user',text);setMd(renderMsg('bot','').querySelector('.md'),waked);ta.value='';auto();return;}
    if(agentMode&&text){return runAgent(text);}
    if(!current){newSession();keepGreeting();}
    const sent=attachments.slice(), kept=sent.map(a=>({name:a.name,kind:a.kind,size:a.size,thumb:a.thumb||''}));
    const s=curSession();
    const history=sessionHistory(s);
    renderMsg('user',text||'(sent attachment)',sent);
    if(s){s.msgs.push({role:'user',text:text||'(sent attachment)',atts:kept,at:Date.now()});if(!s.title)s.title=(text||'Attachment').slice(0,32);saveSessions();renderSessions();}
    const predicted=estimateTier(text); activeTier=predicted;
    ta.value='';auto();attachments=[];renderChips();setBusy(true,predicted);
    const node=renderMsg('bot',''); const md=node.querySelector('.md');
    md.innerHTML='<span class="think" role="status" aria-label="Working"><i></i></span>'+(predicted==='ultra'?'<span class="tiernote">reasoning model — this can take a moment</span>':predicted==='smart'?'<span class="tiernote">smart model</span>':'');
    let reply='', streamed='', statusTimer=0;
    const t0=performance.now(); let tFirst=0;
    // A slow tool names what it is doing; the seconds count from the turn's start, like the total below.
    const stopStatus=()=>{if(statusTimer){clearInterval(statusTimer);statusTimer=0;}};
    const showStatus=(text)=>{stopStatus();md.innerHTML='<span class="think" role="status" aria-label="Working"><i></i></span><span class="tiernote toolstatus"></span>';const note=md.querySelector('.toolstatus');const paint=()=>{note.textContent=text+'… '+Math.floor((performance.now()-t0)/1000)+'s';};paint();statusTimer=setInterval(paint,1000);};
    // The model's reasoning, live: a Thinking block above the reply, open while it thinks and
    // folded once the answer starts. Only a model that sends reasoning ever gets one.
    let thinkBox=null, thinkT0=0, thinkFolded=false;
    const showThought=(text)=>{
      if(!thinkBox){thinkBox=document.createElement('details');thinkBox.className='thinkblk live';thinkBox.open=true;
        thinkBox.innerHTML='<summary>Thinking…</summary><div class="thinktext"></div>';md.before(thinkBox);thinkT0=performance.now();}
      const box=thinkBox.querySelector('.thinktext');box.append(text);   // appended, not rewritten: a long think is thousands of pieces
      box.scrollTop=box.scrollHeight;chat.scrollTop=chat.scrollHeight;};
    const foldThought=()=>{if(!thinkBox||thinkFolded)return;thinkFolded=true;thinkBox.open=false;thinkBox.classList.remove('live');
      thinkBox.querySelector('summary').textContent='Thought for '+Math.max(1,Math.round((performance.now()-thinkT0)/1000))+'s';};
    // How the turn was worked out, step by step: which router matched, what ran, which model answered.
    let routeBox=null;
    const showRoute=(st)=>{
      const line=routeLine(st);if(!line)return;
      if(!routeBox){routeBox=document.createElement('details');routeBox.className='routeblk live';routeBox.open=true;
        routeBox.innerHTML='<summary>Working it out…</summary><ol class="rsteps"></ol>';(thinkBox||md).before(routeBox);}
      const list=routeBox.querySelector('.rsteps');
      let row=st.kind==='tool'||st.kind==='web'?list.querySelector('li.running[data-k="'+st.kind+(st.verb||'')+'"]'):null;
      if(!row){row=document.createElement('li');row.dataset.k=st.kind+(st.verb||'');list.appendChild(row);}
      row.className=st.status||'done';row.textContent=line;chat.scrollTop=chat.scrollHeight;};
    const foldRoute=()=>{if(!routeBox||!routeBox.classList.contains('live'))return;routeBox.classList.remove('live');routeBox.open=false;
      routeBox.querySelectorAll('li.running').forEach(li=>li.className='done');
      const n=routeBox.querySelectorAll('li').length;
      routeBox.querySelector('summary').textContent='Route · '+n+' step'+(n===1?'':'s')+' · '+((performance.now()-t0)/1000).toFixed(1)+'s';};
    currentAbort=new AbortController();currentRequest=uuid();
    let myEpoch=ttsEpoch;                                // this turn's speech; a stop invalidates it
    try{
      const speakStream=voiceActive; if(speakStream)voiceTurnReset();
      myEpoch=ttsEpoch;
      const r=await fetch('/api/stream',{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-Request':currentRequest},signal:currentAbort.signal,body:JSON.stringify({command:text,attachments:sent.map(a=>a.path),history,voice:speakStream})});
      if(!r.ok)throw new Error((await r.json()).message||'Request failed');
      const reader=r.body.getReader(), dec=new TextDecoder(); let buf='', done=null;
      while(true){
        const {done:fin,value}=await reader.read(); if(fin)break;
        buf+=dec.decode(value,{stream:true}); let i;
        while((i=buf.indexOf('\n\n'))>=0){
          const line=buf.slice(0,i); buf=buf.slice(i+2);
          if(!line.startsWith('data:'))continue;
          let ev; try{ev=JSON.parse(line.slice(5).trim());}catch(e){continue;}
          if(ev.type==='token'){stopStatus();foldThought();if(!tFirst)tFirst=performance.now();if(speakStream&&!streamed)vmark('reply');streamed+=ev.text;md.innerHTML=mdToHtml(streamed);chat.scrollTop=chat.scrollHeight;}
          else if(ev.type==='reasoning'){if(typeof ev.text==='string'&&ev.text&&!thinkFolded)showThought(ev.text);}
          else if(ev.type==='reset'){streamed='';md.innerHTML='';ttsQueue=[];if(thinkBox){thinkBox.remove();thinkBox=null;thinkFolded=false;}}
          else if(ev.type==='tts'){if(speakStream&&myEpoch===ttsEpoch)enqueueTTS(ev.text);}
          else if(ev.type==='approval'){showApproval(ev.request);}
          else if(ev.type==='status'){if(!streamed&&typeof ev.text==='string')showStatus(ev.text);}
          else if(ev.type==='route'){if(ev.step&&typeof ev.step==='object')showRoute(ev.step);}
          else if(ev.type==='done'){stopStatus();foldThought();foldRoute();if(speakStream)vmark('done');done=ev;}
        }
      }
      const d=done||{ok:false,message:(streamed?streamed+'\n\n':'')+'Connection ended before the reply completed.',data:{}};
      reply=d.message||streamed||'(no output)';
      if(!d.ok)node.classList.add('err');
      if(d.ok&&d.data&&(d.data.due_local||d.data.job)){remPermission();checkReminders();}   // a reminder, timer or alarm was just set
      // Chat already revealed itself token-by-token; a local command result arrives
      // whole (streamed==''), so give it the same live feel with a typewriter pass.
      if(streamed||(d.data&&d.data.record))setMd(md,reply); else typewriter(md,reply);
      const chartable=d.ok?chartData(d.data):null;
      if(chartable){const chart=drawChart(chartable);if(chart)md.after(chart);}
      activeTier=(d.data&&d.data.planner&&d.data.planner.model)||predicted;
      const data=Object.assign({},d.data||{});['planner','messages','sources','fields','fill_preview','field_mappings','results'].forEach(k=>delete data[k]);
      if(Object.keys(data).length){const det=document.createElement('details');det.className='det';det.innerHTML='<summary>details</summary>';const pre=document.createElement('div');pre.className='data';pre.textContent=JSON.stringify(data,null,2);det.appendChild(pre);node.querySelector('.content').appendChild(det);}
      // Show which model answered and how long it took, so tier/latency is visible.
      const planner=d.data&&d.data.planner, totalS=((performance.now()-t0)/1000).toFixed(1), bits=[];
      if(planner&&planner.model){const nm={fast:PLANNER,smart:SMART,ultra:ULTRA,openrouter:'backup model',unavailable:'no model reachable'}[planner.model]||planner.model;bits.push(nm);if(tFirst)bits.push('first token '+((tFirst-t0)/1000).toFixed(1)+'s');}
      else bits.push('local');
      bits.push(totalS+'s'+(planner&&planner.model?' total':''));
      const meta=document.createElement('div');meta.className='meta';meta.textContent='⚡ '+bits.join(' · ');node.querySelector('.content').appendChild(meta);
      const ss=s, message={role:'bot',text:reply,extra:dataDigest(d.data),at:Date.now()};if(chartable)message.chart=chartable;if(ss){ss.msgs.push(message);saveSessions();}
      if(d.ok&&d.data&&d.data.record)startRecording(d.data.record.seconds,node,ss,message);
      loadVault();
    }catch(err){
      if(err&&err.name==='AbortError'){reply=streamed;setMd(md,streamed||'_(stopped)_');const ss=s;if(ss&&streamed){ss.msgs.push({role:'bot',text:streamed,at:Date.now()});saveSessions();}}
      else{md.innerHTML='';node.classList.add('err');md.textContent='Connection error: '+err;}
    }
    finally{stopStatus();foldThought();currentAbort=null;currentRequest=null;setBusy(false);ta.focus();loadAgents();if(voiceActive)voiceTurnDone(reply,myEpoch);}
    return reply;
  }

  /* autonomous agent mode — streams plan/act/observe steps into a live trace */
  // A team step names who took it: the planner, or a helper it handed part of the goal to.
  function stepRole(st){const tier=st.tier?' · '+st.tier:'';return st.depth?'Helper '+(st.agent||'')+tier:'Planner'+tier;}
  async function runAgent(goal){
    const team=teamMode, who=team?'Team':'Agent';
    if(!current){newSession();keepGreeting();}
    const s=curSession();
    const history=sessionHistory(s);   // captured before this goal is added, like send()
    renderMsg('user',goal); if(s){s.msgs.push({role:'user',text:goal,at:Date.now()});if(!s.title)s.title=goal.slice(0,32);saveSessions();renderSessions();}
    ta.value='';auto();setBusy(true,'smart');
    const node=renderMsg('bot',''); const md=node.querySelector('.md');
    const trace=document.createElement('div');trace.className='trace'+(team?' team':'');
    trace.innerHTML='<div class="thead"><span class="gdot"></span> '+who+' · planning…</div>';
    md.innerHTML='';md.appendChild(trace);
    let reply='', count=0;
    currentAbort=new AbortController();currentRequest=uuid();
    try{
      const r=await fetch('/api/agent',{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-Request':currentRequest},signal:currentAbort.signal,body:JSON.stringify({goal,history,team})});
      if(!r.ok)throw new Error((await r.json()).message||'Request failed');
      const reader=r.body.getReader(), dec=new TextDecoder(); let buf='';
      while(true){
        const {done:fin,value}=await reader.read(); if(fin)break;
        buf+=dec.decode(value,{stream:true}); const parts=buf.split('\n\n'); buf=parts.pop();
        for(const p of parts){const line=p.split('\n').find(x=>x.startsWith('data: '));if(!line)continue;
          let ev;try{ev=JSON.parse(line.slice(6));}catch(e){continue;}
          if(ev.type==='step'){const st=ev.step;const row=document.createElement('div');row.className='tstep '+(st.status||'')+(team&&st.depth?' sub':'');count++;
            if(team&&st.depth)row.style.setProperty('--depth',String(st.depth));
            row.innerHTML=(team?'<span class="trole'+(st.depth?' helper':'')+'">'+esc(stepRole(st))+'</span>':'')+
              '<div class="tn">step '+(st.index+1)+(st.thought?' · '+esc(st.thought):'')+'</div>'+
              '<span class="tcmd">'+esc(st.command)+'</span><div class="tobs">'+esc(st.message)+'</div>';
            trace.appendChild(row);chat.scrollTop=chat.scrollHeight;
            trace.querySelector('.thead').innerHTML='<span class="gdot"></span> '+who+' · '+count+' step(s)…';}
          else if(ev.type==='approval'){showApproval(ev.request);}
          else if(ev.type==='done'){reply=ev.message||'';trace.classList.add(ev.ok?'done':'fail');
            trace.querySelector('.thead').innerHTML='<span class="gdot"></span> '+who+' · '+(ev.ok?'done':'stopped');
            const ans=document.createElement('div');ans.className='md';ans.style.marginTop='8px';setMd(ans,reply);
            node.querySelector('.content').appendChild(ans);}
        }
      }
      const ss=s;if(ss&&reply){ss.msgs.push({role:'bot',text:reply,at:Date.now()});saveSessions();}
      loadVault();
    }catch(err){
      if(err&&err.name==='AbortError'){trace.classList.add('fail');trace.querySelector('.thead').innerHTML='<span class="gdot"></span> '+who+' · stopped';}
      else{node.classList.add('err');const e=document.createElement('div');e.className='md';e.textContent='Agent error: '+err;node.querySelector('.content').appendChild(e);}
    }
    finally{currentAbort=null;currentRequest=null;setBusy(false);ta.focus();loadAgents();if(voiceActive&&reply)speak(reply);}
    return reply;
  }

  /* connections dropdown */
  const PLANNER='{{PLANNER}}', SMART='{{SMART}}', ULTRA='{{ULTRA}}', VISION='{{VISION}}';
  const conn={fast:[PLANNER!=='heuristic'?'ok':'off',PLANNER],smart:[SMART!=='—'?'ok':'off',SMART],ultra:[ULTRA!=='—'?'ok':'off',ULTRA],vision:[VISION!=='—'?'ok':'off',VISION],vault:['off','checking…'],gpu:['off','n/a']};
  function renderConn(){
    const cap=s=>s.charAt(0).toUpperCase()+s.slice(1);
    const rows=[[cap(TIER_NAME.fast),conn.fast],[cap(TIER_NAME.smart),conn.smart],[cap(TIER_NAME.ultra),conn.ultra],['Vision model',conn.vision],['Obsidian vault',conn.vault],['GPU',conn.gpu]].filter(([,v])=>v);
    document.getElementById('connlist').innerHTML=rows.map(([k,[s,v]])=>'<div class="crow"><span class="d '+(s==='ok'?'':s)+'"></span><span class="k">'+k+'</span><span class="v" title="'+esc(String(v))+'">'+esc(String(v))+'</span></div>').join('');
  }
  renderConn();

  /* metrics */
  function bar(label,val,unit,cls){return '<div class="metric"><div class="top"><span>'+label+'</span><b>'+(val==null?'n/a':val+unit)+'</b></div><div class="bar '+(cls||'')+'"><i style="width:'+(val==null?0:Math.min(val,100))+'%"></i></div></div>';}
  function gpuAdapterName(g,index){return (typeof g.name==='string'&&g.name.trim())||('GPU '+(index+1));}
  function gpuLabel(g,index){return esc(gpuAdapterName(g,index))+(g.util_kind==='3D'?' (3D)':'');}
  async function loadMetrics(){try{const m=await (await fetch('/api/metrics')).json();let h=bar('CPU',m.cpu_percent,'%');h+=bar('Memory',m.ram_percent,'%');(m.gpus||[]).forEach((g,index)=>{h+=bar(gpuLabel(g,index),g.util_percent,'%','g');h+=bar('VRAM · '+esc(gpuAdapterName(g,index)),g.mem_used_mb!=null&&g.mem_total_mb>0?Math.round(g.mem_used_mb/g.mem_total_mb*100):null,'%','g');});document.getElementById('metrics').innerHTML=h;
    if(m.gpus&&m.gpus.length){conn.gpu=['ok',gpuAdapterName(m.gpus[0],0)];}else{conn.gpu=['off','metrics unavailable'];}renderConn();}catch(e){}}
  const pollWhenVisible=(fn,ms)=>setInterval(()=>{if(!document.hidden)fn();},ms);

  /* setup: each capability, whether it is ready, and the next step if not (developers only) */
  const setupPanel=document.getElementById('setupPanel'),setupList=document.getElementById('setupList');
  const SETUP_STATE={ready:'ready',off:'not set up',missing:'missing',busy:'busy',broken:'needs fixing'};
  async function loadSetup(){
    let d=null;try{const r=await fetch('/api/setup');d=await r.json();if(!r.ok||!d.ok)return;}catch(e){return;}
    setupList.textContent='';
    d.items.forEach(item=>{
      // Built as nodes: the text is the server's, but it is never treated as markup.
      const row=document.createElement('div');row.className='crow setrow';row.dataset.state=item.state;
      const dot=document.createElement('span');dot.className='d'+(item.state==='ready'?'':item.state==='off'?' off':' warn');
      const name=document.createElement('span');name.className='k';name.textContent=item.name;
      const state=document.createElement('span');state.className='v';state.textContent=SETUP_STATE[item.state]||item.state;
      const more=document.createElement('span');more.className='setmore';more.textContent=item.detail||'';
      if(item.next){const next=document.createElement('span');next.className='setnext';next.textContent=item.next;more.append(next);}
      row.append(dot,name,state,more);setupList.append(row);
    });
    const todo=d.items.filter(item=>item.state!=='ready').length;
    setupPanel.querySelector('summary').textContent='Setup'+(todo?' · '+todo+' to look at':' · all set');
  }
  setupPanel.addEventListener('toggle',()=>{if(setupPanel.open)loadSetup();});
  /* diagnosis: every check above plus one live call to each model tier, on request (developers only) */
  const diagBtn=document.getElementById('diagBtn'),diagMsg=document.getElementById('diagMsg'),diagList=document.getElementById('diagList');
  diagBtn.addEventListener('click',async()=>{
    diagBtn.disabled=true;diagMsg.classList.remove('err');diagList.textContent='';
    diagMsg.textContent='Checking everything and calling each model once…';
    let d=null;
    try{const r=await fetch('/api/diagnose',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});d=await r.json();if(!r.ok||!d.ok)throw new Error('refused');}
    catch(e){diagMsg.classList.add('err');diagMsg.textContent='Could not run the diagnosis.';diagBtn.disabled=false;return;}
    diagMsg.textContent=d.verdict+' Checked in '+d.seconds+' s.';
    d.findings.forEach(f=>{
      // Built as nodes, like the Setup rows: the text is the server's, never treated as markup.
      const row=document.createElement('div');row.className='crow setrow';row.dataset.severity=f.severity;
      const dot=document.createElement('span');dot.className='d '+(f.severity==='problem'?'bad':'warn');
      const name=document.createElement('span');name.className='k';name.textContent=f.area;
      const state=document.createElement('span');state.className='v';state.textContent=f.severity==='problem'?'needs fixing':'worth a look';
      const more=document.createElement('span');more.className='setmore';more.textContent=f.detail||'';
      if(f.fix){const next=document.createElement('span');next.className='setnext';next.textContent=f.fix;more.append(next);}
      row.append(dot,name,state,more);diagList.append(row);
    });
    if(d.working.length){const ok=document.createElement('div');ok.className='schedmsg';ok.textContent='Working: '+d.working.join(', ')+'.';diagList.append(ok);}
    diagBtn.disabled=false;loadSetup();   // the probes updated each tier's state
  });
  const drawerOpen=()=>document.getElementById('sysDrawer').classList.contains('open');
  pollWhenVisible(()=>{if(drawerOpen())loadMetrics();},5000);loadMetrics();

  /* vault + note browser */
  function renderNoteList(names){
    const notes=document.getElementById('notes');notes.innerHTML='';
    if(!names.length){const e=document.createElement('div');e.className='note';e.textContent='no notes';notes.appendChild(e);return;}
    names.forEach(name=>{const e=document.createElement('button');e.className='note clk';e.textContent=name;e.title=name;e.onclick=()=>openNote(name);notes.appendChild(e);});
  }
  let allNotes=[];
  async function loadVault(){try{const r=await fetch('/api/vault');if(r.headers.get('X-Jarvis-Denied')){conn.vault=null;renderConn();return;}const v=await r.json();const d=document.querySelector('#vstat .d');const t=document.getElementById('vtext');if(v.ok){d.classList.remove('off');t.textContent=(v.status.note_count||0)+' notes connected';conn.vault=['ok',(v.status.note_count||0)+' notes'];}else{d.classList.add('off');t.textContent='not connected';conn.vault=['off','not connected'];}renderConn();allNotes=(v.notes||[]).map(n=>n.name);renderNoteList(allNotes.slice(0,12));}catch(e){}}
  async function openNote(name){
    const nv=document.getElementById('noteViewer');document.body.appendChild(nv);
    document.getElementById('nvTitle').textContent=name;
    document.getElementById('nvBody').innerHTML='<div style="color:var(--muted)">Loading…</div>';
    document.getElementById('nvLinks').innerHTML='';
    nv.classList.add('open');
    try{
      const r=await fetch('/api/notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'read',name})});
      const d=await r.json();
      if(!d.ok){document.getElementById('nvBody').innerHTML='<div style="color:var(--warn)">'+esc(d.message||'Could not open note.')+'</div>';return;}
      document.getElementById('nvTitle').textContent=d.name||name;
      setMd(document.getElementById('nvBody'),d.text||'');
      const links=document.getElementById('nvLinks');links.innerHTML='';
      const group=(label,arr)=>{if(!arr||!arr.length)return;const l=document.createElement('span');l.className='lbl';l.textContent=label;links.appendChild(l);arr.forEach(nm=>{const c=document.createElement('button');c.className='lk';c.textContent=nm;c.onclick=()=>openNote(nm);links.appendChild(c);});};
      group('links to',d.outlinks);group('linked from',d.backlinks);
    }catch(e){document.getElementById('nvBody').innerHTML='<div style="color:var(--warn)">Could not reach the vault.</div>';}
  }
  document.getElementById('nvClose').onclick=()=>document.getElementById('noteViewer').classList.remove('open');
  let vaultSearchTimer=null;
  document.getElementById('vaultSearch').addEventListener('input',function(){
    clearTimeout(vaultSearchTimer);const q=this.value.trim();
    vaultSearchTimer=setTimeout(async()=>{
      if(!q){renderNoteList(allNotes.slice(0,12));return;}
      try{const r=await fetch('/api/notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'search',query:q})});
        const d=await r.json();renderNoteList((d.results||[]).map(h=>h.name));}catch(e){}
    },220);
  });
  loadVault();

  /* agent control room */
  async function loadAgents(){try{const r=await fetch('/api/agents');const d=await r.json();if(!d.ok)return;const s=d.control_room.summary;
    document.getElementById('agentSummary').innerHTML='<div class="agentSummary"><div class="agentStat"><b>'+s.working+'</b><span>working</span></div><div class="agentStat"><b>'+s.idle+'</b><span>idle</span></div><div class="agentStat"><b>'+s.available+'</b><span>registered</span></div></div>';
    document.getElementById('agentList').innerHTML=d.control_room.agents.map(a=>{const done=(a.completed||0)>0?' · ✓'+a.completed:'';const fail=(a.failed||0)>0?' ✗'+a.failed:'';return '<button class="agentcard '+a.status+'" data-agent="'+esc(a.id)+'"><div class="top"><span class="dot"></span><b>'+esc(a.name)+'</b><span class="status">'+esc(a.status)+done+fail+'</span></div><div class="role">'+esc(a.role)+'</div><div class="task">'+esc(a.current_task||a.last_message||'Ready.')+'</div></button>';}).join('');
    document.querySelectorAll('.agentcard').forEach(btn=>{btn.onclick=()=>send('agent '+btn.dataset.agent);});
  }catch(e){document.getElementById('agentSummary').textContent='Could not refresh tool activity.';}}
  pollWhenVisible(()=>{if(drawerOpen())loadAgents();},5000);loadAgents();

  /* scheduled jobs */
  function renderSchedule(jobs){
    const list=document.getElementById('schedList');
    if(!jobs||!jobs.length){list.innerHTML='<div class="note">No scheduled jobs yet.</div>';return;}
    list.innerHTML=jobs.map(j=>{
      const last=j.last_run_at?('· last '+esc(String(j.last_run_at).slice(0,16).replace('T',' '))+(j.last_status?' ('+esc(j.last_status)+')':'')):'· not run yet';
      const toggle=j.enabled?'disable':'enable';
      return '<div class="schedcard'+(j.enabled?'':' off')+'"><div class="top"><span class="kind">'+esc(j.kind)+'</span><span class="when">'+esc(j.schedule_text||'')+'</span></div>'+
        '<div class="spec">'+esc(j.spec||'')+'</div>'+
        '<div class="meta"><span>'+(j.run_count||0)+' run(s) '+last+'</span>'+
        '<button data-act="'+toggle+'" data-id="'+j.id+'">'+toggle+'</button>'+
        '<button data-act="remove" data-id="'+j.id+'">remove</button></div></div>';
    }).join('');
    list.querySelectorAll('button[data-act]').forEach(b=>{b.onclick=()=>postSched({action:b.dataset.act,id:b.dataset.id});});
  }
  async function loadSchedule(){try{const d=await (await fetch('/api/schedule')).json();renderSchedule(d.jobs);}catch(e){document.getElementById('schedMsg').textContent='Could not load schedules. Check the local server.';}}
  async function postSched(payload){
    const msg=document.getElementById('schedMsg');msg.className='schedmsg';msg.textContent='…';
    try{const r=await fetch('/api/schedule',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      const d=await r.json();msg.textContent=d.message||'';msg.className='schedmsg'+(d.ok?'':' err');renderSchedule(d.jobs);
      if(d.ok&&payload.action==='add'){document.getElementById('schedWhen').value='';document.getElementById('schedSpec').value='';}
    }catch(e){msg.textContent='Could not reach the scheduler.';msg.className='schedmsg err';}
  }
  document.getElementById('schedAdd').onclick=()=>postSched({action:'add',kind:document.getElementById('schedKind').value,
    when:document.getElementById('schedWhen').value,spec:document.getElementById('schedSpec').value});
  document.getElementById('schedSpec').addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('schedAdd').click();});
  document.getElementById('schedPanel').addEventListener('toggle',function(){if(this.open)loadSchedule();});
  pollWhenVisible(()=>{if(document.getElementById('schedPanel').open)loadSchedule();},15000);

  /* skills: run and forget go through the chat as typed commands, so each step asks at its own risk */
  function renderSkills(skills){
    const list=document.getElementById('skillsList');
    if(!skills||!skills.length){list.innerHTML='<div class="note">No skills yet.</div>';return;}
    list.innerHTML=skills.map(s=>{
      const name=esc(String(s.name||'')),steps=s.commands||[];
      return '<div class="schedcard"><div class="top"><span class="kind">'+name+'</span><span class="when">'+steps.length+' step(s)</span></div>'+
        steps.map((c,i)=>'<div class="spec">'+(i+1)+'. '+esc(String(c))+'</div>').join('')+
        '<div class="meta"><span>from the '+esc(String(s.source||'run'))+'</span>'+
        '<button data-skill="run" data-name="'+name+'">run</button>'+
        '<button data-skill="forget" data-name="'+name+'">forget</button></div></div>';
    }).join('');
    list.querySelectorAll('button[data-skill]').forEach(b=>{b.onclick=async()=>{await send('skill '+b.dataset.skill+' '+b.dataset.name);loadSkills();};});
  }
  async function loadSkills(){try{const d=await (await fetch('/api/skills')).json();renderSkills(d.skills);}catch(e){document.getElementById('skillsMsg').textContent='Could not load skills. Check the local server.';}}
  document.getElementById('skillsPanel').addEventListener('toggle',function(){if(this.open)loadSkills();});

  /* agent runs */
  function renderAgentRuns(runs){
    const list=document.getElementById('runsList');
    if(!runs||!runs.length){list.innerHTML='<div class="note">No agent runs yet.</div>';return;}
    list.innerHTML=runs.slice().reverse().map(r=>{
      const status=String(r.status||'');
      const cls=['ok','failed','stopped'].includes(status)?status:'';
      const when=r.created_at?esc(String(r.created_at).slice(0,16).replace('T',' ')):'';
      const summary=esc(String(r.ok_count||0))+' ok / '+esc(String(r.failed_count||0))+' failed across '+esc(String(r.step_count||0))+' steps';
      const steps=(r.steps||[]).map(s=>{
        const idx=esc(String(s.index||0));
        const stepStatus=esc(String(s.status||''));
        const cmd=esc(String(s.command||''));
        const thought=esc(String(s.thought||''));
        const msg=esc(String(s.message||''));
        return '<div class="runstep"><div class="meta"><span>'+idx+' &middot; '+stepStatus+'</span></div>'+
          '<div class="cmd">'+cmd+'</div><div class="txt">'+thought+(thought&&msg?'<br>':'')+msg+'</div></div>';
      }).join('');
      const answer=r.final_answer?'<div class="answer">'+esc(String(r.final_answer))+'</div>':'';
      return '<details class="runcard '+cls+'"><summary><div class="top"><span class="status">'+esc(status)+'</span><span class="when">'+when+'</span></div>'+
        '<div class="goal">'+esc(String(r.goal||''))+'</div><div class="meta"><span>'+summary+'</span></div></summary>'+answer+steps+'</details>';
    }).join('');
  }
  async function loadAgentRuns(){try{const d=await (await fetch('/api/agent-runs')).json();renderAgentRuns(d.runs);}catch(e){}}
  document.getElementById('runsPanel').addEventListener('toggle',function(){if(this.open)loadAgentRuns();});
  pollWhenVisible(()=>{if(document.getElementById('runsPanel').open)loadAgentRuns();},10000);

  /* map */
  async function loadMap(query){
    const msg=document.getElementById('mapMsg'),view=document.getElementById('mapView');
    msg.className='mapmsg';msg.textContent='Locating…';
    try{
      const r=await fetch('/api/map',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query})});
      const d=await r.json();
      if(!d.ok){msg.textContent=d.message||'Not found.';msg.className='mapmsg err';view.innerHTML='';return;}
      msg.textContent=d.message||'';
      let h='';
      if(d.embed)h+='<iframe class="mapframe" src="'+esc(d.embed)+'" loading="lazy" title="map"></iframe>';
      (d.points||[]).forEach(p=>{h+='<div class="mappt"><b>'+esc(String(p.role||'place'))+'</b>'+esc(String(p.label||''))+'</div>';});
      if(d.directions)h+='<a class="maplink" href="'+esc(d.directions)+'" target="_blank" rel="noopener">Open route on OpenStreetMap &#8599;</a>';
      view.innerHTML=h;
    }catch(e){msg.textContent='Could not reach the map service.';msg.className='mapmsg err';}
  }
  document.getElementById('mapGo').onclick=()=>{const q=document.getElementById('mapQuery').value.trim();if(q)loadMap(q);};
  document.getElementById('mapQuery').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();document.getElementById('mapGo').click();}});

  /* trip planner */
  let tripStops=[];
  function renderTripStops(){
    const box=document.getElementById('tripStops');box.innerHTML='';
    tripStops.forEach((s,i)=>{
      const row=document.createElement('div');row.className='tripstop';
      row.innerHTML='<span class="seq">'+(i+1)+'</span><span class="nm">'+esc(s)+'</span>';
      const up=document.createElement('button');up.textContent='↑';up.title='move up';up.onclick=()=>{if(i>0){[tripStops[i-1],tripStops[i]]=[tripStops[i],tripStops[i-1]];renderTripStops();}};
      const dn=document.createElement('button');dn.textContent='↓';dn.title='move down';dn.onclick=()=>{if(i<tripStops.length-1){[tripStops[i+1],tripStops[i]]=[tripStops[i],tripStops[i+1]];renderTripStops();}};
      const rm=document.createElement('button');rm.textContent='✕';rm.title='remove';rm.onclick=()=>{tripStops.splice(i,1);renderTripStops();};
      row.appendChild(up);row.appendChild(dn);row.appendChild(rm);box.appendChild(row);
    });
  }
  function addTripStop(){const inp=document.getElementById('tripStop');const v=inp.value.trim();if(v){tripStops.push(v);inp.value='';renderTripStops();inp.focus();}}
  document.getElementById('tripAdd').onclick=addTripStop;
  document.getElementById('tripStop').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();addTripStop();}});
  function tripSvg(d){
    const box=d.bbox; if(!box||box.length!==4)return '';
    const W=300,H=150,pad=14;
    const lon2x=lon=>pad+(box[2]===box[0]?W/2:(lon-box[0])/(box[2]-box[0])*(W-2*pad));
    const lat2y=lat=>pad+(box[3]===box[1]?H/2:(box[3]-lat)/(box[3]-box[1])*(H-2*pad)); // lat inverted for screen
    const line=(d.geometry&&d.geometry.length>1)?d.geometry:(d.points||[]).map(p=>[p.longitude,p.latitude]);
    let path='';line.forEach((c,i)=>{path+=(i?'L':'M')+lon2x(c[0]).toFixed(1)+' '+lat2y(c[1]).toFixed(1)+' ';});
    let dots='';(d.points||[]).forEach((p,i)=>{const x=lon2x(p.longitude),y=lat2y(p.latitude);dots+='<circle class="stopdot" cx="'+x.toFixed(1)+'" cy="'+y.toFixed(1)+'" r="7"/><text class="stopnum" x="'+x.toFixed(1)+'" y="'+(y+3).toFixed(1)+'" text-anchor="middle">'+(i+1)+'</text>';});
    return '<svg class="tripsvg" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="xMidYMid meet"><path class="route" d="'+path+'"/>'+dots+'</svg>';
  }
  function fmtDur(sec){if(sec==null)return '';const m=Math.round(sec/60);if(m<60)return m+' min';return Math.floor(m/60)+'h '+String(m%60).padStart(2,'0')+'m';}
  document.getElementById('tripGo').onclick=async()=>{
    const msg=document.getElementById('tripMsg'),view=document.getElementById('tripView');
    if(tripStops.length<2){msg.className='mapmsg err';msg.textContent='Add at least two stops.';return;}
    msg.className='mapmsg';msg.textContent='Planning…';view.innerHTML='';
    try{
      const r=await fetch('/api/trip',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({stops:tripStops})});
      const d=await r.json();
      if(!d.ok){msg.className='mapmsg err';msg.textContent=d.message||'Could not plan the trip.';return;}
      msg.textContent='';
      let h=tripSvg(d);
      (d.legs||[]).forEach(l=>{h+='<div class="tripleg">'+esc(l.from)+' → '+esc(l.to)+' <span class="d">'+(l.miles!=null?Math.round(l.miles)+' mi':'')+(l.seconds!=null?' · ~'+fmtDur(l.seconds):'')+'</span></div>';});
      if(d.total_mi!=null)h+='<div class="triptotal">Total: '+Math.round(d.total_mi)+' mi'+(d.total_seconds!=null?' · ~'+fmtDur(d.total_seconds):'')+'</div>';
      if(d.directions)h+='<a class="maplink" href="'+esc(d.directions)+'" target="_blank" rel="noopener">Open full route on OpenStreetMap ↗</a>';
      view.innerHTML=h;
    }catch(e){msg.className='mapmsg err';msg.textContent='Could not reach the trip service.';}
  };

  /* adaptive HUD: transparency, compact layout, always-on-top */
  const hudPop=document.getElementById('hudPop'),hudBtn=document.getElementById('hudBtn');
  const opRange=document.getElementById('opacityRange'),opVal=document.getElementById('opacityVal');
  const onTopToggle=document.getElementById('onTopToggle'),compactBtn=document.getElementById('compactBtn');
  async function postWindow(body){try{const r=await fetch('/api/window',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return await r.json();}catch(e){return {native:false};}}
  async function applyOpacity(pct,post){
    const o=pct/100; opVal.textContent=pct+'%';
    // Live visual fade; if a real desktop window handled it, drop the CSS fade.
    document.querySelector('.app').style.opacity=String(o);
    if(post){const d=await postWindow({opacity:o}); if(d&&d.applied&&d.applied.opacity!=null){document.querySelector('.app').style.opacity='';}}
  }
  opRange.addEventListener('input',()=>applyOpacity(+opRange.value,false));
  opRange.addEventListener('change',()=>{localStorage.setItem('hudOpacity',opRange.value);applyOpacity(+opRange.value,true);});
  // How loud the user must be to talk over a spoken reply — the floor under the threshold
  // in serverBargeStart. Every room leaks our own output back into the microphone by a
  // different amount, so this is the one number worth tuning from the meter in the voice
  // panel rather than from source. The slider carries thousandths.
  const bargeRange=document.getElementById('bargeRange'),bargeVal=document.getElementById('bargeVal');
  let bargeFloor=0.045;
  function applyBargeFloor(thou){bargeFloor=thou/1000;bargeVal.textContent=bargeFloor.toFixed(3);}
  bargeRange.addEventListener('input',()=>applyBargeFloor(+bargeRange.value));
  bargeRange.addEventListener('change',()=>{try{localStorage.setItem('jarvis_bargefloor',bargeRange.value);}catch(e){}});
  // Where the voice dock — the microphone meter, and the orb-focus voice toggle — can sit.
  // It is fixed to the viewport, and .stage is display:none in compact layout and under
  // 1100px, so ask the stage whether it is on screen rather than restating its breakpoints
  // here: a breakpoint changed in one place only would otherwise strand the meter again.
  // --composer-h is the composer's real height, because that is what the meter has to
  // clear when it docks above it, and the textarea grows as you type.
  const stageEl=document.querySelector('.stage'),composerEl=document.querySelector('.composer');
  function syncDock(){
    document.querySelector('.app').classList.toggle('stageless',getComputedStyle(stageEl).display==='none');
    document.documentElement.style.setProperty('--composer-h',composerEl.offsetHeight+'px');
  }
  addEventListener('resize',syncDock);
  if(window.ResizeObserver)new ResizeObserver(syncDock).observe(composerEl);
  function setCompact(on){if(on&&orbFocus)setOrbFocus(false,true);document.body.classList.toggle('compact',on);compactBtn.classList.toggle('on',on);compactBtn.setAttribute('aria-checked',String(on));localStorage.setItem('hudCompact',on?'1':'0');syncDock();if(!on)requestAnimationFrame(fitCanvas);}
  compactBtn.onclick=()=>setCompact(!document.body.classList.contains('compact'));
  const railToggle=document.getElementById('railToggle');
  function setRailMin(on){document.body.classList.toggle('railmin',on);railToggle.setAttribute('aria-pressed',String(on));const t=on?'Expand the sidebar':'Collapse the sidebar';railToggle.title=t;railToggle.setAttribute('aria-label',t);try{localStorage.setItem('hudRailMin',on?'1':'0');}catch(e){}}
  railToggle.onclick=()=>setRailMin(!document.body.classList.contains('railmin'));
  try{if(localStorage.getItem('hudRailMin')==='1')setRailMin(true);}catch(e){}
  document.getElementById('orbBtn').onclick=()=>setOrbFocus(!orbFocus,true);
  document.getElementById('orbFocusSw').onclick=()=>setOrbFocus(!orbFocus,true);
  async function setOnTop(on,post){onTopToggle.classList.toggle('on',on);onTopToggle.setAttribute('aria-checked',String(on));localStorage.setItem('hudOnTop',on?'1':'0');if(post){const d=await postWindow({on_top:on});if(!(d&&d.applied&&d.applied.on_top!=null))document.getElementById('hudHint').textContent='Always-on-top works only in the desktop app.';}}
  onTopToggle.onclick=()=>setOnTop(!onTopToggle.classList.contains('on'),true);
  hudBtn.onclick=e=>{e.stopPropagation();hudPop.classList.toggle('open');hudBtn.classList.toggle('on',hudPop.classList.contains('open'));};
  document.addEventListener('click',e=>{if(!hudPop.contains(e.target)&&e.target!==hudBtn){hudPop.classList.remove('open');hudBtn.classList.remove('on');}});

  /* account: set sign-in up on this machine, or say who is signed in, sign out, change the password */
  (function(){
    const box=document.getElementById('acct'),who=document.getElementById('acctWho'),out=document.getElementById('acctOut'),
          pw=document.getElementById('acctPw'),form=document.getElementById('acctForm'),intro=document.getElementById('acctIntro'),
          user=document.getElementById('acctUser'),cur=document.getElementById('acctCur'),nw=document.getElementById('acctNew'),
          nw2=document.getElementById('acctNew2'),go=document.getElementById('acctGo'),msg=document.getElementById('acctMsg'),
          role=document.getElementById('acctRole'),manage=document.getElementById('acctManage'),
          panel=document.getElementById('acctPanel'),admList=document.getElementById('admList'),
          admCur=document.getElementById('admCur'),admMsg=document.getElementById('admMsg'),admAdd=document.getElementById('admAdd');
    let mode='';   // '' | 'setup' | 'password'
    function show(next){
      mode=next;form.hidden=!mode;user.hidden=mode!=='setup';cur.hidden=mode!=='password';
      intro.textContent=mode==='setup'?'Anyone who opens this app can use it. Set up an owner account and it will ask everyone to sign in.':'';
      go.textContent=mode==='setup'?'Set up sign-in':'Change password';msg.textContent='';
    }
    let seenId;   // whose page this is; a different answer later means someone else signed in
    async function refresh(){
      let d=null;try{d=await (await fetch('/api/me')).json();}catch(e){return;}
      if(!d||!d.ok)return;
      seenId=d.user?d.user.id:(d.accounts?null:'');
      if(seenId!==null)loadChats(seenId,!!(d.user&&d.user.role==='dev'));
      if(d.user){box.hidden=false;who.textContent='Signed in as '+d.user.username;document.body.dataset.role=d.user.role;
        // A personal account may attach only a picture or a clip; the server refuses anything else.
        fileIn.accept=d.user.role==='dev'?'':'image/*,video/*';fileIn.multiple=d.user.role==='dev';attachBtn.title=d.user.role==='dev'?'Attach a file':'Attach a picture or a video';
        // Accounts are managed on this computer only, and only by a developer: the server says so too.
        const admin=d.user.role==='dev'&&d.local;manage.hidden=panel.hidden=!admin;
        const hi=document.querySelector('#empty h1');if(hi)hi.textContent='How can I help, '+d.user.username.charAt(0).toUpperCase()+d.user.username.slice(1)+'?';
        role.textContent=d.user.role==='dev'?'Developer account':'Personal account';out.hidden=false;pw.hidden=false;document.getElementById('acctGoogle').hidden=false;show('');}
      else if(!d.accounts&&d.local){box.hidden=false;who.textContent='Sign-in is off';role.textContent='';out.hidden=true;pw.hidden=true;show('setup');}
      else box.hidden=true;
    }
    pw.onclick=()=>show(mode==='password'?'':'password');
    const google=document.getElementById('acctGoogle'),gf=document.getElementById('acctGoogleForm'),
          gi=document.getElementById('acctGoogleInfo'),gp=document.getElementById('acctGoogleCur'),
          gl=document.getElementById('acctGoogleLink'),gu=document.getElementById('acctGoogleUnlink'),
          gm=document.getElementById('acctGoogleMsg'),gc=document.getElementById('acctGoogleCancel');
    google.onclick=async()=>{
      gf.hidden=!gf.hidden;if(gf.hidden)return;
      try{
        const r=await fetch('/auth/google/status'),d=await r.json();
        gi.textContent=!r.ok?d.message:(d.linked?'Linked to '+(d.email||'your Google identity')+'.':'Each Google identity links to one local account. For everyday use, link your personal account and keep the developer password. This does not connect Gmail.');
        gl.hidden=!!d.linked;gu.hidden=!d.linked;
        gl.disabled=!r.ok||!d.configured||!d.has_password;gu.disabled=!r.ok||!d.has_password;
        gp.hidden=!r.ok||!d.has_password;
        gm.textContent=!r.ok?'':(!d.has_password?'Ask the owner to set a local password using python -m laptop_agent.accounts password <username> before changing this link.':(!d.configured?'Ask the owner to configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET for a Desktop client.':''));
      }catch(e){gm.textContent='Could not check Google sign-in.';gl.disabled=gu.disabled=true;}
    };
    gf.onsubmit=async ev=>{
      ev.preventDefault();if(gl.disabled||gl.hidden)return;
      if(!gp.value){gm.textContent='Type your current password first.';gp.focus();return;}
      gl.disabled=gu.disabled=true;const current=gp.value;gp.value='';
      await window.jarvisGoogle({purpose:'link',current,message:gm,cancelButton:gc});
      gl.disabled=gu.disabled=false;
    };
    gu.onclick=async()=>{
      if(!gp.value){gm.textContent='Type your current password first.';gp.focus();return;}
      gu.disabled=true;const current=gp.value;gp.value='';
      try{
        const r=await fetch('/auth/google/unlink',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({current})});
        const d=await r.json();if(r.ok){location.reload();return;}gm.textContent=d.message;
      }catch(e){gm.textContent='Could not reach the app.';}
      gu.disabled=false;
    };
    function button(label,run){const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=run;return b;}
    function say(text,bad){admMsg.textContent=text||'';admMsg.classList.toggle('err',!!bad);}
    function renderAccounts(d){
      admList.textContent='';
      (d.accounts||[]).forEach(a=>{
        // Built as nodes, never markup: a username is data.
        const card=document.createElement('div');card.className='schedcard'+(a.disabled?' off':'');
        const top=document.createElement('div');top.className='top';
        const kind=document.createElement('span');kind.className='kind';kind.textContent=a.role==='dev'?'Developer':'Personal';
        const when=document.createElement('span');when.className='when';when.textContent=a.id===d.me?'you':(a.disabled?'disabled':'');
        top.append(kind,when);
        const name=document.createElement('div');name.className='spec';name.textContent=a.username;
        card.append(top,name);
        if(a.id!==d.me){
          const meta=document.createElement('div');meta.className='meta';
          let armed=null;
          const del=button('delete',()=>{
            if(!armed){del.textContent='confirm delete';armed=setTimeout(()=>{del.textContent='delete';armed=null;},4000);return;}
            clearTimeout(armed);act({action:'delete',username:a.username});});
          meta.append(
            button(a.role==='dev'?'make personal':'make developer',()=>act({action:'role',username:a.username,role:a.role==='dev'?'personal':'dev'})),
            button(a.disabled?'enable':'disable',()=>act({action:a.disabled?'enable':'disable',username:a.username})),
            button('new password',()=>{
              if(meta.querySelector('input'))return;
              const input=document.createElement('input');input.type='password';input.autocomplete='new-password';
              input.placeholder='Their new password';input.setAttribute('aria-label','New password for '+a.username);
              meta.replaceChildren(input,button('save',()=>act({action:'password',username:a.username,password:input.value})));
              input.focus();}),
            del);
          card.append(meta);
        }
        admList.append(card);
      });
    }
    async function loadAccounts(){
      try{const r=await fetch('/api/accounts');const d=await r.json();if(r.ok)renderAccounts(d);else say(d.message,true);}
      catch(e){say('Could not reach the app.',true);}
    }
    async function act(body){
      if(!admCur.value){say('Type your password first: every change asks for it.',true);admCur.focus();return false;}
      // Used once: left in the field it would answer for every later click at this keyboard.
      const current=admCur.value;admCur.value='';
      say('Working…');
      try{
        const r=await fetch('/api/accounts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,current})});
        const d=await r.json().catch(()=>({}));
        if(r.ok){renderAccounts(d);say(d.message);return true;}
        say(d.message||('Could not change that (HTTP '+r.status+').'),true);
      }catch(e){say('Could not reach the app.',true);}
      return false;
    }
    panel.addEventListener('toggle',()=>{if(panel.open)loadAccounts();else admCur.value='';});
    manage.onclick=()=>{hudPop.classList.remove('open');hudBtn.classList.remove('on');setDrawer(true,hudBtn);panel.open=true;panel.scrollIntoView({block:'nearest'});};
    admAdd.addEventListener('submit',async ev=>{
      ev.preventDefault();
      const user=document.getElementById('admUser'),pass=document.getElementById('admPw');
      if(await act({action:'create',username:user.value,role:document.getElementById('admRole').value,password:pass.value})){user.value=pass.value='';}
    });
    out.onclick=async()=>{
      try{await fetch('/auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});}catch(e){}
      location.reload();
    };
    form.addEventListener('submit',async ev=>{
      ev.preventDefault();msg.textContent='';
      if(nw.value!==nw2.value){msg.textContent='The two passwords differ.';return;}
      const setup=mode==='setup';
      go.disabled=true;
      try{
        const r=await fetch(setup?'/auth/bootstrap':'/auth/password',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify(setup?{username:user.value,password:nw.value}:{current:cur.value,new:nw.value})});
        const d=await r.json().catch(()=>({}));
        if(r.ok&&setup){location.reload();return;}
        // Say what the server said; never guess a cause for a refusal.
        msg.textContent=d.message||(r.ok?'Saved.':'Could not save (HTTP '+r.status+').');
        if(r.ok){cur.value=nw.value=nw2.value='';}
      }catch(e){msg.textContent='Could not reach the app.';}
      go.disabled=false;
    });
    refresh();
    // Signing in as someone else in another tab changes this tab's cookie too, while its screen
    // and memory still hold the previous account's chats: reload rather than carry them over.
    async function checkIdentity(){
      if(seenId===undefined)return;
      let d=null;try{d=await (await fetch('/api/me')).json();}catch(e){return;}
      if(d&&d.ok&&(d.user?d.user.id:(d.accounts?null:''))!==seenId)location.reload();
    }
    window.addEventListener('focus',checkIdentity);
    setInterval(()=>{if(!document.hidden)checkIdentity();},30000);
  })();
  (function restoreHud(){
    const op=localStorage.getItem('hudOpacity'); if(op){opRange.value=op;applyOpacity(+op,true);}
    let bf=null; try{bf=localStorage.getItem('jarvis_bargefloor');}catch(e){}
    if(bf)bargeRange.value=bf;
    applyBargeFloor(+bargeRange.value);
    if(localStorage.getItem('hudCompact')==='1')setCompact(true);
    if(localStorage.getItem('hudOrbFocus')==='1')setOrbFocus(true,false,true);   // restoring a layout should not animate
    if(localStorage.getItem('hudOnTop')==='1')setOnTop(true,true);
    syncDock();
  })();

  /* system status drawer: models, usage, vault and the tool panels live here so the
     main view stays quiet; opened from the status pill or the rail footer */
  const sysDrawer=document.getElementById('sysDrawer'),scrim=document.getElementById('scrim'),healthPill=document.getElementById('healthPill'),
        healthText=document.getElementById('healthText'),railStatus=document.getElementById('railStatus'),railText=document.getElementById('railText');
  let drawerOpener=null;
  const appRoot=document.querySelector('.app');
  function setDrawer(open,opener){
    if(open)drawerOpener=opener||document.activeElement;
    else{appRoot.inert=false;if(sysDrawer.contains(document.activeElement))(drawerOpener&&drawerOpener.focus?drawerOpener:healthPill).focus();}   // move focus out before hiding
    sysDrawer.classList.toggle('open',open);scrim.classList.toggle('open',open);
    sysDrawer.setAttribute('aria-hidden',String(!open));
    healthPill.setAttribute('aria-expanded',String(open));railStatus.setAttribute('aria-expanded',String(open));
    if(open){appRoot.inert=true;loadMetrics();loadAgents();document.getElementById('drawerClose').focus();} else drawerOpener=null;   // inert keeps Tab inside the drawer
  }
  function setStatus(cls,label){   // one health state painted on both drawer triggers
    healthPill.className='pill '+cls;healthText.textContent=label;
    railStatus.className='sysbtn '+cls;railText.textContent=label;
    const name='System status: '+label;healthPill.setAttribute('aria-label',name);railStatus.setAttribute('aria-label',name);
  }
  healthPill.onclick=()=>setDrawer(!sysDrawer.classList.contains('open'),healthPill);
  railStatus.onclick=()=>setDrawer(true,railStatus);
  document.getElementById('drawerClose').onclick=()=>setDrawer(false);
  scrim.onclick=()=>setDrawer(false);

  /* multi-page router */
  const VIEWS=['chat','overview','jobs','pipeline','code'];
  function setView(v){
    const sub=String(v||'').split('/')[1]||'';v=String(v||'').split('/')[0];
    if(VIEWS.indexOf(v)<0)v='chat';
    if(v==='code'){let t=sub;if(!t)try{t=localStorage.getItem('jarvisCodeTab')||'';}catch(e){}codeTab(t||'course');}
    if(v!=='chat'&&orbFocus)setOrbFocus(false,false,true);   // the orb only exists on the chat view
    document.body.dataset.view=v;
    syncDock();                                            // the other views hide the stage
    document.getElementById('orbBtn').style.display=v==='chat'?'':'none';
    if(v==='chat')requestAnimationFrame(fitCanvas);
    document.querySelectorAll('#nav .navbtn').forEach(b=>b.classList.toggle('on',b.dataset.view===v));
    if(v==='jobs')loadJobs();
    if(v==='overview')loadOverview();
    if(v==='pipeline')loadPipeline();
    pipeAutoRefresh(v==='pipeline');
  }
  document.querySelectorAll('#nav .navbtn[data-view]').forEach(b=>{b.onclick=()=>{location.hash='#/'+b.dataset.view;};});
  window.addEventListener('hashchange',()=>setView(location.hash.replace('#/','')));

  /* inline SVG charts (no CDN — works offline) */
  // A forecast drawn from the numbers the tool computed, never from the reply text: recent
  // history, the forecast, and the band only when every lower and upper bound exists (the
  // tool's own rule). History is cut to eight times the steps ahead (12 to 48 points): with
  // all 48 behind three steps, the forecast and its band had 6% of the width. Built as DOM
  // nodes, so a column name or a label can never be read as markup.
  // What a chart needs and nothing more, kept on the saved message so a reopened chat draws it
  // again: the tool digest is cut at 2,000 characters, and a series can hold 4,096 values.
  function chartData(data){
    const c=data&&data.chart;
    if(c&&c.kind==='bar'&&Array.isArray(c.labels)&&Array.isArray(c.values))
      return {bar:{title:String(c.title||''),labels:c.labels.slice(0,24).map(String),values:c.values.slice(0,24).map(Number)}};
    if(!(data&&data.forecast&&data.series))return null;
    const f=data.forecast, s=data.series, values=s.values||[];
    return {labels:data.labels||[],forecast:{enough_data:f.enough_data,points:f.points||[],lower:f.lower||[],upper:f.upper||[]},
            series:{labels:(s.labels||[]).slice(-48),values:values.slice(-48),total:values.length}};
  }
  function drawChart(c){return c&&c.bar?barChart(c.bar):forecastChart(c);}
  // A breakdown ("total revenue by region in sales.csv"): one horizontal bar per group, in the
  // order the tool chose - largest first, or by period for a time breakdown. Built as DOM nodes,
  // like the forecast, so a group's name from the user's file is never read as markup.
  function barChart(b){
    const labels=b.labels||[], values=b.values||[], n=Math.min(labels.length,values.length);
    if(!n||!values.slice(0,n).every(v=>Number.isFinite(v)))return null;
    const lo=Math.min(0,...values.slice(0,n)), hi=Math.max(0,...values.slice(0,n)), span=(hi-lo)||1;
    const W=600,row=22,T=6,L=150,R=70,H=T+n*row+4, x=v=>L+(W-L-R)*(v-lo)/span;
    const NS='http://www.w3.org/2000/svg', svg=document.createElementNS(NS,'svg');
    svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('class','fchart bchart');svg.setAttribute('role','img');
    svg.setAttribute('aria-label',(b.title||'Bar chart')+': '+n+' bars');
    const add=(tag,attrs,text)=>{const e=document.createElementNS(NS,tag);for(const k in attrs)e.setAttribute(k,attrs[k]);if(text!=null)e.textContent=text;svg.appendChild(e);return e;};
    const fmt=v=>Math.abs(v)>=100?Math.round(v).toLocaleString():Math.abs(v)>=1||v===0?String(+v.toFixed(2)):String(+v.toPrecision(3));
    for(let i=0;i<n;i++){
      const v=values[i], y=T+i*row, x0=x(Math.min(0,v)), w=Math.max(2,Math.abs(x(v)-x(0)));
      const name=labels[i].length>22?labels[i].slice(0,21)+'…':labels[i];
      add('text',{x:L-8,y:y+14,'text-anchor':'end','font-size':11,style:'fill:var(--text-2);font-family:var(--sans)'},name);
      add('rect',{x:x0,y:y+3,width:w,height:row-8,rx:3,style:'fill:var(--accent);fill-opacity:'+(i?'.55':'.85')});
      add('text',{x:x0+w+6,y:y+14,'font-size':11,style:'fill:var(--muted);font-family:var(--sans)'},fmt(v));
    }
    return svg;
  }
  function forecastChart(data){
    const f=data.forecast||{}, s=data.series||{}, next=data.labels||[], pts=f.points||[];
    const keep=Math.max(12,Math.min(48,8*pts.length));
    const all=s.values||[], hist=all.slice(-keep), names=(s.labels||[]).slice(-keep);
    if(!f.enough_data||!pts.length||!hist.length)return null;
    const lowB=f.lower||[], highB=f.upper||[];
    const banded=lowB.length===pts.length&&highB.length===pts.length&&lowB.concat(highB).every(v=>typeof v==='number');
    const ys=hist.concat(pts,banded?lowB:[],banded?highB:[]);
    let lo=Math.min(...ys), hi=Math.max(...ys);
    // Padding scaled to the value: past ~9e15, adding 1 rounds back to the same number, and a
    // flat series at 1e20 drew every point at NaN (Codex's review).
    if(hi===lo){const d=Math.max(Math.abs(hi)*.05,1);hi+=d;lo-=d;}
    const pad=(hi-lo)*.08, top=hi+pad, bottom=lo-pad;
    const W=600,H=200,L=52,R=12,T=12,B=24,n=hist.length+pts.length,h0=hist.length-1;
    const x=i=>L+(W-L-R)*(n<=1?0:i/(n-1)), y=v=>T+(H-T-B)*(1-(v-bottom)/(top-bottom));
    const NS='http://www.w3.org/2000/svg', svg=document.createElementNS(NS,'svg');
    svg.setAttribute('viewBox','0 0 '+W+' '+H);svg.setAttribute('class','fchart');svg.setAttribute('role','img');
    svg.setAttribute('aria-label','Forecast chart: '+hist.length+' past values and '+pts.length+' ahead'+(banded?', with the measured range':''));
    const add=(tag,attrs,text,parent)=>{const e=document.createElementNS(NS,tag);for(const k in attrs)e.setAttribute(k,attrs[k]);if(text!=null)e.textContent=text;(parent||svg).appendChild(e);return e;};
    // The reply's own rule (`_shown`): under 1, three significant figures. Two decimals put 0 on
    // every gridline of a small series, such as an error rate (review of #159).
    const fmt=v=>Math.abs(v)>=100?Math.round(v).toLocaleString():Math.abs(v)>=1||v===0?String(+v.toFixed(2)):String(+v.toPrecision(3));
    [lo,(lo+hi)/2,hi].forEach(v=>{add('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),style:'stroke:var(--hair);stroke-width:1'});
      add('text',{x:L-6,y:y(v)+3,'text-anchor':'end','font-size':10,style:'fill:var(--muted);font-family:var(--sans)'},fmt(v));});
    if(banded&&pts.length>1){const upper=pts.map((_,k)=>x(h0+1+k)+','+y(highB[k])), lower=pts.map((_,k)=>x(h0+1+k)+','+y(lowB[k])).reverse();
      add('polygon',{points:upper.concat(lower).join(' '),class:'fband',style:'fill:var(--accent);fill-opacity:.16;stroke:none'});}
    else if(banded){
      // One step has no width to fill: as a polygon its two corners shared an x, so the measured
      // range had no area and did not show (Codex's review). An interval marker with caps instead.
      const cx=x(h0+1), up=y(highB[0]), down=y(lowB[0]);
      const band=add('g',{class:'fband',style:'stroke:var(--accent);stroke-opacity:.55;stroke-width:2'});
      [[cx,cx,up,down],[cx-5,cx+5,up,up],[cx-5,cx+5,down,down]].forEach(([x1,x2,y1,y2])=>add('line',{x1,x2,y1,y2},null,band));}
    add('line',{x1:x(h0),x2:x(h0),y1:T,y2:H-B,style:'stroke:var(--hair-2);stroke-dasharray:3 3'});
    add('polyline',{points:hist.map((v,i)=>x(i)+','+y(v)).join(' '),class:'fhist',style:'fill:none;stroke:var(--text-2);stroke-width:1.6'});
    add('polyline',{points:[x(h0)+','+y(hist[h0])].concat(pts.map((v,k)=>x(h0+1+k)+','+y(v))).join(' '),class:'fline',
      style:'fill:none;stroke:var(--accent);stroke-width:2;stroke-dasharray:5 4'});
    pts.forEach((v,k)=>add('circle',{cx:x(h0+1+k),cy:y(v),r:2.6,style:'fill:var(--accent)'}));
    const label=(i,t,anchor)=>add('text',{x:x(i),y:H-7,'text-anchor':anchor,'font-size':10,style:'fill:var(--muted);font-family:var(--sans)'},t);
    label(0,names[0]||'','start');
    if(x(n-1)-x(h0)>70&&x(h0)-x(0)>70)label(h0,names[h0]||'','middle');
    label(n-1,next[next.length-1]||'','end');
    const total=s.total||all.length;
    if(total>hist.length)add('text',{x:L+4,y:T+10,'font-size':10,style:'fill:var(--faint);font-family:var(--sans)'},'last '+hist.length+' of '+total);
    return svg;
  }
  const STAGES=['lead','applied','screen','interview','final','offer','rejected'];
  function svgFunnel(funnel){
    const max=Math.max(1,...funnel.map(f=>f.count));
    const rowH=26, W=300, padL=78, barW=W-padL-30;
    let h=funnel.length*rowH+8, y=4, out='<svg width="100%" viewBox="0 0 '+W+' '+h+'" preserveAspectRatio="xMidYMid meet" style="font-family:var(--sans)">';
    funnel.forEach(f=>{
      const w=Math.max(2,Math.round(f.count/max*barW));
      out+='<text x="0" y="'+(y+12)+'" style="fill:var(--muted)" font-size="10">'+esc(f.stage)+'</text>';
      out+='<rect x="'+padL+'" y="'+y+'" width="'+w+'" height="16" rx="4" style="fill:var(--accent);fill-opacity:.85"/>';
      out+='<text x="'+(padL+w+5)+'" y="'+(y+12)+'" style="fill:var(--text-2)" font-size="10">'+f.count+'</text>';
      y+=rowH;
    });
    return out+'</svg>';
  }
  function svgTrend(byWeek){
    if(!byWeek||!byWeek.length)return '<div style="color:var(--muted);font-size:11px">No applications yet.</div>';
    const max=Math.max(1,...byWeek.map(w=>w.count));
    const W=300,H=120,padB=22,n=byWeek.length,bw=Math.min(34,(W-20)/n-6);
    let out='<svg width="100%" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="xMidYMid meet" style="font-family:var(--sans)">';
    byWeek.forEach((wk,i)=>{
      const x=12+i*((W-20)/n), bh=Math.round(wk.count/max*(H-padB-10));
      out+='<rect x="'+x+'" y="'+(H-padB-bh)+'" width="'+bw+'" height="'+Math.max(2,bh)+'" rx="3" style="fill:var(--accent);fill-opacity:.7"/>';
      out+='<text x="'+(x+bw/2)+'" y="'+(H-padB-bh-4)+'" style="fill:var(--text-2)" font-size="9" text-anchor="middle">'+wk.count+'</text>';
      out+='<text x="'+(x+bw/2)+'" y="'+(H-7)+'" style="fill:var(--muted)" font-size="8" text-anchor="middle">'+esc(wk.week.split('-W')[1]||'')+'</text>';
    });
    return out+'</svg>';
  }
  function statCard(k,v,sub){return '<div class="statcard"><div class="k">'+esc(k)+'</div><div class="v">'+v+(sub?' <small>'+esc(sub)+'</small>':'')+'</div></div>';}

  /* job tracker page */
  function fillStageSelect(sel,current){sel.innerHTML='';STAGES.forEach(s=>{const o=document.createElement('option');o.value=s;o.textContent=s;if(s===current)o.selected=true;sel.appendChild(o);});}
  async function loadJobs(){
    try{const d=await (await fetch('/api/jobs')).json();renderJobs(d);}catch(e){document.getElementById('jobList').innerHTML='<div style="color:var(--warn)">Could not load jobs.</div>';}
  }
  function renderJobs(d){
    const s=d.stats||{funnel:[],by_week:[]};
    document.getElementById('jobSub').textContent=(s.applications||0)+' application(s)';
    document.getElementById('jobStats').innerHTML=
      statCard('Applications',s.applications||0)+statCard('Interviews',s.interviews||0)+statCard('Offers',s.offers||0)+statCard('Response rate',Math.round((s.response_rate||0)*100)+'%');
    document.getElementById('jobFunnel').innerHTML=svgFunnel(s.funnel||[]);
    document.getElementById('jobTrend').innerHTML=svgTrend(s.by_week||[]);
    const list=document.getElementById('jobList');list.innerHTML='';
    if(!(d.jobs||[]).length){list.innerHTML='<div style="color:var(--muted);font-size:12px">No applications yet — add one above.</div>';return;}
    d.jobs.forEach(j=>{
      const row=document.createElement('div');row.className='jobrow';
      row.innerHTML='<div class="co">'+esc(j.company)+(j.role?'<small>'+esc(j.role)+'</small>':'')+'</div>';
      const sel=document.createElement('select');fillStageSelect(sel,j.stage);sel.setAttribute('aria-label','Stage for '+j.company);sel.onchange=()=>postJob({action:'update',id:j.id,stage:sel.value});
      row.appendChild(sel);
      const nd=document.createElement('span');nd.className='nd';nd.textContent=j.next_date||'';row.appendChild(nd);
      const rm=document.createElement('button');rm.className='rm';rm.innerHTML='&times;';rm.title='remove';rm.onclick=()=>postJob({action:'remove',id:j.id});
      row.appendChild(rm);list.appendChild(row);
    });
  }
  async function postJob(body){try{const r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json();if(!d.ok)throw new Error(d.message||'Job update failed');renderJobs(d);return true;}catch(e){document.getElementById('jobSub').textContent=String(e);return false;}}
  (function initJobForm(){
    fillStageSelect(document.getElementById('jobStage'),'applied');
    document.getElementById('jobAdd').onclick=async()=>{
      const c=document.getElementById('jobCompany'),r=document.getElementById('jobRole'),s=document.getElementById('jobStage');
      if(!c.value.trim())return;
      if(await postJob({action:'add',company:c.value.trim(),role:r.value.trim(),stage:s.value})){c.value='';r.value='';c.focus();}
    };
    document.getElementById('jobCompany').addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('jobAdd').click();});
  })();

  /* CoPilot — tailor a resume to a JD (ATS score + grounded bullets/cover letter) */
  document.getElementById('tlGo').onclick=async()=>{
    const resume=document.getElementById('tlResume').value.trim(),jd=document.getElementById('tlJD').value.trim();
    const msg=document.getElementById('tlMsg'),res=document.getElementById('tlResult');
    if(!resume||!jd){msg.className='mapmsg err';msg.textContent='Paste both your resume and the job description.';return;}
    msg.className='mapmsg';msg.textContent='Tailoring… this can take a moment.';res.innerHTML='';
    try{
      const r=await fetch('/api/copilot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({resume_text:resume,job_text:jd,company:document.getElementById('tlCompany').value.trim(),role:document.getElementById('tlRole').value.trim()})});
      const d=await r.json();
      if(!d.ok){msg.className='mapmsg err';msg.textContent=d.message||'Could not tailor.';return;}
      msg.textContent=(d.ats&&typeof d.ats.score==='number')?('ATS match '+d.ats.score+'%'+(d.used_llm?'':' · add a model key for the written sections')):'';
      setMd(res,d.message||'');
    }catch(e){msg.className='mapmsg err';msg.textContent='Could not reach the copilot.';}
  };

  /* live pipeline page */
  const PIPE_STAGES=['lead','applied','screen','interview','final','offer','rejected'];
  let pipeTimer=null, pipeBusy=false;
  function scoreBadge(ats){
    if(!ats||typeof ats.score!=='number')return '<span class="score s-na">no score</span>';
    const c=ats.score>=70?'s-hi':(ats.score>=45?'s-mid':'s-lo');
    return '<span class="score '+c+'" title="'+(ats.hit_count||0)+'/'+((ats.hit_count||0)+(ats.miss_count||0))+' keywords">ATS '+ats.score+'%</span>';
  }
  async function loadPipeline(){
    try{const d=await (await fetch('/api/pipeline')).json();renderPipeline(d);}
    catch(e){document.getElementById('pipeBoard').innerHTML='<div style="color:var(--warn)">Could not load pipeline.</div>';}
  }
  let profileLoaded=false;
  function renderPipeline(d){
    const s=d.stats||{}, r=d.resume||{};
    if(!profileLoaded){const p=r.profile||{};document.getElementById('rsContact').value=p.contact_links||'';document.getElementById('rsCerts').value=p.cert_links||'';document.getElementById('rsGithub').value=p.github_user||'';profileLoaded=true;}
    document.getElementById('pipeSub').textContent=(s.leads||0)+' lead(s) · '+(s.total||0)+' tracked';
    document.getElementById('pipeStats').innerHTML=
      statCard('Leads',s.leads||0)+statCard('Applications',s.applications||0)+statCard('Interviews',s.interviews||0)+statCard('Offers',s.offers||0);
    document.getElementById('rsStat').textContent=r.present?('resume set · '+(r.chars||0)+' chars'+(r.source?(' · '+r.source):'')):'no base resume yet — paste or load a file to enable scoring';
    const byStage={};PIPE_STAGES.forEach(st=>byStage[st]=[]);
    (d.jobs||[]).forEach(j=>{(byStage[j.stage]||(byStage[j.stage]=[])).push(j);});
    const board=document.getElementById('pipeBoard');board.innerHTML='';
    PIPE_STAGES.forEach(st=>{
      const col=document.createElement('div');col.className='col';
      col.innerHTML='<h4>'+esc(st)+' <b>'+byStage[st].length+'</b></h4>';
      byStage[st].forEach(j=>col.appendChild(pipeCard(j)));
      board.appendChild(col);
    });
  }
  function pipeCard(j){
    const card=document.createElement('div');card.className='pcard';
    let h='<div class="pco">'+esc(j.company||'')+'</div>';
    if(j.role)h+='<div class="prole">'+esc(j.role)+'</div>';
    h+='<div class="prow">'+scoreBadge(j.ats)+(j.tailored?'<span class="badge t-on">tailored</span>':'<span class="badge">not tailored</span>')+'</div>';
    card.innerHTML=h;
    const row=document.createElement('div');row.className='prow';row.style.marginTop='7px';
    const sel=document.createElement('select');fillStageSelect(sel,j.stage);sel.setAttribute('aria-label','Stage for '+j.company);sel.onchange=()=>postPipe({action:'stage',id:j.id,stage:sel.value});row.appendChild(sel);
    const tb=document.createElement('button');tb.textContent=j.tailored?'Re-tailor':'Tailor';tb.onclick=()=>tailorJob(j.id,tb);row.appendChild(tb);
    if(j.tailored_pdf){const pb=document.createElement('button');pb.textContent='PDF';pb.title='Download tailored resume PDF';pb.onclick=()=>window.open('/api/resume-pdf?id='+j.id,'_blank');row.appendChild(pb);}
    if(j.tailored&&j.tailored_package){const vb=document.createElement('button');vb.textContent='Preview';vb.onclick=()=>showPackage(j);row.appendChild(vb);}
    if(j.url&&/^https?:\/\//i.test(j.url)){const lb=document.createElement('button');lb.textContent='Open';lb.onclick=()=>window.open(j.url,'_blank','noopener');row.appendChild(lb);}
    card.appendChild(row);
    return card;
  }
  function showPackage(j){
    document.getElementById('pkgTitle').textContent='Tailored resume — '+(j.company||'')+(j.role?(' · '+j.role):'');
    const frame=document.createElement('iframe');
    frame.style.cssText='width:100%;height:760px;border:1px solid var(--hair-2);border-radius:8px;background:#fff';
    frame.setAttribute('sandbox','');frame.title='Tailored resume preview';
    frame.srcdoc=j.tailored_package||'';
    const body=document.getElementById('pkgBody');body.innerHTML='';body.appendChild(frame);
    document.getElementById('pkgCard').style.display='block';
    document.getElementById('pkgCard').scrollIntoView({behavior:'smooth',block:'nearest'});
  }
  async function postPipe(body){
    const msg=document.getElementById('pipeMsg');
    try{pipeBusy=true;const r=await fetch('/api/pipeline',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      const d=await r.json();if(d.message){msg.className='mapmsg'+(d.ok?'':' err');msg.textContent=d.message;}renderPipeline(d);return d;}
    catch(e){msg.className='mapmsg err';msg.textContent='Could not reach the server.';}
    finally{pipeBusy=false;}
  }
  async function tailorJob(id,btn){
    const msg=document.getElementById('pipeMsg');msg.className='mapmsg';msg.textContent='Tailoring #'+id+'… this can take a moment.';
    if(btn){btn.disabled=true;btn.textContent='…';}
    const d=await postPipe({action:'tailor',id:id});
    if(btn)btn.disabled=false;
    if(d&&d.ok){const j=(d.jobs||[]).find(x=>x.id===id);if(j)showPackage(j);}
  }
  (function initPipe(){
    document.getElementById('rsProfileSave').onclick=()=>postPipe({action:'profile',profile:{contact_links:document.getElementById('rsContact').value,cert_links:document.getElementById('rsCerts').value,github_user:document.getElementById('rsGithub').value}});
    document.getElementById('pullBtn').onclick=async()=>{
      const b=document.getElementById('pullBtn'),msg=document.getElementById('pipeMsg');
      b.disabled=true;b.textContent='⟳ Pulling…';msg.className='mapmsg';msg.textContent='Pulling leads from Jobright…';
      await postPipe({action:'pull'});b.disabled=false;b.textContent='⟳ Pull from Jobright';
    };
    document.getElementById('rsSave').onclick=async()=>{
      const t=document.getElementById('rsText').value.trim();if(!t)return;
      await postPipe({action:'resume',text:t});
    };
    document.getElementById('rsLoad').onclick=async()=>{
      const p=document.getElementById('rsPath').value.trim();if(!p)return;
      await postPipe({action:'resume_file',path:p});
    };
    document.getElementById('clearBtn').onclick=async()=>{
      if(!confirm('Remove all sourced leads? Your tracked applications are kept.'))return;
      await postPipe({action:'clear_leads'});
    };
    document.getElementById('autoRef').onchange=e=>pipeAutoRefresh(document.body.dataset.view==='pipeline');
  })();
  function pipeAutoRefresh(on){
    if(pipeTimer){clearInterval(pipeTimer);pipeTimer=null;}
    if(on&&document.getElementById('autoRef').checked){
      pipeTimer=setInterval(()=>{if(!document.hidden&&!pipeBusy&&document.body.dataset.view==='pipeline')loadPipeline();},20000);
    }
  }

  /* overview page */
  const HEALTH_LABEL={ok:'Online',degraded:'AI unreachable',setup:'Offline tools',checking:'Checking AI'};
  async function loadOverview(){
    document.getElementById('ovSub').textContent='Loading overview…';
    try{
      const personal=document.body.dataset.role==='personal';   // the job search is the owner's
      const [h,m,j]=await Promise.all([fetch('/api/health').then(r=>r.json()),fetch('/api/metrics').then(r=>r.json()),
        personal?Promise.resolve({}):fetch('/api/jobs').then(r=>r.json())]);
      const tiers=(h.llm&&h.llm.tiers)||{};
      const busy=Object.values(tiers).filter(v=>v==='degraded').length;
      document.getElementById('ovSub').textContent=new Date().toLocaleString();
      document.getElementById('ovCards').innerHTML=
        statCard('AI status',HEALTH_LABEL[h.overall]||'Unknown',busy?busy+' tier busy':'')+
        (personal?'':statCard('Applications',(j.stats&&j.stats.applications)||0,((j.stats&&j.stats.offers)||0)+' offers'))+
        statCard('CPU',Math.round(m.cpu_percent||0)+'%')+
        statCard('Memory',Math.round(m.ram_percent||0)+'%');
      let mh='';mh+=bar('CPU',m.cpu_percent,'%');mh+=bar('Memory',m.ram_percent,'%');(m.gpus||[]).forEach((g,index)=>{mh+=bar(gpuLabel(g,index),g.util_percent,'%','g');});
      document.getElementById('ovMetrics').innerHTML=mh;
      document.getElementById('ovFunnel').innerHTML=svgFunnel((j.stats&&j.stats.funnel)||[]);
    }catch(e){document.getElementById('ovSub').textContent='Overview could not load. Check the local server and retry.';}
  }
  setView(location.hash.replace('#/','')||'chat');

  /* health / first-run */
  async function loadHealth(){try{const h=await (await fetch('/api/health')).json();
    setSttEngine(h.stt&&h.stt.engine);
    ttsEngine=(h.tts&&h.tts.engine)||null;
    const pill=healthPill;
    let label=HEALTH_LABEL[h.overall]||'Unknown';
    const busy=Object.entries((h.llm&&h.llm.tiers)||{}).filter(([k,v])=>v==='degraded').map(([k])=>k);
    if(h.overall==='ok'&&busy.length){label=busy.join('/')+' model busy';}
    setStatus(h.overall+(h.overall==='ok'&&busy.length?' busy':''),label);
    const tierNote=busy.length?` · busy: ${busy.join(', ')} (using a faster model)`:'';
    pill.title=`AI: ${h.llm.configured?(h.llm.reachable===false?'configured but unreachable':h.llm.reachable===true?'connected':'configured, checking'):'not configured'} · vault: ${h.vault.connected?'connected':'off'} · email: ${h.email.configured?'on':'off'}${tierNote}`;
    railStatus.title=pill.title;
    if(h.storage_warnings?.length){hint.textContent=h.storage_warnings.join(' ');}
    const card=document.getElementById('setupCard');
    if(card){
      if(h.overall==='setup'){card.style.display='';card.innerHTML='<b>Connect your AI</b>No language model is configured, so I can only use offline routing. Set <code>LAPTOP_AGENT_LLM_PROVIDER=openai-compatible</code> and your model connection in <code>.env</code> (e.g. <code>OPENAI_API_KEY</code>, <code>OPENAI_MODEL</code>, <code>OPENAI_BASE_URL</code>) and restart. File, search, and memory commands still work without it.';}
      else if(h.overall==='degraded'){card.style.display='';card.innerHTML='<b>AI endpoint unreachable</b>Your model is configured but I can\'t reach it right now — check your network or API key. Offline commands (files, search, memory) still work.';}
      else card.style.display='none';
    }
  }catch(e){}}
  pollWhenVisible(loadHealth,12000);loadHealth();
  document.addEventListener('visibilitychange',()=>{if(document.hidden)return;if(drawerOpen()){loadMetrics();loadAgents();}loadHealth();if(document.getElementById('schedPanel').open)loadSchedule();if(document.getElementById('runsPanel').open)loadAgentRuns();if(document.body.dataset.view==='pipeline')loadPipeline();});

  /* voice */
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition; let rec=null,dictating=false;
  // Native app window (pywebview): ?app=1 is set by run_desktop. There is no Web Speech
  // API, so voice records audio and uses the server (/api/transcribe + /api/tts).
  const NATIVE=location.search.indexOf('app=1')>=0;
  // Server speech: record here, transcribe on the server (hosted Parakeet ~1s, or a local
  // engine). More accurate than the browser recognizer. It has no recognizer running while
  // we speak, so spoken barge-in works on microphone *level* instead (serverBargeStart):
  // the mic stays open with echo cancellation and sustained sound above our own leakage
  // cuts the reply off. Space and Interrupt remain the guaranteed manual fallback.
  let typeAnim=true;
  try{typeAnim=localStorage.getItem('jarvis_typeanim')!=='off';}catch(e){}
  let sttServer=false, sttEngine=null;
  try{const saved=localStorage.getItem('jarvis_stt');if(saved)sttServer=saved==='server';}catch(e){}
  let sttChosen=false;
  try{sttChosen=!!localStorage.getItem('jarvis_stt');}catch(e){}
  function useServerStt(){return NATIVE||(sttServer&&!!sttEngine);}
  // Replies are spoken by /api/tts in the app window, which has no speechSynthesis, and in a
  // tab whenever the server has Magpie: hosted Magpie beats the browser's voices, the offline
  // pyttsx3 one does not, and LAPTOP_AGENT_TTS=offline reports pyttsx3, so it keeps a tab local.
  let ttsEngine=null;
  function useServerTts(){return NATIVE||ttsEngine==='riva:magpie';}
  function setSttEngine(name){
    sttEngine=name||null;
    // Nothing was chosen yet: prefer the server whenever the server has an engine, since
    // that is the accurate path. An explicit choice always wins.
    if(!sttChosen)sttServer=!!sttEngine;
    const box=document.getElementById('sttServer');
    if(box){
      box.setAttribute('aria-checked',String(useServerStt()));
      box.classList.toggle('on',useServerStt());
      box.disabled=!sttEngine||NATIVE;
    }
    const note=document.getElementById('sttNote');
    if(note)note.textContent=NATIVE?'The app window always transcribes on the server.'
      :!sttEngine?'No server engine installed — using the browser recognizer.'
      :sttServer?(sttEngine+' — accurate. Just start talking to cut in, or press Space.')
      :(sttEngine+' available. The browser recognizer is flakier but can be interrupted by voice.');
  }
  (function(){
    const box=document.getElementById('typeAnim');
    const paint=()=>{box.setAttribute('aria-checked',String(typeAnim));box.classList.toggle('on',typeAnim);};
    paint();
    box.onclick=()=>{typeAnim=!typeAnim;try{localStorage.setItem('jarvis_typeanim',typeAnim?'on':'off');}catch(e){}paint();};
  })();
  document.getElementById('sttServer').onclick=()=>{
    if(!sttEngine||NATIVE)return;
    sttServer=!sttServer; sttChosen=true;
    try{localStorage.setItem('jarvis_stt',sttServer?'server':'browser');}catch(e){}
    setSttEngine(sttEngine);
  };
  if(!SR)micBtn.style.display='none';                   // dictation needs Web Speech; voice mode uses the server in NATIVE
  // pick the most human-sounding installed voice (Edge "Natural"/"Online" neural voices)
  let ttsVoice=null;
  function pickVoice(){
    if(!window.speechSynthesis)return;const vs=speechSynthesis.getVoices(); if(!vs.length)return;
    const prefer=['Natural','Online','Aria','Jenny','Ava','Emma','Sonia','Libby','Michelle','Andrew','Guy','Ryan','Google US English'];
    for(const p of prefer){const v=vs.find(x=>x.name.includes(p)&&/^en/i.test(x.lang));if(v){ttsVoice=v;return;}}
    ttsVoice=vs.find(x=>/^en/i.test(x.lang))||vs[0];
  }
  if(window.speechSynthesis)speechSynthesis.onvoiceschanged=pickVoice; pickVoice();
  window.addEventListener('pagehide',()=>{if(activeRecording)activeRecording.stop(false);endVoice();stopGen();});
  micBtn.onclick=()=>{if(!SR)return;if(dictating){rec&&rec.stop();return;}rec=new SR();rec.lang='en-US';rec.interimResults=true;dictating=true;micBtn.classList.add('live');const base=ta.value?ta.value+' ':'';rec.onresult=e=>{let t='';for(let i=e.resultIndex;i<e.results.length;i++)t+=e.results[i][0].transcript;ta.value=base+t;auto();};rec.onend=()=>{dictating=false;micBtn.classList.remove('live');};rec.start();};
  // One handler, two buttons. The orb-focus one is a second surface for the same toggle,
  // not a second implementation — the availability check below is the thing that must not
  // be duplicated, since it is the only place that knows voice cannot run here at all.
  function toggleVoice(){if(!SR&&!NATIVE){alert('Speech recognition is not available here.');return;}voiceActive?endVoice():startVoice();}
  voiceBtn.onclick=toggleVoice;
  if(orbVoiceBtn)orbVoiceBtn.onclick=toggleVoice;
  // Push to talk: Ctrl+Space here, and Ctrl+Alt+J from any app through the desktop window's
  // global hotkey (hotkey.py), which calls jarvisHotkey. Captured first, so the Space handlers
  // below (interrupt, stop a recording) never see the same press.
  window.jarvisHotkey=toggleVoice;
  const desktopHotkeyChannel=new URLSearchParams(location.search).get('desktop_hotkey');
  if(desktopHotkeyChannel){
    let last=null,closed=false;
    window.addEventListener('pagehide',()=>{closed=true;});
    (async function listenDesktopHotkey(){
      while(!closed){
        try{
          const query=new URLSearchParams({channel:desktopHotkeyChannel});
          if(last!==null)query.set('after',String(last));
          const response=await fetch('/api/hotkey?'+query);
          if(!response.ok)return;
          const next=Number((await response.json()).sequence);
          if(closed||!Number.isSafeInteger(next))return;
          if(last!==null)for(let n=last;n<next;n++)toggleVoice();
          last=next;
        }catch(e){if(!closed)await new Promise(resolve=>setTimeout(resolve,1000));}
      }
    })();
  }
  document.addEventListener('keydown',e=>{
    if(e.ctrlKey&&!e.altKey&&!e.metaKey&&e.code==='Space'&&!e.repeat){e.stopImmediatePropagation();toggleVoice();}
  },true);
  // Both surfaces show the same state. Whichever one is on screen has to be right.
  function paintVoiceButtons(on){
    voiceBtn.classList.toggle('on',on);
    if(orbVoiceBtn){orbVoiceBtn.classList.toggle('on',on);orbVoiceBtn.setAttribute('aria-pressed',String(on));}
  }
  // "Hey Jarvis" (Jeevan's choice, 2026-10-15: on unless switched off). The microphone stays open,
  // each burst of speech is cut into a clip and checked on this laptop (/api/wake, local Whisper),
  // and nothing else is done with it. It steps aside while voice mode has the microphone and comes
  // back after; while we speak, record or think, what it hears is dropped.
  const WAKE_KEY='jarvis_wake', wakeBtn=document.getElementById('wakeBtn');
  let wakeOn=true; try{wakeOn=localStorage.getItem(WAKE_KEY)!=='off';}catch(e){}
  let wakeStop=null, wakeChecking=false, wakeUnavailable=false;
  function paintWake(){
    if(!wakeBtn)return;
    wakeBtn.classList.toggle('on',wakeOn&&!wakeUnavailable);wakeBtn.setAttribute('aria-pressed',String(wakeOn));
    wakeBtn.title=wakeUnavailable?'"Hey Jarvis" needs local speech recognition on the server (pip install openai-whisper)'
      :wakeOn?'Listening for "Hey Jarvis" - click to stop':'"Hey Jarvis" is off - click to listen for it';
  }
  function setWake(on){wakeOn=on;try{localStorage.setItem(WAKE_KEY,on?'on':'off');}catch(e){}paintWake();if(on)wakeResume();else wakePause();}
  if(wakeBtn)wakeBtn.onclick=()=>setWake(!wakeOn);
  function wakePause(){if(wakeStop){const stop=wakeStop;wakeStop=null;stop();}}
  function wakeResume(){setTimeout(wakeListen,800);}
  async function wakeListen(){
    if(!wakeOn||wakeUnavailable||wakeStop||voiceActive)return;
    if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia)return;   // http on a LAN address: no microphone at all
    let stream;
    try{stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});}
    catch(e){return;}
    if(!wakeOn||voiceActive||wakeStop){stream.getTracks().forEach(t=>t.stop());return;}
    const ac=new (window.AudioContext||window.webkitAudioContext)();try{await ac.resume();}catch(e){}
    const src=ac.createMediaStreamSource(stream), proc=ac.createScriptProcessor(4096,1,1), sink=ac.createGain();sink.gain.value=0;
    const rate=ac.sampleRate||48000, frameMs=4096/rate*1000;
    let floor=0.01, clip=[], loud=0, quiet=0, inSpeech=false;
    const stop=()=>{try{proc.disconnect();}catch(e){}try{src.disconnect();}catch(e){}try{ac.close();}catch(e){}stream.getTracks().forEach(t=>t.stop());};
    wakeStop=stop;
    proc.onaudioprocess=e=>{
      if(wakeStop!==stop)return;
      if(busy||voiceActive||speaking||activeRecording||performance.now()-speechEndedAt<800){clip=[];inSpeech=false;loud=0;return;}
      const ch=e.inputBuffer.getChannelData(0);let sum=0;for(let i=0;i<ch.length;i+=4)sum+=ch[i]*ch[i];
      const level=Math.sqrt(sum/(ch.length/4)), bar=Math.max(0.02,floor*3);
      if(!inSpeech){
        floor=floor*0.95+level*0.05;
        clip.push(new Float32Array(ch));if(clip.length>3)clip.shift();     // a little from before the voice began
        if(level>bar){loud+=frameMs;if(loud>=150){inSpeech=true;quiet=0;}}else loud=0;
        return;
      }
      clip.push(new Float32Array(ch));
      quiet=level>bar?0:quiet+frameMs;
      const length=clip.length*frameMs;
      if(quiet>=600||length>=6000){
        const samples=flattenF32(clip);clip=[];inSpeech=false;loud=0;quiet=0;
        if(length>=400)wakeCheck(samples,rate);
      }
    };
    src.connect(proc);proc.connect(sink);sink.connect(ac.destination);
  }
  async function wakeCheck(samples,rate){
    if(wakeChecking||busy)return;                  // a burst while a chat or wake check is running is dropped
    wakeChecking=true;
    const busyEpoch=wakeBusyEpoch;
    try{
      const r=await fetch('/api/wake',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({audio:encodeWavB64(samples,rate)})});
      const d=await r.json();
      if(d.available===false){wakeUnavailable=true;wakePause();paintWake();return;}
      if(d.wake&&wakeOn&&!voiceActive&&!busy&&busyEpoch===wakeBusyEpoch){wakePause();chime();startVoice((d.rest||'').trim());}
    }catch(e){}
    finally{wakeChecking=false;}
  }
  // "turn off the wake word", "stop listening for hey jarvis", and back on: answered here.
  const WAKE_SAID=/^\s*(?:please\s+)?(?:(?:turn|switch)\s+(off|on)\s+(?:the\s+)?(?:wake\s*word|hey\s+jarvis|always[\s-]listening)|(stop|start|resume)\s+listening\s+for\s+(?:the\s+)?(?:wake\s*word|hey\s+jarvis))\s*[.!]*\s*$/i;
  function wakeCommand(text){
    const m=WAKE_SAID.exec(text||'');if(!m)return null;
    const on=(m[1]||m[2]).toLowerCase(), want=on==='on'||on==='start'||on==='resume';
    setWake(want);
    return want?'Listening for "Hey Jarvis" again.':'Okay, I\'ve stopped listening for "Hey Jarvis". Say or type "turn on the wake word" to bring it back.';
  }
  paintWake();wakeResume();
  // A conversation that "Hey Jarvis" or the greeting opened ends when the user goes quiet, and the
  // microphone goes back to listening for the name. One started from the Voice button stays on.
  const QUIET_END_MS=12000, UNHEARD_SPEECH_MS=30000;
  let voiceCasual=false, lastVoiceActivity=0;
  // Greeted once a window when the app opens (Jeevan, 2026-10-15). In the app window it is spoken
  // and the conversation is open for an answer; in a tab, where sound needs a click first, it is
  // shown. With the wake word off the microphone stays closed, so it is shown only.
  // The first message starts a session, which clears the chat; the greeting it answers stays.
  let greetNode=null;
  function keepGreeting(){if(greetNode){clearEmpty();chat.appendChild(greetNode);greetNode=null;}}
  async function greet(){
    try{if(sessionStorage.getItem('jarvis_greeted'))return;sessionStorage.setItem('jarvis_greeted','1');}catch(e){}
    let d=null;try{d=await (await fetch('/api/greeting')).json();}catch(e){}
    if(!d||!d.ok||!d.text)return;
    // Too late once the user has started: it would land under their own message.
    if(!chat.querySelector('.empty'))return;
    greetNode=renderMsg('bot','');setMd(greetNode.querySelector('.md'),d.text);
    if(!NATIVE||!wakeOn||voiceActive||busy||activeRecording)return;
    voiceGeneration++;voiceActive=true;voiceCasual=true;lastVoiceActivity=performance.now();spokenRecent=[];bargeReset();
    document.body.classList.add('voicing');paintVoiceButtons(true);wakePause();voiceTurnReset();streamComplete=true;enqueueTTS(d.text);
  }
  setTimeout(greet,600);
  vend.onclick=endVoice;
  if(vint)vint.onclick=interruptNow;
  function vSet(st,l){voice.dataset.state=st;vstate.textContent=l;}
  // Voice mode is signalled by a violet theme shift (body.voicing) — no full-screen
  // written overlay. The conversation itself still streams into the chat panel.
  let captureStop=null,activeAudio=null,activeAudioURL=null,voiceGeneration=0;
  function releaseAudio(){if(activeAudio){activeAudio.onended=activeAudio.onerror=null;activeAudio.pause();activeAudio.src='';activeAudio=null;}if(activeAudioURL){URL.revokeObjectURL(activeAudioURL);activeAudioURL=null;}}
  function startVoice(first){if(activeRecording){voiceNotice('Stop the current recording before starting voice chat.');return;}voiceGeneration++;voiceActive=true;spokenRecent=[];bargeReset();voiceCasual=typeof first==='string';lastVoiceActivity=performance.now();document.body.classList.add('voicing');paintVoiceButtons(true);wakePause();if(typeof first==='string'&&first){vtrans.textContent=first;vSet('thinking','Thinking');send(first);}else listen();}
  function endVoice(){voiceGeneration++;voiceActive=false;bargePaused=false;if(captureStop){captureStop();captureStop=null;}releaseAudio();recognizing=false;bargeStop();document.body.classList.remove('voicing');paintVoiceButtons(false);setCore('idle');ttsQueue=[];speaking=false;streamComplete=true;try{rec&&rec.stop();}catch(e){}try{speechSynthesis.cancel();}catch(e){}wakeResume();}
  let recognizing=false, speaking=false;
  // streaming speech: sentences arrive as `tts` events mid-generation and are spoken
  // one at a time so the first sentence plays while the rest is still being written.
  // Bumped every time speech is stopped. A turn that is still streaming keeps sending
  // `tts` events, and clearing the queue does not stop the next one arriving: pressing
  // Space silenced the current sentence and then the reply carried straight on with the
  // next. An event from a turn that was interrupted is dropped rather than spoken.
  let ttsQueue=[], streamComplete=false, spokeAny=false, ttsEpoch=0;
  function voiceTurnReset(){ttsQueue=[];streamComplete=false;spokeAny=false;speaking=false;falsePauses=0;}   // no cancel(): Chrome drops the next speak() if cancel() ran just before it
  function voiceTurnDone(reply,epoch){
    if(epoch!==undefined&&epoch!==ttsEpoch)return;        // this turn was interrupted; do not speak its reply
    streamComplete=true;
    if(!spokeAny){ if(reply){enqueueTTS(reply);} else { afterTurn(); } }   // no streamed sentences (e.g. a tool result) — speak the whole reply
    else pumpTTS();                                                        // resume check in case the queue already drained
  }
  function enqueueTTS(text){const t=(text||'').trim();if(!t)return;spokeAny=true;ttsQueue.push(t);pumpTTS();prefetchTTS();}
  function pumpTTS(){
    if(!voiceActive){ttsQueue=[];return;}
    if(speaking)return;                                  // one utterance at a time
    if(!ttsQueue.length){if(streamComplete)afterTurn();return;}
    speakChunk(ttsQueue.shift());
  }
  // 800ms, not 500: Bluetooth speakers are still playing the reply's last words for a few
  // hundred ms after the browser reports it ended, and the microphone heard them.
  function afterTurn(){lastVoiceActivity=performance.now();bargeStop();if(voiceActive)setTimeout(()=>{if(voiceActive&&!speaking&&!ttsQueue.length)listen();},800);else setCore('idle');}  // echo-guard delay; release the barge mic before listening reopens it
  // What is actually worth saying out loud. A picture, a link target or a code block has
  // nothing speakable in it, and reading a URL aloud used to feed a garbled "slash api
  // slash image question mark name equals…" back into the microphone — which the echo
  // guard could not match, so the agent answered itself and drew again. Mirrors
  // voice.clean_for_speech on the server.
  function speakable(text){
    let t=String(text||'');
    t=t.replace(/```[\s\S]*?```/g,' ');
    t=t.replace(/!\[[^\]]*\]\([^)]*\)/g,' ');       // an embedded picture
    t=t.replace(/\[([^\]]+)\]\([^)]*\)/g,'$1');     // a link reads as its label
    t=t.replace(/(?:https?:\/\/|www\.)\S+/gi,' ');
    t=t.replace(/(^|\s)\/\S*\/\S+/g,' ');           // bare paths like /api/image?name=…
    t=t.replace(/^\s*[-*•·]\s+/gm,'');   // a leading bullet marker is not a word
    t=t.replace(/\s*(?:→|->)\s*/g,' to ');   // an arrow reads as "to" (voice.py's _ARROW)
    t=t.replace(/[`*#_>\[\]()|~]+/g,' ');
    return t.replace(/\s+/g,' ').replace(/ ([.,!?;:])/g,'$1').trim();
  }
  // The last few things we actually said. Compared one at a time rather than as one
  // long blob: the old accumulator grew to 600 characters, so its word set matched
  // almost any real sentence and the user's own interruptions were rejected as echo.
  let spokenRecent=[], speechEndedAt=0;
  function rememberSpoken(t){spokenRecent.push(t);if(spokenRecent.length>6)spokenRecent.shift();}
  // reject recognized speech that is really the agent hearing its own voice
  function isEcho(q){
    const norm=s=>s.toLowerCase().replace(/[^a-z0-9 ]/g,'').replace(/\s+/g,' ').trim();
    const a=norm(q); if(!a)return false;
    const aw=a.split(' ');
    // Also each pair said back to back: the microphone does not hear sentence boundaries,
    // so "…in snow. The weather in…" matched neither half well enough and was answered as
    // the user. Pairs, never the whole history - a long blob matches any real sentence.
    const heard=spokenRecent.concat(spokenRecent.slice(1).map((s,i)=>spokenRecent[i]+' '+s));
    for(const spoken of heard){
      const b=norm(spoken); if(!b)continue;
      if(b.includes(a)||a.includes(b))return true;
      const bw=new Set(b.split(' '));
      if(aw.length>1 && aw.filter(w=>bw.has(w)).length/aw.length>0.7)return true;
    }
    return false;
  }
  // --- barge-in: keep a recognizer alive while J.A.R.V.I.S speaks; if the user says a
  // real phrase (not the TTS echo) it stops talking and answers the new input with the
  // prior context. Best with headphones — open speakers can feed the voice back into
  // the mic. The Interrupt button / Space bar are the always-reliable manual fallback.
  let barge=null, barged=false;
  // Loop breaker. On open speakers the microphone hears the reply, and a mis-classified
  // echo starts a turn that speaks, is heard again, and starts another — which is how a
  // single "draw a city" became four images. Two spoken interruptions inside 25s are
  // allowed; a third means we are hearing ourselves, so spoken barge-in switches off for
  // the rest of the session and the manual Interrupt stays available.
  let bargeOff=false, bargeCount=0, bargeWindow=0;
  function bargeAllowed(){
    const now=performance.now();
    if(now-bargeWindow>25000){bargeWindow=now;bargeCount=0;}
    if(++bargeCount>2){
      bargeOff=true; bargeStop();
      voiceNotice('I kept hearing my own voice, so voice interruption is off. Press Space to cut in.');
      return false;
    }
    return true;
  }
  function bargeReset(){bargeOff=false;bargeCount=0;bargeWindow=performance.now();voiceNotice('');}   // voice restarted or Space pressed: the notice no longer holds
  function bargeStop(){if(barge){try{barge.onresult=barge.onerror=barge.onend=null;barge.abort();}catch(e){}barge=null;}serverBargeStop();}

  // --- barge-in when speech is transcribed on the server -----------------------------
  // Server STT records rather than running the browser recognizer, so there is no
  // recognizer listening while we speak and nothing could interrupt by voice at all —
  // `bargeStart` used to return immediately whenever `useServerStt()` was true, which is
  // the default as soon as the server has an engine. Listen for *energy* instead: hold the
  // microphone open with echo cancellation while J.A.R.V.I.S talks, learn how loud our own
  // output still leaks through, and treat sustained sound well above that as the user
  // starting to speak. The capture keeps running through the interruption, so the words
  // said before the trigger are transcribed too — otherwise re-opening the microphone
  // swallowed the first half of the sentence.
  let sBarge=null;
  // --- the meter ---------------------------------------------------------------------
  // Barge-in was fixed twice on paper and still reported as not working, because nobody
  // could see what the microphone was hearing: the threshold was a constant in a closure.
  // Show it. `peak` is what we just heard, `leak` is how much of our own voice survives
  // echo cancellation, `trig` is what the user has to beat. Square-rooted so the
  // interesting range (0-0.15) occupies most of the bar instead of its first eighth.
  const METER_FS=0.5, METER_MS=80;
  let meterAt=0;
  const vmFill=document.getElementById('vmfill'),
        vmThr=document.getElementById('vmthr'),vmBox=document.getElementById('vmeter'),
        vmNow=document.getElementById('vmnow'),vmLeak=document.getElementById('vmleak'),
        vmTrig=document.getElementById('vmtrig');
  const meterPct=v=>Math.min(100,Math.sqrt(Math.max(0,v)/METER_FS)*100);
  function meterShow(on){if(vmBox)vmBox.hidden=!on;if(!on)meterAt=0;}
  function meterPaint(peak,leak,trig,force){
    if(!vmBox||vmBox.hidden)return;
    const now=performance.now();
    if(!force&&now-meterAt<METER_MS)return;               // just under one frame (4096/48000 = 85ms): one paint per callback
    meterAt=now;
    const bar=vmFill&&vmFill.parentNode;
    if(vmFill)vmFill.style.width=meterPct(peak).toFixed(1)+'%';
    if(vmThr)vmThr.style.left=meterPct(trig).toFixed(1)+'%';
    if(bar)bar.classList.toggle('over',peak>trig);
    if(vmNow)vmNow.textContent=peak.toFixed(3);
    if(vmLeak)vmLeak.textContent=leak.toFixed(3);
    if(vmTrig)vmTrig.textContent=trig.toFixed(3);
  }
  function serverBargeStop(){
    meterShow(false);
    if(!sBarge)return;
    const s=sBarge; sBarge=null;
    try{s.proc.onaudioprocess=null;s.proc.disconnect();}catch(e){}
    try{s.src.disconnect();}catch(e){}
    try{s.ac.close();}catch(e){}
    try{s.stream.getTracks().forEach(t=>t.stop());}catch(e){}
  }
  // A loud moment only pauses the reply until its words are heard, so it is not an
  // interruption and does not count toward bargeAllowed(): it did, and three coughs in
  // one reply switched voice interruption off for the session. Pauses get their own
  // limit instead, because every sentence re-arms barge-in - an echo that keeps clearing
  // the bar would pause and resume the reply to its end. After two, the rest of that
  // reply plays through; voiceTurnReset() starts the next one fresh.
  let bargePaused=false, falsePauses=0;
  function commitBarge(){
    bargePaused=false; barged=true; ttsEpoch++;
    try{speechSynthesis.cancel();}catch(_){}
    try{if(activeAudio)activeAudio.pause();}catch(_){}
    releaseAudio(); ttsQueue=[]; speaking=false; streamComplete=true;
    if(busy)stopGen();
  }
  function resumeAfterFalseBarge(){
    if(!bargePaused){listen();return;}
    bargePaused=false; falsePauses++;
    try{if(activeAudio)activeAudio.play();else speechSynthesis.resume();}catch(_){}
    setCore('speaking'); vSet('speaking','Speaking');
    if(speaking)serverBargeStart();                     // keep listening for a real interruption
  }
  function ourVoicePlaying(){
    try{if(activeAudio&&!activeAudio.paused&&activeAudio.currentTime>0)return true;}catch(e){}
    try{return !!(window.speechSynthesis&&speechSynthesis.speaking);}catch(e){return false;}
  }
  async function serverBargeStart(){
    if(sBarge||!voiceActive||bargeOff||falsePauses>=2||!navigator.mediaDevices)return;
    const generation=voiceGeneration;
    let stream;
    try{stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});}
    catch(e){return;}                                    // no microphone: Space and Interrupt still cut in
    if(!voiceActive||generation!==voiceGeneration||!speaking){stream.getTracks().forEach(t=>t.stop());return;}
    let ac;
    try{ac=new (window.AudioContext||window.webkitAudioContext)();}
    catch(e){stream.getTracks().forEach(t=>t.stop());return;}
    const src=ac.createMediaStreamSource(stream), proc=ac.createScriptProcessor(4096,1,1), sink=ac.createGain();
    sink.gain.value=0;                                   // a muted sink keeps the graph running without feedback
    sBarge={stream,ac,src,proc};
    barged=false;
    const rate=ac.sampleRate||48000, MAX=rate*12;
    const samples=[]; let held=0;
    let floor=0.015, learned=0, loudMs=0, lastLoud=0, fired=false, firedAt=0;
    const level=()=>Math.max(bargeFloor,floor*2.2);      // never trust a threshold below room noise
    meterShow(true); meterPaint(0,floor,level(),true);
    const finishBarge=async()=>{
      const chunks=samples.slice(); serverBargeStop();
      if(!voiceActive||generation!==voiceGeneration)return;
      vSet('thinking','Transcribing…');
      let q='';
      try{
        const r=await fetch('/api/transcribe',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({audio:encodeWavB64(flattenF32(chunks),rate),ext:'wav'})});
        const d=await r.json(); q=(d.text||'').trim();
      }catch(e){}
      if(!voiceActive||generation!==voiceGeneration)return;
      // Three words and not our own, the rule the browser barge-in always had. Anything
      // less - "G men.", "Properly." - is our voice or the room, and the reply resumes.
      if(q.split(/\s+/).filter(Boolean).length<3||isEcho(q)){resumeAfterFalseBarge();return;}
      if(!bargeAllowed()){resumeAfterFalseBarge();return;}   // a third real interruption inside 25s: we are hearing ourselves
      commitBarge();
      vtrans.textContent=q; vSet('thinking','Thinking');
      send(q);
    };
    proc.onaudioprocess=e=>{
      if(!sBarge)return;
      const ch=e.inputBuffer.getChannelData(0);
      samples.push(new Float32Array(ch)); held+=ch.length;
      while(held>MAX&&samples.length>1){held-=samples[0].length;samples.shift();}
      let peak=0;for(let i=0;i<ch.length;i+=4){const v=Math.abs(ch[i]);if(v>peak)peak=v;}
      const now=performance.now();
      meterPaint(peak,floor,level());
      if(!fired){
        // The first frames of PLAYBACK are our own voice leaking past echo cancellation:
        // measure it. This started before the audio was even fetched, learned silence, set
        // the bar at the floor, and then our own voice cleared it and was answered.
        if(!ourVoicePlaying())return;
        if(learned++<6){floor=Math.max(floor,peak);return;}
        if(peak>level()){loudMs+=ch.length/rate*1000;lastLoud=now;}
        else if(now-lastLoud>250)loudMs=0;               // a cough or a door is not a sentence
        if(loudMs<220)return;
        // Stop talking immediately. Not stopSpeaking(), which would tear down this very
        // capture — the rest of what the user is saying still has to be recorded.
        fired=true; firedAt=now; lastLoud=now;
        // Keep ~0.6s before the trigger (the start of what the user said), not the 12s of
        // our own reply that the buffer held - that was transcribed and sent as a question.
        const keep=Math.ceil(0.6*rate/4096); if(samples.length>keep)samples.splice(0,samples.length-keep);
        // Pause, not stop: until the words are heard this may be our own voice or the room,
        // and cutting the reply for it lost the rest of the answer (the biryani recipe ended
        // at "cilant"). commitBarge() makes it final; resumeAfterFalseBarge() undoes it.
        bargePaused=true;
        try{if(activeAudio)activeAudio.pause();else speechSynthesis.pause();}catch(_){}
        setCore('listening'); vSet('listening','Listening'); vtrans.textContent='Listening — go ahead';
        return;
      }
      if(peak>level())lastLoud=now;
      else if(now-lastLoud>1000)return finishBarge();     // ~1s of silence ends the sentence
      if(now-firedAt>14000)finishBarge();                 // hard cap
    };
    try{src.connect(proc);proc.connect(sink);sink.connect(ac.destination);}
    catch(e){serverBargeStop();}
  }

  function bargeStart(){
    if(!voiceActive||bargeOff)return;
    if(useServerStt()){serverBargeStart();return;}        // no recognizer to listen with — watch the microphone level
    if(!SR)return; bargeStop(); barged=false;
    try{barge=new SR();}catch(e){return;}
    barge.lang='en-US';barge.interimResults=true;barge.continuous=true;
    barge.onresult=e=>{if(barged)return;let t='';for(let i=0;i<e.results.length;i++)t+=e.results[i][0].transcript;
      // Three words, not two: "a city" is echo, "add a spaceship to it" is a person.
      const q=t.trim(); if(q.split(/\s+/).filter(Boolean).length>=3 && !isEcho(q) && bargeAllowed()){barged=true;userInterrupt(q);}};
    barge.onerror=()=>{};
    barge.onend=()=>{if(barge&&voiceActive&&speaking&&!barged){try{barge.start();}catch(e){}}};
    try{barge.start();}catch(e){}
  }
  function stopSpeaking(){bargePaused=false;ttsEpoch++;try{speechSynthesis.cancel();}catch(e){}try{if(activeAudio)activeAudio.pause();}catch(e){}releaseAudio();ttsQueue=[];speaking=false;streamComplete=true;bargeStop();}
  // Manual cut-in: stop speaking AND stop generating, then listen. Without stopGen the
  // reply kept being written server-side and its next sentence was spoken over the top.
  function interruptNow(){if(!voiceActive)return;bargeReset();stopSpeaking();if(busy)stopGen();vSet('listening','Listening');listen();}
  function userInterrupt(q){if(!voiceActive)return;stopSpeaking();if(busy)stopGen();vSet('thinking','Thinking');setTimeout(()=>{if(voiceActive)send(q);},200);}  // spoken barge-in: abort any in-flight turn, then answer with context
  // --- voice timing HUD: marks where each turn spends time so latency is visible ---
  let vT0=0, vMarks=[], vTimes={}, vSent=false;
  function vstart(){vT0=performance.now();vMarks=[];vTimes={};vSent=false;}
  // The first audio of a reply sends the turn's marks to the timings log (tracing.log_voice): timings only, no words.
  function vsend(){if(vSent||vTimes.settle==null||vTimes.reply==null)return;vSent=true;
    const marks={};for(const k of ['settle','stt','reply','speak'])if(vTimes[k]!=null)marks[k]=vTimes[k];
    fetch('/api/voice-timing',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({marks})}).catch(()=>{});}
  function vmark(label){const s=(performance.now()-vT0)/1000, dt=s.toFixed(1);vMarks.push(label+' '+dt);if(vTimes[label]==null)vTimes[label]=Math.round(s*1000)/1000;if(label==='speak')vsend();const e=document.getElementById('vdbg');if(e)e.textContent='⏱ '+vMarks.join(' · ')+'s';try{console.log('[voice]',label,dt+'s');}catch(_){}}
  function listen(){
    if(voiceCasual&&voiceActive&&!speaking&&performance.now()-lastVoiceActivity>QUIET_END_MS){endVoice();return;}
    if(useServerStt())return nativeListen();             // record here, transcribe on the server
    if(!voiceActive||recognizing||speaking)return;      // never listen while speaking
    setCore('listening');vSet('listening','Listening');vtrans.textContent='Listening — speak now';
    vstart();
    // continuous + our own silence timer: Chrome's built-in end-of-speech detection can
    // wait many seconds before firing onend, which feels like a long "thinking" pause.
    // We finalize ~1.2s after the user stops talking so the turn snaps to the reply.
    rec=new SR();rec.lang='en-US';rec.interimResults=true;rec.continuous=true;recognizing=true;
    let fin='',heard=false,silence=null,handled=false;
    // Act on the transcript we already have the moment the user pauses, and abort()
    // immediately — waiting for Chrome's stop()/onend stalled ~28s in testing.
    const handle=async(raw)=>{
      if(handled)return; handled=true; recognizing=false; clearTimeout(silence);
      try{rec.abort();}catch(e){}
      if(!voiceActive||speaking)return;
      const q=(raw||'').trim();
      // The tail of an utterance is still in the air right after it ends; anything the
      // recognizer reports in that window is ours, not the user's.
      if(performance.now()-speechEndedAt<400){listen();return;}
      if(q.length<2||isEcho(q)){listen();return;}      // ignore noise, empty, or our own echo
      vSet('thinking','Thinking');
      await send(q);                                    // send() streams sentences back via voiceTurnDone; it drives speech, not us
    };
    const finalize=()=>{vmark('settle');handle(fin||vtrans.textContent);};
    // A recognizer can stay open in silence without a result or an end, so the quiet end of a
    // casual talk cannot wait for the next listen(): give up on it here. The quiet is counted from
    // when speech ends, since a first result can come long after speech starts; a recognizer that
    // reports speech and then nothing at all, ever, is given up on after UNHEARD_SPEECH_MS.
    let soundAt=lastVoiceActivity,speechSince=0;
    const quietCheck=()=>{if(handled||heard)return;const now=performance.now();
      const left=speechSince?UNHEARD_SPEECH_MS-(now-speechSince):QUIET_END_MS-(now-soundAt);
      if(left<=0)handle('');else setTimeout(quietCheck,left+50);};
    if(voiceCasual)setTimeout(quietCheck,Math.max(0,QUIET_END_MS-(performance.now()-soundAt))+50);
    rec.onstart=()=>vmark('mic-on');
    rec.onspeechstart=()=>{vmark('speech');speechSince=performance.now();};
    rec.onspeechend=()=>{soundAt=performance.now();speechSince=0;};
    rec.onresult=e=>{let t='';for(let i=0;i<e.results.length;i++)t+=e.results[i][0].transcript;if(!heard)vmark('heard');heard=true;fin=t;vtrans.textContent=t;clearTimeout(silence);silence=setTimeout(finalize,1000);};
    rec.onerror=(e)=>{const err=(e&&e.error)||'?';vmark('err:'+err);
      if(err==='no-speech'||err==='aborted')return;         // benign — silence timer / restart handles it
      const M={'not-allowed':'Microphone blocked. Allow mic access for this site (click the camera/lock icon by the address bar), then start Voice again.','service-not-allowed':'Microphone is blocked by the browser or OS. Allow mic access, then retry.','audio-capture':'No microphone found. Connect or enable a mic, then retry.','network':'Speech recognition needs an internet connection in this browser, and it appears offline or blocked.'};
      voiceNotice(M[err]||('Voice error: '+err));vSet('idle','Voice error');
      if(err==='not-allowed'||err==='service-not-allowed'||err==='audio-capture'){recognizing=false;endVoice();}};
    rec.onend=()=>{vmark('rec-end');if(!handled)handle(fin||(heard?vtrans.textContent:''));};  // fallback only
    try{rec.start();}catch(e){recognizing=false;voiceNotice('Could not start the microphone: '+((e&&e.message)||e));vSet('idle','Voice error');}
  }
  // --- native (app-window) voice: record -> /api/transcribe, play /api/tts ---
  // Capture raw PCM and encode a 16kHz mono 16-bit WAV in the browser, so the server
  // can transcribe with a lightweight engine (Vosk) using only the stdlib — no ffmpeg.
  function flattenF32(chunks){let n=0;for(const c of chunks)n+=c.length;const out=new Float32Array(n);let o=0;for(const c of chunks){out.set(c,o);o+=c.length;}return out;}
  function encodeWavB64(samples,inRate){
    const outRate=16000, ratio=inRate/outRate, outLen=Math.max(1,Math.floor(samples.length/ratio));
    const bytes=outLen*2, buf=new ArrayBuffer(44+bytes), dv=new DataView(buf);
    const w=(o,s)=>{for(let i=0;i<s.length;i++)dv.setUint8(o+i,s.charCodeAt(i));};
    w(0,'RIFF');dv.setUint32(4,36+bytes,true);w(8,'WAVE');w(12,'fmt ');dv.setUint32(16,16,true);
    dv.setUint16(20,1,true);dv.setUint16(22,1,true);dv.setUint32(24,outRate,true);dv.setUint32(28,outRate*2,true);dv.setUint16(32,2,true);dv.setUint16(34,16,true);
    w(36,'data');dv.setUint32(40,bytes,true);
    for(let i=0;i<outLen;i++){let s=samples[Math.floor(i*ratio)]||0;s=Math.max(-1,Math.min(1,s));dv.setInt16(44+i*2,s<0?s*0x8000:s*0x7FFF,true);}
    let bin='';const u8=new Uint8Array(buf);for(let i=0;i<u8.length;i++)bin+=String.fromCharCode(u8[i]);
    return 'data:audio/wav;base64,'+btoa(bin);
  }
  // Kept recordings have a separate lifecycle from disposable speech-loop clips.
  let activeRecording=null;
  const transcribingRecordings=new Set();
  document.addEventListener('keydown',e=>{
    if(activeRecording&&e.code==='Space'&&!e.repeat){e.preventDefault();e.stopImmediatePropagation();activeRecording.stop(true);}
  },true);
  function refreshRecordedMessage(node,session,message){
    setMd(node.querySelector('.md'),message.text);
    saveSessions();
    if(session&&curSession()===session&&!node.isConnected)loadSession(session.id);
  }
  function renderRecording(node,session,message){
    const recording=message.recording;
    if(!recording||!/^recording-[a-f0-9]{32}\.wav$/.test(recording.name))return;
    const card=document.createElement('section');card.className='recording-card';
    card.setAttribute('aria-label','Saved voice recording');
    const audio=document.createElement('audio');audio.controls=true;audio.preload='metadata';
    audio.src='/api/recording?name='+encodeURIComponent(recording.name);card.appendChild(audio);
    const save=document.createElement('a');save.href=audio.src+'&download=1';save.download=recording.name;save.textContent='Save WAV';card.appendChild(save);
    const button=document.createElement('button');button.type='button';button.textContent='Transcribe recording';
    button.disabled=transcribingRecordings.has(recording.name);card.appendChild(button);
    const note=document.createElement('p');note.className='recording-note';note.setAttribute('role','status');
    note.textContent='Saved on this computer. Transcription uses your configured speech engine, which may send audio to a hosted service.';card.appendChild(note);
    button.onclick=async()=>{
      if(transcribingRecordings.has(recording.name))return;
      transcribingRecordings.add(recording.name);button.disabled=true;note.textContent='Transcribing…';
      try{
        let response;
        try{response=await fetch('/api/recordings/transcribe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:recording.name})});}
        catch(e){throw new Error('The server could not be reached.');}
        const result=await response.json().catch(()=>({}));
        if(!response.ok||!result.ok)throw new Error(result.message||(response.ok?'No speech was recognized.':'The server replied with an error ('+response.status+').'));
        message.text=(recording.caption||'Voice recording saved.')+'\n\nTranscript:\n'+result.text;
        recording.transcript=result.text;
        refreshRecordedMessage(node,session,message);note.textContent='Transcript added to this conversation.';
      }catch(e){const why=String(e.message).trim();note.textContent='Transcription failed: '+(/[.!?]$/.test(why)?why:why+'.')+' The recording is still saved.';}
      finally{transcribingRecordings.delete(recording.name);button.disabled=false;if(session&&curSession()===session&&!node.isConnected)loadSession(session.id);}
    };
    node.querySelector('.content').appendChild(card);
  }
  async function startRecording(seconds,node,session,message){
    if(!Number.isFinite(seconds)||seconds<=0||seconds>120)return;
    if(activeRecording){message.text='A recording is already active. Stop it before starting another.';refreshRecordedMessage(node,session,message);return;}
    endVoice();
    const card=document.createElement('section');card.className='recording-card recorder-live';card.setAttribute('aria-label','Voice recorder');
    const status=document.createElement('p');status.setAttribute('role','status');status.textContent='Waiting for microphone permission…';card.appendChild(status);
    const button=document.createElement('button');button.type='button';button.textContent='Stop';card.appendChild(button);document.body.appendChild(card);
    let stream,ac,source,processor,sink,timeout,ticker,finished=false,count=0;
    const samples=[];
    const cleanup=()=>{
      clearTimeout(timeout);clearInterval(ticker);
      if(processor){processor.onaudioprocess=null;processor.disconnect();}
      if(source)source.disconnect();if(sink)sink.disconnect();
      if(stream)stream.getTracks().forEach(track=>track.stop());
      if(ac)ac.close().catch(()=>{});
    };
    const finish=async(keep=true)=>{
      if(finished)return;finished=true;
      const rate=ac&&ac.sampleRate;cleanup();button.disabled=true;status.textContent='Saving recording…';
      try{
        if(!keep||!count){message.text='Recording cancelled. No audio was saved.';return;}
        const response=await fetch('/api/recordings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({audio:encodeWavB64(flattenF32(samples),rate)})});
        const result=await response.json();
        if(!response.ok||!result.ok)throw new Error(result.message||'Could not save recording.');
        message.text='Voice recording saved ('+result.recording.seconds.toFixed(1)+' seconds).';
        message.recording=Object.assign({},result.recording,{caption:message.text});
        renderRecording(node,session,message);
      }catch(e){message.text='Could not save recording: '+e.message;}
      finally{activeRecording=null;card.remove();refreshRecordedMessage(node,session,message);}
    };
    activeRecording={stop:finish};button.onclick=()=>finish(true);
    try{
      if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia)throw new Error('Microphone access needs a secure connection. Open J.A.R.V.I.S on this computer (localhost) or use HTTPS.');
      stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});
      if(finished){stream.getTracks().forEach(track=>track.stop());return;}
      ac=new (window.AudioContext||window.webkitAudioContext)();await ac.resume();
      if(finished){cleanup();return;}
      source=ac.createMediaStreamSource(stream);processor=ac.createScriptProcessor(4096,1,1);sink=ac.createGain();sink.gain.value=0;
      const limit=Math.floor(seconds*ac.sampleRate),started=performance.now();
      processor.onaudioprocess=e=>{
        if(finished)return;
        const chunk=e.inputBuffer.getChannelData(0).slice(0,limit-count);samples.push(chunk);count+=chunk.length;
        if(count>=limit)finish(true);
      };
      const paint=()=>{status.textContent='Recording · '+Math.max(0,seconds-(performance.now()-started)/1000).toFixed(1)+' seconds left · Space to stop';};
      source.connect(processor);processor.connect(sink);sink.connect(ac.destination);
      paint();ticker=setInterval(paint,100);timeout=setTimeout(()=>finish(true),seconds*1000);
    }catch(e){
      if(finished)return;
      finished=true;cleanup();activeRecording=null;card.remove();
      message.text='Recording could not start: '+e.message;refreshRecordedMessage(node,session,message);
    }
  }
  async function nativeListen(){
    if(!voiceActive||recognizing||speaking)return;
    setCore('listening');vSet('listening','Listening');vtrans.textContent='Listening — speak now';vstart();recognizing=true;
    const generation=voiceGeneration;
    let stream;
    try{stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true}});}
    catch(e){recognizing=false;vSet('idle','Mic blocked');
      // Over http on a LAN address there is no microphone to permit: the browser removes
      // navigator.mediaDevices outside a secure context, so blaming permissions sends
      // people to a settings screen that cannot fix it.
      voiceNotice(window.isSecureContext
        ? 'Microphone permission is needed for voice.'
        : 'Voice needs a secure connection. Over http on a network address the browser blocks the microphone entirely — open J.A.R.V.I.S on the computer itself for voice.');
      return;}
    if(!voiceActive||generation!==voiceGeneration){stream.getTracks().forEach(t=>t.stop());recognizing=false;return;}
    const ac=new (window.AudioContext||window.webkitAudioContext)();
    const srcN=ac.createMediaStreamSource(stream), proc=ac.createScriptProcessor(4096,1,1), sink=ac.createGain();
    sink.gain.value=0;  // route through a muted sink so the graph runs without speaker feedback
    const samples=[]; let spoke=false,loudFor=0,lastLoud=performance.now(),stopped=false,t0=performance.now();
    const cleanup=()=>{try{proc.disconnect();}catch(e){}try{srcN.disconnect();}catch(e){}try{ac.close();}catch(e){}stream.getTracks().forEach(t=>t.stop());};
    captureStop=()=>{stopped=true;cleanup();recognizing=false;};
    const finish=async()=>{
      if(stopped)return; stopped=true; cleanup();captureStop=null; recognizing=false; vmark('rec-end');
      if(!voiceActive||speaking)return;
      if(!spoke||!samples.length){listen();return;}
      vSet('thinking','Transcribing…');
      let q='';
      try{const b64=encodeWavB64(flattenF32(samples),ac.sampleRate||48000);
        const r=await fetch('/api/transcribe',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({audio:b64,ext:'wav'})});
        const d=await r.json();vmark('stt');q=(d.text||'').trim();
        if(d.failed&&d.message)voiceNotice(d.message);       // a broken engine, not silence: that is ok:false too
      }catch(e){}
      if(!voiceActive||generation!==voiceGeneration)return;
      // The browser path always had these two guards; this one had neither, so anything
      // it caught of our own voice - a reminder read aloud, a reply's tail - was answered.
      if(q.length<2||isEcho(q)){listen();return;}
      vtrans.textContent=q;vSet('thinking','Thinking');
      await send(q);
    };
    proc.onaudioprocess=e=>{
      if(stopped)return;
      const ch=e.inputBuffer.getChannelData(0); samples.push(new Float32Array(ch));
      let peak=0;for(let i=0;i<ch.length;i+=8){const v=Math.abs(ch[i]);if(v>peak)peak=v;}
      const now=performance.now();
      if(now-speechEndedAt<800)return;                  // the tail of what we just said
      // A quarter second of sound, not one loud 85ms frame: a click or a speaker's tail
      // was transcribed into "Properly." and answered.
      if(peak>0.035){loudFor+=ch.length/(ac.sampleRate||48000)*1000;lastLoud=now;if(!spoke&&loudFor>=250){spoke=true;vmark('speech');}}
      else if(spoke&&now-lastLoud>1000){vmark('settle');finish();return;}   // ~1s silence after speech
      else if(!spoke&&now-lastLoud>250)loudFor=0;                            // clicks seconds apart do not add up to speech
      if(now-t0>12000)finish();                                              // hard cap
    };
    try{srcN.connect(proc);proc.connect(sink);sink.connect(ac.destination);vmark('mic-on');}catch(e){recognizing=false;cleanup();}
  }
  // Hosted speech costs ~0.7s a sentence, and fetching each one only after the one before had
  // finished put that silence between every two sentences, so the next sentence in the queue
  // is fetched while this one plays. A prefetch is used only by the same epoch and voice
  // session that asked for it: a stop clears the queue, but not a request already out.
  let ttsAhead=null;
  function fetchTTS(clean){
    return fetch('/api/tts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:clean})})
      .then(r=>{if(!r.ok)throw new Error('tts '+r.status);return r.arrayBuffer();});
  }
  function prefetchTTS(){
    if(!voiceActive||!useServerTts()||!ttsQueue.length)return;
    const clean=speakable(ttsQueue[0]);
    if(!clean||(ttsAhead&&ttsAhead.clean===clean&&ttsAhead.epoch===ttsEpoch&&ttsAhead.generation===voiceGeneration))return;
    const audio=fetchTTS(clean);audio.catch(()=>{});     // a failure is dealt with when its sentence comes up
    ttsAhead={clean,epoch:ttsEpoch,generation:voiceGeneration,audio};
  }
  function takeTTS(clean){
    const ahead=ttsAhead;ttsAhead=null;
    return ahead&&ahead.clean===clean&&ahead.epoch===ttsEpoch&&ahead.generation===voiceGeneration?ahead.audio:fetchTTS(clean);
  }
  async function playTTS(clean){
    const generation=voiceGeneration, epoch=ttsEpoch;
    const pending=takeTTS(clean);
    prefetchTTS();
    let bytes=null;
    try{bytes=await pending;}catch(e){}
    // Stopped while the audio was on its way. The stop cleared the queue and moved the epoch
    // on, but this request was already out, and its sentence played over the listening turn.
    const stale=()=>!voiceActive||generation!==voiceGeneration||epoch!==ttsEpoch;
    if(stale())return;
    if(!bytes)return speakFallback(clean);
    releaseAudio();activeAudioURL=URL.createObjectURL(new Blob([bytes],{type:'audio/wav'}));const a=activeAudio=new Audio(activeAudioURL);
    talkEnv=wavEnvelope(bytes);talkAudio=a;
    a.onended=()=>{if(barged)return;if(!useServerStt())bargeStop();releaseAudio();speechEndedAt=performance.now();speaking=false;pumpTTS();};
    a.onerror=()=>{if(barged)return;releaseAudio();speakFallback(clean);};
    vmark('speak');
    try{await a.play();}
    catch(e){if(!stale()&&activeAudio===a&&!barged){releaseAudio();speakFallback(clean);}}   // e.g. autoplay refused
  }
  // A sentence /api/tts could not voice. A tab says it in the browser's own voice; the app
  // window has none, so it goes on to the next.
  function speakFallback(clean){
    if(!NATIVE&&window.speechSynthesis)return speakBrowser(clean);
    speaking=false;pumpTTS();
  }
  function speakChunk(text){
    const clean=speakable(text);
    if(!clean){pumpTTS();return;}
    speaking=true; try{rec&&rec.stop();}catch(e){}      // stop the main turn recognizer
    bargeStart();                                       // …but keep a barge recognizer alive so speech can be interrupted
    rememberSpoken(clean);
    setCore('speaking');vSet('speaking','Speaking');
    if(voiceActive)vtrans.textContent=clean.slice(0,240);                  // static, readable subtitles
    if(useServerTts())playTTS(clean);else speakBrowser(clean);
  }
  function speakBrowser(clean){
    try{
    try{speechSynthesis.resume();}catch(e){}            // defeat Chrome's "paused engine" bug that silently swallows speak()
    if(!ttsVoice)pickVoice();
    const u=new SpeechSynthesisUtterance(clean.slice(0,800));if(ttsVoice)u.voice=ttsVoice;u.rate=1.0;u.pitch=1.0;
    u.onstart=()=>vmark('speak');
    talkEnv=null;talkAudio=null;
    u.onboundary=(e)=>{talkKick=1;if(voiceActive&&e.charIndex!=null){const end=e.charIndex+(e.charLength||0);const start=Math.max(0,end-240);vtrans.textContent=(start>0?'…':'')+clean.slice(start,start+240);}};
    // Keep the server-mode barge microphone open across sentences: reopening it per
    // sentence costs a getUserMedia round trip and leaves a deaf gap between them.
    u.onend=()=>{if(barged)return;if(!useServerStt())bargeStop();speechEndedAt=performance.now();speaking=false;pumpTTS();};   // next sentence, or resume listening when the queue drains
    u.onerror=()=>{if(barged)return;if(!useServerStt())bargeStop();speechEndedAt=performance.now();speaking=false;pumpTTS();};
    speechSynthesis.speak(u);
  }catch(e){bargeStop();speaking=false;pumpTTS();}}

  /* ---- reply actions: copy, read aloud, regenerate, correct; edit on your own messages ---- */
  const ICON={
    copy:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/></svg>',
    speak:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></svg>',
    stop:'<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
    regen:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg>',
    edit:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/></svg>'};
  function actBtn(cls,label,icon,fn){const b=document.createElement('button');b.type='button';b.className='mact '+cls;b.title=label;b.setAttribute('aria-label',label);b.innerHTML=icon;b.onclick=fn;return b;}
  function msgActions(m,role,text){
    const row=document.createElement('div');row.className='msgacts';
    if(role==='user'){
      row.appendChild(actBtn('editbtn','Edit and resend',ICON.edit,()=>{ta.value=text;auto();ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length);}));
      return row;
    }
    // .copybtn keeps its old class: it is the same Copy, now one of a row
    const cp=actBtn('copybtn','Copy this reply',ICON.copy,()=>copyText(m.querySelector('.md').innerText).then(ok=>{cp.classList.toggle('done',!!ok);setTimeout(()=>cp.classList.remove('done'),1200);}));
    row.appendChild(cp);
    const sp=actBtn('speakbtn','Read aloud',ICON.speak,()=>readAloud(m.querySelector('.md').innerText,sp));
    row.appendChild(sp);
    row.appendChild(actBtn('regenbtn','Regenerate',ICON.regen,()=>regenerate(m)));
    row.appendChild(actBtn('wrongbtn','Correct this answer',ICON.edit,()=>correctReply(m)));
    return row;
  }
  // Starts the sentence the server keeps as a correction; the user finishes and sends it. The last
  // reply only, because that is the one the server takes it to be about.
  function correctReply(m){
    const all=chat.querySelectorAll('.msg');
    if(all[all.length-1]!==m){hint.textContent='Only the latest reply can be corrected.';return;}
    ta.value="That's wrong, it's ";auto();ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length);
  }
  // Regenerate the LAST reply only: the question goes back through send(), so the answer is
  // a real new turn with the same history it had the first time.
  function regenerate(m){
    if(busy){hint.textContent='Wait for the current reply to finish first.';return;}
    const all=[...chat.querySelectorAll('.msg')];
    if(all[all.length-1]!==m){hint.textContent='Only the latest reply can be regenerated.';return;}
    const s=curSession();
    let qi=-1; if(s)for(let i=s.msgs.length-1;i>=0;i--){if(s.msgs[i].role==='user'){qi=i;break;}}
    const userNodes=all.filter(n=>n.classList.contains('user'));
    const qNode=userNodes[userNodes.length-1]; if(!qNode||qi<0)return;
    const q=s.msgs[qi].text;
    if(s.msgs[qi].atts&&s.msgs[qi].atts.length){hint.textContent='That question had an attachment; send it again to include the file.';return;}
    // A turn the page answers itself (the wake word) is shown but never saved, so the last
    // question on screen and the last one saved can differ; redoing either would be wrong.
    if(qNode.querySelector('.md').innerText.trim()!==String(q).trim()){hint.textContent='That reply cannot be regenerated; send the question again.';return;}
    s.msgs.splice(qi);saveSessions();
    let n=qNode;while(n){const nx=n.nextElementSibling;n.remove();n=nx;}
    // Redo the turn the way it was answered, whatever the agent switch says now.
    const was=[agentMode,teamMode];agentMode=!!m.querySelector('.trace');teamMode=!!m.querySelector('.trace.team');try{send(q);}finally{[agentMode,teamMode]=was;}
  }
  // Read a reply aloud on its own, outside voice mode: server speech when the server has
  // it, the browser's voice otherwise. The orb talks along either way.
  let readEpoch=0,readAudio=null,readBtn=null,readDone=null;
  function stopReading(){readEpoch++;if(readAudio){readAudio.pause();URL.revokeObjectURL(readAudio.src);readAudio=null;}
    if(readDone){readDone();readDone=null;}
    if(!readBtn)return;   // speech this feature did not start (voice mode's) is not ours to cancel
    try{speechSynthesis.cancel();}catch(e){}
    readBtn.innerHTML=ICON.speak;readBtn.classList.remove('on');readBtn.title='Read aloud';readBtn=null;
    if(!busy&&!voiceActive)setCore('idle');talkAudio=null;}
  async function readAloud(text,btn){
    if(readBtn===btn){stopReading();return;}
    if(voiceActive){hint.textContent='End voice mode to read a reply aloud.';return;}
    stopReading();
    const parts=(speakable(text)||'').match(/[^.!?\n]+[.!?]*\s*/g)||[];
    if(!parts.length)return;
    const my=++readEpoch; readBtn=btn; btn.innerHTML=ICON.stop; btn.classList.add('on'); btn.title='Stop reading';
    setCore('speaking');
    const chunks=[];let cur='';parts.forEach(p=>{if((cur+p).length>280&&cur){chunks.push(cur);cur='';}cur+=p;});if(cur.trim())chunks.push(cur);
    for(const c of chunks){
      if(my!==readEpoch)return;
      let bytes=null;
      if(useServerTts()){try{bytes=await fetchTTS(c.trim());}catch(e){bytes=null;}}
      if(my!==readEpoch)return;
      if(bytes){
        await new Promise(res=>{readDone=res;const url=URL.createObjectURL(new Blob([bytes],{type:'audio/wav'})),a=readAudio=new Audio(url);
          talkEnv=wavEnvelope(bytes);talkAudio=a;
          a.onended=a.onerror=()=>{URL.revokeObjectURL(url);if(readAudio===a)readAudio=null;readDone=null;res();};a.play().catch(()=>a.onended());});
      }else if(window.speechSynthesis){
        await new Promise(res=>{readDone=res;const u=new SpeechSynthesisUtterance(c);if(ttsVoice)u.voice=ttsVoice;talkEnv=null;talkAudio=null;
          u.onboundary=()=>{talkKick=1;};u.onend=u.onerror=()=>res();speechSynthesis.speak(u);});
      }else{hint.textContent='No voice is available to read this aloud.';break;}
    }
    if(my===readEpoch)stopReading();
  }

  /* ---- slash commands and quick tools: everything the assistant can do, one keystroke away.
     Each fills the composer with a phrase the instant router already understands (checked
     against planner/heuristic.py), with the caret where your words go; nothing is sent until
     you press Enter. Actions run straight away. ---- */
  const SLASH=[
    {k:'weather',t:'Weather',d:'Forecast for a place',x:'weather in |',q:1},
    {k:'remind',t:'Reminder',d:'Tell you at a time',x:'remind me to | in 10 minutes',q:1},
    {k:'timer',t:'Timer',d:'Count down',x:'set a timer for |'},
    {k:'alarm',t:'Alarm',d:'Wake or alert at a time',x:'set an alarm for |'},
    {k:'research',t:'Research',d:'A multi-source report with citations',x:'research |',q:1},
    {k:'search',t:'Web search',d:'Search the web',x:'search the web for |'},
    {k:'news',t:'News',d:'Latest headlines on a topic',x:'latest news on |',q:1},
    {k:'draw',t:'Draw',d:'Make an image from words',x:'draw |',q:1},
    {k:'inbox',t:'Inbox',d:'Digest of unread email',x:'check my inbox|',q:1},
    {k:'translate',t:'Translate',d:'Between 34 languages',x:'translate | to Spanish',q:1},
    {k:'time',t:'World time',d:'The time anywhere',x:'what time is it in |'},
    {k:'convert',t:'Convert',d:'Units and measures',x:'convert |'},
    {k:'summarize',t:'Summarize a file',d:'Read and summarize a file',x:'summarize the file |'},
    {k:'solve',t:'Decide',d:'Researched options and a plan',x:'solve |'},
    {k:'screen',t:'Read my screen',d:'Look at what is on screen',x:"what's on my screen|",dev:1},
    {k:'memory',t:'Memory',d:'What I remember about you',x:'what do you remember about me|'},
    {k:'agent',t:'Agent mode',d:'Plan and act over several steps',run:()=>setAgentMode(!agentMode),dev:1},
    {k:'team',t:'Team mode',d:'A planner and helper agents share the goal',run:()=>setAgentMode(!(agentMode&&teamMode),true),dev:1},
    {k:'code',t:'Code playground',d:'Write and run JavaScript, then ask why',run:()=>{location.hash='#/code/playground';}},
    {k:'learn',t:'Code course',d:'Learn Python, SQL, Rust or JavaScript by typing it',run:()=>{location.hash='#/code/course';}},
    {k:'new',t:'New chat',d:'Start a fresh conversation',run:()=>{newSession();}},
    {k:'incognito',t:'Incognito chat',d:'A chat that is never saved',run:()=>document.getElementById('newGhost').click()},
    {k:'voice',t:'Voice mode',d:'Talk hands-free',run:()=>document.getElementById('voiceBtn').click()},
    {k:'focus',t:'Focus the orb',d:'Hide the chat; Esc to come back',run:()=>setOrbFocus(true,true)},
    {k:'status',t:'System status',d:'Models, usage and tools',run:()=>setDrawer(true)},
  ];
  const slashEl=document.getElementById('slash'),quickEl=document.getElementById('quick');
  let slashItems=[],slashAt=0;
  const allowed=c=>!(c.dev&&document.body.dataset.role==='personal');
  function fillComposer(x){const at=x.indexOf('|');ta.value=x.replace('|','');auto();ta.focus();const pos=at<0?ta.value.length:at;ta.setSelectionRange(pos,pos);}
  function pickSlash(c){closeSlash();if(c.run){ta.value='';auto();c.run();return;}fillComposer(c.x);}
  function closeSlash(){slashEl.hidden=true;slashItems=[];ta.removeAttribute('aria-activedescendant');}
  function paintSlash(){
    slashEl.innerHTML='';
    slashItems.forEach((c,i)=>{const b=document.createElement('button');b.type='button';b.id='slash-'+c.k;b.className='slashitem'+(i===slashAt?' on':'');b.setAttribute('role','option');b.setAttribute('aria-selected',String(i===slashAt));
      b.innerHTML='<span class="sk">/'+esc(c.k)+'</span><span class="st">'+esc(c.t)+'</span><span class="sd">'+esc(c.d)+'</span>'+(c.run?'<span class="sr">action</span>':'');
      b.onmousedown=e=>{e.preventDefault();pickSlash(c);};b.onmousemove=()=>{if(slashAt!==i){slashAt=i;paintSlash();}};slashEl.appendChild(b);});
    const on=slashEl.querySelector('.on');if(on){ta.setAttribute('aria-activedescendant',on.id);on.scrollIntoView({block:'nearest'});}
  }
  function updateSlash(){
    const v=ta.value; const m=/^\/(\S*)$/.exec(v);
    if(!m){closeSlash();return;}
    const q=m[1].toLowerCase();
    // The command typed in full comes first: "/new" is New chat, not the /news listed before it.
    slashItems=SLASH.filter(allowed).filter(c=>!q||c.k.startsWith(q)||c.t.toLowerCase().includes(q)).sort((a,b)=>(b.k===q)-(a.k===q));
    if(!slashItems.length){closeSlash();return;}
    slashAt=Math.min(slashAt,slashItems.length-1);slashEl.hidden=false;paintSlash();
  }
  ta.addEventListener('input',()=>{slashAt=0;updateSlash();});
  ta.addEventListener('blur',()=>setTimeout(closeSlash,120));
  // capture: runs before the composer's own Enter-to-send handler
  ta.addEventListener('keydown',e=>{
    if(slashEl.hidden||!slashItems.length||e.isComposing)return;   // Enter that commits an IME word is not a pick
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();slashAt=(slashAt+(e.key==='ArrowDown'?1:-1)+slashItems.length)%slashItems.length;paintSlash();}
    else if(e.key==='Enter'||e.key==='Tab'){e.preventDefault();e.stopImmediatePropagation();pickSlash(slashItems[slashAt]);}
    else if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();closeSlash();}
  },true);
  function paintQuick(){
    quickEl.innerHTML='';
    SLASH.filter(c=>c.q&&allowed(c)).forEach(c=>{const b=document.createElement('button');b.type='button';b.className='qchip';b.textContent=c.t;b.title=c.d;b.onclick=()=>fillComposer(c.x);quickEl.appendChild(b);});
    const more=document.createElement('button');more.type='button';more.className='qchip more';more.textContent='/ More';more.title='All commands';
    more.onclick=()=>{ta.value='/';auto();ta.focus();updateSlash();};quickEl.appendChild(more);
  }
  paintQuick();
  new MutationObserver(paintQuick).observe(document.body,{attributes:true,attributeFilter:['data-role']});
  chatSearchEl.addEventListener('input',renderSessions);
  chatSearchEl.addEventListener('keydown',e=>{if(e.key==='Escape'){chatSearchEl.value='';renderSessions();}});

  /* ---- code playground (#/code, /code): write JavaScript, run it, ask for an explanation.
     The code runs in a frame with sandbox="allow-scripts" and no allow-same-origin, so it has an
     opaque origin: it cannot read this page, its token or its storage, nor call the app as you.
     A srcdoc frame inherits this page's CSP (script-src 'nonce-…', no 'unsafe-eval'), so the code
     is placed in a <script> carrying the page's nonce rather than eval'd, and the frame's own
     meta policy (default-src 'none') blocks the requests it could make. It can still navigate itself
     to a site the page's frame-src allows (OpenStreetMap, for the map), so the page promises no access
     to the app, not no network. Nothing runs on the server. ---- */
  const IDE_NONCE='{{NONCE}}', IDE_KEY='jarvisIdeCode', IDE_MAX_LINES=1000;
  const IDE_SAMPLE='// Write JavaScript and press Run (Ctrl+Enter).\nconst names = ["Ada", "Grace", "Linus"];\nfor (const name of names) {\n  console.log(`Hello, ${name}!`);\n}\n';
  const ideCode=document.getElementById('ideCode'), ideGutter=document.getElementById('ideGutter'), ideOut=document.getElementById('ideOut'),
    ideExp=document.getElementById('ideExplainOut'), ideRunBtn=document.getElementById('ideRun'), ideStopBtn=document.getElementById('ideStop'),
    ideExplainBtn=document.getElementById('ideExplain'), ideHost=document.getElementById('ideHost');
  let ideFrame=null, ideRunId=0, ideT0=0, ideLinesOut=0, ideError='', ideTabFree=false, ideAbort=null;
  // A block with no language opens only when it reads as JavaScript; models often leave shell and Python unlabelled.
  function ideRunnable(lang,code){if(lang)return ['js','javascript','node','mjs'].indexOf(lang)>=0;return (/\b(console\.\w+|const|let|var|function)\b|=>/).test(code||'');}
  function ideLines(){const n=ideCode.value.split('\n').length;let s='';for(let i=1;i<=n;i++)s+=i+'\n';ideGutter.textContent=s;ideGutter.scrollTop=ideCode.scrollTop;}
  function ideSave(){try{localStorage.setItem(IDE_KEY,ideCode.value);}catch(e){}}
  function ideEdited(){ideLines();ideSave();ideError='';}   // an error belongs to the code that raised it
  // Tab indents (Shift+Tab outdents) the line or every selected line; Escape then Tab leaves the editor.
  function ideIndent(out){
    const v=ideCode.value, a=ideCode.selectionStart, b=ideCode.selectionEnd, from=v.lastIndexOf('\n',a-1)+1;
    if(a===b&&!out){ideCode.setRangeText('  ',a,b,'end');ideEdited();return;}
    const changed=v.slice(from,b).split('\n').map(l=>out?l.replace(/^ {1,2}|^\t/,''):'  '+l).join('\n');
    ideCode.setRangeText(changed,from,b,a===b?'end':'select');ideEdited();
  }
  ideCode.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();ideRunCode();return;}
    if(e.key==='Escape'){ideTabFree=true;e.stopPropagation();return;}
    if(e.key==='Enter'&&!e.shiftKey&&!e.altKey){
      const v=ideCode.value,a=ideCode.selectionStart,indent=(/^[ \t]*/.exec(v.slice(v.lastIndexOf('\n',a-1)+1,a))||[''])[0];
      if(indent){e.preventDefault();ideCode.setRangeText('\n'+indent,a,ideCode.selectionEnd,'end');ideEdited();}
      return;
    }
    if(e.key!=='Tab'||ideTabFree)return;
    e.preventDefault();ideIndent(e.shiftKey);
  });
  ideCode.addEventListener('focus',()=>{ideTabFree=false;});
  ideCode.addEventListener('input',ideEdited);
  ideCode.addEventListener('scroll',()=>{ideGutter.scrollTop=ideCode.scrollTop;});
  try{ideCode.value=localStorage.getItem(IDE_KEY)||IDE_SAMPLE;}catch(e){ideCode.value=IDE_SAMPLE;}
  ideLines();

  function ideLine(kind,text){
    if(ideLinesOut>=IDE_MAX_LINES)return;
    const row=document.createElement('div');row.className='ideln '+kind;
    row.textContent=++ideLinesOut===IDE_MAX_LINES?'… output stopped at '+IDE_MAX_LINES+' lines':text;
    ideOut.appendChild(row);ideOut.scrollTop=ideOut.scrollHeight;
  }
  // The user's first line is the document's third: the bridge sits on line 1, its <script> tag on line 2.
  const IDE_FIRST_LINE=3;
  function ideSrcdoc(code,run){
    const bridge="(function(){var R="+run+",F="+IDE_FIRST_LINE+";function S(x){if(typeof x==='string')return x;if(x instanceof Error)return String(x);"+
      "try{var j=JSON.stringify(x,null,2);return j===undefined?String(x):j}catch(e){return String(x)}}"+
      "function P(k,a){parent.postMessage({ide:R,kind:k,text:Array.prototype.map.call(a,S).join(' ')},'*')}"+
      "['log','info','warn','error','debug'].forEach(function(k){console[k]=function(){P(k==='debug'||k==='info'?'log':k,arguments)}});"+
      "window.onerror=function(m,s,l,c,e){P('error',[(e&&e.name?e.name+': '+e.message:String(m))+(l>=F?' (line '+(l-F+1)+')':'')]);return true};"+
      "window.addEventListener('unhandledrejection',function(e){var r=e.reason;P('error',['Uncaught (in promise) '+(r&&r.message?r.message:S(r))])})})();";
    // A closing script tag or an HTML comment opener in the code would end or confuse its script
    // element (and, written literally here, this page's own); the escaped forms mean the same
    // inside JavaScript strings, comments and regular expressions (`\x21` is "!", and unlike `\!` it
    // is valid in a unicode-mode regular expression too).
    const safe=code.replace(/<\/(script)/gi,'<\\/$1').replace(/<!-{2}/g,'<\\x21--');
    const tag='<script nonce="'+IDE_NONCE+'">', end='<\/script>';
    return '<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'nonce-'+IDE_NONCE+'\'">'+tag+bridge+end+'\n'+
      tag+'\n'+safe+'\n'+end+tag+'parent.postMessage({ide:'+run+',kind:"done"},"*")'+end;
  }
  function ideStop(quiet){
    if(ideFrame){ideFrame.remove();ideFrame=null;if(!quiet)ideLine('info','Stopped.');}
    ideStopBtn.hidden=true;
  }
  function ideRunCode(){
    ideStop(true);
    ideOut.textContent='';ideLinesOut=0;ideError='';
    const run=++ideRunId, frame=document.createElement('iframe');
    frame.setAttribute('sandbox','allow-scripts');frame.title='Code sandbox';frame.tabIndex=-1;
    frame.srcdoc=ideSrcdoc(ideCode.value,run);
    ideFrame=frame;ideT0=performance.now();ideStopBtn.hidden=false;
    ideHost.appendChild(frame);
  }
  window.addEventListener('message',e=>{
    if(!ideFrame||e.source!==ideFrame.contentWindow)return;
    const d=e.data;if(!d||typeof d!=='object'||d.ide!==ideRunId)return;
    if(d.kind==='done'){ideLine('info','Finished in '+Math.round(performance.now()-ideT0)+' ms'+(ideError?', with an error.':'.'));return;}
    const kind=['log','warn','error'].indexOf(d.kind)>=0?d.kind:'log', text=String(d.text==null?'':d.text);
    if(kind==='error'&&!ideError)ideError=text;
    ideLine(kind,text);
  });
  async function ideExplain(){
    if(ideAbort){ideAbort.abort();return;}
    const code=ideCode.value;
    if(!code.trim()){setMd(ideExp,'_Write some code first._');return;}
    const request=uuid();ideAbort=new AbortController();ideExplainBtn.textContent='Stop';
    ideExp.innerHTML='<span class="think" role="status" aria-label="Working"><i></i></span>';
    let text='', done=null;
    try{
      const r=await fetch('/api/explain',{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-Request':request},signal:ideAbort.signal,body:JSON.stringify({code,error:ideError})});
      if(!r.ok)throw new Error((await r.json()).message||'Request failed');
      const reader=r.body.getReader(), dec=new TextDecoder();let buf='';
      while(true){
        const {done:fin,value}=await reader.read();if(fin)break;
        buf+=dec.decode(value,{stream:true});let i;
        while((i=buf.indexOf('\n\n'))>=0){
          const line=buf.slice(0,i);buf=buf.slice(i+2);
          if(!line.startsWith('data:'))continue;
          let ev;try{ev=JSON.parse(line.slice(5).trim());}catch(err){continue;}
          if(ev.type==='token'){text+=ev.text;ideExp.innerHTML=mdToHtml(text);ideExp.scrollTop=ideExp.scrollHeight;}
          else if(ev.type==='reset'){text='';ideExp.innerHTML='';}
          else if(ev.type==='done')done=ev;
        }
      }
      if(done&&!done.ok){ideExp.textContent=done.message||'Could not explain that.';}
      else setMd(ideExp,(done&&done.message)||text||'Connection ended before the explanation completed.');
    }catch(err){
      if(err&&err.name==='AbortError'){fetch('/api/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:request})}).catch(()=>{});setMd(ideExp,text||'_(stopped)_');}
      else ideExp.textContent='Could not explain: '+((err&&err.message)||err);
    }
    finally{ideAbort=null;ideExplainBtn.textContent='Explain';}
  }
  function openInIde(code){
    ideStop(true);ideCode.value=String(code||'').replace(/\n$/,'');ideEdited();
    ideOut.textContent='';ideLinesOut=0;ideError='';ideExp.innerHTML='';
    location.hash='#/code/playground';setTimeout(()=>ideCode.focus(),0);
  }
  ideRunBtn.onclick=ideRunCode;
  ideStopBtn.onclick=()=>ideStop(false);
  ideExplainBtn.onclick=ideExplain;
  document.getElementById('ideClear').onclick=()=>{ideOut.textContent='';ideLinesOut=0;ideError='';};

  /* ---- the course (#/code/course): Python, SQL, Rust and JavaScript, basics to advanced.
     Each lesson is three steps. Learn: the idea with worked examples. Example: the lesson's
     program run a line at a time, each line's effect drawn on the stage (variables as boxes,
     lists, calls, output; for SQL the order a query really runs in and the rows that made it).
     Try it: a task on a blank editor, read as it is typed. Finished lines are checked at once
     here (typos of names the language knows, colons, brackets, quotes), the goal list ticks as
     the code meets it, and J.A.R.V.I.S reads each finished line too. A mistake is pointed at
     first; what to write appears only on the third time the line is left still wrong, and the
     hints go one at a time. JavaScript runs in the sealed sandbox and SQL on a throwaway copy
     of the course database on the server; Python and Rust are judged by J.A.R.V.I.S. The
     stage's runs come from course_visuals.py; nothing of the learner's is run but JS and SQL. */
  const C_KEY='jarvisCourse', C_CHANCES=3;
  const cEl=id=>document.getElementById(id);
  let course=null, cLang='python', cLesson=null, cStep='learn', cSaved={lang:'python',at:{},done:{},xp:0,days:[]};
  try{const s=JSON.parse(localStorage.getItem(C_KEY)||'null');if(s&&typeof s==='object')cSaved=Object.assign(cSaved,s);}catch(e){}
  function cSave(){try{localStorage.setItem(C_KEY,JSON.stringify(cSaved));}catch(e){}}
  // Hoisted and called by setView, which can run on load before the consts above exist: it
  // reads only the document, and the course loads once this script has finished.
  function codeTab(t){
    const el=id=>document.getElementById(id);
    t=t==='playground'?'playground':'course';
    el('course').hidden=t!=='course';el('playground').hidden=t!=='playground';
    document.querySelectorAll('.codetab').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.tab===t)));
    el('codeSub').textContent=t==='course'?'Learn it, watch it run, then write it yourself while J.A.R.V.I.S reads along.':'JavaScript, run in a sealed sandbox in this browser, with no access to the app or your files.';
    try{localStorage.setItem('jarvisCodeTab',t);}catch(e){}
    if(t==='course')queueMicrotask(()=>loadCourse());
  }
  document.querySelectorAll('.codetab').forEach(b=>{b.onclick=()=>{location.hash='#/code/'+b.dataset.tab;};});
  async function loadCourse(){
    if(course)return;
    try{
      const r=await fetch('/api/course');const d=await r.json();
      if(!r.ok||!d.ok)throw new Error(d.message||'The course did not load.');
      course=d;
    }catch(err){cEl('cTitle').textContent='The course could not load';cEl('cTeach').textContent=String((err&&err.message)||err);return;}
    cLang=course.languages.some(l=>l.id===cSaved.lang)?cSaved.lang:'python';
    cRenderLangs();cOpen(cSaved.at[cLang]);cHud();
  }
  function cLanguage(){return course.languages.find(l=>l.id===cLang);}
  function cRenderLangs(){
    const box=cEl('cLangs');box.textContent='';
    course.languages.forEach(l=>{const b=document.createElement('button');b.type='button';b.className='clang';b.setAttribute('role','radio');
      b.setAttribute('aria-checked',String(l.id===cLang));b.textContent=l.name;
      b.onclick=()=>{cLang=l.id;cSaved.lang=l.id;cSave();cRenderLangs();cOpen(cSaved.at[l.id]);};box.appendChild(b);});
  }
  function cStars(n){return '\u2605'.repeat(n)+'\u2606'.repeat(3-n);}
  function cRenderList(){
    const lang=cLanguage(), nav=cEl('cLessons');nav.textContent='';
    const done=lang.lessons.filter(l=>cSaved.done[l.id]).length;
    cEl('cProg').textContent=done+' of '+lang.lessons.length+' lessons done';
    course.levels.forEach(level=>{
      const items=lang.lessons.filter(l=>l.level===level);if(!items.length)return;
      const h=document.createElement('div');h.className='clvl';h.textContent=level[0].toUpperCase()+level.slice(1);nav.appendChild(h);
      items.forEach(l=>{const b=document.createElement('button');b.type='button';b.className='citem'+(cLesson&&l.id===cLesson.id?' on':'')+(cSaved.done[l.id]?' done':'');
        b.textContent=l.title;if(cLesson&&l.id===cLesson.id)b.setAttribute('aria-current','true');
        const d=cSaved.done[l.id];if(d&&d.stars){const s=document.createElement('span');s.className='cst';s.textContent=cStars(d.stars);b.appendChild(s);}
        b.onclick=()=>cOpen(l.id);nav.appendChild(b);});
    });
  }
  function cOpen(id){
    const lang=cLanguage();
    cLesson=lang.lessons.find(l=>l.id===id)||lang.lessons.find(l=>!cSaved.done[l.id])||lang.lessons[0];
    cSaved.at[cLang]=cLesson.id;cSave();
    cEl('cLevel').textContent=lang.name+' \u00b7 '+cLesson.level;cEl('cTitle').textContent=cLesson.title;
    setMd(cEl('cTeach'),cLesson.teach);
    cEl('cNext').hidden=true;
    cExampleReset();cTryReset();cRenderList();cGo('learn');
  }
  function cGo(step){
    cStep=step;
    ['learn','example','try'].forEach(s=>{cEl('c'+s[0].toUpperCase()+s.slice(1)).hidden=s!==step;});
    document.querySelectorAll('.cstep').forEach(b=>{const on=b.dataset.step===step;b.setAttribute('aria-selected',String(on));b.classList.toggle('on',on);});
    if(step==='try')setTimeout(()=>cEl('cEditor').focus(),0);
  }
  document.querySelectorAll('.cstep').forEach(b=>{b.onclick=()=>cGo(b.dataset.step);});
  cEl('cToExample').onclick=()=>cGo('example');
  cEl('cToTry').onclick=()=>cGo('try');

  /* -- the stage: what a line just did -- */
  const TYPE_WORD={int:'number',float:'decimal',str:'text',bool:'true/false',none:'nothing',list:'list',dict:'dictionary',function:'function',class:'type',object:'object',generator:'generator',other:'value'};
  const SQL_ORDER=['FROM','JOIN','WHERE','GROUP BY','HAVING','SELECT','ORDER BY','LIMIT'];
  const SQL_WHY={'FROM':'first it picks the table','JOIN':'then pairs rows with the second table','WHERE':'then throws away rows that fail the test','GROUP BY':'then deals rows into groups','HAVING':'then throws away groups that fail','SELECT':'only now picks the columns','ORDER BY':'then sorts what is left','LIMIT':'and finally keeps the first few'};
  const ORDINAL=['1st','2nd','3rd','4th','5th','6th','7th','8th'];
  let cPrevVars=[], cExLine=0, cPlayT=0, cQueue=[], cAuto=0;
  function cBox(v,state){
    const el=document.createElement('div');el.className='vbox t-'+(TYPE_WORD[v.type]?v.type:'other')+(state?' '+state:'');
    const name=document.createElement('div');name.className='vname';name.textContent=v.name;
    const kind=document.createElement('div');kind.className='vtype';kind.textContent=v.type==='object'?v.value:(TYPE_WORD[v.type]||v.type);
    let body;
    if(v.type==='list'&&v.items){
      body=document.createElement('div');body.className='vlist';
      if(!v.items.length){const e=document.createElement('span');e.className='vempty';e.textContent='empty';body.appendChild(e);}
      v.items.forEach((item,i)=>{const cell=document.createElement('div');cell.className='vcell';cell.appendChild(cCube(item));
        const ix=document.createElement('span');ix.className='vix';ix.textContent='['+i+']';cell.appendChild(ix);body.appendChild(cell);});
    }else if((v.type==='dict'&&v.pairs)||(v.type==='object'&&v.fields)){
      body=document.createElement('div');body.className='vcards';const rows=v.pairs||v.fields;
      if(!rows.length){const e=document.createElement('span');e.className='vempty';e.textContent='empty';body.appendChild(e);}
      rows.forEach(([k,val])=>{const r=document.createElement('div');r.className='vcard';
        const kk=document.createElement('span');kk.className='vk';kk.textContent=k;const vv=document.createElement('span');vv.className='vv';vv.textContent=val;
        r.append(kk,vv);body.appendChild(r);});
    }else body=cCube(v.type==='function'?'\u0192':v.type==='class'?'T':v.type==='generator'?'\u27f3':v.value);
    el.append(name,body,kind);return el;
  }
  function cCube(text){
    const cube=document.createElement('div');cube.className='cube';
    const front=document.createElement('div');front.className='f front'+(String(text).length>6?' long':'');front.textContent=text;
    const top=document.createElement('div');top.className='f top';const side=document.createElement('div');side.className='f side';
    cube.append(front,top,side);return cube;
  }
  const cSame=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  function cCaption(run,line){
    if(run.skipped)return 'Line '+line+' is skipped: the test before it was false, so this branch never runs.';
    if(cLang==='sql'){
      const n=run.result?run.result.rows.length:0;
      return run.result?'Line '+line+': the query runs. '+n+' row'+(n===1?'':'s')+' made it into the result: they are the bright ones in the table, and the faded rows were left out.'
        :'Line '+line+': '+(run.note?run.note[0].toUpperCase()+run.note.slice(1):'done')+'. The tables show the data as it is now.';
    }
    const bits=[], before=new Map(cPrevVars.map(v=>[v.name,v]));
    (run.vars||[]).forEach(v=>{const was=before.get(v.name);
      if(!was)bits.push('made '+v.name+(['function','class','list','dict','object','generator'].indexOf(v.type)>=0?' (a '+TYPE_WORD[v.type]+')':' = '+v.value));
      else if(!cSame(was,v))bits.push(v.name+' is now '+(['list','dict','object'].indexOf(v.type)>=0?'changed':v.value));});
    if(run.frame)bits.push('inside '+run.frame.name+'()');
    if(run.out&&run.out.length)bits.push('printed '+run.out.map(o=>'"'+o+'"').join(', '));
    let text='Line '+line+': '+(bits.length?bits.join(', '):'sets things up for what comes next');
    if(run.note)text+='. '+run.note[0].toUpperCase()+run.note.slice(1);
    return text+'.';
  }
  function cPlayRun(run,line){
    const cap=cEl('cCaption');cap.textContent=cCaption(run,line);cap.classList.remove('pop');void cap.offsetWidth;cap.classList.add('pop');
    cMarkLine(line,run.skipped?'skip':'ran');
    if(run.skipped)return;
    if(cLang==='sql'){cSqlShow(cEl('cSql'),run,cLesson.code);return;}
    const mem=cEl('cMem'), before=new Map(cPrevVars.map(v=>[v.name,v]));mem.textContent='';
    (run.vars||[]).forEach(v=>{const was=before.get(v.name);mem.appendChild(cBox(v,!was?'new':cSame(was,v)?'':'changed'));});
    cPrevVars=run.vars||[];
    const fr=cEl('cFrame');
    if(run.frame){fr.hidden=false;fr.textContent='';const h=document.createElement('div');h.className='cframe-h';h.textContent=run.frame.name+'() \u2014 its own variables';fr.appendChild(h);
      const box=document.createElement('div');box.className='cmem';(run.frame.vars||[]).forEach(v=>box.appendChild(cBox(v,'new')));fr.appendChild(box);}
    else fr.hidden=true;
    (run.out||[]).forEach(o=>{const ln=document.createElement('div');ln.className='ctl new';ln.textContent=o;cEl('cTermOut').appendChild(ln);});
    cEl('cTermOut').scrollTop=cEl('cTermOut').scrollHeight;
  }
  function cMarkLine(line,kind){
    cEl('cCode').querySelectorAll('.cl').forEach((el,i)=>{el.classList.toggle('now',i===line-1);if(i===line-1){el.classList.remove('ran','skip');el.classList.add(kind);}});
  }
  function cExampleReset(){
    clearTimeout(cPlayT);cPlayT=0;cQueue=[];cPrevVars=[];cExLine=0;
    const code=cEl('cCode');code.textContent='';
    cLesson.code.split('\n').forEach((text,i)=>{const row=document.createElement('div');row.className='cl';
      const n=document.createElement('span');n.className='cln';n.textContent=i+1;const t=document.createElement('span');t.textContent=text||' ';row.append(n,t);code.appendChild(row);});
    cEl('cMem').textContent='';cEl('cTermOut').textContent='';cEl('cFrame').hidden=true;
    const sql=cLang==='sql';cEl('cMemWrap').hidden=sql;cEl('cTerm').hidden=sql;cEl('cSql').hidden=!sql;
    if(sql)cSqlBase(cEl('cSql'),cLesson.code);
    cEl('cCaption').textContent=sql?'Press Run to see the order SQL really works in. It is not the order you write it.':'Press Run line 1 and watch what the computer does with it.';
    cEl('cToTry').classList.remove('glow');
    cExButton();
  }
  function cExButton(){
    const total=cLesson.code.split('\n').length, b=cEl('cStepBtn');
    b.textContent=cExLine>=total?'Run again':'Run line '+(cExLine+1);
    cEl('cExStat').textContent=cExLine?cExLine+' of '+total+' lines run':'';
    if(cExLine>=total)cEl('cToTry').classList.add('glow');
  }
  function cRunNext(){
    const lines=cLesson.code.split('\n'), runs=(course.visuals[cLesson.id]||[]);
    if(cExLine>=lines.length){cExampleReset();}
    while(cExLine<lines.length-1&&!lines[cExLine].trim())cExLine++;   // blank lines have nothing to show
    const index=cExLine++, list=runs[index]||[];
    if(!list.length){cMarkLine(index+1,'ran');const cap=cEl('cCaption');
      cap.textContent='Line '+(index+1)+': '+(cLang==='sql'?(cSqlLight(cEl('cSql'),lines.slice(0,cExLine).join('\n'))||'part of the statement; it runs when the statement ends with ;'):'structure only: nothing happens on this line by itself.');}
    else if(cLang==='sql')cSqlLight(cEl('cSql'),lines.slice(0,cExLine).join('\n'));
    list.forEach(run=>cQueue.push([run,index+1]));
    if(!cPlayT)cPump();
    cExButton();
  }
  function cPump(){const next=cQueue.shift();if(!next){cPlayT=0;return;}cPlayRun(next[0],next[1]);cPlayT=setTimeout(cPump,reducedMotion.matches?80:(cQueue.length>2?520:850));}
  cEl('cStepBtn').onclick=()=>{clearInterval(cAuto);cAuto=0;cRunNext();};
  cEl('cPlayAll').onclick=()=>{clearInterval(cAuto);cExampleReset();cRunNext();
    cAuto=setInterval(()=>{if(cExLine>=cLesson.code.split('\n').length){clearInterval(cAuto);cAuto=0;return;}if(!cQueue.length&&!cPlayT)cRunNext();},reducedMotion.matches?150:600);};
  cEl('cRestartEx').onclick=()=>{clearInterval(cAuto);cAuto=0;cExampleReset();};
  /* -- SQL on the stage: the run order, the tables, the result -- */
  function cSqlBase(box,code){
    box.textContent='';
    const pipe=document.createElement('div');pipe.className='cpipe';
    SQL_ORDER.forEach((s,i)=>{const chip=document.createElement('div');chip.className='cchip';chip.dataset.stage=s;
      const n=document.createElement('b');n.textContent=i+1;const t=document.createElement('span');t.textContent=s;chip.append(n,t);pipe.appendChild(chip);});
    const tables=document.createElement('div');tables.className='ctables';
    Object.keys(course.sql_tables).filter(name=>new RegExp('\\b'+name+'\\b','i').test(code)).forEach(name=>tables.appendChild(cTable(name,course.sql_tables[name],null)));
    const res=document.createElement('div');res.className='cresult';
    box.append(pipe,tables,res);
  }
  function cTable(name,t,reached){
    const card=document.createElement('div');card.className='ctable';
    const h=document.createElement('div');h.className='ctable-h';h.textContent=name;card.appendChild(h);
    const grid=document.createElement('table'), head=document.createElement('tr');
    (t.cols||[]).forEach(c=>{const th=document.createElement('th');th.textContent=c;head.appendChild(th);});grid.appendChild(head);
    (t.rows||[]).forEach((row,i)=>{const tr=document.createElement('tr');if(reached)tr.className=reached.indexOf(i)>=0?'hit':'miss';
      row.forEach(c=>{const td=document.createElement('td');td.textContent=c;tr.appendChild(td);});grid.appendChild(tr);});
    card.appendChild(grid);return card;
  }
  // Lights the stages the statement being written has, in the order SQL runs them; says what a new one does.
  function cSqlLight(box,typed){
    const text=typed.toUpperCase().replace(/'[^']*'?/g,"''"), stmt=text.slice(text.lastIndexOf(';',text.length-2)+1);
    let said='';
    SQL_ORDER.forEach((s,i)=>{const chip=box.querySelector('.cchip[data-stage="'+s+'"]');if(!chip)return;
      const on=new RegExp('\\b'+s.replace(' ','\\s+')+'\\b').test(stmt), was=chip.classList.contains('lit');
      chip.classList.toggle('lit',on);
      if(on&&!was){chip.classList.remove('pop');void chip.offsetWidth;chip.classList.add('pop');said=s+' runs '+ORDINAL[i]+': '+SQL_WHY[s]+'.'+(s==='SELECT'?' You write it first, but it waits for the rows.':'');}});
    return said;
  }
  function cSqlShow(box,run,code){
    const tables=box.querySelector('.ctables'), res=box.querySelector('.cresult');
    const result=run.result||(run.cols?{cols:run.cols,rows:run.rows}:null);
    tables.textContent='';
    Object.keys(run.tables||{}).filter(name=>new RegExp('\\b'+name+'\\b','i').test(code))
      .forEach(name=>tables.appendChild(cTable(name,run.tables[name],result?((run.reached||{})[name]||[]):null)));
    res.textContent='';
    if(result){const card=cTable('result',result,null);card.classList.add('isresult');res.appendChild(card);}
  }

  /* -- Try it: a blank editor, read line by line -- */
  let cTried=0, cHintsUsed=0, cIssueSeen={}, cLastLine=-1, cReviewAt=0, cReviewed='', cReviewAbort=null, cLintT=0;
  const cEditor=cEl('cEditor');
  function cTryReset(){
    cTried=0;cHintsUsed=0;cIssueSeen={};cLastLine=-1;cReviewed='';cRun=0;
    if(cReviewAbort){cReviewAbort.abort();cReviewAbort=null;}
    const ch=cLesson.challenge;
    setMd(cEl('cTask'),ch.task);
    const goals=cEl('cGoals');goals.textContent='';
    ch.goals.forEach(([label])=>{const li=document.createElement('li');li.textContent=label;goals.appendChild(li);});
    const exp=cEl('cExpect');exp.textContent='';
    if(ch.expected.cols)exp.appendChild(cTable('expected',ch.expected,null));else exp.textContent=ch.expected.output;
    cEditor.value=(cSaved.drafts&&cSaved.drafts[cLesson.id])||'';
    cEl('cTutor').textContent='';cEl('cHintBox').textContent='';cEl('cHint').textContent='Hint (3 left)';cEl('cCombo').hidden=true;
    const sql=cLang==='sql';cEl('cTrySql').hidden=!sql;cEl('cTryOut').hidden=sql;cEl('cTryOutText').textContent='';
    if(sql)cSqlBase(cEl('cTrySql'),'people orders');
    cEl('cCheck').textContent=(cLang==='python'||cLang==='rust')?'Check with J.A.R.V.I.S':'Run & check';
    cTryLines();cLint(false);
  }
  function cTryLines(){
    const n=cEditor.value.split('\n').length;let s='';for(let i=1;i<=n;i++)s+=i+'\n';cEl('cGut').textContent=s;cEl('cGut').scrollTop=cEditor.scrollTop;
  }
  function cCursorLine(){return cEditor.value.slice(0,cEditor.selectionStart).split('\n').length-1;}
  // Names each language knows, so a near miss ("pirnt") can be named a typo.
  const C_KNOWN={
    python:['print','input','len','range','int','str','float','list','dict','set','tuple','sum','max','min','sorted','return','def','class','import','from','for','while','if','elif','else','True','False','None','and','or','not','in','is','try','except','finally','raise','with','as','yield','async','await','lambda','pass','break','continue','self','append','upper','lower','items','keys','values','asyncio','dataclass','dataclasses','contextmanager','contextlib','gather','sleep','enumerate','isinstance','ZeroDivisionError','ValueError'],
    sql:['SELECT','FROM','WHERE','ORDER','GROUP','BY','HAVING','LIMIT','JOIN','LEFT','INNER','ON','AS','AND','OR','NOT','IN','LIKE','COUNT','SUM','AVG','MIN','MAX','DISTINCT','INSERT','INTO','VALUES','UPDATE','SET','DELETE','CREATE','TABLE','INDEX','PRIMARY','KEY','INTEGER','TEXT','REAL','NULL','UNIQUE','WITH','CASE','WHEN','THEN','ELSE','END','OVER','PARTITION','ROW_NUMBER','RANK','DESC','ASC','COALESCE','people','orders','name','city','age','item','amount','person_id'],
    rust:['fn','main','let','mut','println','format','struct','impl','enum','match','trait','for','in','if','else','while','loop','return','use','std','String','Vec','Option','Some','None','Result','Ok','Err','self','Self','push','len','iter','map','filter','collect','sum','unwrap','thread','spawn','join','move','HashMap','collections','insert','i32','u32','usize','f64','str','bool','true','false','vec','pub','const','from'],
    javascript:['console','log','const','let','var','function','return','if','else','for','of','in','while','class','new','this','true','false','null','undefined','async','await','try','catch','finally','throw','JSON','stringify','parse','Object','keys','map','filter','reduce','length','toUpperCase','Promise','setTimeout','resolve','yield','constructor']
  };
  function cDist(a,b){
    if(Math.abs(a.length-b.length)>2)return 9;
    const d=[];for(let i=0;i<=a.length;i++)d[i]=[i];for(let j=1;j<=b.length;j++)d[0][j]=j;
    for(let i=1;i<=a.length;i++)for(let j=1;j<=b.length;j++)d[i][j]=Math.min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(a[i-1]===b[j-1]?0:1));
    return d[a.length][b.length];
  }
  // Blanks the inside of each string so a word or bracket in text is never read as code.
  function cStrip(line){return line.replace(/(["'`])(?:\\.|(?!\1).)*\1/g,m=>m[0]+' '.repeat(Math.max(0,m.length-2))+m[m.length-1]);}
  function cComment(line){const m=cLang==='python'?line.indexOf('#'):cLang==='sql'?line.indexOf('--'):line.indexOf('//');return m>=0?line.slice(0,m):line;}
  // What is wrong on the finished lines: what to say now, and the fix to show on the third try.
  function cIssues(code,current){
    const lines=code.split('\n'), out=[], known=C_KNOWN[cLang]||[], lang=cLanguage().name;
    const declared=new Set();
    const grab=(re,pick)=>{let m;while((m=re.exec(code)))pick(m).forEach(w=>declared.add(w));};
    grab(/\b(?:def|class|let|const|var|function|fn|struct|enum|trait|mut)\s+([A-Za-z_]\w*)/g,m=>[m[1]]);
    grab(/^\s*([A-Za-z_]\w*)\s*(?::[^=]*)?=/gm,m=>[m[1]]);
    grab(/\bfor\s+(?:\(\s*(?:const|let)\s+)?([A-Za-z_]\w*)/g,m=>[m[1]]);
    grab(/\(([^()]*)\)\s*(?::|=>|->|\{)/g,m=>m[1].match(/[A-Za-z_]\w*/g)||[]);
    grab(/\bAS\s+([A-Za-z_]\w*)/gi,m=>[m[1]]);
    grab(/\b([A-Za-z_]\w*)\s*:/g,m=>[m[1]]);   // object keys, struct fields, type hints
    const depth=[];
    lines.forEach((raw,i)=>{
      const done=i!==current, line=cComment(cStrip(raw)), t=line.trim();
      for(let k=0;k<line.length;k++){const c=line[k];
        if('([{'.includes(c))depth.push([c,i]);
        else if(')]}'.includes(c)){const want={')':'(',']':'[','}':'{'}[c];const open=depth.pop();
          if(!open||open[0]!==want){if(done)out.push({line:i,key:'close'+c,say:'there is a '+c+' here with no '+want+' opening it',fix:'remove this '+c+', or add the '+want+' it closes'});if(open)depth.push(open);}}}
      if(!done||!t)return;
      const quotes=cLang==='rust'?['"']:['"',"'"];
      quotes.forEach(q=>{const n=(raw.replace(/\\./g,'').split(q).length-1);
        if(n%2)out.push({line:i,key:'q'+q,say:'a '+(q==='"'?'double':'single')+' quote is opened and never closed',fix:'add the closing '+q+' at the end of the text'});});
      (line.match(/(^|[^.\w])([A-Za-z_]\w{2,})/g)||[]).map(w=>w.replace(/^[^A-Za-z_]+/,'')).forEach(w=>{
        if(declared.has(w)||known.indexOf(w)>=0)return;
        if(cLang==='sql'&&known.some(k=>k.toUpperCase()===w.toUpperCase()))return;
        const cased=known.find(k=>k.toLowerCase()===w.toLowerCase());
        if(cased){out.push({line:i,key:'case'+w,say:'"'+w+'": capital letters matter in '+lang,fix:'write it as "'+cased+'"'});return;}
        let best='',bd=9;known.forEach(k=>{if(k.length<3)return;const d=cLang==='sql'?cDist(w.toUpperCase(),k.toUpperCase()):cDist(w,k);if(d<bd){bd=d;best=k;}});
        if(bd>0&&bd<=(w.length>4?2:1))out.push({line:i,key:'typo'+w,say:'"'+w+'" is not a word '+lang+' knows',fix:'you meant "'+best+'"'});
      });
      if(cLang==='python'){
        if(/^(if|elif|else|for|while|def|class|try|except|finally|with)\b/.test(t)&&!/:$/.test(t))out.push({line:i,key:'colon',say:'this line starts a block, and a block header ends with a colon',fix:'put : at the end of the line'});
        if(/^(if|elif|while)\b[^=!<>]*[^=!<>]=[^=]/.test(t))out.push({line:i,key:'eq',say:'one = stores a value, but this line is comparing',fix:'use == to compare'});
        if(/^print\s+[^(\s]/.test(t))out.push({line:i,key:'printp',say:'print needs brackets around what it prints',fix:'write print(...)'});
        const next=lines[i+1];
        if(/:$/.test(t)&&next!==undefined&&next.trim()&&i+1!==current&&next.match(/^\s*/)[0].length<=raw.match(/^\s*/)[0].length)out.push({line:i+1,key:'indent',say:'the line under a colon belongs to that block, so it is indented',fix:'add 4 spaces at the start of this line'});
      }
      if(cLang==='sql'){
        if(/"[^"]*"/.test(raw))out.push({line:i,key:'dq',say:'SQL text values go in single quotes',fix:"write 'London', not \"London\""});
        if(/==/.test(line))out.push({line:i,key:'eqeq',say:'SQL compares with a single =',fix:'use = instead of =='});
      }
      if(cLang==='rust'){
        if(/\bprintln\s*\(/.test(line))out.push({line:i,key:'macro',say:'println is a macro, and macros are called with !',fix:'write println!(...)'});
        if(/^let\b/.test(t)&&!/[;{(,.=|]$/.test(t))out.push({line:i,key:'semi',say:'a let statement ends with a semicolon',fix:'put ; at the end of the line'});
        if(/'[^'\\]{2,}'/.test(raw)&&!/(<|&)\s*'[a-z]/.test(raw))out.push({line:i,key:'sq',say:'single quotes hold one character in Rust',fix:'use double quotes for text'});
      }
      if(cLang==='javascript'&&/\b(if|while)\s*\([^=!<>]*[^=!<>]=[^=]/.test(line))out.push({line:i,key:'eq',say:'one = stores a value, but this condition should compare',fix:'use === to compare'});
    });
    const unclosed=depth.find(d=>d[1]!==current&&d[1]<lines.length-1);
    if(unclosed&&!(unclosed[0]==='{')&&current>unclosed[1]+1)out.push({line:unclosed[1],key:'open'+unclosed[0],say:'a '+unclosed[0]+' opened here is never closed',fix:'add the '+{'(':')','[':']','{':'}'}[unclosed[0]]+' that closes it'});
    return out;
  }
  // Re-read the code. Leaving a line still wrong counts as a try at it; the fix shows on the third.
  function cLint(left){
    const code=cEditor.value, cur=cCursorLine(), issues=cIssues(code,cur), box=cEl('cIssues');
    box.textContent='';
    const live=new Set();
    issues.forEach(is=>{const id=is.line+':'+is.key;live.add(id);
      if(left&&is.line===cLastLine)cIssueSeen[id]=(cIssueSeen[id]||0)+1;
      const tries=Math.max(1,cIssueSeen[id]||0), left_=C_CHANCES-tries, li=document.createElement('li');
      li.className=tries>=C_CHANCES?'reveal':'bad';
      const b=document.createElement('b');b.textContent='Line '+(is.line+1)+': ';li.appendChild(b);
      li.appendChild(document.createTextNode(is.say+(tries>=C_CHANCES?'. '+is.fix[0].toUpperCase()+is.fix.slice(1)+'.':'. Have another look ('+left_+' more '+(left_===1?'go':'goes')+' before I show you).')));
      box.appendChild(li);});
    // A line being edited is not judged, so its count waits; a count goes once the line is fixed.
    Object.keys(cIssueSeen).forEach(id=>{if(!live.has(id)&&Number(id.split(':')[0])!==cur)delete cIssueSeen[id];});
    const bad=new Set(issues.map(i=>i.line));
    let s='';code.split('\n').forEach((_,i)=>{s+=(bad.has(i)?'\u25cf ':'')+(i+1)+'\n';});cEl('cGut').textContent=s;
    cEl('cDot').className='cdot'+(issues.length?' bad':code.trim()?' ok':'');
    if(!issues.length){const li=document.createElement('li');li.className='good';li.textContent=code.trim()?'Every finished line reads fine so far.':'Start typing. I read each line as you finish it.';box.appendChild(li);}
    const goals=cEl('cGoals').children;
    cLesson.challenge.goals.forEach(([,pattern],i)=>{let flags=cLang==='sql'?'i':'',src=pattern;if(src.startsWith('(?m)')){src=src.slice(4);flags+='m';}
      let met=false;try{met=new RegExp(src,flags).test(code);}catch(e){}
      const g=goals[i];if(!g)return;const was=g.classList.contains('met');g.classList.toggle('met',met);
      if(met&&!was){g.classList.add('pop');setTimeout(()=>g.classList.remove('pop'),600);}});
    if(cLang==='sql'){const said=cSqlLight(cEl('cTrySql'),code);if(said&&!cReviewAbort)cEl('cTutor').textContent=said;}
    return issues;
  }
  let cRun=0;
  cEditor.addEventListener('input',()=>{
    if(cLastLine<0)cLastLine=cCursorLine();   // the line being typed, so leaving it counts as a try
    cTryLines();cSaved.drafts=cSaved.drafts||{};cSaved.drafts[cLesson.id]=cEditor.value;cSave();
    clearTimeout(cLintT);cLintT=setTimeout(()=>cLint(false),250);
  });
  function cLeftLine(){
    const cur=cCursorLine();if(cur===cLastLine)return;
    const was=cLastLine, issues=cLint(true);cLastLine=cur;
    if(was<0)return;
    if(!(cEditor.value.split('\n')[was]||'').trim())return;
    if(issues.some(i=>i.line===was)){cCombo(false);return;}
    cCombo(true);cAddXp(2);cHud();
    // J.A.R.V.I.S reads along: after a clean finished line, at most every few seconds.
    if(Date.now()-cReviewAt>6000&&cEditor.value.trim()!==cReviewed)cReview(false);
  }
  cEditor.addEventListener('keyup',e=>{if(['Enter','ArrowUp','ArrowDown','PageUp','PageDown'].indexOf(e.key)>=0)cLeftLine();});
  cEditor.addEventListener('click',cLeftLine);
  cEditor.addEventListener('scroll',()=>{cEl('cGut').scrollTop=cEditor.scrollTop;});
  cEditor.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();cCheck();return;}
    if(e.key==='Tab'&&!e.shiftKey&&!e.altKey){e.preventDefault();cEditor.setRangeText('    ',cEditor.selectionStart,cEditor.selectionEnd,'end');cEditor.dispatchEvent(new Event('input'));return;}
    if(e.key==='Enter'&&!e.shiftKey){
      // Keep the indentation, and step in after a line that opens a block.
      const v=cEditor.value,a=cEditor.selectionStart,line=v.slice(v.lastIndexOf('\n',a-1)+1,a),ind=(line.match(/^\s*/)||[''])[0];
      const more=/[:{(]\s*$/.test(cComment(line))?(cLang==='javascript'||cLang==='sql'?'  ':'    '):'';
      e.preventDefault();cEditor.setRangeText('\n'+ind+more,a,cEditor.selectionEnd,'end');cEditor.dispatchEvent(new Event('input'));
    }
  });
  async function cStream(body,onText){
    const request=uuid();cReviewAbort=new AbortController();
    let text='',done=null;
    try{
      const r=await fetch('/api/course/review',{method:'POST',headers:{'Content-Type':'application/json','X-Jarvis-Request':request},signal:cReviewAbort.signal,body:JSON.stringify(body)});
      if(!r.ok)throw new Error((await r.json()).message||'Request failed');
      const reader=r.body.getReader(),dec=new TextDecoder();let buf='';
      while(true){const {done:fin,value}=await reader.read();if(fin)break;buf+=dec.decode(value,{stream:true});let i;
        while((i=buf.indexOf('\n\n'))>=0){const ln=buf.slice(0,i);buf=buf.slice(i+2);if(!ln.startsWith('data:'))continue;
          let ev;try{ev=JSON.parse(ln.slice(5).trim());}catch(err){continue;}
          if(ev.type==='token'){text+=ev.text;onText(text);}else if(ev.type==='reset'){text='';onText('');}else if(ev.type==='done')done=ev;}}
    }catch(err){
      if(err&&err.name==='AbortError'){fetch('/api/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:request})}).catch(()=>{});return null;}
      return {ok:false,message:'Could not reach J.A.R.V.I.S: '+((err&&err.message)||err),data:{}};
    }finally{cReviewAbort=null;}
    return done||{ok:!!text,message:text,data:{}};
  }
  async function cReview(final){
    if(cReviewAbort)cReviewAbort.abort();
    const code=cEditor.value;if(!code.trim())return null;
    cReviewAt=Date.now();cReviewed=code.trim();
    const out=cEl('cTutor');out.innerHTML='<span class="think" role="status" aria-label="Reading"><i></i></span>';cEl('cDot').classList.add('reading');
    const done=await cStream({lesson:cLesson.id,code:code,final:final},t=>{out.innerHTML=mdToHtml(t);});
    cEl('cDot').classList.remove('reading');
    if(!done)return null;
    setMd(out,done.message||'');
    return done;
  }
  cEl('cAsk').onclick=()=>cReview(false);
  cEl('cHint').onclick=()=>{
    const hints=cLesson.challenge.hints;if(cHintsUsed>=hints.length)return;
    const li=document.createElement('li');li.textContent=hints[cHintsUsed++];cEl('cHintBox').appendChild(li);
    cEl('cHint').textContent=cHintsUsed>=hints.length?'No more hints':'Hint ('+(hints.length-cHintsUsed)+' left)';
  };
  function cRunJs(code){
    return new Promise(resolve=>{
      const run=++ideRunId, frame=document.createElement('iframe'), lines=[];let settle=0, error='';
      frame.setAttribute('sandbox','allow-scripts');frame.title='Practice sandbox';frame.tabIndex=-1;
      const finish=()=>{window.removeEventListener('message',on);frame.remove();resolve({lines,error});};
      const on=e=>{if(e.source!==frame.contentWindow)return;const d=e.data;if(!d||typeof d!=='object'||d.ide!==run)return;
        if(d.kind==='done'){clearTimeout(settle);settle=setTimeout(finish,400);return;}
        if(d.kind==='error'){if(!error)error=String(d.text);}else lines.push(String(d.text==null?'':d.text));};
      window.addEventListener('message',on);
      frame.srcdoc=ideSrcdoc(code,run);ideHost.appendChild(frame);
      settle=setTimeout(finish,3000);
    });
  }
  async function cCheck(){
    const code=cEditor.value;if(!code.trim()){cEl('cTutor').textContent='Write your program first, then check it.';return;}
    cTried++;const ch=cLesson.challenge;let passed=false;
    if(cLang==='javascript'){
      const got=await cRunJs(code), want=ch.expected.output;
      cEl('cTryOutText').textContent=got.lines.join('\n')+(got.error?(got.lines.length?'\n':'')+got.error:'');
      passed=!got.error&&got.lines.join('\n')===want;
      cEl('cTutor').textContent=passed?'Exactly right.':got.error?'It stopped with an error: '+got.error:'It ran, but printed something different from what the task asks. Compare it with "What it should print".';
    }else if(cLang==='sql'){
      const r=await fetch('/api/course/sql',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});const d=await r.json();
      if(!d.ok){cEl('cTutor').textContent='SQLite says: '+(d.error||d.message);}
      else{cSqlShow(cEl('cTrySql'),d,code+' people orders');
        const want=ch.expected, rowsSorted=x=>JSON.stringify((x||[]).map(r=>JSON.stringify(r)).sort());
        passed=cSame(d.cols,want.cols)&&cSame(d.rows,want.rows);
        cEl('cTutor').textContent=passed?'Exactly the rows the task asks for.':!d.cols?'That ran but returned no rows: finish with a SELECT.'
          :(cSame(d.cols,want.cols)&&rowsSorted(d.rows)===rowsSorted(want.rows))?'The right rows, in a different order. Check what the task says about order.'
          :'It ran, but the result is not the one asked for. Compare it with the expected table.';}
    }else{
      const done=await cReview(true);
      passed=!!(done&&done.ok&&done.data&&done.data.passed);
    }
    if(passed)cWin();else cCombo(false);
  }
  cEl('cCheck').onclick=cCheck;
  function cWin(){
    const stars=cHintsUsed===0&&cTried===1?3:cHintsUsed<=1&&cTried<=2?2:1;
    const prev=cSaved.done[cLesson.id];
    cSaved.done[cLesson.id]={stars:Math.max(stars,(prev&&prev.stars)||0),at:Date.now()};
    const today=cToday();cSaved.days=(cSaved.days||[]).filter(d=>d!==today).concat([today]).slice(-60);
    cAddXp(30+stars*20);cSave();cHud();cRenderList();cConfetti();
    cPopBadge(cStars(stars)+'  Lesson done!');
    const ls=cLanguage().lessons,i=ls.findIndex(l=>l.id===cLesson.id);
    cEl('cNext').hidden=!ls[i+1];
  }
  cEl('cNext').onclick=()=>{const ls=cLanguage().lessons,i=ls.findIndex(l=>l.id===cLesson.id);if(ls[i+1])cOpen(ls[i+1].id);};
  cEl('cClear').onclick=()=>{cEditor.value='';cEditor.dispatchEvent(new Event('input'));cEditor.focus();};

  /* -- momentum: XP and levels, a day streak, clean lines in a row, stars, a burst on finishing -- */
  let cStreakRun=0;
  function cLevel(xp){let level=1,need=100;while(xp>=need){xp-=need;level++;need=100+level*25;}return {level,into:xp,need};}
  function cToday(){const d=new Date();return d.getFullYear()+'-'+(d.getMonth()+1)+'-'+d.getDate();}
  function cDays(){const days=new Set(cSaved.days||[]);let n=0;const d=new Date();if(!days.has(cToday()))d.setDate(d.getDate()-1);
    while(days.has(d.getFullYear()+'-'+(d.getMonth()+1)+'-'+d.getDate())){n++;d.setDate(d.getDate()-1);}return n;}
  function cHud(){
    const xp=cSaved.xp||0,l=cLevel(xp),s=cDays();
    cEl('cLvlText').textContent='Level '+l.level+' \u00b7 '+xp+' XP';cEl('cLvlFill').style.width=Math.round(100*l.into/l.need)+'%';
    cEl('cStreak').textContent=s?s+'-day streak':'Finish a lesson to start a streak';cEl('cStreak').classList.toggle('on',s>0);
  }
  function cAddXp(n){const before=cLevel(cSaved.xp||0).level;cSaved.xp=(cSaved.xp||0)+n;if(cLevel(cSaved.xp).level>before)cPopBadge('Level '+cLevel(cSaved.xp).level+'!');cSave();}
  function cCombo(ok){
    const el=cEl('cCombo');
    if(!ok){cStreakRun=0;el.hidden=true;return;}
    cStreakRun++;
    if(cStreakRun>=2){el.hidden=false;el.textContent=cStreakRun+' clean lines';el.classList.remove('pop');void el.offsetWidth;el.classList.add('pop');}
    if([3,5,10].indexOf(cStreakRun)>=0)cPopBadge(cStreakRun+' clean lines in a row!');
  }
  function cPopBadge(text){const b=document.createElement('div');b.className='cbadge';b.textContent=text;cEl('cBadges').appendChild(b);setTimeout(()=>b.remove(),1800);}
  function cConfetti(){
    if(reducedMotion.matches)return;
    const cv=cEl('cConfetti'),ctx=cv.getContext('2d'),w=cv.width=innerWidth,h=cv.height=innerHeight;
    const cols=['#5fd0e6','#c07cff','#41d99b','#f3bb5a','#ff6f7e'],bits=[];
    for(let i=0;i<150;i++)bits.push({x:w/2+(Math.random()-.5)*200,y:h*.42,vx:(Math.random()-.5)*15,vy:-Math.random()*14-4,r:Math.random()*6.283,s:4+Math.random()*6,c:cols[i%cols.length]});
    cv.hidden=false;const t0=performance.now();
    (function frame(now){const t=now-t0;ctx.clearRect(0,0,w,h);
      bits.forEach(b=>{b.vy+=0.38;b.x+=b.vx;b.y+=b.vy;b.vx*=0.99;b.r+=0.2;ctx.save();ctx.translate(b.x,b.y);ctx.rotate(b.r);ctx.globalAlpha=Math.max(0,1-t/1700);ctx.fillStyle=b.c;ctx.fillRect(-b.s/2,-b.s/4,b.s,b.s/2);ctx.restore();});
      if(t<1700)requestAnimationFrame(frame);else{ctx.clearRect(0,0,w,h);cv.hidden=true;}})(t0);
  }

  renderSessions(); ta.focus();
  document.querySelectorAll('textarea,input,select,button').forEach(el=>{
    if(!el.getAttribute('aria-label')&&!el.labels?.length){const name=el.title||el.placeholder||el.textContent.trim()||el.id;if(name)el.setAttribute('aria-label',name);}
  });
