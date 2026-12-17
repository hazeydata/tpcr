// Animation-only overlay on the Option A observed (reply) card HTML. All values read from the DOM; final state == static card.
// Timeline A (build_day.sh renders 7.0 s at 30 fps): kicker, brand and headline fade in; direction labels and row lines;
// park names; forecast numbers; zero line grows down; scale numbers; then each bar grows out from zero while its gap
// label counts and the observed number counts from the forecast to the observed value; the bottom key fades in last.
// Settled by ~5.1 s, then a hold on the final card. Closed rows (class "closed") are static.
(function(){
const q=new URLSearchParams(location.hash.slice(1)),t=parseFloat(q.get('t'));
const cl=x=>Math.min(1,Math.max(0,x)),eo=x=>1-Math.pow(1-cl(x),3),p=(s,d)=>eo((t-s)/d);
const num=s=>parseFloat(s.replace('−','-'));
const fmt=(v,signed)=>{const r=Math.round(v*10)/10;if(!signed)return r.toFixed(1);if(r===0)return '0.0';return (r<0?'−':'+')+Math.abs(r).toFixed(1);};
const T={kh:[0,.4],h:[.25,.5],hdr:[.6,.4],n:i=>[.9+.15*i,.4],ax:[1.5,.5],tk:[1.8,.4],fc:[2.1,.4],bar:i=>[2.6+.45*i,.9],note:[4.6,.4]};
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const f=(el,a,dy)=>{const base=el.dataset.base??(el.dataset.base=el.style.transform||'');el.style.opacity=a;
 if(dy)el.style.transform=(base+(a>=1?'':` translateY(${(1-a)*dy}px)`)).trim();};
f($('.k'),p(...T.kh),12);f($('.h'),p(...T.h),16);f($('.brand'),p(...T.kh));
$$('.sub').forEach(e=>f(e,p(...T.hdr)));$$('.rl').forEach(e=>f(e,p(...T.hdr)));
const zero=$('.zero');zero.style.transformOrigin='top';zero.style.transform=t>=T.ax[0]+T.ax[1]?'':`scaleY(${p(...T.ax)})`;
$$('.scale').forEach(e=>f(e,p(...T.tk)));f($('.key'),p(...T.note),8);
$$('.r:not(.closed)').forEach((r,i)=>{
 const obsEl=r.querySelector('.pobs'),fcEl=r.querySelector('.pfc'),rect=r.querySelector('.pbar'),tx=r.querySelector('.pgap');
 f(r.querySelector('.pname'),p(...T.n(i)));f(fcEl,p(...T.fc));
 const [s,d]=T.bar(i),e=p(s,d),started=t>=s;
 obsEl.style.opacity=started?1:0;
 if(t>=s+d)return;
 const x=+rect.getAttribute('x'),w=+rect.getAttribute('width'),lx=+tx.getAttribute('x'),fcv=num(fcEl.textContent),obsv=num(obsEl.textContent);
 const neg=obsv<fcv,anc=tx.getAttribute('text-anchor'),inside=(anc==='start')===neg,tw=tx.getComputedTextLength();
 const cw=w*e,end=neg?x+w-cw:x+cw,fin=neg?x:x+w,g=Math.round((obsv-fcv)*e*10)/10;
 rect.style.opacity=started&&cw>0?1:0;
 rect.setAttribute('width',cw.toFixed(1));rect.setAttribute('x',(neg?end:x).toFixed(1));
 tx.setAttribute('x',(lx+end-fin).toFixed(1));
 tx.style.opacity=started&&(!inside||cw>Math.abs(lx-fin)+tw+6)?1:0;
 tx.textContent=fmt(g,true);obsEl.textContent=fmt(fcv+g,false);
});
})();
