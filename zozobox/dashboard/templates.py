"""Jinja2 templates, CSS and JS for the dashboard, kept in Python so they ship
with the package without package-data configuration. Autoescaping is on.
"""

from __future__ import annotations

from hashlib import sha256

CSS = r"""
:root{--bg:#fbfaf7;--fg:#222;--muted:#6b6b6b;--card:#fff;--line:#e4e1da;--accent:#2f6fdf;
--ok:#1e8a4c;--warn:#a46200;--bad:#c0392b;--chip:#f0eee8}
@media (prefers-color-scheme:dark){:root{--bg:#16171a;--fg:#e8e6e1;--muted:#a0a0a0;
--card:#202226;--line:#34363b;--accent:#7aa7ff;--ok:#4cc28a;--warn:#e0a040;--bad:#ff7a6b;
--chip:#2a2c31}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}
header{background:var(--card);border-bottom:1px solid var(--line);padding:8px 16px;
position:sticky;top:0;z-index:2}
header .brand{font-weight:700;margin-right:8px}
nav{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:center}
nav a{color:var(--fg);text-decoration:none;padding:4px 0}
nav a.on{color:var(--accent);font-weight:600}
nav form{margin:0 0 0 auto}
main{max-width:960px;margin:0 auto;padding:16px}
h1{font-size:1.4rem;margin:.2rem 0 1rem}h2{font-size:1.1rem;margin:1.2rem 0 .5rem;overflow-wrap:anywhere}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;
margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.grid .card{margin:0}
.muted{color:var(--muted)}.small{font-size:.875rem}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}
.chip{display:inline-block;background:var(--chip);border-radius:999px;padding:1px 8px;
font-size:.8rem;margin:0 4px 2px 0}
.chip.ok{background:transparent;border:1px solid var(--ok)}
.chip.warn{background:transparent;border:1px solid var(--warn)}
.chip.bad{background:transparent;border:1px solid var(--bad)}
.flash{border-left:4px solid var(--accent);padding:8px 12px;background:var(--card);margin:0 0 12px}
.flash.bad{border-color:var(--bad)}
table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
.scroll{overflow-x:auto}.scroll .chip{white-space:nowrap}
[hidden]{display:none!important}
button,.btn{font:inherit;border:1px solid var(--line);background:var(--chip);color:var(--fg);
border-radius:8px;padding:6px 12px;cursor:pointer;text-decoration:none;display:inline-block}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--card)}
button.danger{background:transparent;border-color:var(--bad);color:var(--bad)}
form.inline{display:inline}
label{display:block;margin:8px 0 2px;font-weight:600}
input,select,textarea{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;
background:var(--card);color:var(--fg);width:100%;max-width:360px}
::placeholder{color:var(--muted);opacity:1}
input[type=checkbox],input[type=radio]{width:auto}
/* iOS adds the padding to the width of its own date and time fields, so they overflow. */
input[type=date],input[type=time]{-webkit-appearance:none;appearance:none;min-width:0}
::-webkit-date-and-time-value{min-height:1.45em;text-align:left}
textarea{vertical-align:top}
.hint{color:var(--muted);font-size:.875rem;margin:4px 0 12px}
fieldset{border:0;border-top:1px solid var(--line);margin:0 0 8px;padding:8px 0 0;min-width:0}
legend{padding:0 8px 0 0;font-weight:600}
.row{display:flex;gap:8px;flex-wrap:wrap}.row>*{flex:1 1 120px;min-width:0}
audio{width:100%;max-width:360px;display:block;margin:4px 0}
img.preview{max-width:100%;width:240px;border:1px solid var(--line);background:#fff;display:block;
margin:4px 0}
.today{display:flex;gap:12px;padding:12px 0;border-top:1px solid var(--line)}
.today>:last-child{flex:1;min-width:0}
.today h3{font-size:1rem;margin:0 0 4px}.today h3 .chip{font-weight:400}.today p{margin:4px 0}
.today .pic{flex:0 0 112px}
.today .pic img{display:block;width:112px;height:150px;object-fit:contain;background:#fff;
border:1px solid var(--line)}
.settings .card h2{font-size:1.3rem;margin:2rem 0 .75rem;padding-top:1.25rem;border-top:2px solid var(--line)}
.settings .card h2:first-of-type{margin-top:0;padding-top:0;border:0}
#soundboard,#phone-line{scroll-margin-top:130px}
#phone-line .warn,.links{overflow-wrap:anywhere}.links button{min-height:44px}.links .text{user-select:all;
-webkit-user-select:all}
summary{cursor:pointer;padding:11px 0}
.bar{background:var(--chip);border-radius:6px;height:14px;overflow:hidden}
.bar>span{display:block;height:100%;background:var(--accent)}
.bar.over>span{background:var(--bad)}
.text{white-space:pre-wrap;max-height:16rem;overflow:auto;background:var(--chip);padding:8px;
border-radius:6px;font-size:.92rem}
dl{margin:0}dt{font-weight:600;margin-top:4px}dd{margin:0 0 4px}
.tabs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
.tabs a{padding:4px 10px;border-radius:999px;background:var(--chip);color:var(--fg);
text-decoration:none}.tabs a.on{background:var(--accent);color:#fff}
.login{max-width:380px;margin:10vh auto}
"""

JS = r"""
(function(){
  function fmt(s){if(s<=0)return "review window over";var m=Math.ceil(s/60),h=Math.floor(m/60);
    m=m%60;if(h&&!m)return h+" h left";return (h?h+" h ":"")+m+" min left";}
  function tick(){var els=document.querySelectorAll("[data-ends]");
    for(var i=0;i<els.length;i++){var e=els[i];var t=Date.parse(e.getAttribute("data-ends"));
      if(!isNaN(t))e.textContent=fmt((t-Date.now())/1000);}}
  tick();setInterval(tick,30000);
  document.addEventListener("submit",function(ev){var f=ev.target;
    var msg=f.getAttribute("data-confirm");
    if(f.id==="phone-line")msg=callerChanges(f);
    if(isSettings(f)&&[].some.call(document.forms,function(o){
      return o!==f&&isSettings(o)&&unsaved(o);}))
      msg=(msg?msg+"\n":"")+
        "Your other changes on this page aren't saved and will be lost. Continue?";
    if(msg&&!window.confirm(msg))ev.preventDefault();
    // A second click would make another link, and the first address would be lost.
    else if(f.classList.contains("link"))[].forEach.call(f.elements,function(e){
      if(e.type==="submit")e.disabled=true;});});
  // Must match _with_saved_ids and parse_phone_form in app.py, or the question says something the save does not do.
  function callerChanges(f){
    var rows=[].map.call(f.querySelectorAll("[name=caller_name]"),function(e){
      var box=e.closest("fieldset"),typed=box.querySelector("[name=caller_number]").value;
      var digits=typed.replace(/\D/g,"");
      return {name:e.value.normalize("NFC").trim().replace(/ {2,}/g," "),
        number:digits.length===10&&typed.indexOf("+")<0?"1"+digits:digits,
        hears:box.querySelector("[name=reply_contact]").checked,
        was:e.getAttribute("data-saved"),old:e.getAttribute("data-number"),
        who:e.getAttribute("data-who"),link:e.hasAttribute("data-link"),
        heard:e.hasAttribute("data-hears")};});
    var empty=!rows.some(function(r){return r.name||r.number;});
    if(!empty&&rows.some(function(r){return !r.name&&(r.number||r.hears);}))return "";
    var people=rows.filter(function(r){return r.was;});
    [function(r,p){return r===p;},
     function(r,p){return r.number===p.old&&(r.number||r.was);}
    ].forEach(function(rule){rows.forEach(function(r){
      var p=r.name&&!r.is&&people.find(function(p){return !p.now&&r.name===p.was&&rule(r,p);});
      if(p){r.is=p;p.now=r;}});});
    var asks=people.filter(function(p){return !p.now;}).map(function(p){
      return (p.name&&!p.is?"Change "+p.who+" to "+p.name+"? "+p.name+" starts with no messages. ":
        "Remove "+p.who+"? ")+p.who+"'s messages stop playing and stay in the archive under that name."+
        (p.link?" "+p.who+"'s private link stops working.":"");});
    var child=f.getAttribute("data-child"),heard=people.find(function(p){return p.heard;});
    var hears=empty?people[0]&&{name:"Grandma-La"}:rows.find(function(r){return r.hears;});
    if(heard&&hears===heard&&heard.is!==heard)
      asks.push("Nobody will hear "+child+"'s messages until you choose someone.");
    else if(hears&&(!heard||hears.is!==heard))
      asks.push(hears.name+" will hear "+child+"'s new messages. The ones for "+
        (heard&&!empty?heard.who:"anyone else")+
        " stop playing on the phone line for good, and stay in the archive.");
    return asks.join("\n");}
  function isSettings(f){return f.getAttribute("action").indexOf("/settings")===0;}
  // Compares with what the server sent, so it also sees what a button filled in.
  function unsaved(f){
    return f.hasAttribute("data-unsaved")||[].some.call(f.elements,function(e){
      if(e.type==="password")return false; // the browser may have filled it in
      if(e.options)return [].some.call(e.options,function(o){
        return o.selected!==o.defaultSelected;});
      return e.defaultValue!==undefined&&
        (e.value!==e.defaultValue||e.checked!==e.defaultChecked);});}
  var locate=document.getElementById("use-location");
  if(locate)locate.addEventListener("click",function(){
    var msg=document.getElementById("use-location-msg");
    function done(text){locate.disabled=false;msg.textContent=text;}
    function fail(){done("Couldn't get your location. You can type it in instead.");}
    locate.disabled=true;msg.textContent="";
    if(!navigator.geolocation){fail();return;}
    navigator.geolocation.getCurrentPosition(function(p){
      document.getElementById("lat").value=p.coords.latitude.toFixed(3);
      document.getElementById("lon").value=p.coords.longitude.toFixed(3);
      done(document.getElementById("ln").value.trim()?
        "Location filled in. Press Save to keep it.":"Now type the town's name.");
    },fail,{timeout:10000});
  });
  var share=document.getElementById("share-contact");
  if(share)share.addEventListener("click",function(ev){
    var card=share.getAttribute("data-card").replace(/\r?\n/g,"\r\n");
    var files=[new File([card],"contact.vcf",{type:"text/vcard"})];
    if(!navigator.canShare||!navigator.canShare({files:files}))return;
    ev.preventDefault();
    navigator.share({files:files}).catch(function(e){
      if(e.name!=="AbortError")window.location.href=share.href;});
  });
  if(share)document.addEventListener("visibilitychange",function(){
    if(document.visibilityState!=="visible")return;
    fetch(share.href).then(function(r){
      // Once the session has ended, this is the login page.
      if(r.ok&&!r.redirected)return r.text().then(function(t){share.setAttribute("data-card",t);});
    }).catch(function(){});
  });
  var address=document.getElementById("link-address");
  if(address){
    // Reloading the answer to the form would post it again and replace the link.
    history.replaceState(null,"","/settings");
    document.querySelector("#new-link h2").focus();
    var linkMsg=document.getElementById("link-msg");
    var send=document.getElementById("share-link");
    send.hidden=!navigator.share;
    send.addEventListener("click",function(){
      linkMsg.textContent="";
      navigator.share({url:address.textContent}).then(function(){linkMsg.textContent="Shared.";},
        function(e){if(e.name!=="AbortError")linkMsg.textContent="Couldn't share it. Use Copy instead.";});
    });
    document.getElementById("copy-link").addEventListener("click",function(){
      function fail(){
        window.getSelection().selectAllChildren(address);
        linkMsg.textContent="Couldn't copy it. The address is selected: copy it from there.";}
      linkMsg.textContent="";
      if(!navigator.clipboard){fail();return;}
      navigator.clipboard.writeText(address.textContent)
        .then(function(){linkMsg.textContent="Copied.";},fail);
    });
  }
  var add=document.getElementById("add-caller");
  if(add)add.addEventListener("click",function(){
    var row=document.getElementById("caller-row");
    var n=add.form.querySelectorAll("[name=caller_name]").length+1;
    add.parentNode.insertAdjacentHTML("beforebegin",row.innerHTML.replace(/__N__/g,n));
    add.hidden=n>=+row.getAttribute("data-max");
    document.getElementById("pn"+n).focus();
  });
  var suggest=document.getElementById("suggest-places");
  if(suggest)suggest.addEventListener("click",function(){
    var msg=document.getElementById("suggest-places-msg");
    var box=document.getElementById("places");
    function done(text){suggest.disabled=false;msg.textContent=text;}
    function fail(){done("Couldn't get ideas right now. Try again later.");}
    function full(){done("The list is full. Remove a line to add another.");}
    function lines(){return box.value.split("\n").map(function(l){return l.trim().toLowerCase();})
      .filter(Boolean);}
    if(lines().length>=8){full();return;}
    suggest.disabled=true;msg.textContent="Looking for ideas...";
    fetch("/settings/suggest-places",{method:"POST",body:new URLSearchParams({
      csrf_token:suggest.form.elements.csrf_token.value,
      town:document.getElementById("ln").value
    })}).then(function(r){
      if(r.redirected||r.status===403){
        done("Please reload the page and log in again. Copy anything you typed first.");return;}
      return r.json().then(show);
    }).catch(fail);
    function show(d){
      if(!d.places){if(d.error)done(d.error);else fail();return;}
      var have=lines();
      var add=d.places.filter(function(p){return have.indexOf(p.toLowerCase())<0;})
        .slice(0,Math.max(0,8-have.length));
      if(!add.length){if(have.length>=8)full();else done("No new ideas to add.");return;}
      box.value=(have.length?box.value.replace(/\n*$/,"\n"):"")+add.join("\n");
      done("Check the list, then press Save.");
    }
  });
})();
"""

def _static_url(name: str, body: str) -> str:
    """A quoted URL that changes with the file, because browsers keep it for a day."""
    return f'"/static/{name}?v={sha256(body.encode()).hexdigest()[:12]}"'


BASE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{% block title %}{{ title or "Button box" }}{% endblock %} · Button box</title>
<link rel="stylesheet" href=""" + _static_url("style.css", CSS) + r""">
<script src=""" + _static_url("app.js", JS) + r""" defer></script>
</head><body>
{% if authed %}
<header><nav>
<span class="brand">Button box</span>
{% for href, name in nav %}<a href="{{ href }}" class="{{ 'on' if active == href }}">{{ name }}{% if href == '/approvals' and nav_pending %} <span class="chip warn">{{ nav_pending }}</span>{% endif %}</a>{% endfor %}
<form method="post" action="/logout"><input type="hidden" name="csrf_token" value="{{ csrf }}"><button>Log out</button></form>
</nav></header>
{% endif %}
<main>
{% if flash %}<div class="flash {{ 'bad' if flash_bad }}">{{ flash }}</div>{% endif %}
{% block body %}{% endblock %}
</main></body></html>
"""

CSRF = '<input type="hidden" name="csrf_token" value="{{ csrf }}">'

MACROS = r"""
{% macro media(rel, label="") -%}
{% if rel %}{% set mk = rel|media_kind %}
{% if mk == 'audio' %}<audio controls preload="none" src="{{ rel|media_url }}"{% if label %} aria-label="{{ label }}"{% endif %}></audio>
{% elif mk == 'image' %}<a href="{{ rel|media_url }}"><img class="preview" loading="lazy" src="{{ rel|media_url }}" alt=""></a>
{% else %}<a href="{{ rel|media_url }}">{{ rel }}</a>{% endif %}
{% endif %}
{%- endmacro %}
{% macro content_status(item) -%}
<span class="chip {{ 'ok' if item.safety.value == 'passed' else ('bad' if item.safety.value == 'failed' else 'warn') }}">safety: {{ item.safety.value }}</span>
<span class="chip {{ 'ok' if item.approval.value in ('approved','auto') else ('bad' if item.approval.value == 'rejected' else 'warn') }}">{{ item.approval.value }}</span>
{% if item.withheld %}<span class="chip bad">withheld</span>{% endif %}
{% if item.superseded %}<span class="chip">superseded</span>{% endif %}
{% if item.served %}<span class="chip">served {{ item.served_day }}</span>{% endif %}
{% if item.completed_at %}<span class="chip ok">heard</span>{% endif %}
{%- endmacro %}
{% macro meta_list(meta) -%}
<dl>{% for k, v in meta.items() %}{% if v not in (None, '', [], {}) %}
<dt>{{ k }}</dt><dd>{% if v is string %}{% if v|length > 120 %}<div class="text">{{ v }}</div>{% else %}{{ v }}{% endif %}{% else %}<div class="text">{{ v|tojson_pretty }}</div>{% endif %}</dd>
{% endif %}{% endfor %}</dl>
{%- endmacro %}
{% macro caller_state(m) -%}
{% if m.state == 'plays' %}<span class="chip ok">plays on the red button</span>
{% elif m.state == 'no_sound' %}<span class="small bad">can't play: its sound file is missing</span>
{% elif m.state == 'replaced' %}<span class="small muted">replaced by a newer one from the same caller</span>
{% elif m.state == 'removed' %}<span class="small muted">from someone no longer on the list, so it doesn't play</span>
{% else %}<span class="chip bad">withheld</span>{% endif %}
{%- endmacro %}
{% macro sync_warning(sync, child_name) -%}
{% if sync.never %}<p class="warn">The sync client hasn't reported yet. Changes like withholding {{ child_name }}'s message reach the cloud only once it runs.</p>
{% elif sync.stale %}<p class="warn">No successful sync for a while: the cloud isn't getting updates (e.g. withheld messages) until it reconnects.</p>{% endif %}
{%- endmacro %}
{% macro rec_who(r, callers, child_name) -%}
{% if r.slot.value == 'child_user' %}{{ child_name }}{% if r.meta.to %} to {{ r.meta.to }}{% endif %}{% elif r.id in callers %}{{ callers[r.id].name }}{% else %}Caller{% endif %}
{%- endmacro %}
{% macro rec_status(r, callers={}) -%}
{% if r.status.value == 'held' %}<a class="chip warn" href="/approvals">waiting for approval</a>
{% elif r.id in callers %}{{ caller_state(callers[r.id]) }}
{% else %}<span class="chip {{ 'ok' if r.status.value == 'live' else ('bad' if r.status.value == 'withheld' else '') }}">{{ r.status.value }}</span>{% endif %}
{% if r.heard_at %}<span class="chip">heard {{ r.heard_at|local }}</span>{% endif %}
{% if r.published_at %}{% if r.status.value == 'live' %}<span class="chip ok">published {{ r.published_at|local }}</span>{% else %}<span class="chip">previously published {{ r.published_at|local }}</span>{% endif %}{% endif %}
{%- endmacro %}
"""

SETUP = r"""{% extends "base.html" %}{% block body %}
<div class="login card"><h1>Welcome</h1>
<p>Choose the parent password for this dashboard. You'll need it on every device.</p>
{% if error %}<div class="flash bad">{{ error }}</div>{% endif %}
<form method="post" action="/setup">""" + CSRF + r"""
<input type="hidden" name="setup_token" value="{{ setup_token or '' }}">
<label for="pw">Password</label><input id="pw" type="password" name="password" autocomplete="new-password" required minlength="8">
<label for="pw2">Repeat it</label><input id="pw2" type="password" name="confirm" autocomplete="new-password" required minlength="8">
<p><button class="primary">Set password</button></p></form></div>
{% endblock %}"""

SETUP_LOCKED = r"""{% extends "base.html" %}{% block body %}
<div class="login card"><h1>Welcome</h1>
<p>Setting the first parent password needs the setup link. On the box, run
<code>cat ~/.local/share/zozobox/dashboard-setup-token</code> as the service user
(or look in <code>journalctl -u app-zozobox -g setup</code>) and open
<code>/setup?token=&lt;token&gt;</code> on this address.</p></div>
{% endblock %}"""

LOGIN = r"""{% extends "base.html" %}{% block body %}
<div class="login card"><h1>Button box</h1>
{% if error %}<div class="flash bad">{{ error }}</div>{% endif %}
<form method="post" action="/login">""" + CSRF + r"""
<input type="hidden" name="next" value="{{ next }}">
<label for="pw">Parent password</label><input id="pw" type="password" name="password" autocomplete="current-password" required autofocus>
<p><button class="primary">Log in</button></p></form></div>
{% endblock %}"""

HOME = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Today{% if h.today %} · {{ h.today.strftime('%a %b %d') }}{% endif %}
{% if h.quiet %}<span class="chip">quiet hours</span>{% endif %}</h1>
{% if h.spend and h.spend.over %}<div class="flash bad">Monthly spend cap reached: new content is paused and {{ child_name }} gets cached and evergreen content.</div>{% endif %}
{% if h.pending_approvals %}<div class="flash">{{ h.pending_approvals }} item(s) waiting for <a href="/approvals">approval</a>.</div>{% endif %}
<section class="card"><h2>What {{ child_name }} gets today</h2>
{% if h.items is none %}<p class="warn">Unavailable.</p>
{% else %}<p class="small muted">Each press plays the next card in this order. A card prints once a day; after that a press only plays its words. The story has its own button.</p>
{% for t in h.items %}{% set story = t.kind == 'story' %}{% set verb = 'heard' if story else 'printed' %}<div class="today">
{% if t.item and not story %}<a class="pic" href="/card/{{ t.item.id }}.png"><img loading="lazy" width="112" height="150" src="/card/{{ t.item.id }}.png" alt="The {{ t.kind }} card, full size"></a>{% endif %}
{% set name = t.item and (t.item.meta.get('title') or t.item.meta.get('letter') or t.item.meta.get('summary')) %}
<div><h3>{{ t.kind|capitalize }}{{ ': ' ~ name if name }}
{% if t.done %} <span class="chip ok">{{ verb }} today</span>
{% elif t.item or t.kind == 'mood' %} <span class="chip">not {{ verb }} yet</span>{% endif %}
{% if t.next_up %} <span class="chip">next press</span>{% endif %}</h3>
{% if t.kind == 'mood' %}<p>Prints the feeling {{ child_name }} answers with.</p>
{% elif not t.item %}<p>Nothing is ready{{ ', so the box skips this card' if not story }}.{% if t.waiting %} <a href="/approvals">{{ t.waiting }} waiting for approval</a>.{% endif %}</p>{% endif %}
{% set says = t.says|join(' ') %}{% set whole = story and t.item %}
{% if says and not whole %}<p>Says: “{{ says }}”</p>{% endif %}
{% if t.audio %}<details><summary>{{ 'Read and listen' if story else 'Listen' }}</summary>{% if whole %}<div class="text">{{ says }}</div>{% endif %}{% for rel in t.audio %}{{ m.media(rel) }}{% endfor %}</details>{% endif %}
</div></div>{% endfor %}{% endif %}
</section>
<section class="card" id="soundboard"><h2>Soundboard</h2>
{% if sounds is none %}<p class="warn">Unavailable.</p>
{% elif not sounds %}<p class="muted">No sounds yet.</p>
{% else %}<p class="small muted">Each press plays one of these at random, then the animal's name if one is shown.</p>
<details><summary>Listen to all {{ sounds|length }}</summary><div class="grid">
{% for s in sounds %}<div><h3>{{ s.name }}</h3><audio controls preload="none" src="{{ s.clip|sound_url }}" aria-label="{{ s.name }}"></audio>
{% if s.says %}<p class="small">Then says: “{{ s.says[0] }}”</p><audio controls preload="none" src="{{ s.says[1]|sound_url }}" aria-label="{{ s.says[0] }}"></audio>{% endif %}</div>
{% endfor %}</div></details>{% endif %}
</section>
<div class="grid">
<div class="card"><h2>Box processes</h2>
{% if h.processes %}{% for name, state in h.processes.items() %}
<p>{{ name|capitalize }} <span class="chip {{ 'bad' if state.startswith(('disabled', 'retrying', 'paused')) }}">{{ state }}</span></p>
{% endfor %}<p class="small muted">Restarts since supervisor startup. Check the hardware separately.</p>
{% else %}<p class="warn">No recent supervisor report. Engine and sync status unknown.</p>{% endif %}
</div>
<div class="card"><h2>Messages</h2>
{% if h.sync and h.sync.phone_number %}<p>Number to call: <a href="tel:{{ h.sync.phone_number }}">{{ h.sync.phone_number|phone }}</a></p>
<form method="post" action="/phone-card">""" + CSRF + r"""{% if h.quiet %}<label class="small"><input type="checkbox" name="force" value="1"> print anyway</label>{% endif %}<button>Print a card with the number</button></form>
<p><a class="btn" id="share-contact" href="/contact.vcf" data-card="{{ h.sync.phone_number|contact_card(saved_name, last_name) }}">Share contact card</a></p>{% endif %}
{% if h.withholds is none %}<p class="warn">Withhold status unavailable.</p>
{% elif false in h.withholds.values() %}<p class="warn">Withholding pending. A reply may still play or publish until the cloud confirms.</p>{% endif %}
{% if h.caller_messages is none %}<p class="warn">Messages unavailable.</p>
{% else %}{% for msg in h.caller_messages %}<p>{{ msg.name }}: {% if msg.state == 'no_sound' %}{{ m.caller_state(msg) }}{% else %}{{ 'heard' if msg.rec.heard_at else 'new, not heard yet' }}{% endif %}</p>
{% else %}<p class="muted">No messages for {{ child_name }}.</p>{% endfor %}{% endif %}
<p>{{ Child_name }}: {% if h.child_review %}{% if h.child_review.in_review %}in review, <span data-ends="{{ h.child_review.ends_at.isoformat() }}">{{ h.child_review.remaining_s|remaining }}</span>{% if h.child_review.paused %} (paused for quiet hours){% endif %}{% elif h.child_review.published %}published{% if h.reply_name %} to {{ h.reply_name }}{% endif %}{% elif h.child_review.awaiting_publish %}{{ 'approved' if h.child_review.rec.approved else 'review over' }}, waiting for the cloud to publish{% else %}{{ h.child_review.rec.status.value }}{% endif %}{% else %}<span class="muted">no message</span>{% endif %}</p>
<a class="btn" href="/recordings">Recordings</a>
</div>
<div class="card"><h2>Spend this month</h2>
{% if h.spend %}<p>${{ '%.2f'|format(h.spend.month_to_date_usd) }} of ${{ '%.2f'|format(h.spend.cap_usd) }}</p>
<div class="bar {{ 'over' if h.spend.over }}"><span style="width:{{ (h.spend.fraction*100)|round|int }}%"></span></div>
{% for p, v in h.spend.by_provider.items() %}<span class="chip">{{ p }} ${{ '%.2f'|format(v) }}</span>{% endfor %}
{% else %}<p class="muted">Unavailable.</p>{% endif %}
</div>
<div class="card"><h2>Sync</h2>
{% if h.sync %}{% if not h.sync.never %}<p>{% if h.sync.online is sameas false %}<span class="chip bad">offline</span>{% elif h.sync.online %}<span class="chip ok">online</span>{% endif %}
Last good sync: {% if h.sync.last_ok_at %}{{ h.sync.last_ok_at|local }}{% else %}never{% endif %}{% if h.sync.last_run_at %} <span class="small muted">(last try {{ h.sync.last_run_at|local }})</span>{% endif %}</p>{% endif %}
{{ m.sync_warning(h.sync, child_name) }}
{% if h.sync.last_error %}<p class="warn small">{{ h.sync.last_error[:300] }}</p>{% endif %}
{% else %}<p class="muted">Sync status unavailable.</p>{% endif %}
{% if h.outbox %}<p>{{ h.outbox.pending }} waiting · {{ h.outbox.inflight }} uploading · {{ h.outbox.done }} done</p>
{% if h.outbox.failing %}<p class="warn">{{ h.outbox.failing }} retrying{% if h.outbox.last_error %}: {{ h.outbox.last_error[:200] }}{% endif %}</p>{% endif %}
{% if h.outbox.oldest_pending_at %}<p class="small muted">Oldest waiting since {{ h.outbox.oldest_pending_at|local }}</p>{% endif %}
{% else %}<p class="muted">Unavailable.</p>{% endif %}
</div>
<div class="card"><h2>Disk</h2>
{% if h.disk %}<p>Media {{ h.disk.media_bytes|size }} · DB {{ h.disk.db_bytes|size }}</p>
<p class="{{ 'bad' if h.disk.free_bytes < 1073741824 else '' }}">Free {{ h.disk.free_bytes|size }}</p>
{% else %}<p class="muted">Unavailable.</p>{% endif %}
</div>
</div>
<h2>Safety checks</h2>
<div class="card">{% if h.safety_events or h.safety_items %}
{% if h.safety_items %}<h3>Items that failed the check (never served)</h3>
<ul>{% for i in h.safety_items %}<li>{{ i.kind.value|capitalize }}: {{ i.meta.get('title') or i.meta.get('letter') or i.meta.get('summary') or i.id }} <span class="small muted">{{ i.created_at|local }}</span>{% if i.safety_note %}: {{ i.safety_note }}{% endif %}
 <a href="/archive/item/{{ i.id }}">view</a></li>{% endfor %}</ul>{% endif %}
{% if h.safety_events %}<h3>Failed attempts (last 14 days)</h3>
<ul>{% for e in h.safety_events %}<li>{{ e.ts|local }}: {{ e.payload.get('kind') }} failed at {{ e.payload.get('stage') }} (attempt {{ e.payload.get('attempt') }}){% if e.payload.get('reasons') %}: {{ e.payload.get('reasons')|join('; ') }}{% endif %}
{% if e.payload.get('item_id') %} <a href="/archive/item/{{ e.payload.get('item_id') }}">view</a>{% endif %}</li>{% endfor %}</ul>{% endif %}
{% else %}<p class="ok">No safety failures.</p>{% endif %}</div>
{% if h.errors %}<h2>Errors (last 24 h)</h2><div class="card"><ul>
{% for e in h.errors %}<li>{{ e.ts|local }}: {{ e.payload.get('kind') }} {{ e.payload.get('item') or '' }} {{ (e.payload.get('error') or '')[:200] }}</li>{% endfor %}</ul></div>{% endif %}
{% endblock %}"""

APPROVALS = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Approvals</h1>
{% if holds or some_callers %}<p>These wait for your OK: {% if some_callers %}messages from some callers{{ ', ' if holds }}{% endif %}{% for k in holds %}{{ hold_phrases[k] }}{{ ', ' if not loop.last }}{% endfor %}. <a href="/settings">Change in Settings</a></p>
{% elif holds is not none %}{% if items or held %}<p>New items don't wait for approval. The ones below still need your OK.</p>
{% elif held is not none %}<p>Nothing waits for approval right now. You can change that in <a href="/settings">Settings</a>.</p>{% endif %}{% endif %}
{% if held is none %}<p class="warn">Messages unavailable.</p>{% endif %}
{% if held and held|length > 1 %}<p class="muted">Only the newest approved message from each person plays.</p>{% endif %}
{% for rec, who in held or [] %}{% set what = 'message from ' ~ who ~ ', ' ~ rec.created_at|local %}<div class="card" id="message-{{ rec.id }}">
<h2>From {{ who }} <span class="small muted">{{ rec.created_at|local }}</span></h2>
{{ m.media(rec.media, 'Play the ' ~ what) }}
<div class="row" style="margin-top:8px">
<form class="inline" method="post" action="/recordings/{{ rec.id }}/approve">""" + CSRF + r"""<button class="primary" aria-label="Approve the {{ what }}">Approve</button></form>
<form class="inline" method="post" action="/recordings/{{ rec.id }}/reject">""" + CSRF + r"""<button class="danger" aria-label="Reject the {{ what }}">Reject</button></form>
</div></div>
{% endfor %}
{% for item in items %}<div class="card" id="item-{{ item.id }}">
<h2>{{ item.kind.value|capitalize }} <span class="small muted">{{ item.created_at|local }}{% if item.for_date %} · for {{ item.for_date }}{% endif %}</span></h2>
{{ m.content_status(item) }}
{% if item.safety_note %}<p class="warn small">{{ item.safety_note }}</p>{% endif %}
{{ m.meta_list(item.meta) }}
{% for key, rel in item.media.items() %}<div><span class="small muted">{{ key }}</span>{{ m.media(rel) }}</div>{% endfor %}
<div class="row" style="margin-top:8px">
<form class="inline" method="post" action="/approvals/{{ item.id }}/approve">""" + CSRF + r"""<button class="primary" {{ 'disabled' if item.safety.value == 'failed' }}>Approve</button></form>
<form class="inline" method="post" action="/approvals/{{ item.id }}/reject">""" + CSRF + r"""<button class="danger">Reject</button></form>
</div></div>
{% else %}{% if held == [] and (holds is none or holds or some_callers) %}<p class="muted">Nothing is waiting for approval.</p>{% endif %}{% endfor %}
{% endblock %}"""

ARCHIVE = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Archive</h1>
<div class="tabs">{% for k in kinds %}<a href="/archive?kind={{ k }}{% if day %}&day={{ day }}{% endif %}" class="{{ 'on' if k == kind }}">{{ k }}</a>{% endfor %}</div>
<form method="get" action="/archive" class="row"><input type="hidden" name="kind" value="{{ kind }}">
<div><label for="day">Day</label><input id="day" type="date" name="day" value="{{ day or '' }}"></div>
<div style="align-self:end"><button>Show</button> {% if day %}<a class="btn" href="/archive?kind={{ kind }}">All days</a>{% endif %}</div></form>
<p class="hint">Leave the day empty to see every day.</p>
{% if kind == 'soundboard' %}<p>This tab has only the computer-voice clips. Every sound the button plays is on <a href="/#soundboard">Home</a>.</p>{% endif %}
{% if kind in content_kinds %}
{% for item in items %}<div class="card"><b><a href="/archive/item/{{ item.id }}">{{ item.meta.get('title') or item.meta.get('letter') or (item.meta.get('key') and (item.meta.get('text') or item.meta.get('key'))) or item.meta.get('summary') or item.kind.value }}</a></b>
<span class="small muted">{{ item.created_at|local }}{% if item.for_date %} · for {{ item.for_date }}{% endif %}</span><br>{{ m.content_status(item) }}</div>
{% else %}<p class="muted">Nothing here.</p>{% endfor %}
{% elif kind == 'prints' %}
<div class="grid">{% for e in items %}<div class="card"><b>{{ e.payload.get('item') }}</b>{% if e.payload.get('reprint') %} <span class="chip">reprint</span>{% endif %}
<div class="small muted">{{ e.ts|local }}</div>{{ m.media(e.media) }}
{% if e.media %}<form method="post" action="/reprint/{{ e.id }}">""" + CSRF + r"""<button>Reprint</button></form>{% endif %}</div>
{% else %}<p class="muted">No prints.</p>{% endfor %}</div>
{% elif kind == 'recordings' %}
{% for r in items %}<div class="card"><b>{{ m.rec_who(r, callers, Child_name) }}</b> <span class="small muted">{{ r.created_at|local }}{% if r.duration_s %} · {{ r.duration_s|round(1) }} s{% endif %}</span>
{{ m.rec_status(r, callers) }}{{ m.media(r.media) }}
<details><summary class="small">Purge permanently…</summary>
<form method="post" action="/archive/purge">""" + CSRF + r"""<input type="hidden" name="target" value="recording"><input type="hidden" name="item_id" value="{{ r.id }}">
<label>Type PURGE to delete this recording from the box forever</label><input name="confirm" autocomplete="off"><p><button class="danger">Purge</button></p></form></details>
</div>{% else %}<p class="muted">No recordings.</p>{% endfor %}
{% elif kind == 'mood' %}
<div class="scroll"><table><tr><th>When</th><th>Label</th><th>Transcript</th><th>Audio</th></tr>
{% for e in items %}<tr><td>{{ e.ts|local }}</td><td>{{ e.payload.get('label') if e.type == 'mood' else 'pending' }}</td><td>{{ e.payload.get('transcript') or '' }}</td><td>{{ m.media(e.media) }}</td></tr>
{% else %}<tr><td colspan="4" class="muted">No mood entries.</td></tr>{% endfor %}</table></div>
{% endif %}
{% endblock %}"""

ITEM = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<p><a href="/archive?kind={{ item.kind.value }}">← {{ item.kind.value }}</a></p>
<h1>{{ item.kind.value|capitalize }} <span class="small muted">{{ item.created_at|local }}</span></h1>
<div class="card">{{ m.content_status(item) }}
{% if item.safety_note %}<p class="warn small">{{ item.safety_note }}</p>{% endif %}
{{ m.meta_list(item.meta) }}
{% for key, rel in item.media.items() %}<div><span class="small muted">{{ key }}</span>{{ m.media(rel) }}</div>{% endfor %}
{% if item.kind.value == 'soundboard' %}<form method="post" action="/approvals/{{ item.id }}/{{ 'reject' if item.servable else 'approve' }}">""" + CSRF + r"""<p><button class="{{ 'danger' if item.servable else 'primary' }}">{{ 'Reject' if item.servable else 'Approve' }}</button></p></form>{% endif %}
</div>
<div class="card"><h2>Purge permanently</h2>
<p class="small">Deletes this item and its files from the box. This can't be undone. (Withholding it instead keeps it in the archive.)</p>
<form method="post" action="/archive/purge">""" + CSRF + r"""<input type="hidden" name="target" value="content"><input type="hidden" name="item_id" value="{{ item.id }}">
<label for="confirm">Type PURGE to confirm</label><input id="confirm" name="confirm" autocomplete="off"><p><button class="danger">Purge</button></p></form></div>
{% endblock %}"""

RECORDINGS = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Recordings</h1>
<h2>{{ Child_name }}'s message{% if reply %} to {{ reply }}{% endif %}</h2>
{% if withholds is none %}<p class="warn">Withhold status unavailable.</p>
{% elif false in withholds.values() %}<p class="warn">Withholding pending. A reply may still play or publish. Refresh after sync to check confirmation.</p>{% endif %}
{% if child %}<div class="card">
<div class="small muted">Recorded {{ child.rec.created_at|local }}{% if child.rec.duration_s %} · {{ child.rec.duration_s|round(1) }} s{% endif %}</div>
{{ m.media(child.rec.media) }}
{% if child.in_review %}<p><b>In review{% if child.paused %} (paused for quiet hours){% endif %}:</b> <span data-ends="{{ child.ends_at.isoformat() }}">{{ child.remaining_s|remaining }}</span>. {% if reply %}{{ reply }} gets it{% else %}It is published{% endif %} around {{ child.ends_at|local }} unless the cloud receives your request to withhold it first. <span class="small muted">(The review clock stops during quiet hours.)</span></p>
{% elif child.published %}<p>Published{% if reply %} to {{ reply }}'s line{% endif %} {{ child.rec.published_at|local }}. Withholding removes it from the line once the cloud confirms.</p>
{% elif child.rec.approved %}<p>You approved it, so there is no review delay. The cloud hasn't reported publishing it yet (it publishes outside quiet hours, once the box has synced). You can still withhold it.</p>
{% else %}<p>The review window is over but the cloud hasn't reported publishing it yet (it publishes outside quiet hours, once the box has synced). You can still withhold it.</p>{% endif %}
<form method="post" action="/recordings/{{ child.rec.id }}/withhold" data-confirm="Request withholding? The message may still play or publish until the cloud confirms.">""" + CSRF + r"""<button class="danger">Withhold</button></form>
</div>{% else %}<p class="muted">No live message from {{ child_name }}.</p>{% endif %}
<div class="card">
{% if waiting %}<p>Asked at {{ asked.created_at|local('%H:%M') }}. Waiting for the box to start. Reload this page to check.</p>
{% elif asked %}{% set at = asked.created_at|local('%H:%M') %}
{% if asked.status.value == 'started' %}<p>The box started at {{ asked.finished_at|local('%H:%M') }}. If {{ child_name }} left a message, it's on this page.</p>
{% elif asked.status.value == 'pending' %}<p class="warn">The box didn't pick up the request from {{ at }}. You can ask again.</p>
{% elif asked.status.value == 'dropped_quiet' %}<p class="warn">The request from {{ at }} was dropped because of quiet hours.</p>
{% elif asked.status.value == 'dropped_no_contact' %}<p class="warn">The request from {{ at }} was dropped because nobody was chosen to hear {{ child_name }}'s messages.</p>
{% else %}<p class="warn">The box couldn't start the recording you asked for at {{ at }}. It may have been busy or restarted, or the parent buttons were held. You can ask again.</p>{% endif %}{% endif %}
{% if reply is none %}<p>Nobody is chosen to hear {{ child_name }}'s messages. <a href="/settings">Choose someone in Settings</a></p>
{% elif not waiting %}<form method="post" action="/recordings/request">""" + CSRF + r"""<button class="primary">Record a message{% if reply %} for {{ reply }}{% endif %}</button></form>
{% if reply %}<p class="hint">{{ Child_name }} can also start one by holding the red button for about 3 seconds.</p>{% endif %}
{% if quiet %}<p class="small muted">It's quiet hours, so the box won't record now.</p>{% endif %}{% endif %}
</div>
<h2>Messages for {{ child_name }}</h2>
{% if messages is none %}<p class="warn">Messages unavailable.</p>
{% else %}{% for msg in messages %}<div class="card"><b>{{ msg.name }}</b> <span class="small muted">Received {{ msg.rec.created_at|local }}</span><br>
{{ m.rec_status(msg.rec, {msg.rec.id: msg}) }}{{ m.media(msg.rec.media) }}
<form method="post" action="/recordings/{{ msg.rec.id }}/withhold" data-confirm="Remove this message from the box? {{ Child_name }} won't hear it.">""" + CSRF + r"""<button class="danger">Withhold</button></form>
</div>{% else %}<p class="muted">No messages for {{ child_name }}.</p>{% endfor %}{% endif %}
<h2>History</h2>
<div class="scroll"><table><tr><th>When</th><th>Who</th><th>Status</th><th>Listen</th><th></th></tr>
{% for r in history %}<tr><td>{{ r.created_at|local }}</td><td>{{ m.rec_who(r, callers, Child_name) }}</td><td>{{ m.rec_status(r, callers) }}
{% if r.slot.value == 'child_user' and not r.never_approved and (r.status.value == 'withheld' or (withholds and r.id in withholds)) %}
{% if withholds and r.id in withholds %}{% if withholds[r.id] %}<span class="chip ok">Cloud confirmed withholding</span>{% else %}<span class="chip bad">Withholding pending</span>{% endif %}
{% else %}<span class="chip">Cloud confirmation unavailable</span>{% endif %}{% endif %}</td><td>{{ m.media(r.media) }}</td>
<td>{% if r.status.value not in ('withheld', 'held') %}<form method="post" action="/recordings/{{ r.id }}/withhold" data-confirm="Withhold this recording?">""" + CSRF + r"""<button class="danger">Withhold</button></form>{% endif %}</td></tr>
{% else %}<tr><td colspan="5" class="muted">No recordings yet.</td></tr>{% endfor %}</table></div>
{% endblock %}"""

MOOD = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Mood log</h1>
<div class="card"><h2>Last {{ days }} days (first mood of each day)</h2>
{% for label, n, pct in summary %}<div class="row" style="align-items:center"><div style="flex:0 0 80px">{{ label }}</div>
<div class="bar" style="flex:1 1 auto"><span style="width:{{ pct }}%"></span></div><div style="flex:0 0 60px;text-align:right">{{ n }}</div></div>{% endfor %}
</div>
<div class="scroll"><table><tr><th>Day</th><th>Today's mood</th><th>All answers</th></tr>
{% for d in rows %}<tr><td>{{ d.day.strftime('%a %b %d') }}</td>
<td>{% if d.first %}<b>{{ d.first.payload.get('label') }}</b>{% if d.first_recognized and d.first_recognized.id != d.first.id %}<div class="small muted">first recognized: {{ d.first_recognized.payload.get('label') }}</div>{% endif %}{% else %}<span class="muted">—</span>{% endif %}</td>
<td>{% for e in d.entries %}<div><span class="small muted">{{ e.ts|local('%H:%M') }}</span> {{ e.payload.get('label') }} <span class="small muted">({{ e.payload.get('source') }})</span>
{% if e.payload.get('transcript') %}<div class="small">“{{ e.payload.get('transcript') }}”</div>{% endif %}{{ m.media(e.media) }}</div>{% endfor %}
{% for e in d.pending %}<div><span class="small muted">{{ e.ts|local('%H:%M') }}</span> <span class="chip warn">waiting for recognition</span>{{ m.media(e.media) }}</div>{% endfor %}</td></tr>
{% else %}<tr><td colspan="3" class="muted">No moods logged yet.</td></tr>{% endfor %}</table></div>
{% endblock %}"""

STATS = r"""{% extends "base.html" %}{% block body %}
<h1>Stats <span class="small muted">last {{ days }} days</span></h1>
<div class="scroll"><table><tr><th>Day</th>{% for c in cols %}<th>{{ c }}</th>{% endfor %}<th>quiet presses</th><th>story heard</th><th>prints</th><th>reprints</th></tr>
{% for r in rows %}<tr><td>{{ r.day.strftime('%a %b %d') }}</td>{% for c in cols %}<td>{{ r.presses[c] }}</td>{% endfor %}
<td>{{ r.quiet_presses }}</td><td>{{ '✓' if r.story_heard else '' }}</td><td>{{ r.prints }}</td><td>{{ r.reprints }}</td></tr>{% endfor %}
</table></div>
<p class="small muted">Presses count accepted presses per button role (ignored re-presses excluded).</p>
{% endblock %}"""

REPRINT = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<h1>Reprint</h1>
<p class="small muted">Reprints don't count toward the daily print limit.{% if quiet %} <b>It's quiet hours</b>: tick “print anyway” to print now.{% endif %}</p>
<form method="get" action="/reprint" class="row"><div><label for="day">Day</label><input id="day" type="date" name="day" value="{{ day or '' }}"></div>
<div style="align-self:end"><button>Show</button></div></form>
<p class="hint">Leave the day empty to see every day.</p>
<div class="grid">{% for e in items %}<div class="card"><b>{{ e.payload.get('item') }}</b>{% if e.payload.get('reprint') %} <span class="chip">reprint</span>{% endif %}
<div class="small muted">{{ e.ts|local }}</div>{{ m.media(e.media) }}
<form method="post" action="/reprint/{{ e.id }}">""" + CSRF + r"""{% if quiet %}<label class="small"><input type="checkbox" name="force" value="1"> print anyway</label>{% endif %}<button class="primary">Reprint</button></form></div>
{% else %}<p class="muted">No prints yet.</p>{% endfor %}</div>
{% endblock %}"""

SETTINGS = r"""{% extends "base.html" %}{% import "macros.html" as m %}{% block body %}
<div class="settings"><h1>Settings</h1>
{% if errors %}<div class="flash bad"><ul>{% for e in errors %}<li>{{ e }}</li>{% endfor %}</ul></div>{% endif %}
{% if made %}<section class="card links" id="new-link"><h2 tabindex="-1">Private link for {{ made.name }}</h2>
<p class="text" id="link-address">{{ made.address }}</p>
<p><button type="button" class="primary" id="share-link" aria-label="Share link for {{ made.name }}" hidden>Share link</button>
<button type="button" id="copy-link" aria-label="Copy link for {{ made.name }}">Copy</button></p>
<p class="small" id="link-msg" role="status"></p>
<p>It starts working within a minute or so while the box is online. This link is shown only now. You can send it again from the chat, or create a new one.{% if made.replaced %} The old link stops working within a minute or so while the box is online.{% endif %}</p>
</section>{% endif %}
<form method="post" action="/settings" class="card"{{ ' data-unsaved' if unsaved == 'settings' }}>""" + CSRF + r"""
<h2>Quiet hours</h2><div class="row">
<div><label for="qs">Start</label><input id="qs" type="time" name="quiet_start" value="{{ f.quiet_start }}" required></div>
<div><label for="qe">End</label><input id="qe" type="time" name="quiet_end" value="{{ f.quiet_end }}" required></div></div>
<label for="tz">Time zone</label><select id="tz" name="timezone">{% for z in zones %}<option {{ 'selected' if z == f.timezone }}>{{ z }}</option>{% endfor %}</select>
<label for="ds">Day starts at</label><input id="ds" type="time" name="day_start" value="{{ f.day_start }}" required>
<h2>Weather location</h2>
<label for="ln">Name</label><input id="ln" name="location_name" value="{{ f.location_name }}" maxlength="100">
<div class="row"><div><label for="lat">Latitude</label><input id="lat" name="location_lat" value="{{ f.location_lat }}" inputmode="decimal"></div>
<div><label for="lon">Longitude</label><input id="lon" name="location_lon" value="{{ f.location_lon }}" inputmode="decimal"></div></div>
<p><button type="button" id="use-location">Use my location</button> <span id="use-location-msg" role="status" class="small muted"></span></p>
<fieldset><legend>Temperatures on the weather card</legend>
{% for value, name in (('imperial', 'Imperial (°F)'), ('metric', 'Metric (°C)')) %}<label class="small"><input type="radio" name="units" value="{{ value }}"{{ ' checked' if f.units == value }}> {{ name }}</label>
{% endfor %}</fieldset>
<h2>{{ Child_name }}'s world</h2>
<label for="care">Caregivers</label><textarea id="care" name="caregivers" rows="4" aria-describedby="care-hint">
{{ f.caregivers }}</textarea><p class="hint" id="care-hint">One name per line.</p>
<label for="friends">Friends</label><textarea id="friends" name="friends" rows="4" aria-describedby="friends-hint">
{{ f.friends }}</textarea><p class="hint" id="friends-hint">For stories only. One first name per line.</p>
<label for="comfort">Comfort things</label><textarea id="comfort" name="comfort_things" rows="4" aria-describedby="comfort-hint">
{{ f.comfort_things }}</textarea><p class="hint" id="comfort-hint">One per line, as Name: what it is.</p>
<label for="places">Places</label><textarea id="places" name="places" rows="5" aria-describedby="places-hint">
{{ f.places }}</textarea><p class="hint" id="places-hint">One per line.</p>
<p><button type="button" id="suggest-places">Suggest places</button> <span id="suggest-places-msg" role="status" class="small muted"></span></p>
<p class="hint">Used now and then in stories and coloring pages. These lists are sent to Claude. What a story or coloring page uses from them is also sent to Microsoft (the voice and, through OpenRouter, the drawings), and kept in your cloud archive.</p>
<h2>Box</h2>
<label for="cn">Child's name</label><input id="cn" name="child_name" value="{{ f.child_name }}" maxlength="30" placeholder="First name or nickname" aria-describedby="cn-hint">
<p class="hint" id="cn-hint">Used in stories, on the phone line and here. Stories that are already made keep the old name. New recordings can take up to a day.</p>
<label for="cl">Child's last name</label><input id="cl" name="child_last_name" value="{{ f.child_last_name }}" maxlength="30" aria-describedby="cl-hint">
<p class="hint" id="cl-hint">Only for the contact card you share.</p>
<label for="rc">Recording cap (seconds)</label><input id="rc" type="number" name="rec_cap_s" min="1" max="300" step="1" value="{{ f.rec_cap_s }}" required aria-describedby="rc-hint">
<p class="hint" id="rc-hint">1 to 300.</p>
<label for="hv">Handset volume</label><input id="hv" type="number" name="handset_volume" min="0" max="1" step="0.05" value="{{ f.handset_volume }}" required aria-describedby="hv-hint">
<p class="hint" id="hv-hint">0 to 1, always under the hearing-safe ceiling.</p>
<label for="sv">Speaker volume</label><input id="sv" type="number" name="speaker_volume" min="0" max="1" step="0.05" value="{{ f.speaker_volume }}" required aria-describedby="sv-hint">
<p class="hint" id="sv-hint">0 to 1, always under its own ceiling. The knob on the amp is separate.</p>
<h2>Cloud</h2>
<label for="sc">Monthly spend cap (USD)</label><input id="sc" type="number" name="spend_cap_usd" min="0" step="0.5" value="{{ f.spend_cap_usd }}" required>
<h2>Parental controls</h2>
<input type="hidden" name="holds_shown" value="1">
<fieldset><legend>Wait for my OK</legend>
{% for kind, label in hold_labels.items() %}<label class="small"><input type="checkbox" name="hold_{{ kind }}" value="1"{{ ' checked' if f['hold_' ~ kind] }}> {{ label }}</label>
{% endfor %}</fieldset>
<p class="hint">Messages from callers: choose for each person under <a href="#phone-line">Phone line</a>.</p>
<p class="hint">A switch affects what arrives after you save. Anything already waiting stays on Approvals.</p>
<label for="rd">Review delay for {{ child_name }}'s outgoing messages (minutes)</label><input id="rd" type="number" name="review_delay_min" min="0" max="10080" step="1" value="{{ f.review_delay_min }}" required>
<p><button class="primary">Save settings</button></p></form>
<form method="post" action="/settings/phone-line" class="card" autocomplete="off" id="phone-line" data-child="{{ child_name }}"{{ ' data-unsaved' if unsaved == 'phone' }}>""" + CSRF + r"""
<input type="hidden" name="phone_line_seen" value="{{ phone.seen }}">
<h2>Phone line</h2>
{% if sync and sync.phone_number %}<p>Number to call: <a href="tel:{{ sync.phone_number }}">{{ sync.phone_number|phone }}</a></p>{% endif %}
{% if sync %}{{ m.sync_warning(sync, child_name) }}{% endif %}
{% if not saved %}<p class="warn">Once you save a list, only these numbers can call. Include Grandma-La.</p>
<p>Until then, Grandma-La can call from the number set up with the phone line, and she hears {{ child_name }}'s messages.</p>
{% else %}<p>Only these numbers can call.</p>{% endif %}
{% macro link_button(c, action, text) %}<button form="link-{{ c.id }}-{{ action }}"{{ ' class="danger"'|safe if action == 'off' }} aria-label="{{ text }} link for {{ link_names[c.id] }}">{{ text }} link</button>{% endmacro %}
{% macro caller_row(n, id="", name="", number="", hold="", per_day="") %}{% set c = saved.get(id) %}<fieldset><legend>Caller {{ n }}</legend>
<input type="hidden" name="caller_id" value="{{ id }}">
<div class="row"><div><label for="pn{{ n }}">Name</label><input id="pn{{ n }}" name="caller_name" value="{{ name }}" maxlength="30" autocomplete="off"{% if c %} data-saved="{{ c.name }}" data-who="{{ link_names[id] }}" data-number="{{ c.number|replace('+', '') }}"{{ ' data-link' if c.link }}{{ ' data-hears' if c.id == listener }}{% endif %}></div>
<div><label for="pp{{ n }}">Phone number</label><input id="pp{{ n }}" type="tel" name="caller_number" value="{{ number }}" autocomplete="off"></div></div>
<div class="row"><div><label for="ph{{ n }}">Their messages</label><select id="ph{{ n }}" name="caller_hold"><option value=""{{ ' selected' if hold != '1' }}>Play right away</option><option value="1"{{ ' selected' if hold == '1' }}>Wait for my OK</option></select></div>
<div><label for="pd{{ n }}">Messages per day</label><input id="pd{{ n }}" type="number" name="caller_per_day" value="{{ per_day }}" min="1" max="{{ max_per_day }}" placeholder="No limit"></div></div>
<label class="small"><input type="radio" name="reply_contact" value="{{ n }}"{{ ' checked' if phone.reply == n|string }}> Hears {{ child_name }}'s messages</label>
{% if sync and sync.message_page %}{% if c %}<p class="links">Private link: <span class="chip">{{ 'On' if c.link else 'None' }}</span><br>{% if c.link %}{{ link_button(c, "create", "Replace") }} {{ link_button(c, "off", "Turn off") }}{% else %}{{ link_button(c, "create", "Create") }}{% endif %}</p>
{% else %}<p class="hint">Save the list first to create a private link.</p>{% endif %}{% endif %}
{% if c and not c.number and not c.link %}<p class="warn">{{ link_names[id] }} has no phone number and no private link, so they can't leave a message.</p>{% endif %}</fieldset>
{% endmacro %}
{% for row in phone.rows %}{{ caller_row(loop.index, *row) }}{% endfor %}
{% if phone.rows|length < max_callers %}<template id="caller-row" data-max="{{ max_callers }}">{{ caller_row("__N__") }}</template>
<noscript>{{ caller_row(phone.rows|length + 1) }}</noscript>
<p><button type="button" id="add-caller">Add another caller</button></p>{% endif %}
<fieldset><label class="small"><input type="radio" name="reply_contact" value=""{{ ' checked' if phone.reply == '' }}> Nobody hears {{ child_name }}'s messages</label></fieldset>
<p class="hint">One caller can also hear {{ child_name }}'s messages. Choose who, or choose Nobody. Someone new hears only messages recorded for them.</p>
<p class="hint">You can add several people before you save. To remove someone, clear both the name and the number, then save. A new name counts as a new person. The old person's messages stop playing and stay in the archive under the old name.</p>
{% if sync and sync.message_page %}<p class="hint">A private link lets someone leave a message from their phone's browser, without calling and without a phone number here. Send it only to that person: anyone who has it can leave a message as them. The link of whoever hears {{ child_name }}'s messages also plays the latest one.</p>
{% else %}<p class="hint">Private links need an updated phone line. If you just updated it, wait a minute and reload this page.</p>{% endif %}
<p><button class="primary">Save phone line</button></p>
<p class="hint">Names and numbers go to your family's own Cloudflare account and to Twilio, the phone service. They are used to recognize callers, greet them by name and text whoever hears {{ child_name }}'s messages. Names also go to Microsoft, which makes the box's voice. Nothing from this list goes to Claude. Messages left with a private link go to the Cloudflare account, not to Twilio.</p>
<h2>Recent unknown callers</h2>
{% if unknown is none %}<p class="muted">Unavailable.</p>
{% elif unknown %}<p class="small muted">These calls were turned away in the last {{ unknown_days }} days. To let someone call, add their number to the list above.</p>
<div class="scroll"><table><tr><th>Number</th><th>Last call</th><th>Calls</th></tr>
{% for u in unknown %}<tr><td>{{ u.number or 'Hidden number' }}</td><td>{{ u.last_at|local }}</td><td>{{ u.count }}</td></tr>
{% endfor %}</table></div>
{% else %}<p class="muted">No unknown callers in the last {{ unknown_days }} days.</p>{% endif %}</form>
{% if sync and sync.message_page %}{% macro link_form(c, action, ask="") %}<form class="link" id="link-{{ c.id }}-{{ action }}" method="post" action="/settings/phone-line/{{ c.id }}/link"{% if ask %} data-confirm="{{ ask }}"{% endif %}>""" + CSRF + r"""
<input type="hidden" name="action" value="{{ action }}"><input type="hidden" name="shown" value="{{ 'on' if c.link }}"></form>
{% endmacro %}
{% for c in saved.values() %}{% set who = link_names[c.id] %}{% if c.link %}{{ link_form(c, "create", "Replace the link for " ~ who ~ "? The one they have stops working.") }}{{ link_form(c, "off", "Turn off the link for " ~ who ~ "? They can't leave messages with it any more.") }}
{% else %}{{ link_form(c, "create") }}{% endif %}{% endfor %}{% endif %}
<form method="post" action="/settings/password" class="card">""" + CSRF + r"""
<h2>Change password</h2>
<label for="cp">Current password</label><input id="cp" type="password" name="current" autocomplete="current-password" required>
<label for="np">New password</label><input id="np" type="password" name="password" autocomplete="new-password" required minlength="8">
<label for="np2">Repeat new password</label><input id="np2" type="password" name="confirm" autocomplete="new-password" required minlength="8">
<p><button>Change password</button></p><p class="hint">Other devices will be logged out.</p></form></div>
{% endblock %}"""

ERROR = r"""{% extends "base.html" %}{% block body %}
<h1>{{ heading }}</h1><p>{{ message }}</p><p><a href="/">Back to the dashboard</a></p>
{% endblock %}"""

TEMPLATES: dict[str, str] = {
    "base.html": BASE,
    "macros.html": MACROS,
    "setup.html": SETUP,
    "login.html": LOGIN,
    "home.html": HOME,
    "setup_locked.html": SETUP_LOCKED,
    "approvals.html": APPROVALS,
    "archive.html": ARCHIVE,
    "item.html": ITEM,
    "recordings.html": RECORDINGS,
    "mood.html": MOOD,
    "stats.html": STATS,
    "reprint.html": REPRINT,
    "settings.html": SETTINGS,
    "error.html": ERROR,
}
