(function(){
  // Scroll-reveal: fade + slide up any element with class "reveal" once it
  // enters the viewport. Falls back to showing everything immediately if
  // IntersectionObserver isn't available.
  function initReveal(){
    var items = document.querySelectorAll('.reveal');
    if(!items.length) return;
    if(!('IntersectionObserver' in window)){
      items.forEach(function(el){ el.classList.add('in-view'); });
      return;
    }
    var obs = new IntersectionObserver(function(entries){
      entries.forEach(function(entry){
        if(entry.isIntersecting){
          entry.target.classList.add('in-view');
          obs.unobserve(entry.target);
        }
      });
    }, {threshold: 0, rootMargin: '0px 0px -8% 0px'});
    // Safety net: never leave a (very tall) section invisible.
    setTimeout(function(){ items.forEach(function(el){ el.classList.add('in-view'); }); }, 2500);
    items.forEach(function(el){ obs.observe(el); });
  }

  // Animated count-up for elements like: <b data-counter="1234">0</b>
  function initCounters(){
    var items = document.querySelectorAll('[data-counter]');
    if(!items.length) return;
    items.forEach(function(el){
      var target = parseFloat(el.getAttribute('data-counter')) || 0;
      var duration = 1400;
      var start = null;
      function step(ts){
        if(start === null) start = ts;
        var progress = Math.min(1, (ts - start) / duration);
        var eased = 1 - Math.pow(1 - progress, 3);
        var value = Math.round(target * eased);
        el.textContent = new Intl.NumberFormat('en-IN').format(value);
        if(progress < 1) requestAnimationFrame(step);
        else el.textContent = new Intl.NumberFormat('en-IN').format(target);
      }
      requestAnimationFrame(step);
    });
  }

  // Hero background slideshow: cycles through ".hero-slide" elements.
  function initHeroSlideshow(){
    var slides = document.querySelectorAll('.hero-slide');
    if(slides.length < 2) return;
    var i = 0;
    setInterval(function(){
      slides[i].classList.remove('active');
      i = (i + 1) % slides.length;
      slides[i].classList.add('active');
    }, 5000);
  }

  // Bengali time-of-day greeting. Looks for <span id="time-greeting">.
  function initGreeting(){
    var el = document.getElementById('time-greeting');
    if(!el) return;
    var hour = new Date().getHours();
    var text;
    if(hour < 5) text = 'শুভ রাত্রি';
    else if(hour < 12) text = 'শুভ সকাল';
    else if(hour < 16) text = 'শুভ দুপুর';
    else if(hour < 19) text = 'শুভ বিকাল';
    else text = 'শুভ সন্ধ্যা';
    var name = el.getAttribute('data-name') || '';
    el.textContent = text + (name ? ', ' + name + '!' : '!');
  }

  function initFlipCards(){
    document.querySelectorAll('.flip-card').forEach(function(card){
      card.addEventListener('click', function(){ card.classList.toggle('flipped'); });
    });
  }

  function init(){
    initReveal();
    initCounters();
    initHeroSlideshow();
    initGreeting();
    initFlipCards();
  }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
