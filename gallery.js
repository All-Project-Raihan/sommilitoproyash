(function(){
  const box=document.getElementById('gallery-lightbox');
  if(!box) return;
  const cards=[...document.querySelectorAll('.gallery-card')];
  const imgs=cards.map(c=>({src:c.querySelector('img')?.src||'',title:c.querySelector('figcaption strong')?.textContent?.trim()||'',meta:c.querySelector('figcaption small')?.textContent?.trim()||''})).filter(x=>x.src);
  if(!imgs.length) return;
  const image=document.getElementById('lightbox-image');
  const caption=document.getElementById('lightbox-caption');
  let index=0;
  function show(i){index=(i+imgs.length)%imgs.length;const x=imgs[index];image.src=x.src;image.alt=x.title;caption.textContent=x.meta?x.title+' — '+x.meta:x.title;box.hidden=false;document.body.classList.add('lightbox-open');}
  function close(){box.hidden=true;document.body.classList.remove('lightbox-open');}
  cards.forEach((c,i)=>c.addEventListener('click',()=>show(i)));
  box.querySelector('.lightbox-close')?.addEventListener('click',close);
  box.querySelector('.lightbox-prev')?.addEventListener('click',()=>show(index-1));
  box.querySelector('.lightbox-next')?.addEventListener('click',()=>show(index+1));
  box.addEventListener('click',e=>{if(e.target===box) close();});
  document.addEventListener('keydown',e=>{if(box.hidden) return;if(e.key==='Escape')close();if(e.key==='ArrowLeft')show(index-1);if(e.key==='ArrowRight')show(index+1);});
})();
