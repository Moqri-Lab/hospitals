// Table of contents highlight and the copy buttons on the About page.
(function(){
  const links=[...document.querySelectorAll('.toc a')], secs=links.map(a=>document.querySelector(a.getAttribute('href')));
  const toc=document.querySelector('.toc');
  const set=id=>links.forEach(a=>{const on=a.getAttribute('href')==='#'+id;a.classList.toggle('on',on);if(on&&getComputedStyle(toc).overflowX==='auto'){toc.scrollTo({left:a.offsetLeft-20,behavior:'smooth'})}});
  const io=new IntersectionObserver(es=>{const v=es.filter(e=>e.isIntersecting).sort((a,b)=>a.boundingClientRect.top-b.boundingClientRect.top)[0];if(v)set(v.target.id)},{rootMargin:'-20% 0px -70% 0px'});
  secs.forEach(s=>s&&io.observe(s));set('what');
  document.querySelectorAll('[data-copy-target]').forEach(b=>b.onclick=()=>{const t=document.getElementById(b.dataset.copyTarget).innerText;navigator.clipboard?.writeText(t);b.textContent='Copied';setTimeout(()=>b.textContent='Copy',1500)});
})();

// The date of the data, for the citation and the footer.

fetch("meta.json").then((r) => r.json()).then((d) => {
  const day = String(d.generated_at).slice(0, 10);
  document.getElementById("cite-date").textContent = `Data as of ${day}.`;
  document.getElementById("foot-date").textContent = ` · data updated ${day}`;
}).catch(() => {});