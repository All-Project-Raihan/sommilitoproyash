(function(){
  function fmt(n){let t=new Intl.NumberFormat('en-IN',{maximumFractionDigits:0}).format(n);return (window.SP&&window.SP.digits()==='bn')?window.SP.toBn(t):t}
  function dark(){return document.documentElement.getAttribute('data-theme')==='dark'}
  function ink(){return dark()?'#e2e8f0':'#172033'}
  function ink2(){return dark()?'#cbd5e1':'#334155'}
  function mute(){return dark()?'#94a3b8':'#64748b'}
  function grid(){return dark()?'#334155':'#dbe3ef'}
  function drawChart(canvas, data, type, hover){
    const ctx=canvas.getContext('2d'), dpr=window.devicePixelRatio||1;
    const rect=canvas.getBoundingClientRect(); const W=Math.max(320,rect.width), H=Math.max(300,rect.height);
    canvas.width=W*dpr; canvas.height=H*dpr; ctx.setTransform(dpr,0,0,dpr,0,0); ctx.clearRect(0,0,W,H);
    const pad={l:58,r:20,t:30,b:48}; const cw=W-pad.l-pad.r, ch=H-pad.t-pad.b;
    const years=data.map(x=>String(x.year));
    canvas._bars=[];
    if(!data.length){ctx.fillText('No chart data available.',20,30);return}
    if(type==='pie'){
      const dep=data.reduce((s,x)=>s+Number(x.paid||0),0), arr=data.reduce((s,x)=>s+Number(x.arrear||0),0), total=dep+arr;
      const cx=W/2, cy=H/2-5, r=Math.min(cw,ch)*.32; let start=-Math.PI/2;
      const vals=[['Deposit',dep],['Arrear',arr]];
      vals.forEach(v=>{const a=total?2*Math.PI*v[1]/total:0;ctx.beginPath();ctx.moveTo(cx,cy);ctx.arc(cx,cy,r,start,start+a);ctx.closePath();ctx.fillStyle=v[0]==='Deposit'?'#2563eb':'#dc2626';ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke();start+=a});
      ctx.fillStyle=ink();ctx.font='bold 16px Arial';ctx.textAlign='center';ctx.fillText('All Years',cx,cy+r+36);
      ctx.textAlign='left'; ctx.font='14px Arial';
      vals.forEach((v,i)=>{const y=H-42+i*22;ctx.fillStyle=v[0]==='Deposit'?'#2563eb':'#dc2626';ctx.fillRect(18,y-11,12,12);ctx.fillStyle=ink();ctx.fillText(v[0]+' ৳'+fmt(v[1]),38,y)})
      return;
    }
    const max=Math.max(1,...data.flatMap(x=>[Number(x.paid||0),Number(x.arrear||0)]));
    ctx.strokeStyle=grid();ctx.lineWidth=1;ctx.font='11px Arial';ctx.fillStyle=mute();ctx.textAlign='right';
    for(let i=0;i<=4;i++){const y=pad.t+ch-(ch*i/4), val=max*i/4;ctx.beginPath();ctx.moveTo(pad.l,y);ctx.lineTo(W-pad.r,y);ctx.stroke();ctx.fillText('৳'+fmt(val),pad.l-8,y+4)}
    const xStep=cw/Math.max(1,data.length); ctx.textAlign='center';ctx.fillStyle=ink2();
    years.forEach((yr,i)=>ctx.fillText(yr,pad.l+xStep*(i+.5),H-20));
    if(type==='bar'){
      data.forEach((x,i)=>{
        const gx=pad.l+xStep*(i+.5), bw=Math.min(28,xStep*.28);
        [['paid','#3b82f6','#1d4ed8',-bw*.55],['arrear','#f87171','#dc2626',bw*.55]].forEach(([k,c1,c2,off])=>{
          const v=Number(x[k]||0), bh=ch*v/max;
          const bx=gx+off-bw*.45, by=pad.t+ch-bh, bwid=bw*.9;
          const grad=ctx.createLinearGradient(0,by,0,pad.t+ch);
          grad.addColorStop(0,c1); grad.addColorStop(1,c2);
          const isHover = hover && hover.i===i && hover.key===k;
          ctx.fillStyle=grad;
          ctx.globalAlpha = (hover && !isHover) ? .55 : 1;
          const r=Math.min(6,bwid/2);
          ctx.beginPath();
          ctx.moveTo(bx,by+r);
          ctx.arcTo(bx,by,bx+r,by,r);
          ctx.lineTo(bx+bwid-r,by);
          ctx.arcTo(bx+bwid,by,bx+bwid,by+r,r);
          ctx.lineTo(bx+bwid,pad.t+ch);
          ctx.lineTo(bx,pad.t+ch);
          ctx.closePath();
          ctx.fill();
          ctx.globalAlpha = 1;
          canvas._bars.push({x:bx,y:by,w:bwid,h:pad.t+ch-by,i,key:k,value:v,year:x.year});
        });
      });
    } else {
      [['paid','#2563eb'],['arrear','#dc2626']].forEach(([k,c])=>{ctx.strokeStyle=c;ctx.lineWidth=3;ctx.beginPath();data.forEach((x,i)=>{const px=pad.l+xStep*(i+.5), py=pad.t+ch-ch*Number(x[k]||0)/max;i?ctx.lineTo(px,py):ctx.moveTo(px,py)});ctx.stroke();ctx.fillStyle=c;data.forEach((x,i)=>{const px=pad.l+xStep*(i+.5),py=pad.t+ch-ch*Number(x[k]||0)/max;ctx.beginPath();ctx.arc(px,py,4,0,Math.PI*2);ctx.fill();canvas._bars.push({x:px-6,y:py-6,w:12,h:12,i,key:k,value:Number(x[k]||0),year:x.year})})});
    }
    ctx.textAlign='left';ctx.font='12px Arial';[['Deposit','#2563eb'],['Arrear','#dc2626']].forEach((v,i)=>{ctx.fillStyle=v[1];ctx.fillRect(pad.l+i*110,pad.t-17,12,12);ctx.fillStyle=ink2();ctx.fillText(v[0],pad.l+18+i*110,pad.t-7)})
  }

  function makeTooltip(){
    const el=document.createElement('div');
    el.style.cssText='position:fixed;pointer-events:none;background:rgba(15,23,42,.92);color:#fff;padding:6px 10px;border-radius:8px;font-size:12px;font-weight:600;z-index:9999;display:none;white-space:nowrap;transition:opacity .1s ease';
    document.body.appendChild(el);
    return el;
  }

  function init(){
    const tooltip = makeTooltip();
    document.querySelectorAll('[data-year-chart]').forEach(box=>{
      const data=JSON.parse(box.dataset.yearChart||'[]'), select=box.querySelector('.chart-type-select'), canvas=box.querySelector('canvas');
      let hover=null;
      function render(){drawChart(canvas,data,select.value,hover);localStorage.setItem('sp_chart_type',select.value)};
      const saved=localStorage.getItem('sp_chart_type');
      if(saved&&['bar','line','pie'].includes(saved))select.value=saved;
      select.addEventListener('change',()=>{hover=null;render()});
      render();
      window.addEventListener('resize',render);window.addEventListener('sp-theme',render);
      canvas.addEventListener('mousemove', e=>{
        if(select.value==='pie' || !canvas._bars){ tooltip.style.display='none'; return; }
        const rect=canvas.getBoundingClientRect();
        const mx=e.clientX-rect.left, my=e.clientY-rect.top;
        const hit=canvas._bars.find(b=>mx>=b.x&&mx<=b.x+b.w&&my>=b.y&&my<=b.y+b.h);
        if(hit){
          hover={i:hit.i,key:hit.key};
          tooltip.style.display='block';
          tooltip.style.left=(e.clientX+12)+'px';
          tooltip.style.top=(e.clientY-24)+'px';
          const label = hit.key==='paid' ? 'Deposit' : 'Arrear';
          tooltip.textContent = hit.year+' — '+label+': ৳'+fmt(hit.value);
          render();
        } else if(hover){
          hover=null; tooltip.style.display='none'; render();
        }
      });
      canvas.addEventListener('mouseleave', ()=>{ hover=null; tooltip.style.display='none'; render(); });
    });
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
