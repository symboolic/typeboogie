/* Actions and accessory selection are independent: changing costume never resets time.
   Every action loops from the same rest pose, so a new action waits for the current loop to
   come back to it (frame wrap) and the cut is seamless; if that takes too long, or the new
   action is bar-locked mid-phrase, the two poses cross-dissolve instead. */
const MASCOT_MAX_WAIT = 650, MASCOT_FADE = 260;
class MascotPlayer {
  constructor() { this.current=null; this.target=null; this.targetSince=0; this.previous=null; this.previousName=null; this.changedAt=0; this.fadeMs=0; this.lastFrame=0; this.accessoryOverride=null; }
  setAccessories(names) { this.accessoryOverride=names===null?null:[...new Set(names)]; }
  // Mascotte v1: idle, look, tap, groove, sing, bounce, bow, notice, sleep. Regole in ordine di priorità, nessuna scelta a caso.
  want(now,state,timing) {
    const recent=timing.lastNoteAt>0 && now-timing.lastNoteAt<1800;
    const quiet=now-Math.max(timing.lastNoteAt||0, timing.since||0);
    if(!state?.enabled) return 'sleep';                                  // spento: dorme
    if(timing.noticeUntil>now) return 'notice';                          // un avviso (nuova uscita audio, aggiornamento…): si accorge
    if(state.playing || timing.musicOn) {                                // la musica suona (anche sull'host, se sei client)
      if(timing.celebrateUntil>now) return 'bounce';                     // 8 battute di fila scrivendo: salta di gioia
      // Ensemble, solista un altro: balla con il gruppo e ogni 4 battute ne passa una a guardare chi suona
      if(timing.otherSolo && (timing.barCount||0)%4===3) return 'look';
      return this.dance(timing);                                         // balla a tempo, secondo come si suona
    }
    if(timing.bowUntil>now) return 'bow';                                // la base si è chiusa col rallentando: inchino
    if(recent) return 'tap';                                             // scrivi con la base spenta: tamburella
    if(quiet>60000) return 'sleep';                                      // 60 s senza tasti: si addormenta
    return Math.floor(now/10000)%3===1 ? 'look' : 'idle';                // a riposo, ogni tanto si guarda intorno
  }
  // Il passo segue la densità delle note (ultime 2 battute): fitta → tap, media → groove, lenta e legata → sing.
  // Si cambia solo a inizio battuta e ogni passo resta almeno 2 battute.
  dance(timing) {
    const bar=timing.barCount||0, rate=timing.noteRate||0;
    const want=rate>5 ? 'tap' : rate<2 ? 'sing' : 'groove';
    if(!this.step || (bar!==this.stepBar && bar-this.stepBar>=2 && want!==this.step)) { this.step=want; this.stepBar=bar; }
    return this.step;
  }
  frameOf(name,now,state,meta,timing,since) {
    const a=meta.anims[name];
    const off=(this.offsets&&this.offsets[name])||0;   // dopo una transizione il ballo riparte dal fotogramma 0, sempre a tempo
    const phase=a.dance && (state?.playing || timing.musicOn)?(now-timing.barPhase)/Math.max(1,timing.beatMs)*a.frames/(a.beats||4)-off:(now-since)*(meta.fps||24)/1000;
    return ((Math.floor(phase)%a.frames)+a.frames)%a.frames;
  }
  rawDancePhase(name,now,state,meta,timing) {
    const a=meta.anims[name];
    return a.dance && (state?.playing || timing.musicOn) ? Math.floor((now-timing.barPhase)/Math.max(1,timing.beatMs)*a.frames/(a.beats||4)) : 0;
  }
  /* Transizioni renderizzate (manifest «transitions», mode «hub»): ogni azione ha punti d'uscita lungo il ciclo,
     ognuno con un clip che porta alla posa di riposo comune, e un clip d'entrata dal riposo al suo fotogramma 0.
     Un cambio A→B aspetta il prossimo punto d'uscita di A (al massimo mezzo secondo), suona out(A,k), poi in(B),
     poi il ciclo di B. Se durante l'uscita il bersaglio cambia ancora, l'entrata è quella del bersaglio più recente. */
  sampleHub(now,state,meta,timing,reduced,name) {
    const T=meta.transitions, fps=meta.fps||24;
    if(this.current===null || !meta.anims[this.current]) { this.current=name; this.changedAt=now; this.seg=null; }
    this.target=name;
    const startLoop=(b)=>{ this.current=b; this.changedAt=now; this.seg=null; this.offsets=this.offsets||{}; this.offsets[b]=this.rawDancePhase(b,now,state,meta,timing); };
    const startIn=(b)=>{ const i=(T.in||{})[b]; if(i && i.frames>0 && meta.anims['~in:'+b]) this.seg={name:'~in:'+b,frames:i.frames,t0:now,next:b}; else startLoop(b); };
    if(this.seg) {   // dentro un clip di transizione: tempo libero a 24 fps
      const f=Math.floor((now-this.seg.t0)*fps/1000);
      if(f<this.seg.frames) return {name:this.seg.name,frame:f};
      if(this.seg.next===null) startIn(this.target); else startLoop(this.seg.next);
      if(this.seg) return {name:this.seg.name,frame:0};
    }
    let frame=reduced?0:this.frameOf(this.current,now,state,meta,timing,this.changedAt);
    if(this.target!==this.current) {
      const exits=((T.out||{})[this.current]||[]);
      const crossed=(k)=>{ const a=this.lastFrame, b=frame; return a<=b ? (k>a && k<=b) : (k>a || k<=b); };
      const ex=reduced ? null : exits.find((e)=>crossed(e.from));
      if(reduced || !exits.length) startLoop(this.target);
      else if(ex) {
        const key='~out:'+this.current+':'+ex.from;
        if(ex.frames>0 && meta.anims[key]) { this.seg={name:key,frames:ex.frames,t0:now,next:null}; this.lastFrame=0; return {name:key,frame:0}; }
        startIn(this.target);
        if(this.seg) { this.lastFrame=0; return {name:this.seg.name,frame:0}; }
      }
      if(this.current===this.target) frame=reduced?0:this.frameOf(this.current,now,state,meta,timing,this.changedAt);
    }
    this.lastFrame=frame;
    return {name:this.current,frame};
  }
  sample(now,state,meta,timing,reduced=false) {
    let name=this.want(now,state,timing);
    if(!meta.anims[name]) name=Object.keys(meta.anims).find((k)=>!k.startsWith('~'));
    if(meta.transitions && meta.transitions.mode==='hub') {
      const p=this.sampleHub(now,state,meta,timing,reduced,name);
      return {name:p.name,frame:p.frame,previous:null,previousFrame:0,mix:1,accessories:[]};
    }
    const ready=timing.ready||(()=>true);
    if(name!==this.target) { this.target=name; this.targetSince=now; }
    if(this.current===null || !meta.anims[this.current]) { this.current=name; this.changedAt=now; this.previous=null; }
    let frame=reduced?0:this.frameOf(this.current,now,state,meta,timing,this.changedAt);
    if(this.target!==this.current && ready(this.target)) {
      const wrapped=frame<this.lastFrame-meta.anims[this.current].frames/2;   // back to the rest pose
      const waited=now-this.targetSince>MASCOT_MAX_WAIT;
      if(reduced || wrapped || waited) {
        this.previous={name:this.current,since:this.changedAt};
        this.fadeMs=reduced?0:(wrapped?90:MASCOT_FADE);
        this.current=this.target; this.changedAt=now;
        frame=reduced?0:this.frameOf(this.current,now,state,meta,timing,now);
      }
    }
    this.lastFrame=frame;
    const mix=this.fadeMs>0?Math.min(1,(now-this.changedAt)/this.fadeMs):1;
    const s=mix*mix*(3-2*mix);   // smoothstep
    const accessories=(this.accessoryOverride===null?[state?.settings?.style]:this.accessoryOverride).filter(k=>(meta.accessories||[]).includes(k));
    return {name:this.current,frame,previous:s<1&&this.previous?this.previous.name:null,previousFrame:s<1&&this.previous?this.frameOf(this.previous.name,now,state,meta,timing,this.previous.since):0,mix:s,accessories};
  }
}
if(typeof module!=='undefined')module.exports=MascotPlayer;
