// Animation-only overlay on the Option A forecast card HTML. Reads all values from the DOM (source data); final state == static card.
// Timeline (build_day.sh renders 7.0 s at 30 fps): header, then rows + bottom scale appear; tracks draw; shaded normal-range
// boxes ease in; forecast dots slide in while the WTI numbers count up; qualifiers ease in. Everything settles by ~5.0 s,
// then a ~2 s hold on the final card. Rows whose qualifier is the dropped standalone "Normal" have no .pqual element.
(function(){
const q=new URLSearchParams(location.hash.slice(1)); const V=q.get('v'), t=parseFloat(q.get('t'));
const eo=x=>1-Math.pow(1-Math.min(1,Math.max(0,x)),3);
const p=(s,d)=>eo((t-s)/d);
const back=x=>{x=Math.min(1,Math.max(0,x));const c=1.70158;return 1+(c+1)*Math.pow(x-1,3)+c*Math.pow(x-1,2);};
const k=document.querySelector('.k'),h=document.querySelector('.h'),br=document.querySelector('.brand');
const subs=[...document.querySelectorAll('.sub')], scale=[...document.querySelectorAll('.scale')], lines=[...document.querySelectorAll('.rl')];
const all=[...document.querySelectorAll('.r')];
const fade=(el,a,dy)=>{el.style.opacity=a;if(dy)el.style.transform=`translateY(${(1-a)*dy}px)`;};
const show=(el,a)=>{el.style.opacity=a;};
const T={k:[0,.4],h:[.3,.5],sub:[.7,.4]};
fade(k,p(...T.k),12);fade(h,p(...T.h),16);subs.forEach(e=>show(e,p(...T.sub)));show(br,p(...T.sub));
let oi=0; // open-row index drives the stagger; closed rows only fade their name and "Closed"
all.forEach(r=>{
  const name=r.querySelector('.pname');
  if(r.classList.contains('closed')){const a=p(1.0+.2*oi,.4);show(name,a);show(r.querySelector('.pclosed'),a);return;}
  const i=oi++;
  const R={n:[1.0+.2*i,.4],b:[1.8+.2*i,.5],c:[2.6+.35*i,1.0],q:[4.3+.15*i,.35]};
  const line=lines[all.indexOf(r)]; if(line)show(line,p(...R.n));
  show(name,p(...R.n));
  const track=r.querySelector('.ptrack'),box=r.querySelector('.pbox'),dot=r.querySelector('.pdot'),num=r.querySelector('.pval'),ql=r.querySelector('.pqual');
  const b=p(...R.b);track.style.opacity=b;track.setAttribute('x2',(752*b).toFixed(1));
  const bx0=parseFloat(box.dataset.x0||box.getAttribute('x')),bw=parseFloat(box.dataset.w0||box.getAttribute('width'));
  if(!box.dataset.x0){box.dataset.x0=bx0;box.dataset.w0=bw;}
  box.style.opacity=b;box.setAttribute('x',(bx0+bw/2*(1-b)).toFixed(1));box.setAttribute('width',(bw*b).toFixed(1));
  const cx=parseFloat(dot.dataset.cx0||dot.getAttribute('cx')); if(!dot.dataset.cx0)dot.dataset.cx0=cx;
  const val=parseFloat(num.dataset.v0||num.textContent); if(!num.dataset.v0)num.dataset.v0=val;
  const c=p(...R.c),on=t>=R.c[0]?1:0;dot.style.opacity=on;dot.setAttribute('cx',(cx*c).toFixed(1));
  num.style.opacity=on;const v0=V==='F'?10:0;num.textContent=(c>=1?val:Math.round((v0+(val-v0)*c)*10)/10).toFixed(1);
  if(ql){const qa=Math.min(1,Math.max(0,(t-R.q[0])/R.q[1]));ql.style.opacity=eo(qa);ql.style.transform=`scale(${qa>=1?1:0.85+0.15*back(qa)})`;ql.style.transformOrigin='left center';
    if(t>=R.q[0]+R.q[1]){ql.style.transform='';}}
});
scale.forEach(e=>show(e,p(.7,.4)));
})();
