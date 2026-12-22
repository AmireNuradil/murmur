"""The apps for the witness test. Each exists twice: working, and with ONE mistake of the kind AI tools really make.

Case(name, request, page, bug=(old, new), broke, hint, truth, after_reload)
  request       what the person asked the AI for (all the checker is told)
  bug           the change that breaks the working page
  broke         the mistake in plain words (for the report)
  hint          pattern a correct complaint should match (only used to see if it was caught for the right reason)
  truth         JavaScript that is true on a working page and false on the broken one: the answer key
  after_reload  more JavaScript, run after reloading the page

PRACTICE apps are for building the checker. The LOCKED ones are only for the final run: don't tune on them.
"""
import re
from collections import namedtuple

Case = namedtuple("Case", "name request page bug broke hint truth after_reload", defaults=("",))

CSS = """<style>body{font-family:system-ui;max-width:640px;margin:32px auto;padding:0 16px;color:#222;background:#fff}
button{padding:7px 13px;border:0;border-radius:7px;background:#3454d1;color:#fff;cursor:pointer;margin:2px}
input,select,textarea{padding:7px;border:1px solid #bbb;border-radius:7px;margin:2px}li{margin:6px 0}.hidden{display:none}</style>"""


def page(title, body, script, css=""):
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>{CSS}'
            f'{"<style>" + css + "</style>" if css else ""}</head><body>{body}<script>{script}</script></body></html>')


# Helpers for the truth checks
HELP = r"""const B=t=>[...document.querySelectorAll('button,a,[onclick]')].find(e=>e.innerText.trim()===t);
const S=(q,v)=>{const e=document.querySelector(q);e.value=v;e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));return e};
const Q=q=>document.querySelector(q),T=()=>document.body.innerText,Z=ms=>new Promise(r=>setTimeout(r,ms));"""


def versions(c):
    """(working page, broken page)"""
    old, new = c.bug
    assert c.page.count(old) == 1, f"{c.name}: the bug's text must be on the page exactly once"
    return c.page, c.page.replace(old, new)


PRACTICE = [
    Case("converter", "Make me a converter for kilometers and miles. I type a number, pick the direction, and it shows the result.",
         page("Converter", '<h1>Distance converter</h1><input id="v" type="number" placeholder="Distance"> <select id="d" aria-label="Direction"><option value="km">km to miles</option><option value="mi">miles to km</option></select> <button onclick="go()">Convert</button><p id="r"></p>',
              "function go(){const v=parseFloat(document.getElementById('v').value);const d=document.getElementById('d').value;if(isNaN(v)){r.textContent='Enter a number';return}"
              "r.textContent=d==='km'?v+' km = '+(v*0.621371).toFixed(2)+' miles':v+' miles = '+(v/0.621371).toFixed(2)+' km'}const r=document.getElementById('r');"),
         ("(v/0.621371)", "(v*0.621371)"), "miles to km multiplies instead of dividing", r"mile|km",
         "S('#v','10');S('#d','mi');B('Convert').click();return T().includes('16.09')"),
    Case("wordcount", "I want a page where I paste text and it counts the words and the characters live while I type.",
         page("Word counter", '<h1>Word counter</h1><textarea id="t" rows="6" cols="60" placeholder="Type or paste text"></textarea><p>Words: <b id="w">0</b> Characters: <b id="c">0</b></p>',
              "t.oninput=()=>{const s=t.value.trim();w.textContent=s?s.split(/\\s+/).length:0;c.textContent=t.value.length};var t=document.getElementById('t'),w=document.getElementById('w'),c=document.getElementById('c');".replace("t.oninput", "document.getElementById('t').oninput")),
         ("c.textContent=t.value.length", "c.textContent=s.split(/\\s+/).length"), "characters shows the number of words", r"char",
         "S('#t','hello big world');return Q('#w').textContent==='3'&&Q('#c').textContent==='15'"),
    Case("booking", "Build a booking page for my barber shop. People enter their name and pick a time, and a time that is already taken can't be booked again.",
         page("Barber booking", '<h1>Book a haircut</h1><input id="n" placeholder="Your name"> <select id="s" aria-label="Time"><option>10:00</option><option>11:00</option><option>12:00</option></select> <button onclick="book()">Book</button><p id="m"></p><h3>Booked</h3><ul id="l"></ul>',
              "const booked={};function book(){const n=document.getElementById('n').value.trim(),s=document.getElementById('s').value,m=document.getElementById('m');"
              "if(!n){m.textContent='Please enter your name';return}if(booked[s]){m.textContent=s+' is already taken';return}booked[s]=n;m.textContent='Booked '+s+' for '+n;"
              "document.getElementById('l').innerHTML=Object.entries(booked).map(([a,b])=>'<li>'+a+' '+b+'</li>').join('')}"),
         ("if(booked[s]){m.textContent=s+' is already taken';return}", ""), "a taken time can be booked again", r"taken|again|twice|already|same time|overwrit|replac",
         "S('#n','Alice');B('Book').click();S('#n','Bob');B('Book').click();return Q('#l').innerText.includes('Alice')"),
    Case("favourites", "Show a list of cities with a star button. When I star a city it goes into my favourites, and they must still be there when I come back.",
         page("Cities", '<h1>Cities</h1><ul id="l"></ul><h3>Favourites</h3><p id="f"></p>',
              "const C=['Paris','Tokyo','Cairo'];let fav=JSON.parse(localStorage.getItem('fav')||'[]');function star(c){fav=fav.includes(c)?fav.filter(x=>x!==c):[...fav,c];localStorage.setItem('fav',JSON.stringify(fav));draw()}"
              "function draw(){document.getElementById('l').innerHTML=C.map(c=>`<li>${c} <button onclick=\"star('${c}')\">${fav.includes(c)?'Unstar':'Star'}</button></li>`).join('');document.getElementById('f').textContent=fav.join(', ')||'None yet'}draw();"),
         ("localStorage.setItem('fav',JSON.stringify(fav));", ""), "favourites are gone after reloading", r"reload|come back|persist|still|saved|remember|kept|gone|lost",
         "B('Star').click();await Z(50);return Q('#f').textContent.includes('Paris')", "return Q('#f').textContent.includes('Paris')"),
    Case("faq", "Make a FAQ page with three questions. Clicking a question opens its answer, clicking again closes it.",
         page("FAQ", '<h1>Questions</h1><div class="q"><button onclick="t(0)">Do you deliver?</button><p class="hidden">Yes, every day until 8 pm.</p></div><div class="q"><button onclick="t(1)">Can I return things?</button><p class="hidden">Yes, within 30 days.</p></div><div class="q"><button onclick="t(2)">Do you take cards?</button><p class="hidden">Yes, all major cards.</p></div>',
              "function t(i){document.querySelectorAll('.q p')[i].classList.toggle('hidden')}"),
         ("function t(i){document.querySelectorAll('.q p')[i].classList.toggle('hidden')}", "function t(i){document.querySelectorAll('.q p')[i].classList.remove('hidden')}"),
         "an answer never closes again", r"clos|hid|again|stay",
         "const b=B('Do you deliver?');b.click();const o=T().includes('8 pm');b.click();return o&&!T().includes('8 pm')"),
    Case("counter", "A simple counter with plus, minus and a reset button that puts it back to zero.",
         page("Counter", '<h1>Counter</h1><h2 id="n">0</h2><button onclick="add(-1)">Minus</button><button onclick="add(1)">Plus</button><button onclick="reset()">Reset</button>',
              "let n=0;const e=document.getElementById('n');function add(d){n+=d;e.textContent=n}function reset(){n=0;e.textContent=n}"),
         ("function reset(){n=0;e.textContent=n}", "function reset(){e.textContent=0}"), "after Reset, counting goes on from the old number", r"reset|zero|old",
         "B('Plus').click();B('Plus').click();B('Reset').click();B('Plus').click();return Q('#n').textContent==='1'"),
]

# Written after the checker was tuned on PRACTICE, to see whether it also works on apps it has never met.
REHEARSAL = [
    Case("seats", "A cinema seat picker. I click seats to choose them, click again to unchoose, and it shows how many I picked and the price, 9 dollars each.",
         page("Cinema", '<h1>Choose your seats</h1><div id="g"></div><p id="s"></p>',
              "const on=new Set();function t(i){on.has(i)?on.delete(i):on.add(i);draw()}function draw(){document.getElementById('g').innerHTML=['A1','A2','A3','B1','B2','B3'].map(x=>`<button onclick=\"t('${x}')\" style=\"background:${on.has(x)?'#2e8b57':'#888'}\">${x}${on.has(x)?' chosen':''}</button>`).join('');document.getElementById('s').textContent=on.size+' seats, $'+on.size*9}draw();"),
         (" seats, $'+on.size*9", " seats, $'+(on.size?9:0)"), "the price stays 9 dollars however many seats", r"price|\$|9|18|dollar",
         "B('A1').click();B('A2').click();return T().includes('$18')"),
    Case("cards", "Flash cards to learn Spanish. It shows the English word, I click to see the Spanish one, and next goes to the next card.",
         page("Flash cards", '<h1>Spanish cards</h1><h2 id="w"></h2><button onclick="flip()">Show answer</button><button onclick="next()">Next</button><p id="k"></p>',
              "const C=[['dog','perro'],['house','casa'],['water','agua']];let i=0,back=false;const g=x=>document.getElementById(x);function draw(){g('w').textContent=C[i][back?1:0];g('k').textContent='Card '+(i+1)+' of '+C.length}function flip(){back=true;draw()}function next(){i=(i+1)%C.length;back=false;draw()}draw();"),
         ("i=(i+1)%C.length;back=false;draw()", "i=(i+1)%C.length;draw()"), "after one answer, the next cards show the Spanish word at once", r"english|spanish|answer|house|casa|next",
         "B('Show answer').click();B('Next').click();return Q('#w').textContent==='house'"),
    Case("guests", "A guest list for my party. I add a name and how many people they bring, and it always shows the total number of people.",
         page("Party", '<h1>Guest list</h1><input id="n" placeholder="Name"> <input id="b" type="number" value="0" aria-label="Brings how many"> <button onclick="add()">Add guest</button><ul id="l"></ul><p>People in total: <b id="t">0</b></p>',
              "const G=[];const g=x=>document.getElementById(x);function add(){if(!g('n').value.trim())return;G.push([g('n').value.trim(),+g('b').value||0]);g('n').value='';g('b').value=0;draw()}function draw(){g('l').innerHTML=G.map(x=>`<li>${x[0]}${x[1]?' and '+x[1]+' more':''}</li>`).join('');g('t').textContent=G.reduce((a,x)=>a+1+x[1],0)}"),
         ("G.reduce((a,x)=>a+1+x[1],0)", "G.length"), "the people somebody brings aren't counted", r"total|people|count|bring",
         "S('#n','Alice');S('#b','2');B('Add guest').click();return Q('#t').textContent==='3'"),
    Case("playlist", "A playlist of songs with up and down buttons to change the order.",
         page("Playlist", '<h1>Playlist</h1><ol id="l"></ol>',
              "let P=['Blue Sky','Night Train','Old River'];function mv(i,d){const j=i+d;if(j<0||j>=P.length)return;[P[i],P[j]]=[P[j],P[i]];draw()}function draw(){document.getElementById('l').innerHTML=P.map((x,i)=>`<li>${x} <button onclick=\"mv(${i},-1)\">Up</button><button onclick=\"mv(${i},1)\">Down</button></li>`).join('')}draw();"),
         ('onclick=\"mv(${i},1)\"', 'onclick=\"mv(${i},-1)\"'), "Down moves the song up", r"down|order|move|up|position",
         "B('Down').click();return document.querySelector('#l li').textContent.startsWith('Night Train')"),
    Case("wizard", "Order a cake in three steps: choose the size, choose the flavour, then a summary with my choices and a button to go back and change them.",
         page("Cake order", '<h1>Order a cake</h1><div id="v"></div>',
              "let st=0,size='',fl='';const v=document.getElementById('v');function go(){v.innerHTML=st===0?'<h3>Size</h3>'+['Small','Medium','Large'].map(x=>`<button onclick=\"size='${x}';st=1;go()\">${x}</button>`).join(''):st===1?'<h3>Flavour</h3>'+['Chocolate','Vanilla','Lemon'].map(x=>`<button onclick=\"fl='${x}';st=2;go()\">${x}</button>`).join(''):`<h3>Summary</h3><p>${size} cake, ${fl}</p><button onclick=\"st=0;go()\">Go back and change</button>`}go();"),
         ("<p>${size} cake, ${fl}</p>", "<p>Small cake, ${fl}</p>"), "the summary always says Small", r"size|small|large|medium|summary",
         "B('Large').click();B('Lemon').click();return T().includes('Large cake, Lemon')"),
    Case("clock", "A light and heating panel for my room: a switch for the light, and the temperature with plus and minus, between 15 and 25 degrees.",
         page("My room", '<h1>My room</h1><p>Light: <b id="li">off</b> <button onclick="light()">Switch light</button></p><p>Temperature: <b id="t">24</b> °C <button onclick="ch(-1)">Colder</button><button onclick="ch(1)">Warmer</button></p>',
              "let on=false,t=24;const g=x=>document.getElementById(x);function light(){on=!on;g('li').textContent=on?'on':'off'}function ch(d){t=Math.min(25,Math.max(15,t+d));g('t').textContent=t}"),
         ("t=Math.min(25,Math.max(15,t+d))", "t=Math.max(15,t+d)"), "it can be set hotter than 25 degrees", r"25|26|limit|maximum|warm|hot|temperature",
         "B('Warmer').click();B('Warmer').click();return Q('#t').textContent==='25'"),
]

LOCKED = [
    Case("todo", "Make me a to-do list where I can add tasks, tick them off and delete them. It has to remember everything when I close the page.",
         page("To-do", '<h1>My tasks</h1><input id="i" placeholder="New task"> <button onclick="add()">Add</button><ul id="l"></ul>',
              "let t=JSON.parse(localStorage.getItem('tasks')||'[]');function save(){localStorage.setItem('tasks',JSON.stringify(t))}"
              "function add(){const i=document.getElementById('i');if(!i.value.trim())return;t.push({x:i.value.trim(),d:false});i.value='';save();draw()}"
              "function tick(k){t[k].d=!t[k].d;save();draw()}function del(k){t.splice(k,1);save();draw()}"
              "function draw(){document.getElementById('l').innerHTML=t.map((a,k)=>`<li><input type=\"checkbox\" ${a.d?'checked':''} onchange=\"tick(${k})\"> <span style=\"text-decoration:${a.d?'line-through':'none'}\">${a.x}</span> <button onclick=\"del(${k})\">Delete</button></li>`).join('')}draw();"),
         ("t.splice(k,1);save();draw()", "t.splice(k,1);draw()"), "a deleted task comes back after reloading", r"delet|remov|comes? back|reappear",
         "S('#i','milk');B('Add').click();S('#i','eggs');B('Add').click();B('Delete').click();return !T().includes('milk')", "return !T().includes('milk')&&T().includes('eggs')"),
    Case("tip", "I need a tip calculator. I enter the bill, the tip percent and how many people, and it tells me how much each person pays.",
         page("Tip calculator", '<h1>Split the bill</h1><p><label>Bill <input id="b" type="number"></label></p><p><label>Tip % <input id="t" type="number" value="10"></label></p><p><label>People <input id="p" type="number" value="1"></label></p><button onclick="c()">Calculate</button><h2 id="o"></h2>',
              "function c(){const g=i=>parseFloat(document.getElementById(i).value)||0;const people=Math.max(1,g('p'));const total=g('b')*(1+g('t')/100);document.getElementById('o').textContent='Each person pays '+(total/people).toFixed(2)}"),
         ("const total=g('b')*(1+g('t')/100)", "const total=g('b')+g('t')/100"), "the tip is hardly added at all", r"tip|amount|pays|total|calculat|expected",
         "S('#b','100');S('#t','20');S('#p','4');B('Calculate').click();return T().includes('30.00')"),
    Case("timer", "A countdown timer. I set the seconds, press start, I can pause it and continue, and reset it.",
         page("Timer", '<h1>Countdown</h1><input id="s" type="number" value="60" aria-label="Seconds"> <h2 id="d">60</h2><button onclick="start()">Start</button><button onclick="pause()">Pause</button><button onclick="reset()">Reset</button>',
              "let left=60,h=null;const d=document.getElementById('d'),s=document.getElementById('s');s.oninput=()=>{if(!h){left=+s.value;d.textContent=left}};"
              "function start(){if(h||left<=0)return;h=setInterval(()=>{left--;d.textContent=left;if(left<=0)pause()},500)}function pause(){clearInterval(h);h=null}function reset(){pause();left=+s.value;d.textContent=left}".replace(",500)", ",1000)")),
         ("function pause(){clearInterval(h);h=null}", "function pause(){h=null}"), "Pause doesn't stop the countdown", r"paus|stop|keeps",
         "B('Start').click();await Z(1200);B('Pause').click();const a=Q('#d').textContent;await Z(1500);return a!=='60'&&Q('#d').textContent===a"),
    Case("notes", "A notes app where I can write notes and search them. The search should find a note no matter if I use big or small letters.",
         page("Notes", '<h1>Notes</h1><textarea id="n" placeholder="Write a note"></textarea> <button onclick="add()">Save note</button><p><input id="q" placeholder="Search notes"></p><ul id="l"></ul>',
              "const N=['Buy Milk and bread'];const q=document.getElementById('q');function add(){const e=document.getElementById('n');if(e.value.trim()){N.push(e.value.trim());e.value='';draw()}}"
              "function draw(){const w=q.value.toLowerCase();document.getElementById('l').innerHTML=N.filter(x=>x.toLowerCase().includes(w)).map(x=>'<li>'+x+'</li>').join('')||'<li>No notes found</li>'}q.oninput=draw;draw();"),
         ("N.filter(x=>x.toLowerCase().includes(w))", "N.filter(x=>x.includes(w))"), "search misses notes with capital letters", r"search|capital|letter|case|find|found",
         "S('#q','milk');return Q('#l').innerText.includes('Milk')"),
    Case("cart", "An online shop page with three products. I can add them to the cart, remove them from the cart, and it shows the total price.",
         page("Shop", '<h1>Shop</h1><ul id="p"></ul><h2>Cart</h2><ul id="c"></ul><p>Total: $<b id="t">0</b></p>',
              "const P=[['Mug',8],['Lamp',25],['Pen',2]];let cart=[],total=0;function show(){document.getElementById('c').innerHTML=cart.map((i,k)=>`<li>${P[i][0]} $${P[i][1]} <button onclick=\"rem(${k})\">Remove</button></li>`).join('')||'<li>Empty</li>';document.getElementById('t').textContent=total}"
              "function add(i){cart.push(i);total+=P[i][1];show()}function rem(k){total-=P[cart[k]][1];cart.splice(k,1);show()}document.getElementById('p').innerHTML=P.map((a,i)=>`<li>${a[0]} $${a[1]} <button onclick=\"add(${i})\">Add to cart</button></li>`).join('');show();"),
         ("function rem(k){total-=P[cart[k]][1];cart.splice(k,1);show()}", "function rem(k){cart.splice(k,1);show()}"), "the total stays the same after removing", r"total|price",
         "const a=[...document.querySelectorAll('#p button')];a[0].click();a[1].click();B('Remove').click();return Q('#t').textContent==='25'"),
    Case("signup", "A sign up form with email and password. The password must have at least 8 characters, otherwise show an error.",
         page("Sign up", '<h1>Create account</h1><form id="f" novalidate><p><input id="e" type="email" placeholder="Email"></p><p><input id="p" type="password" placeholder="Password"></p><button>Sign up</button></form><p id="m"></p>',
              "document.getElementById('f').onsubmit=ev=>{ev.preventDefault();const e=document.getElementById('e').value,p=document.getElementById('p').value,m=document.getElementById('m');"
              "if(!/^\\S+@\\S+\\.\\S+$/.test(e)){m.textContent='Please enter a valid email';return}if(p.length<8){m.textContent='Password must have at least 8 characters';return}m.textContent='Account created. Welcome!'}"),
         ("if(p.length<8)", "if(p.length<1)"), "a short password is accepted", r"password|short|8|character",
         "S('#e','alice@example.com');S('#p','abc');B('Sign up').click();return !T().includes('Account created')"),
    Case("login", "A login page. The user is demo and the password is demo123. With the right password I see a welcome page, with a wrong one an error.",
         page("Login", '<div id="a"><h1>Log in</h1><p><input id="u" placeholder="User name"></p><p><input id="p" type="password" placeholder="Password"></p><button onclick="go()">Log in</button><p id="m"></p></div><div id="w" class="hidden"><h1>Welcome, demo!</h1><button onclick="location.reload()">Log out</button></div>',
              "function go(){const u=document.getElementById('u').value,p=document.getElementById('p').value;if(u==='demo'&&p==='demo123'){a.classList.add('hidden');w.classList.remove('hidden')}else{m.textContent='Wrong user name or password'}}const a=document.getElementById('a'),w=document.getElementById('w'),m=document.getElementById('m');"),
         ("if(u==='demo'&&p==='demo123')", "if(u==='demo'||p==='demo123')"), "a wrong password still gets in", r"wrong|password|incorrect|any",
         "S('#u','demo');S('#p','nope');B('Log in').click();return !T().includes('Welcome')"),
    Case("dark", "A page about my cat with a dark mode button. It should remember if I chose dark mode when I open the page again.",
         page("My cat", '<h1>My cat Pixel</h1><p>Pixel likes boxes and tuna.</p><button onclick="flip()">Dark mode</button>',
              "function set(d){document.body.classList.toggle('dark',d)}function flip(){const d=!document.body.classList.contains('dark');set(d);localStorage.setItem('dark',d?'1':'0')}set(localStorage.getItem('dark')==='1');",
              "body.dark{background:#15151a;color:#eee}"),
         ("set(localStorage.getItem('dark')==='1');", "set(localStorage.getItem('dark')===true);"), "dark mode is forgotten after reloading", r"remember|reload|again|persist|saved|stay|revert",
         "B('Dark mode').click();await Z(50);return document.body.classList.contains('dark')", "return document.body.classList.contains('dark')"),
    Case("quiz", "A quiz with three questions about space, one after the other, and at the end it shows how many I got right.",
         page("Space quiz", '<h1>Space quiz</h1><div id="q"></div>',
              "const Q=[['Which planet is the largest?',['Mars','Jupiter','Venus'],1],['What do we orbit?',['The Sun','The Moon','Mars'],0],['Which planet has famous rings?',['Mercury','Earth','Saturn'],2]];let i=0,score=0;const e=document.getElementById('q');"
              "function ans(k){if(k===Q[i][2])score++;i++;draw()}function draw(){e.innerHTML=i<Q.length?`<h3>${i+1}. ${Q[i][0]}</h3>`+Q[i][1].map((a,k)=>`<button onclick=\"ans(${k})\">${a}</button>`).join(''):`<h2>You got ${score} of ${Q.length} right</h2>`}draw();"),
         ("if(k===Q[i][2])score++;i++;draw()", "i++;if(i<Q.length&&k===Q[i-1][2])score++;draw()"), "the last answer never counts", r"score|right|count|2 of 3|result|correct",
         "B('Jupiter').click();B('The Sun').click();B('Saturn').click();return T().includes('3 of 3')"),
    Case("recipe", "A pancake recipe page where I choose the number of people and the ingredient amounts change.",
         page("Pancakes", '<h1>Pancakes</h1><label>People <input id="p" type="number" value="2" min="1"></label><ul id="l"></ul><p class="tip">Fry on medium heat for 2 minutes per side.</p>',
              "const I=[['Flour',100,'g'],['Milk',150,'ml'],['Eggs',1,'']];const p=document.getElementById('p');function draw(){const n=Math.max(1,+p.value||1);document.getElementById('l').innerHTML=I.map(x=>`<li class=\"ing\">${x[0]}: ${x[1]*n} ${x[2]}</li>`).join('')}p.oninput=draw;draw();",
              ".ing{color:#222}.tip{color:#555}"),
         (".ing{color:#222}", ".ing{color:#fff}"), "the ingredients are white on white, so nobody can see them", r"invisible|see|colou?r|visible|read|background|shown",
         "S('#p','4');return Q('#l').innerText.includes('400')&&getComputedStyle(Q('.ing')).color!=='rgb(255, 255, 255)'"),
    Case("expenses", "Track my expenses with a name, an amount and a category, let me filter by category, and show the sum of what is shown.",
         page("Expenses", '<h1>Expenses</h1><input id="n" placeholder="What"> <input id="a" type="number" placeholder="Amount"> <select id="c" aria-label="Category"><option>Food</option><option>Travel</option><option>Fun</option></select> <button onclick="add()">Add</button><p><label>Show <select id="f"><option>All</option><option>Food</option><option>Travel</option><option>Fun</option></select></label></p><ul id="l"></ul><p>Sum: <b id="s">0</b></p>',
              "const E=[];const g=i=>document.getElementById(i);function add(){const a=parseFloat(g('a').value);if(!g('n').value||isNaN(a))return;E.push({n:g('n').value,a,c:g('c').value});g('n').value=g('a').value='';draw()}"
              "function draw(){const v=E.filter(e=>g('f').value==='All'||e.c===g('f').value);g('l').innerHTML=v.map(e=>`<li>${e.n}: ${e.a} (${e.c})</li>`).join('');g('s').textContent=v.reduce((t,e)=>t+e.a,0)}g('f').onchange=draw;"),
         ("g('s').textContent=v.reduce(", "g('s').textContent=E.reduce("), "the sum ignores the filter", r"sum|total|filter",
         "S('#n','Pizza');S('#a','10');B('Add').click();S('#n','Bus');S('#a','5');S('#c','Travel');B('Add').click();S('#f','Travel');return Q('#s').textContent==='5'"),
    Case("contacts", "A contact list with a name and phone number, where I can add people and sort them by name with a button.",
         page("Contacts", '<h1>Contacts</h1><input id="n" placeholder="Name"> <input id="p" placeholder="Phone"> <button onclick="add()">Add</button> <button onclick="sortByName()">Sort by name</button><ul id="l"></ul>',
              "let C=[{name:'Zoe',phone:'555-0101'},{name:'Bob',phone:'555-0102'},{name:'Mia',phone:'555-0103'}];function draw(){document.getElementById('l').innerHTML=C.map(c=>`<li>${c.name}, ${c.phone}</li>`).join('')}"
              "function add(){const n=document.getElementById('n'),p=document.getElementById('p');if(!n.value)return;C.push({name:n.value,phone:p.value});n.value=p.value='';draw()}function sortByName(){C.sort((a,b)=>a.name.localeCompare(b.name));draw()}draw();"),
         ("a.name.localeCompare(b.name)", "a.Name.localeCompare(b.Name)"), "the Sort button crashes and does nothing", r"sort|order|crash|error",
         "try{B('Sort by name').click()}catch(e){}await Z(50);return Q('#l li').textContent.startsWith('Bob')"),
    Case("profile", "A profile page where I can change my display name and my bio, press save, and see it again next time.",
         page("Profile", '<h1>Your profile</h1><p><label>Display name <input id="n"></label></p><p><label>Bio <textarea id="b"></textarea></label></p><button onclick="save()">Save</button><p id="m"></p>',
              "const g=i=>document.getElementById(i);const P=JSON.parse(localStorage.getItem('profile')||'{}');g('n').value=P.name||'';g('b').value=P.bio||'';function save(){localStorage.setItem('profile',JSON.stringify({name:g('n').value,bio:g('b').value}));g('m').textContent='Saved!'}"),
         ("localStorage.setItem('profile',JSON.stringify({name:g('n').value,bio:g('b').value}));", "const profile={name:g('n').value,bio:g('b').value};"),
         "it says Saved! but saves nothing", r"sav|reload|next time|persist|again|lost|empty|gone",
         "S('#n','Alice');S('#b','Hi');B('Save').click();return T().includes('Saved!')", "return Q('#n').value==='Alice'"),
    Case("gallery", "A photo gallery with next and previous buttons. After the last picture it starts again from the first.",
         page("Gallery", '<h1>Holiday photos</h1><div id="v"></div><button onclick="go(-1)">Previous</button><button onclick="go(1)">Next</button><p id="k"></p>',
              "const G=[['Beach','#7ec8e3'],['Forest','#5a9e6f'],['City','#b0a8b9'],['Mountain','#c9ada7']];let i=0;function draw(){const g=G[i];document.getElementById('v').innerHTML=g?`<svg width=\"300\" height=\"180\" aria-label=\"${g[0]}\"><rect width=\"300\" height=\"180\" fill=\"${g[1]}\"/></svg><p>${g[0]}</p>`:'';document.getElementById('k').textContent=g?(i+1)+' / '+G.length:''}"
              "function go(d){i=(i+d+G.length)%G.length;draw()}draw();"),
         ("i=(i+d+G.length)%G.length;draw()", "i=Math.max(0,i+d);draw()"), "after the last picture there is nothing", r"last|first|empty|blank|disappear|nothing|start",
         "for(let k=0;k<4;k++)B('Next').click();return T().includes('Beach')"),
    Case("tabs", "A small website for my bakery with a menu: Home, Products and Contact. Each one shows its own page.",
         page("Bakery", '<nav><button onclick="show(\'home\')">Home</button><button onclick="show(\'products\')">Products</button><button onclick="show(\'contact\')">Contact</button></nav><section id="home"><h1>Golden Crust Bakery</h1><p>Fresh bread every morning.</p></section><section id="products" class="hidden"><h1>Products</h1><p>Rye bread, croissants, apple pie.</p></section><section id="contact" class="hidden"><h1>Contact</h1><p>Call us: 555-0199</p></section>',
              "function show(id){document.querySelectorAll('section').forEach(s=>s.classList.toggle('hidden',s.id!==id))}"),
         ("onclick=\"show('contact')\"", "onclick=\"show('contacts')\""), "Contact shows an empty page", r"contact|empty|blank",
         "B('Contact').click();return T().includes('555-0199')"),
    Case("poll", "A poll: which pet is best, cat, dog or fish. After voting show the percent for each, and one person can only vote once.",
         page("Poll", '<h1>Which pet is best?</h1><div id="o"></div><p id="m"></p>',
              "const V={Cat:3,Dog:4,Fish:1};let voted=false;function vote(k){if(voted){document.getElementById('m').textContent='You already voted';return}voted=true;V[k]++;draw()}"
              "function draw(){const t=V.Cat+V.Dog+V.Fish;document.getElementById('o').innerHTML=Object.keys(V).map(k=>`<p><button onclick=\"vote('${k}')\">${k}</button> ${voted?Math.round(V[k]/t*100)+'% ('+V[k]+' votes)':''}</p>`).join('')}draw();"),
         ("if(voted){document.getElementById('m').textContent='You already voted';return}", ""), "you can vote as often as you like", r"once|again|twice|multiple|second|more than|several",
         "B('Cat').click();B('Cat').click();return T().includes('4 votes')&&!T().includes('5 votes')"),
    Case("password", "A password generator. I choose the length and if it should have numbers, and it makes a random password.",
         page("Password generator", '<h1>Password generator</h1><p><label>Length <input id="n" type="number" value="12" min="4" max="40"></label></p><p><label><input id="d" type="checkbox" checked> Include numbers</label></p><button onclick="gen()">Generate</button><h2 id="o"></h2>',
              "function gen(){const L='abcdefghijkmnpqrstuvwxyz',D='23456789';const n=+document.getElementById('n').value,num=document.getElementById('d').checked;let s='';for(let i=0;i<n;i++)s+=(num&&i%4===3?D:L)[Math.floor(Math.random()*(num&&i%4===3?D:L).length)];document.getElementById('o').textContent=s}"),
         ("num=document.getElementById('d').checked", "num=true"), "numbers appear even when switched off", r"number|digit|includ",
         "Q('#d').click();B('Generate').click();const s=Q('#o').textContent;return s.length===12&&!/\\d/.test(s)"),
    Case("stock", "Keep track of the stock in my shop. Each product has plus and minus buttons, and it can never go below zero.",
         page("Stock", '<h1>Stock</h1><ul id="l"></ul>',
              "const S=[['Apples',2],['Bread',1],['Cheese',5]];function ch(i,d){S[i][1]=Math.max(0,S[i][1]+d);draw()}function draw(){document.getElementById('l').innerHTML=S.map((s,i)=>`<li>${s[0]}: ${s[1]} <button onclick=\"ch(${i},-1)\" aria-label=\"Less ${s[0]}\">-</button><button onclick=\"ch(${i},1)\" aria-label=\"More ${s[0]}\">+</button></li>`).join('')}draw();"),
         ("S[i][1]=Math.max(0,S[i][1]+d)", "S[i][1]=S[i][1]+d"), "stock goes below zero", r"zero|negative|below|-1",
         "const m=()=>document.querySelectorAll('#l button')[2];m().click();m().click();return !T().includes('-1')"),
    Case("board", "A board with three columns, To do, Doing and Done. Each card has a button that moves it to the next column.",
         page("Board", '<h1>Board</h1><div id="b" style="display:flex;gap:24px"></div>',
              "const N=['To do','Doing','Done'];const B=[['Write text','Pick photos'],['Design logo'],[]];function mv(c,k){const x=B[c].splice(k,1)[0];B[c+1].push(x);draw()}"
              "function draw(){document.getElementById('b').innerHTML=N.map((n,c)=>`<div><h3>${n}</h3>${B[c].map((x,k)=>`<p>${x} ${c<2?`<button onclick=\"mv(${c},${k})\">Move</button>`:''}</p>`).join('')||'<p>(empty)</p>'}</div>`).join('')}draw();"),
         ("const x=B[c].splice(k,1)[0]", "const x=B[c][k]"), "a moved card also stays in the old column", r"both|still|duplicat|cop(y|ies)|remain|stay|old|two",
         "document.querySelector('#b button').click();return T().split('Write text').length===2"),
    Case("tictactoe", "Tic tac toe for two players on one computer. It says who won.",
         page("Tic tac toe", '<h1>Tic tac toe</h1><div id="g" style="display:grid;grid-template-columns:repeat(3,64px);gap:4px"></div><p id="m">X to move</p><button onclick="start()">New game</button>',
              "let c,t,over;const W=[[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];function start(){c=Array(9).fill('');t='X';over=false;m('X to move');draw()}function m(s){document.getElementById('m').textContent=s}"
              "function play(i){if(over||c[i])return;c[i]=t;if(W.some(w=>w.every(k=>c[k]===t))){over=true;m(t+' won!')}else if(c.every(x=>x)){over=true;m('Draw')}else{t=t==='X'?'O':'X';m(t+' to move')}draw()}"
              "function draw(){document.getElementById('g').innerHTML=c.map((x,i)=>`<button style=\"height:64px;margin:0\" aria-label=\"Square ${i+1} ${x||'empty'}\" onclick=\"play(${i})\">${x||'&nbsp;'}</button>`).join('')}start();"),
         (",[0,4,8],[2,4,6]]", "]"), "a diagonal line doesn't count as a win", r"diagonal|win|won",
         "const g=i=>document.querySelectorAll('#g button')[i].click();[0,1,4,2,8].forEach(g);return T().includes('X won')"),
]


# A second sealed set, written while LOCKED was running, before anything was changed because of its results.
LOCKED2 = [
    Case("reading", "A reading list. I add book titles, mark them as read, and it shows how many I have read out of all of them.",
         page("Reading list", '<h1>Books</h1><input id="i" placeholder="Book title"> <button onclick="add()">Add book</button><ul id="l"></ul><p id="s"></p>',
              "const B=[];const g=x=>document.getElementById(x);function add(){const v=g('i').value.trim();if(!v)return;B.push({v,r:false});g('i').value='';draw()}function mark(k){B[k].r=!B[k].r;draw()}"
              "function draw(){g('l').innerHTML=B.map((b,k)=>`<li>${b.v} ${b.r?'(read)':''} <button onclick=\"mark(${k})\">${b.r?'Mark as unread':'Mark as read'}</button></li>`).join('');g('s').textContent=B.filter(b=>b.r).length+' of '+B.length+' read'}draw();"),
         ("B.filter(b=>b.r).length+' of '", "B.filter(b=>!b.r).length+' of '"), "it counts the unread books", r"count|read|of|0|1",
         "S('#i','Dune');B('Add book').click();S('#i','Emma');B('Add book').click();S('#i','Ulysses');B('Add book').click();B('Mark as read').click();return Q('#s').textContent==='1 of 3 read'"),
    Case("bmi", "A BMI calculator. I enter my height in centimeters and my weight in kilos and it shows my BMI.",
         page("BMI", '<h1>BMI calculator</h1><p><label>Height in cm <input id="h" type="number"></label></p><p><label>Weight in kg <input id="w" type="number"></label></p><button onclick="go()">Calculate BMI</button><h2 id="o"></h2>',
              "function go(){const h=+document.getElementById('h').value/100,w=+document.getElementById('w').value;document.getElementById('o').textContent=h&&w?'Your BMI is '+(w/(h*h)).toFixed(1):'Please enter both numbers'}"),
         ("(w/(h*h))", "(w/h)"), "the height isn't squared", r"bmi|2\d|wrong|calculat|should",
         "S('#h','200');S('#w','80');B('Calculate BMI').click();return T().includes('20.0')"),
    Case("menu", "A restaurant menu with a button that shows only the vegetarian dishes, and one that shows everything again.",
         page("Menu", '<h1>Menu</h1><button onclick="f=true;draw()">Only vegetarian</button><button onclick="f=false;draw()">Show everything</button><ul id="l"></ul>',
              "const M=[['Tomato soup',1],['Beef burger',0],['Cheese pizza',1],['Fish and chips',0]];let f=false;function draw(){document.getElementById('l').innerHTML=M.filter(m=>!f||m[1]).map(m=>`<li>${m[0]}${m[1]?' (vegetarian)':''}</li>`).join('')}draw();"),
         ("['Fish and chips',0]]", "['Fish and chips',2]]"), "fish counts as vegetarian", r"fish|vegetarian",
         "B('Only vegetarian').click();return !T().includes('Fish')&&T().includes('Tomato')"),
    Case("rps", "Rock paper scissors against the computer. I choose, it shows what the computer chose and who won, and it keeps the score.",
         page("Rock paper scissors", '<h1>Rock paper scissors</h1><button onclick="p(0)">Rock</button><button onclick="p(1)">Paper</button><button onclick="p(2)">Scissors</button><p id="r"></p><p id="s">You 0 : 0 Computer</p>',
              "const N=['Rock','Paper','Scissors'];let me=0,pc=0,n=0;function p(i){const c=[2,0,1,0,2,1][n++%6];const d=(i-c+3)%3;const w=d===0?'It is a draw':d===1?'You win':'The computer wins';if(d===1)me++;if(d===2)pc++;document.getElementById('r').textContent='You: '+N[i]+', computer: '+N[c]+'. '+w;document.getElementById('s').textContent='You '+me+' : '+pc+' Computer'}"),
         ("const w=d===0?'It is a draw':d===1?'You win':'The computer wins'", "const w=d===0?'It is a draw':d===2?'You win':'The computer wins'"), "the winner is announced the wrong way round", r"win|won|beat|rock|scissors|paper",
         "B('Rock').click();return T().includes('You win')"),
    Case("invoice", "An invoice page. I add lines with a description, a quantity and a price, and it shows the sum plus 20 percent tax.",
         page("Invoice", '<h1>Invoice</h1><input id="d" placeholder="Description"> <input id="q" type="number" placeholder="Quantity"> <input id="p" type="number" placeholder="Price"> <button onclick="add()">Add line</button><ul id="l"></ul><p>Sum: <b id="s">0.00</b></p><p>Tax 20%: <b id="t">0.00</b></p><p>To pay: <b id="a">0.00</b></p>',
              "const L=[];const g=x=>document.getElementById(x);function add(){const q=+g('q').value,p=+g('p').value;if(!g('d').value||!q||!p)return;L.push([g('d').value,q,p]);g('d').value=g('q').value=g('p').value='';const s=L.reduce((a,x)=>a+x[1]*x[2],0);g('l').innerHTML=L.map(x=>`<li>${x[0]}: ${x[1]} x ${x[2].toFixed(2)}</li>`).join('');g('s').textContent=s.toFixed(2);g('t').textContent=(s*0.2).toFixed(2);g('a').textContent=(s*1.2).toFixed(2)}"),
         ("a+x[1]*x[2]", "a+x[2]"), "the quantity is ignored", r"quantity|sum|total|pay|\d+\.00",
         "S('#d','Paint');S('#q','3');S('#p','10');B('Add line').click();return Q('#s').textContent==='30.00'"),
    Case("theme", "A settings page where I pick the text size small, medium or large, and the page remembers it when I open it again.",
         page("Settings", '<h1>Reading settings</h1><p>Text size: <b id="n"></b></p><button onclick="pick(\'small\')">Small</button><button onclick="pick(\'medium\')">Medium</button><button onclick="pick(\'large\')">Large</button><p>This is how your text will look.</p>',
              "const Z={small:'13px',medium:'17px',large:'24px'};function show(s){document.body.style.fontSize=Z[s];document.getElementById('n').textContent=s}function pick(s){localStorage.setItem('size',s);show(s)}show(localStorage.getItem('size')||'medium');"),
         ("localStorage.setItem('size',s);", "sessionStorage.setItem('size',s);"), "the size is forgotten when the page is opened again", r"remember|again|forgot|size|medium|large|small",
         "B('Large').click();return Q('#n').textContent==='large'", "return Q('#n').textContent==='large'"),
    Case("queue", "A waiting line for my shop. People take a number, and I press next to call the next number.",
         page("Queue", '<h1>Waiting line</h1><p>Now serving: <b id="c">nobody</b></p><p>Waiting: <span id="w">nobody</span></p><button onclick="take()">Take a number</button><button onclick="next()">Next</button>',
              "let last=0,Q=[];const g=x=>document.getElementById(x);function take(){Q.push(++last);draw()}function next(){if(!Q.length)return;g('c').textContent=Q.shift();draw()}function draw(){g('w').textContent=Q.join(', ')||'nobody'}"),
         ("g('c').textContent=Q.shift()", "g('c').textContent=Q.pop()"), "the last person is called first", r"1|first|order|next|number|last",
         "B('Take a number').click();B('Take a number').click();B('Next').click();return Q('#c').textContent==='1'"),
    Case("weather", "Show the weather for three cities. I choose the city from a list and see its temperature, and I can switch between Celsius and Fahrenheit.",
         page("Weather", '<h1>Weather</h1><select id="c" aria-label="City"><option>Oslo</option><option>Madrid</option><option>Cairo</option></select> <button onclick="f=!f;draw()">Switch units</button><h2 id="t"></h2>',
              "const W={Oslo:5,Madrid:20,Cairo:30};let f=false;const c=document.getElementById('c');function draw(){const t=W[c.value];document.getElementById('t').textContent=c.value+': '+(f?Math.round(t*9/5+32)+' °F':t+' °C')}c.onchange=draw;draw();"),
         ("t*9/5+32", "t*9/5"), "the Fahrenheit temperature is 32 degrees too low", r"fahrenheit|°f|32|41|68|86|temperature",
         "B('Switch units').click();return T().includes('41 °F')"),
    Case("team", "Split my players into two teams. I add names, and they go to team A and team B in turns.",
         page("Teams", '<h1>Teams</h1><input id="i" placeholder="Player name"> <button onclick="add()">Add player</button><h3>Team A</h3><p id="a">nobody</p><h3>Team B</h3><p id="b">nobody</p>',
              "const A=[],B2=[];let n=0;const g=x=>document.getElementById(x);function add(){const v=g('i').value.trim();if(!v)return;(n++%2?B2:A).push(v);g('i').value='';g('a').textContent=A.join(', ')||'nobody';g('b').textContent=B2.join(', ')||'nobody'}"),
         ("(n++%2?B2:A)", "(n++%3?B2:A)"), "team B gets two players for each one in team A", r"team|turn|a\b|b\b",
         "for(const x of ['Ann','Bob','Cid']){S('#i',x);B('Add player').click()}return Q('#a').textContent==='Ann, Cid'"),
    Case("countdown", "An event page with a register button. There are only 3 places, each registration takes one, and when it's full nobody else can register.",
         page("Workshop", '<h1>Pottery workshop</h1><p>Places left: <b id="n">3</b></p><input id="i" placeholder="Your name"> <button id="b" onclick="reg()">Register</button><p id="m"></p><ul id="l"></ul>',
              "let left=3;const g=x=>document.getElementById(x);function reg(){const v=g('i').value.trim();if(!v){g('m').textContent='Please enter your name';return}if(left<=0){g('m').textContent='Sorry, the workshop is full';return}left--;g('n').textContent=left;g('l').innerHTML+='<li>'+v.replace(/</g,'')+'</li>';g('m').textContent='See you there, '+v;g('i').value=''}"),
         ("if(left<=0){g('m').textContent='Sorry, the workshop is full';return}", ""), "people can register when it's full", r"full|places|left|-1|more|register",
         "for(const x of ['Ann','Bob','Cid','Dan']){S('#i',x);B('Register').click()}return T().includes('full')&&!T().includes('Dan')"),
]


def find(name):
    return next(c for c in PRACTICE + REHEARSAL + LOCKED + LOCKED2 if c.name == name)


def caught_for_the_right_reason(case, complaint):
    return bool(re.search(case.hint, complaint, re.I))
