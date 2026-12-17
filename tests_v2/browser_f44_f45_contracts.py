"""Behavioral component contracts with actual production ES modules/CSS.
An isolated loopback static server supplies no backend and never uses a database.
The real deployment has a separate authenticated E2E gate in qa/phase3d_real.py.
"""
from pathlib import Path
import argparse,json,threading,traceback,sys,re
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1];FRONT=ROOT/'frontend/v2'
sys.stdout.reconfigure(encoding='utf-8');sys.stderr.reconfigure(encoding='utf-8')
MUTANTS={
 'F44.1':('js/shells.mjs','["/administration/sessions", "clock", "Sessioni"','["/administration/wrong", "clock", "Sessioni"'),
 'F44.2':('js/administration-pages.mjs','listAdminUsers({...formData(),page,page_size:10})','listAdminUsers({...formData(),role_code:undefined,page,page_size:10})'),
 'F44.3':('js/administration-pages.mjs','shortDate(s.last_seen_at)','shortDate(s.created_at)'),
 'F44.4':('js/administration-pages.mjs','try{const result=await api.provisionStaffAccount(values);','try{success.hidden=false;const result=await api.provisionStaffAccount(values);'),
 'F44.5':('styles/administration.css','background:var(--salus-admin-primary);','background:#007b6e;'),
 'F44.6':('js/components.mjs','h("th", { scope: "col"','h("th", { scope: "row"'),
 'F45.1':('js/components.mjs','mountDialog(dialog); cancel.focus(); return dialog;','mountDialog(dialog); confirm.focus(); return dialog;'),
 'F45.2':('styles/base.css','text-size-adjust:100%','text-size-adjust:auto'),
 'F45.3':('styles/pages.css',None,None),
 'C021.1':('js/administration-pages.mjs',"error?.code==='REAUTHENTICATION_REQUIRED'","error?.code==='REAUTH_MUTANT'"),
 'C021.2':('js/mfa-pages.mjs','store.setSession(result.session);  // C02.1 first enrolment','/* mutant */  // C02.1 first enrolment'),
 'C021.3':('js/mfa-pages.mjs','error?.code === "REAUTHENTICATION_REQUIRED"','error?.code === "REAUTH_MUTANT"'),
 'C03.1':('styles/pages.css','.reception-date-control{position:relative;min-height:var(--control-height)}','.reception-date-control{position:relative}'),
 'C03.2':('styles/components.css','cursor:pointer;justify-self:stretch;text-align:left}','cursor:pointer}'),
 'C03.3':('js/components.mjs','if (dialog.open && !dialog.contains(document.activeElement)) dialog.querySelector(".alert")?.focus();','/* mutant: focus not restored */'),
 'C03.4':('styles/pages.css','.reception-dashboard__rail>:only-child{grid-column:1/-1}','.reception-dashboard__rail>:only-child{}'),
 'C03.6':('styles/pages.css','.reception-agenda-rail>:only-child{grid-column:1/-1}','.reception-agenda-rail>:only-child{}'),
 'C031.U3':('styles/premium.css','.reception-table--queue tbody tr{display:grid;','.reception-table--queue tbody tr{'),
 'C042.U3A':('styles/premium.css','gap:.35rem .75rem;align-items:start;padding:.75rem .85rem}','gap:.35rem .75rem;align-items:center;padding:.75rem .85rem}'),
 'C031.U4':('styles/premium.css','.reception-agenda-page .reception-table--agenda td{overflow-wrap:break-word}','.reception-agenda-page .reception-table--agenda td{overflow-wrap:anywhere}'),
 'C031.U6':('styles/premium.css','.reception-appointment-page .reception-appointment-summary-list > div{align-content:start}','.reception-appointment-page .reception-appointment-summary-list > div{}'),
 'C031.U9':('styles/premium.css','.reception-slot-row.is-selected .button.reception-slot-select{background:var(--salus-primary);','.reception-slot-row.is-selected .button.reception-slot-select{'),
 'C031.R1A':('js/workflow-pages.mjs','reasons: RECTIFICATION_REASONS, confirmLabel: "Rettifica check-in"','reasons: null, confirmLabel: "Rettifica check-in"'),
 'C031.R1A2':('js/workflow-pages.mjs','["Data di nascita", formatDate(patient.date_of_birth)], ["Orario"','["Orario"'),
 'C031.R1A3':('js/workflow-pages.mjs','const timelineEvents = administrativeTimeline(row);','const timelineEvents = administrativeTimeline(row)?.slice(0, 1);'),
 'C031.R1B':('js/reception-pages.mjs','{ withDate: scope === "backlog" }','{ withDate: false }'),
 'C031.R1C':('js/reception-pages.mjs','h("aside", { className: "stack" }, portalCard, consentCard, limit)','h("aside", { className: "stack" }, portalCard, limit)'),
 'C031.R2':('js/shells.mjs','{ state: "UNREAD", page: 1, page_size: 1 }, { background })','{ state: "UNREAD", page: 1, page_size: 1 })'),
 'C031.N1':('styles/pages.css','.reception-notification{display:grid;grid-template-columns:.7rem 2.8rem minmax(0,1fr) auto;gap:.7rem;','.reception-notification{display:grid;grid-template-columns:3rem minmax(0,1fr) auto;gap:.8rem;'),
 'C031.R4F':('js/reception-pages.mjs','const closureFailed = closureCount === null;','const closureFailed = false;'),
 'C03.5':('js/workflow-pages.mjs','if (dialog.open && !dialog.contains(document.activeElement)) form.querySelector(".alert")?.focus();','/* mutant: focus not restored */'),
}
HTML=b'<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/identity.css"></head><body><a class="skip-link" href="#main-content">Vai al contenuto</a><div id="app"></div><div id="overlay-root"></div></body></html>'
# C03.1 review cases: a controlled catalog API shared by the Reception page renders (no backend).
C031_STUB=r"""const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome'}).format(new Date());const wrap=items=>({payload:{items,links:{},total:items.length}});const api={listServices:async()=>wrap([{public_id:'svc1',name:'Visita dimostrativa'}]),listLocations:async()=>wrap([{public_id:'loc1',name:'Sede Uno'},{public_id:'loc2',name:'Sede Due'}]),listPractitioners:async()=>wrap([{public_id:'pr1',first_name:'Daria',last_name:'Dimostrativa'}]),listRooms:async()=>wrap([])};"""
def server(mutant):
 class Handler(SimpleHTTPRequestHandler):
  def __init__(self,*args,**kw):super().__init__(*args,directory=str(FRONT),**kw)
  # R01-BL-09: one connection per file exhausted the loopback ports of the machine (ERR_NO_BUFFER_SPACE); reuse them.
  protocol_version='HTTP/1.1'
  def log_message(self,*args):pass
  def do_GET(self):
   name=urlsplit(self.path).path.lstrip('/');body=None;mime='text/html'
   if name=='__contract__':body=HTML
   elif name=='__fixture__.mjs':body=(ROOT/'tests_v2/admin_contract_fixture.mjs').read_bytes();mime='text/javascript'
   elif mutant and name==MUTANTS[mutant][0]:
    text=(FRONT/name).read_text(encoding='utf8');_,old,new=MUTANTS[mutant]
    if old is None:text+='\n@media(max-width:47.99rem){.patient-mobile-privacy-note{display:none!important}}\n'
    else:
     assert old in text,('Mutation anchor absent',mutant,old);text=text.replace(old,new) if mutant=='F45.2' else text.replace(old,new,1)
    self.server.mutated=True;body=text.encode();mime='text/css' if name.endswith('.css') else 'text/javascript'
   if body is not None:
    self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
   return super().do_GET()
 http=ThreadingHTTPServer(('127.0.0.1',0),Handler);http.mutated=False;threading.Thread(target=http.serve_forever,daemon=True).start();return http
def mount(p,name):
 p.evaluate('(name)=>contract.mount(name)',name)
 expect(p.locator('main h1')).to_be_visible();expect(p.locator('.service-error')).to_have_count(0)
 if name=='users':expect(p.locator('.admin-user-table tbody tr')).to_have_count(10)
 if name=='detail':expect(p.locator('.admin-sessions-table tbody tr')).to_have_count(1)
 if name=='new':expect(p.locator('#staff-role option')).to_have_count(3)
def contained(p):assert p.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'Document reflow failed'
# C04.2 #72: Reception overview on the phone at controlled instants (Europe/Rome wall time). Rows start at 20:00, 21:00 and
# 22:00 Rome of the frozen day, built with the offset of that day (winter, summer and both DST change days).
U3_RENDER='''async()=>{const {staffShell}=await import('/js/shells.mjs');const {receptionToday}=await import('/js/reception-pages.mjs');const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome'}).format(new Date());const rome=(d,h)=>{const [y,mo,dd]=d.split('-').map(Number);const want=Date.UTC(y,mo-1,dd,h,0);let t=want;for(let k=0;k<3;k+=1){const q=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome',hourCycle:'h23',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).formatToParts(new Date(t)).map(x=>[x.type,x.value]));t+=want-Date.UTC(+q.year,+q.month-1,+q.day,+q.hour,+q.minute);}return new Date(t).toISOString();};const names=[['Maria Annunziata Bartolomea','Castellani-Montefiori'],['Alba','Esempio'],['Luca','Rossi']];const rows=names.map((n,i)=>({public_id:'a'+i,location_public_id:'loc1',practitioner_public_id:'pr1',service_public_id:'svc1',patient:{first_name:n[0],last_name:n[1],date_of_birth:'1984-03-12'},service_name:'Visita specialistica di controllo',status:'BOOKED',version:1,starts_at:rome(day,20+i),ends_at:new Date(Date.parse(rome(day,20+i))+1800000).toISOString()}));for(let i=0;i<120;i+=1)rows.push({...rows[1],public_id:'f'+i,status:'FULFILLED'});const wrap=items=>({payload:{items,links:{},total:items.length}});const api={listServices:async()=>wrap([{public_id:'svc1',name:'Visita'}]),listLocations:async()=>wrap([{public_id:'loc1',name:'Sede demo'}]),listPractitioners:async()=>wrap([{public_id:'pr1',first_name:'Medico',last_name:'Demo'}])};const session={active_role:{role_code:'RECEPTION'},principal:{email:'qa@demo.example.com'},workplace:{organization_name:'Organizzazione demo',location_name:null}};const store={hasCapability:()=>true};const content=receptionToday({reception:{todayAgenda:async()=>rows,closureCount:async()=>128},api,session,store});document.querySelector('#app').replaceChildren(staffShell({session,store,api:{},path:'/app/reception/today',logout:()=>{},content}));return rows.slice(0,3).map(r=>new Intl.DateTimeFormat('it-IT',{timeZone:'Europe/Rome',hour:'2-digit',minute:'2-digit'}).format(new Date(r.starts_at)));}'''
U3_MEASURE='''()=>{const top=e=>e.getBoundingClientRect().top+scrollY;const page=document.querySelector('.reception-dashboard');const head=page.querySelector('.page-header');const buttons=[...head.querySelectorAll('.cluster > .button')].map(b=>b.getBoundingClientRect());const queue=[...page.querySelectorAll('h2')].find(x=>/Da accogliere/.test(x.textContent));const rows=[...page.querySelectorAll('.reception-table tbody tr')].map(r=>Math.round(r.getBoundingClientRect().height));const small=[...page.querySelectorAll('*')].filter(e=>[...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())&&e.getClientRects().length&&parseFloat(getComputedStyle(e).fontSize)<11.99).map(e=>e.textContent.trim().slice(0,30)+' '+getComputedStyle(e).fontSize);const pair=[...page.querySelectorAll('.reception-table tbody tr')].map(r=>Math.abs(r.querySelector('td[data-label="Ora"]').getBoundingClientRect().top-r.querySelector('td[data-label="Stato"]').getBoundingClientRect().top)<6);const late=[...page.querySelectorAll('.reception-table tbody tr')].map(r=>r.classList.contains('reception-table__late')&&!!r.querySelector('.reception-late'));return {pair,late,queue:Math.round(top(queue)-top(head)),sameRow:buttons.length===2&&Math.abs(buttons[0].top-buttons[1].top)<1,buttonH:buttons.map(b=>Math.round(b.height)),metrics:Math.round(page.querySelector('.reception-metrics').getBoundingClientRect().height),rows,small}}'''
# (frozen instant, which of the three rows are overdue). 20:00 is overdue: started means starts_at <= now (reception-logic.mjs).
U3_INSTANTS=(
 ('2026-12-09T00:00:00+01:00',[False,False,False]),
 ('2026-12-09T19:59:00+01:00',[False,False,False]),
 ('2026-12-09T20:00:00+01:00',[True,False,False]),
 ('2026-12-09T20:01:00+01:00',[True,False,False]),
 ('2026-12-09T21:30:00+01:00',[True,True,False]),
 ('2026-12-09T23:59:00+01:00',[True,True,True]),
 ('2026-12-10T00:00:00+01:00',[False,False,False]),  # day change: the overview follows the new Rome day
 ('2026-07-15T21:30:00+02:00',[True,True,False]),  # summer time (CEST)
 ('2026-03-29T21:30:00+02:00',[True,True,False]),  # day of the change to summer time
 ('2026-10-25T20:30:00+01:00',[True,False,False]),  # day of the change to winter time
)
def _u3_at(p,instant,expected,sizes):
 p.clock.set_fixed_time(instant)
 times=p.evaluate(U3_RENDER)
 assert times==['20:00','21:00','22:00'],(instant,'rows are not at 20, 21 and 22 Rome',times)
 expect(p.locator('.reception-dashboard .reception-table tbody tr')).to_have_count(3)
 for w,hgt in sizes:
  p.set_viewport_size({'width':w,'height':hgt})
  m=p.evaluate(U3_MEASURE)
  # Before (rc12, 375 px): queue 614 px below the header top, metrics 288 px, rows 450 px, buttons stacked, 11.2-11.7 px text.
  assert m['late']==expected,(instant,w,'overdue rows differ from the frozen instant',m)
  assert m['sameRow'],(instant,w,'the two header actions are not side by side',m)
  assert m['queue']<=(440 if w==375 else 480),(instant,w,'the welcome queue starts too far down the overview',m)
  assert m['metrics']<=220,(instant,w,'the day counters are not compact',m)
  assert m['rows'] and max(m['rows'])<=300,(instant,w,'queue rows are too tall on the phone',m)
  assert not m['small'],(instant,w,'text below 12 px on the overview',m)
  assert m['pair'] and all(m['pair']),(instant,w,'time and status do not share the first line of each queue card',m)
  if w==375:assert max(m['buttonH'])<=48,(instant,w,'header actions wrap at 375 px',m)
  contained(p)
def _u3(p):
 for instant,expected in U3_INSTANTS:_u3_at(p,instant,expected,((375,667),(320,568)))
 # a browser set to another time zone still shows Rome times and the same overdue rows
 for zone in ('America/Los_Angeles','Asia/Tokyo'):
  other=p.context.browser.new_context(viewport={'width':375,'height':667},locale='it-IT',timezone_id=zone)
  try:
   q=other.new_page();q.set_default_timeout(4000);errors=[];q.on('pageerror',lambda e:errors.append(str(e)))
   q.goto(p.url);q.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}")
   _u3_at(q,'2026-12-09T21:30:00+01:00',[True,True,False],((375,667),))
   assert not errors,(zone,errors)
  finally:other.close()
def contrast(fg,bg):
 def luminance(rgb):
  values=[int(x)/255 for x in re.findall(r'\d+',rgb)[:3]];linear=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in values];return sum(x*w for x,w in zip(linear,[.2126,.7152,.0722]))
 low,high=sorted([luminance(fg),luminance(bg)]);return (high+.05)/(low+.05)
def case(p,key):
 if key=='F44.1':
  mount(p,'users');expect(p.locator('.app-header__administration-label')).to_have_text('Administration');expect(p.locator('.app-header__context')).to_contain_text('Contesto amministrativo')
  nav=p.get_by_role('navigation',name='Administration',exact=True)
  for label,href in [('Utenti','users'),('Ruoli','roles'),('Sessioni','sessions'),('Sicurezza','security')]:expect(nav.get_by_role('link',name=label,exact=True)).to_have_attribute('href','/administration/'+href)
  assert not nav.locator('a[href*="/app/"]').count();expect(p.get_by_text('Ambiente di produzione',exact=True)).to_have_count(0)
  # Negative capability state: no accidental privileged section disclosure.
  p.evaluate("async()=>{const {staffShell}=await import('/js/shells.mjs');const {h}=await import('/js/components.mjs');document.querySelector('#app').replaceChildren(staffShell({session:{active_role:{role_code:'SYSADMIN'},principal:{email:'qa@demo.example.com'}},store:{hasCapability:()=>false},api:{},path:'/administration',logout:()=>{},content:h('main',{},h('h1',{text:'No grants'}))}));}")
  expect(p.get_by_role('navigation',name='Administration',exact=True).get_by_role('link')).to_have_count(0)
 elif key=='F44.2':
  mount(p,'users');prev=p.get_by_role('button',name='Precedente',exact=True);nxt=p.get_by_role('button',name='Successiva',exact=True);expect(prev).to_be_disabled();nxt.click();expect(p.locator('.admin-user-table tbody tr')).to_have_count(2);expect(p.locator('tbody')).to_contain_text('Persona 11');expect(nxt).to_be_disabled();prev.click();expect(p.locator('.admin-user-table tbody tr')).to_have_count(10)
  p.get_by_role('combobox',name='Ruolo',exact=True).select_option('DOCTOR');expect(p.locator('tbody tr')).to_have_count(1);expect(p.locator('tbody')).to_contain_text('Persona 2');assert p.evaluate('contract.calls.at(-1).query')=={'role_code':'DOCTOR','page':1,'page_size':10}
  p.get_by_role('combobox',name='Stato',exact=True).select_option('SUSPENDED');expect(p.get_by_role('heading',name='Nessun account',exact=True)).to_be_visible();assert p.evaluate('contract.calls.at(-1).query.status')=='SUSPENDED'
  p.get_by_role('button',name='Azzera filtri',exact=True).click();expect(p.locator('tbody tr')).to_have_count(10);assert p.evaluate('contract.calls.at(-1).query')=={'page':1,'page_size':10}
  search=p.get_by_role('textbox',name='Cerca per nome o e-mail',exact=True);search.fill('Persona 1');search.press('Enter');expect(p.locator('tbody tr')).to_have_count(4);assert p.evaluate('contract.calls.at(-1).query.q')=='Persona 1'
  search.fill('inesistente');search.press('Enter');expect(p.get_by_role('heading',name='Nessun account',exact=True)).to_be_visible()
 elif key=='F44.3':
  mount(p,'detail');expect(p.locator('.admin-role-table tbody tr')).to_have_count(1);expect(p.locator('.admin-role-table')).to_contain_text('Reception');expect(p.locator('.admin-role-table')).to_contain_text('Sede demo');expect(p.get_by_role('link',name='Cambia assegnazione').first).to_have_attribute('href','/administration/users/u1/assignment')
  # C02 / F44.3: commit b88aa9d (2026-11-25) deliberately removed the placeholder columns "Dispositivo / Browser" and
  # "Ruolo attivo" (no API data behind them). The contract follows the shipped two-column table and keeps BOTH time
  # assertions (Europe/Rome rendering of last_seen_at 10:30Z and idle_expires_at 11:30Z); placeholders must stay absent.
  expect(p.locator('.admin-sessions-table thead th')).to_have_text(['Ultimo utilizzo','Scadenza'])
  cells=p.locator('.admin-sessions-table tbody tr td');expect(cells).to_have_count(2);expect(cells.nth(0)).to_have_text('8 nov 2026, 11:30');expect(cells.nth(1)).to_have_text('8 nov 2026, 12:30')
  expect(p.locator('.admin-sessions-table')).not_to_contain_text('Non disponibile dall’API');expect(p.locator('.admin-sessions-table')).not_to_contain_text('Non esposto dall’API')
  expect(p.get_by_role('button',name='Revoca tutte le sessioni',exact=True)).to_be_visible();assert not p.get_by_role('button',name='Revoca sessione',exact=True).count()
  p.evaluate('delete contract.users[0].assignment');mount(p,'detail');expect(p.locator('.admin-role-table')).to_contain_text('Non assegnato')
 elif key=='F44.4':
  mount(p,'new');submit=p.locator('.admin-submit');expect(p.locator('.admin-created')).to_be_hidden();submit.click();expect(p.locator('.error-summary')).to_be_visible();assert not p.evaluate('contract.calls')
  for id,value in [('staff-first-name','Gaia'),('staff-last-name','QA'),('staff-email','gaia.qa@demo.example.com'),('staff-code','QA001')]:p.locator('#'+id).fill(value)
  p.locator('#staff-role').select_option('DOCTOR');p.locator('#staff-organization').select_option('org1');p.locator('#staff-location').select_option('loc1');submit.click();expect(submit).to_be_disabled();expect(submit).to_have_attribute('aria-busy','true');expect(p.locator('.admin-created')).to_be_hidden()
  assert p.evaluate('contract.calls')==[{'method':'provision','values':{'first_name':'Gaia','last_name':'QA','email':'gaia.qa@demo.example.com','employee_code':'QA001','role_code':'DOCTOR','organization_public_id':'org1','location_public_id':'loc1'}}]
  p.locator('.admin-new-form').dispatch_event('submit');assert len(p.evaluate('contract.calls'))==1
  p.evaluate('contract.reject(500)');expect(p.locator('.admin-form-error')).to_contain_text('Creazione non completata');expect(p.locator('.admin-created')).to_be_hidden();expect(submit).to_be_enabled();submit.click();expect(p.locator('.admin-created')).to_be_hidden()
  p.evaluate('contract.reject(409)');expect(p.locator('.admin-form-error')).to_contain_text('Account già esistente');expect(p.locator('.admin-created')).to_be_hidden();expect(submit).to_be_enabled();submit.click();expect(p.locator('.admin-created')).to_be_hidden();p.evaluate('contract.resolve()');expect(p.locator('.admin-created')).to_be_visible();expect(p.get_by_role('link',name='Apri account',exact=True)).to_have_attribute('href','/administration/users/created-qa');expect(p.locator('.admin-submit')).to_be_disabled();assert len(p.evaluate('contract.calls'))==3
 elif key=='F44.5':
  mount(p,'users')
  for token,selector,prop,value in [('ink','h1','color','rgb(24, 40, 90)'),('muted','.page-intro','color','rgb(65, 80, 110)'),('primary','.admin-primary-link','backgroundColor','rgb(0, 96, 86)'),('soft','.admin-info-banner','backgroundColor','rgb(232, 245, 241)')]:
   original=p.locator(selector).evaluate('(e,prop)=>getComputedStyle(e)[prop]',prop)
   p.evaluate("({token,value})=>{document.documentElement.style.setProperty('--salus-admin-'+token,value)}",{'token':token,'value':value})
   actual=p.locator(selector).evaluate('(e,prop)=>getComputedStyle(e)[prop]',prop);assert actual==value and actual!=original,(token,original,actual,value)
   p.evaluate("token=>document.documentElement.style.removeProperty('--salus-admin-'+token)",token)
  for w,h in [(320,720),(390,844),(768,1024),(1440,900)]:p.set_viewport_size({'width':w,'height':h});contained(p)
  mount(p,'detail');colors=p.locator('.admin-profile small').evaluate("e=>[getComputedStyle(e).color,getComputedStyle(e.closest('.admin-card')).backgroundColor]");assert contrast(*colors)>=4.5,('Provisioned employee code text contrast',colors,contrast(*colors))
 elif key=='F44.6':
  mount(p,'users');expect(p.locator('th[scope=col]')).to_have_count(6);expect(p.locator('td[data-label]')).to_have_count(60)
  expect(p.get_by_role('textbox',name='Cerca per nome o e-mail',exact=True)).to_be_visible()
  for label in ['Stato','Ruolo']:expect(p.get_by_role('combobox',name=label,exact=True)).to_be_visible()
  expect(p.get_by_role('navigation',name='Paginazione utenti')).to_be_visible();expect(p.get_by_role('button',name='Precedente',exact=True)).to_be_disabled();expect(p.get_by_role('button',name='Successiva',exact=True)).to_be_enabled();expect(p.locator('[aria-current=page]').filter(has_text='1')).to_have_count(1)
  wrapper=p.locator('.table-wrap');wrapper.focus();expect(wrapper).to_be_focused();assert p.locator('table').evaluate('e=>e.tagName')=='TABLE'
 elif key=='F45.1':
  # C08: the reason is chosen before the confirmation opens; everything asserted on the dialog is unchanged.
  mount(p,'detail');p.get_by_label('Motivo della modifica').select_option('ADMIN_REQUEST');trigger=p.get_by_role('button',name='Sospendi account',exact=True);trigger.click();dialog=p.get_by_role('dialog');expect(dialog).to_be_visible();cancel=dialog.get_by_role('button',name='Indietro',exact=True);expect(cancel).to_be_focused()
  for _ in range(6):p.keyboard.press('Tab');assert p.evaluate('!!document.activeElement.closest("dialog")')
  p.keyboard.press('Shift+Tab');assert p.evaluate('!!document.activeElement.closest("dialog")');p.keyboard.press('Escape');expect(dialog).to_have_count(0);expect(trigger).to_be_focused();assert not p.evaluate('contract.calls')
  trigger.click();dialog=p.get_by_role('dialog');dialog.get_by_role('button',name='Indietro',exact=True).click();expect(trigger).to_be_focused();assert not p.evaluate('contract.calls')
  p.evaluate("async()=>{const {setBusy}=await import('/js/components.mjs');const b=document.querySelector('.admin-security button');window.contractBusy=b;setBusy(b,true);}");expect(p.locator('.admin-security button').first).to_have_attribute('aria-busy','true');p.evaluate("async()=>{const {setBusy}=await import('/js/components.mjs');setBusy(contractBusy,false);}");assert not p.evaluate('contractBusy.hasAttribute("aria-busy")')
 elif key=='F45.2':
  mount(p,'users');normal_color=p.locator('.field input').evaluate('e=>getComputedStyle(e).color');size=p.evaluate('getComputedStyle(document.documentElement).textSizeAdjust');assert size=='100%',('Text-size-adjust',size)
  p.emulate_media(reduced_motion='reduce');p.evaluate("()=>{const e=document.createElement('div');e.className='skeleton';e.id='motion-probe';document.querySelector('main').append(e)}");duration=p.locator('#motion-probe').evaluate('e=>parseFloat(getComputedStyle(e).animationDuration)');assert duration<=.001,duration
  p.emulate_media(forced_colors='active');assert p.evaluate('matchMedia("(forced-colors:active)").matches');selected=p.locator('.nav-link[aria-current=page]');assert selected.evaluate('e=>parseFloat(getComputedStyle(e).outlineWidth)')>=2,'Selected item requires a forced-colors non-background indicator'
  control=p.locator('.admin-user-table').locator('..');control.focus();expect(control).to_be_focused();assert control.evaluate('e=>parseFloat(getComputedStyle(e).outlineWidth)')>=2
  p.emulate_media(forced_colors='none',contrast='more')
  # CDP acknowledges preference changes before every paint has applied them.
  # Wait for the intended style state and read both properties atomically;
  # separate evaluations can straddle the forced-color transition.
  p.wait_for_function("expected=>{const s=getComputedStyle(document.querySelector('.field input'));return !matchMedia('(forced-colors:active)').matches&&matchMedia('(prefers-contrast:more)').matches&&s.color===expected&&s.borderColor===expected}",arg=normal_color)
  colors=p.locator('.field input').evaluate('e=>{const s=getComputedStyle(e);return [s.color,s.borderColor]}');assert colors==[normal_color,normal_color],'High contrast controls should preserve foreground and strengthen border'
  p.emulate_media(contrast='no-preference');p.set_viewport_size({'width':320,'height':720});contained(p)
 elif key=='F45.3':
  for role in ['PATIENT','RECEPTION','DOCTOR']:
   for w,h in [(320,720),(390,844),(768,1024)]:
    p.set_viewport_size({'width':w,'height':h});p.evaluate("async role=>{const {mountMobile}=await import('/__mobile__.mjs');await mountMobile(role)}",role);expect(p.locator('main')).to_be_visible();expect(p.locator('.service-error')).to_have_count(0)
    if role=='PATIENT':
     expect(p.get_by_role('link',name='Cerca e prenota una visita',exact=True)).to_be_visible()
     expect(p.get_by_role('heading',name='Nessun prossimo appuntamento',exact=True)).to_be_visible()
     expect(p.get_by_role('button',name='Apri notifiche',exact=True)).to_be_visible()
     nav=p.get_by_role('navigation',name='Portale Paziente');assert nav.get_by_role('link').count()==4
    elif role=='RECEPTION':
     expect(p.locator('a[href="/app/reception/book"]:visible').first).to_be_visible();expect(p.locator('#agenda-date')).to_be_attached();expect(p.locator('td[data-label="Stanza"]')).to_have_text('Stanza demo');expect(p.locator('.reception-table tbody')).to_contain_text('Alba QA')
    else:
     expect(p.locator('.doctor-safety')).to_contain_text('GAIA QA');expect(p.get_by_role('link',name='Crea referto',exact=True)).to_be_visible();assert p.locator('.doctor-tabs a').count()==4;expect(p.get_by_role('button',name='Completa accesso',exact=True)).to_be_visible()
    trigger=p.locator('.account-menu__button');trigger.click();popover=p.locator('.account-menu__popover');expect(popover).to_be_visible();expect(popover.locator('.account-menu__identity')).to_contain_text({'PATIENT':'Paziente','RECEPTION':'Reception','DOCTOR':'Medico'}[role]);assert not popover.locator('select').count();p.keyboard.press('Escape');expect(trigger).to_be_focused()
    if role=='RECEPTION':p.evaluate("async()=>{const {mountMobile}=await import('/__mobile__.mjs');await mountMobile('RECEPTION',{emptyAgenda:true})}");expect(p.get_by_role('heading',name='Nessun appuntamento',exact=True)).to_be_visible()
    contained(p)
 elif key=='C021.1':
  # C02.1 / C02-EXT-01: the assisted MFA reset needs the administrator's attestation of the out-of-band identity check,
  # and a stale administrator session (server: 403 REAUTHENTICATION_REQUIRED) leads to a focused "sign in again" action
  # that returns to this exact user page; the generic "not allowed" message must not hide it.
  uid='3f1c2a4e-8b7d-4c6a-9e5f-1a2b3c4d5e6f'
  p.evaluate("""async uid=>{const admin=await import('/js/administration-pages.mjs');const shells=await import('/js/shells.mjs');
   contract.users.push({...contract.users[0],public_id:uid,email:'reset.qa@demo.example.com',display_name:'Persona Reset'});
   const content=admin.administrationUserDetail({api:contract.api,id:uid,logout:()=>contract.calls.push({method:'logout'})});
   document.querySelector('#app').replaceChildren(shells.administrationShell({session:contract.session,store:{hasCapability:()=>true},api:contract.api,path:'/administration/users/'+uid,logout:()=>{},content}));}""",uid)
  panel=p.locator('.admin-mfa-reset');expect(panel).to_be_visible();trigger=panel.get_by_role('button',name='Reimposta secondo fattore',exact=True)
  box=panel.get_by_role('checkbox',name='Ho verificato l’identità della persona con un canale indipendente da questo account')
  # C02.1 browser QA: the generic administration control height must not stretch the native checkbox into a bar
  bb=box.bounding_box();assert bb and bb['height']<=24 and abs(bb['height']-bb['width'])<=4,('attestation checkbox stretched',bb)
  trigger.click();expect(p.locator('dialog[open]')).to_have_count(0);expect(box).to_be_focused();expect(box).to_have_attribute('aria-invalid','true')
  error=panel.locator('#admin-mfa-identity-error');expect(error).to_be_visible();assert 'admin-mfa-identity-error' in (box.get_attribute('aria-describedby') or '')
  assert not [c for c in p.evaluate('contract.calls') if c['method']=='mfaReset']
  box.check();expect(error).to_be_hidden();assert box.get_attribute('aria-invalid') is None
  p.get_by_role('combobox',name='Motivo',exact=True).select_option('FACTOR_COMPROMISED');p.evaluate("()=>{contract.mfaReset='reauth'}");trigger.click()
  dialog=p.get_by_role('dialog');expect(dialog).to_contain_text('Fattore compromesso');expect(dialog).to_contain_text('Verificata con un canale indipendente')
  dialog.get_by_role('button',name='Reimposta',exact=True).click();expect(p.locator('dialog[open]')).to_have_count(0)
  alert=panel.locator('.mfa-reauth');expect(alert).to_contain_text('ultimi 10 minuti');expect(alert).not_to_contain_text('non consentita')
  again=alert.get_by_role('button',name='Accedi di nuovo',exact=True);expect(again).to_be_focused()
  # C02.1 accessibility review (C021-A11Y-01): announced once, by the focus move; no live region nested in another,
  # and the focused action carries the message as its accessible description
  assert alert.get_attribute('role') is None and alert.locator('[role=alert],[role=status],[aria-live]').count()==0,'nested live region in the reauth notice'
  expect(again).to_have_accessible_description(re.compile('ultimi 10 minuti'))
  assert [c for c in p.evaluate('contract.calls') if c['method']=='mfaReset']==[{'method':'mfaReset','id':uid,'body':{'reasonCode':'FACTOR_COMPROMISED','identityVerified':True}}]
  again.click();assert p.evaluate("contract.calls.some(c=>c.method==='logout')")
  assert p.evaluate("[sessionStorage.getItem('salus.returnTo'),sessionStorage.getItem('salus.notice')]")==['/administration/users/'+uid,'reauthAdmin']
  p.evaluate("()=>{contract.mfaReset='ok'}");trigger.click();p.get_by_role('dialog').get_by_role('button',name='Reimposta',exact=True).click();expect(p.locator('dialog[open]')).to_have_count(0)
  expect(panel.locator('.mfa-reauth')).to_have_count(0);assert len([c for c in p.evaluate('contract.calls') if c['method']=='mfaReset'])==2
  # C02.1 browser QA (C021-UI-03): the page reloads after a successful reset and nothing visible changes, so the outcome
  # must be stated in a status message that receives the focus left by the closed dialog
  done=panel.get_by_role('status').filter(has_text='Secondo fattore reimpostato');expect(done).to_be_visible();expect(done).to_be_focused()
  # C02.1 accessibility review (C021-A11Y-02): the outline security actions keep readable text while hovered (WCAG 1.4.3)
  for name in ['Reimposta secondo fattore','Sospendi account','Disabilita account']:
   action=p.get_by_role('button',name=name,exact=True);action.hover()
   ratio=contrast(*action.evaluate('e=>{const s=getComputedStyle(e);return [s.color,s.backgroundColor]}'));assert ratio>=4.5,('hover contrast',name,round(ratio,2))
  # C02.1 independent review (R4): the one-shot success notice belongs to the page view that made the reset; when the
  # reload after a reset fails, a later visit to the same account must not announce a reset it did not make
  box.check();p.evaluate("()=>{contract.failGetAdminUser=true}");trigger.click();p.get_by_role('dialog').get_by_role('button',name='Reimposta',exact=True).click()
  expect(p.locator('dialog[open]')).to_have_count(0);expect(p.locator('.service-error')).to_be_visible();assert len([c for c in p.evaluate('contract.calls') if c['method']=='mfaReset'])==3
  p.evaluate("""async uid=>{const admin=await import('/js/administration-pages.mjs');const shells=await import('/js/shells.mjs');
   const content=admin.administrationUserDetail({api:contract.api,id:uid,logout:()=>contract.calls.push({method:'logout'})});
   document.querySelector('#app').replaceChildren(shells.administrationShell({session:contract.session,store:{hasCapability:()=>true},api:contract.api,path:'/administration/users/'+uid,logout:()=>{},content}));}""",uid)
  expect(panel).to_be_visible();expect(p.locator('#admin-mfa-reset-done')).to_have_count(0)
  for w,h in [(320,720),(390,844),(1440,900)]:p.set_viewport_size({'width':w,'height':h});contained(p)
 elif key=='C021.2':
  # C02.1 / C02-EXT-02: completing the first mandatory enrolment regenerates the session and CSRF tokens server-side.
  # The page must adopt the returned session at once, so nothing done while the one-time recovery codes are shown, or
  # after leaving them, carries the retired pending CSRF. Real modules and session store, controlled synthetic API.
  p.evaluate("""async()=>{const mfa=await import('/js/mfa-pages.mjs');const {createSessionStore}=await import('/js/session-store.mjs');
   const pending={mfa_state:'ENROLLMENT',mfa_methods:['TOTP'],account_context:'APP',csrf_token:'pending-csrf',active_role:{role_code:'DOCTOR'},capabilities:[]};
   const rotated={...pending,mfa_state:'SATISFIED',csrf_token:'rotated-csrf'};
   const store=createSessionStore();store.setSession(pending);window.mfaContract={store,navigations:[]};
   const api={totpEnroll:async()=>({factor_public_id:'f1',secret:'AAAAAAAAAAAAAAAA',qr_svg_data_uri:'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E'}),
     totpConfirm:async()=>({session:rotated,recovery_codes:['QA00-0000','QA00-0001']})};
   const page=mfa.mfaSetupPage({session:pending,api,store,navigate:(path)=>{mfaContract.navigations.push(path);},logout:()=>{},setLeaveGuard:()=>{}});
   document.querySelector('#app').replaceChildren(page.node);}""")
  p.locator('.mfa-method',has_text='App di autenticazione').click()
  p.locator('#mfa-totp-confirm').fill('123456');p.get_by_role('button',name='Conferma e attiva',exact=True).click()
  expect(p.locator('.mfa-recovery')).to_be_visible()
  assert p.evaluate('mfaContract.store.csrfToken()')=='rotated-csrf','codes shown while the store still holds the retired pending CSRF'
  assert p.evaluate('mfaContract.navigations')==[]
  p.locator('#mfa-recovery-ack').check();p.get_by_role('button',name='Entra in Salus',exact=True).click()
  assert len(p.evaluate('mfaContract.navigations'))==1 and p.evaluate('mfaContract.store.csrfToken()')=='rotated-csrf'
 elif key=='C021.3':
  # C02.1 accessibility review (C021-A11Y-01, account-security variant): a stale session (server: 403
  # REAUTHENTICATION_REQUIRED) on a sensitive action is announced once, as the description of the focused
  # "Accedi di nuovo" action that returns to this page. Real module and CSS, controlled synthetic API.
  p.evaluate("""async()=>{const mfa=await import('/js/mfa-pages.mjs');window.secContract={calls:[]};
   const api={listMfaFactors:async()=>({required:true,recovery_codes_remaining:8,webauthn_available:false,factors:[
      {public_id:'f1',kind:'TOTP',label:null,activated_at:'2026-12-01T09:00:00Z',last_used_at:null},
      {public_id:'f2',kind:'TOTP',label:'Telefono di riserva',activated_at:'2026-12-02T09:00:00Z',last_used_at:null}]}),
     regenerateRecoveryCodes:async()=>{secContract.calls.push('regenerate');throw Object.assign(Error('stale'),{status:403,code:'REAUTHENTICATION_REQUIRED'});}};
   document.querySelector('#app').replaceChildren(mfa.accountSecurityPage({api,store:{},logout:()=>secContract.calls.push('logout'),setLeaveGuard:()=>{}}));}""")
  regenerate=p.get_by_role('button',name='Genera nuovi codici',exact=True);expect(regenerate).to_be_enabled();regenerate.click()
  p.get_by_role('dialog').get_by_role('button',name='Genera',exact=True).click();expect(p.locator('dialog[open]')).to_have_count(0)
  notice=p.locator('.mfa-reauth');expect(notice).to_contain_text('ultimi 10 minuti')
  assert notice.get_attribute('role') is None and notice.locator('[role=alert],[role=status],[aria-live]').count()==0,'nested live region in the reauth notice'
  again=notice.get_by_role('button',name='Accedi di nuovo',exact=True);expect(again).to_have_accessible_description(re.compile('ultimi 10 minuti'));expect(again).to_be_focused()
  again.click();assert p.evaluate('secContract.calls')==['regenerate','logout']
  assert p.evaluate("[sessionStorage.getItem('salus.returnTo'),sessionStorage.getItem('salus.notice')]")==['/app/account/security','reauth']
  # C02.1 independent review (N3): in the enrolment panel a stale session is not a wrong code. When the enrolment
  # starts and when the code is confirmed, "Accedi di nuovo" takes the focus and the code field is not marked invalid.
  p.evaluate("""async()=>{const mfa=await import('/js/mfa-pages.mjs');secContract.enrolStale=true;
   const stale=()=>Object.assign(Error('stale'),{status:403,code:'REAUTHENTICATION_REQUIRED'});
   const api={listMfaFactors:async()=>({required:true,recovery_codes_remaining:8,webauthn_available:false,factors:[
      {public_id:'f1',kind:'TOTP',label:null,activated_at:'2026-12-01T09:00:00Z',last_used_at:null}]}),
     totpEnroll:async()=>{if(secContract.enrolStale)throw stale();return {factor_public_id:'f9',secret:'AAAAAAAAAAAAAAAA',qr_svg_data_uri:'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E'};},
     totpConfirm:async()=>{throw stale();}};
   document.querySelector('#app').replaceChildren(mfa.accountSecurityPage({api,store:{},logout:()=>secContract.calls.push('logout'),setLeaveGuard:()=>{}}));}""")
  p.get_by_role('button',name='Aggiungi app di autenticazione',exact=True).click()
  notice=p.locator('.mfa-panel .mfa-reauth');expect(notice).to_contain_text('ultimi 10 minuti')
  again=notice.get_by_role('button',name='Accedi di nuovo',exact=True);expect(again).to_be_focused();expect(again).to_have_accessible_description(re.compile('ultimi 10 minuti'))
  p.evaluate("()=>{secContract.enrolStale=false}");p.locator('.mfa-panel').get_by_role('button',name='Indietro',exact=True).click()
  p.get_by_role('button',name='Aggiungi app di autenticazione',exact=True).click()
  code=p.locator('#mfa-totp-confirm');expect(code).to_be_focused();code.fill('123456');p.get_by_role('button',name='Conferma e attiva',exact=True).click()
  notice=p.locator('.mfa-panel .mfa-reauth');expect(notice).to_contain_text('ultimi 10 minuti')
  expect(notice.get_by_role('button',name='Accedi di nuovo',exact=True)).to_be_focused();assert code.get_attribute('aria-invalid') is None,'stale session presented as a wrong code'
  for w,h in [(320,720),(390,844),(1440,900)]:p.set_viewport_size({'width':w,'height':h});contained(p)
 elif key=='C03.1':
  # C03 review R1 (real Chrome J32 on rc6, 1000 px: label 25 px tall, the invisible 44 px date input stuck out below it).
  # Same markup as receptionAgenda's toolbar (workflow-pages.mjs), real production CSS through identity.css.
  # Re-review RR9: built with the real h()/icon() helpers, with the calendar icon and the .reception-agenda-controls wrapper.
  p.evaluate('''async()=>{const {h}=await import('/js/components.mjs');const {icon}=await import('/js/icons.mjs');const main=h('main',{className:'page-main reception-page reception-agenda-page'});const input=h('input',{id:'c03-agenda-date',name:'date',type:'date',required:true,className:'reception-date-control__input',value:'2026-12-05','aria-label':'Seleziona la data dell’agenda'});const form=h('form',{className:'reception-agenda-toolbar'},h('button',{className:'icon-button reception-day-button',type:'button','aria-label':'Giorno precedente'},icon('arrow-left')),h('label',{className:'reception-date-control',for:'c03-agenda-date'},icon('calendar-days'),h('strong',{className:'reception-date-control__text',text:'Sabato 5 dicembre 2026'}),input),h('button',{className:'icon-button reception-day-button reception-next-day',type:'button','aria-label':'Giorno successivo'},icon('arrow-right')),h('button',{className:'button button--secondary button--compact reception-today-button',type:'button',text:'Oggi'}));main.append(h('div',{className:'reception-agenda-controls'},form));document.body.append(main);}''')
  # Re-review RR1 (real Chrome rc8, 1440 px): above 72rem the input was 1 px with pointer-events:none -> no picker, invisible focus.
  for w in (901,1000,1100,1152,1160,1440):
   p.set_viewport_size({'width':w,'height':700})
   m=p.evaluate('''()=>{const label=document.querySelector('.reception-agenda-page .reception-date-control');label.scrollIntoView({block:'center'});const l=label.getBoundingClientRect(),i=label.querySelector('input').getBoundingClientRect();const cx=(l.left+l.right)/2;const hit=document.elementFromPoint(cx,(l.top+l.bottom)/2),below=document.elementFromPoint(cx,l.bottom+6);const input=label.querySelector('input');input.focus();const ring=getComputedStyle(label).outlineStyle;input.blur();const b=getComputedStyle(label),bw=(s)=>parseFloat(b['border'+s+'Width'])||0;return {height:l.height,top:i.top-l.top-bw('Top'),bottom:l.bottom-i.bottom-bw('Bottom'),left:i.left-l.left-bw('Left'),right:l.right-i.right-bw('Right'),hit:hit&&hit.className,below:below&&below.className,ring:ring}}''')
   # Tablet band: 44 px control height; desktop keeps the 2.65rem toolbar height of the day buttons (above the 24 px target).
   assert m['height']>=(43.5 if w<=1152 else 42),(w,'date label below its control height',m)
   # Re-review RR8: offsets from the label's padding box (inside its border), 0.5 px, so a 1 px overflow of the input is caught.
   assert all(abs(m[k])<=0.5 for k in ('top','bottom','left','right')),(w,'date input not aligned with its label',m)
   assert m['ring']=='solid',(w,'keyboard focus on the date input is not shown on its label',m)
   assert m['hit']=='reception-date-control__input',(w,'label centre does not reach the date input',m)
   assert m['below']!='reception-date-control__input',(w,'invisible date input catches clicks below the label',m)
 elif key=='C03.2':
  # C03 FASE J J-UI-03 (real Chrome J36 on rc7): in the non-danger check-in dialog (.state-dialog text-align:center) the
  # identity tick label was centred over two lines, away from its checkbox.
  p.evaluate('''async()=>{const {confirmationDialog}=await import('/js/components.mjs');confirmationDialog({title:'Confermare il check-in?',message:'Confronta nome, cognome e data di nascita con un documento d’identità del paziente prima di confermare.',contextRows:[['Paziente','Paziente Sintetico · 1 gen 1980']],confirmLabel:'Registra check-in',acknowledgeLabel:'Ho verificato l’identità del paziente con un documento',onConfirm:async()=>{}});}''')
  dialog=p.locator('#overlay-root dialog[open]');expect(dialog).to_be_visible()
  for w,h in [(1440,900),(390,844),(320,720)]:
   p.set_viewport_size({'width':w,'height':h})
   m=p.evaluate('''()=>{const l=document.querySelector('#overlay-root dialog[open] .state-dialog__acknowledge');const box=l.querySelector('input').getBoundingClientRect();const range=document.createRange();range.selectNodeContents(l.querySelector('span'));const lines=[...range.getClientRects()].map(r=>Math.round(r.left-box.right));return {align:getComputedStyle(l).textAlign,lines}}''')
   assert m['align']=='left',(w,m)
   assert m['lines'] and all(0<=x<=16 for x in m['lines']),(w,'acknowledge text lines do not start next to the tick',m)
   contained(p)
  confirm=dialog.get_by_role('button',name='Registra check-in',exact=True);expect(confirm).to_be_disabled()
  dialog.get_by_label('Ho verificato l’identità del paziente con un documento').check();expect(confirm).to_be_enabled()
 elif key=='C03.3':
  # C03 accessibility review A1: setBusy disables the focused confirm button during the request; when the request
  # failed, focus stayed on <body> and a keyboard user had no focused control in the modal dialog.
  p.evaluate('''async()=>{const {confirmationDialog}=await import('/js/components.mjs');confirmationDialog({title:'Confermare il check-in?',message:'Confronta i dati con un documento.',confirmLabel:'Registra check-in',acknowledgeLabel:'Ho verificato l’identità del paziente con un documento',onConfirm:async()=>{await new Promise(r=>setTimeout(r,50));throw Object.assign(Error('conflict'),{status:409});},errorMessage:()=>'Check-in non registrato: lo stato della visita è cambiato.'});}''')
  dialog=p.locator('#overlay-root dialog[open]');expect(dialog).to_be_visible()
  dialog.get_by_label('Ho verificato l’identità del paziente con un documento').check()
  confirm=dialog.get_by_role('button',name='Registra check-in',exact=True);confirm.focus();p.keyboard.press('Enter')
  alert=dialog.get_by_role('alert');expect(alert).to_contain_text('lo stato della visita è cambiato');expect(confirm).to_be_enabled()
  m=p.evaluate('''()=>{const d=document.querySelector('#overlay-root dialog[open]');const a=document.activeElement;return {inside:!!d&&d.contains(a),tag:a&&a.tagName,cls:a&&a.className}}''')
  assert m['inside'],('focus left the dialog after a failed confirmation',m)
  assert 'alert' in (m['cls'] or ''),('the error is not the focused element',m)
 elif key=='C03.4':
  # C03 round-4 review S1 (real Chrome J50 on rc10, 1024 and 800 px): U1 removed the operator context card, so the overview
  # rail (two columns at <=72rem) held one card and left half of the row empty. Real receptionToday with an empty day.
  p.evaluate('''async()=>{const {receptionToday}=await import('/js/reception-pages.mjs');const node=receptionToday({reception:{todayAgenda:async()=>[],closureCount:async()=>0},api:{},session:{active_role:{role_code:'RECEPTION'},workplace:{organization_name:'Organizzazione demo',location_name:null}},store:{hasCapability:()=>true}});document.querySelector('#app').replaceChildren(node);}''')
  expect(p.get_by_role('heading',name='Azioni rapide',exact=True)).to_be_visible()
  for w in (800,1024,1152,1440):
   p.set_viewport_size({'width':w,'height':800})
   m=p.evaluate('''()=>{const rail=document.querySelector('.reception-dashboard__rail');const r=rail.getBoundingClientRect(),c=rail.firstElementChild.getBoundingClientRect();return {rail:Math.round(r.width),card:Math.round(c.width),cards:rail.children.length}}''')
   assert m['cards']==1 and abs(m['rail']-m['card'])<=1,(w,'the only rail card does not fill the rail',m)
  contained(p)
 elif key=='C03.5':
  # C03 round-4 review S2 (real Chrome J51 on rc10): reasonDialog (Reception cancel, no-show, reschedule, MB-03 closure)
  # disabled its focused confirm button during the request; after a 412 focus stayed on <body>, as in A1.
  p.evaluate('''async()=>{const {reasonDialog}=await import('/js/workflow-pages.mjs');reasonDialog({title:'Annullare l’appuntamento?',message:'L’orario tornerà disponibile per altre prenotazioni.',confirmLabel:'Annulla appuntamento',danger:true,onConfirm:async()=>{await new Promise(r=>setTimeout(r,50));throw Object.assign(Error('stale'),{status:412,code:'PRECONDITION_FAILED'});}});}''')
  dialog=p.locator('#overlay-root dialog[open]');expect(dialog).to_be_visible()
  dialog.get_by_label('Motivo').fill('QA_C03_S2')
  confirm=dialog.get_by_role('button',name='Annulla appuntamento',exact=True);confirm.focus();p.keyboard.press('Enter')
  alert=dialog.get_by_role('alert');expect(alert).to_be_visible();expect(confirm).to_be_enabled()
  m=p.evaluate('''()=>{const d=document.querySelector('#overlay-root dialog[open]');const a=document.activeElement;return {inside:!!d&&d.contains(a),tag:a&&a.tagName,cls:a&&a.className}}''')
  assert m['inside'],('focus left the reason dialog after a failed confirmation',m)
  assert 'alert' in (m['cls'] or ''),('the error is not the focused element',m)
 elif key=='C03.6':
  # C03 round-4b R4B-02 (real Chrome J53 on rc11, 1024 px): the agenda rail is two columns at <=72rem but holds only the
  # "In evidenza" card, which filled half of it. Real receptionAgenda with one absence, so the rail is shown.
  p.evaluate('''async day=>{const {receptionAgenda}=await import('/js/workflow-pages.mjs');const wrap=items=>({payload:{items,links:{},total:items.length}});const node=receptionAgenda({session:{active_role:{role_code:'RECEPTION'}},store:{hasCapability:()=>true},reception:{todayAgenda:async d=>[{public_id:'a1',location_public_id:'loc1',practitioner_public_id:'pr1',service_public_id:'svc1',patient:{first_name:'Alba',last_name:'QA',date_of_birth:'1984-03-12'},service_name:'Visita demo',status:'NO_SHOW',version:1,late:null,starts_at:d+'T09:00:00+01:00',ends_at:d+'T09:30:00+01:00'}]},api:{listServices:async()=>wrap([{public_id:'svc1',name:'Visita demo'}]),listLocations:async()=>wrap([{public_id:'loc1',name:'Sede demo'}]),listPractitioners:async()=>wrap([{public_id:'pr1',first_name:'Medico',last_name:'Demo'}])}});document.querySelector('#app').replaceChildren(node);}''','2026-12-05')
  expect(p.get_by_role('heading',name='In evidenza',exact=True)).to_be_visible()
  for w in (800,1024,1152):
   p.set_viewport_size({'width':w,'height':800})
   m=p.evaluate('''()=>{const rail=document.querySelector('.reception-agenda-rail');const r=rail.getBoundingClientRect(),c=rail.firstElementChild.getBoundingClientRect();return {rail:Math.round(r.width),card:Math.round(c.width),cards:rail.children.length,display:getComputedStyle(rail).display}}''')
   assert m['display']!='none' and m['cards']==1 and abs(m['rail']-m['card'])<=1,(w,'the agenda highlight card does not fill its rail',m)
  contained(p)
 elif key in ('C031.U3','C042.U3A'):
  # C03.1 U3 (real Chrome on rc12, 375 px): header 270 px (stacked buttons), counters 288 px, queue heading at 696 px of the
  # page and each queue row about 450 px tall. Real staffShell + receptionToday, long name, three-digit counters.
  # C04.2 #72 (L03): the contract ran on the real clock with rows at a fixed +01:00 offset, so it passed or failed with the
  # time of day (overdue rows from 20:00 Rome) and the season. Now the page clock is frozen at controlled instants, the rows
  # are built from Rome wall time with the right offset, and each instant asserts which rows are overdue. C042.U3A serves the
  # reintroduced defect (centred first-row cells) and must fail.
  _u3(p)
 elif key=='C031.U4':
  # C03.1 U4 (real Chrome on rc12, 1024 px with the sidebar): table 682 px, Paziente 128 px, words broken mid-word
  # ("dimostrativ|a", "Pren|otata", "Ambulato|rio"). Real staffShell + receptionAgenda; priority columns Ora, Paziente,
  # Prestazione, Stato, Azioni; the room stays readable when its column folds.
  p.evaluate('''async()=>{const {staffShell}=await import('/js/shells.mjs');const {receptionAgenda}=await import('/js/workflow-pages.mjs');const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/Rome'}).format(new Date());const people=[['Maria Annunziata Bartolomea','Castellani-Montefiori','CHECKED_IN'],['Alba','Esempio','BOOKED'],['Giovanni Battista','De Santis','CANCELLED'],['Luca','Rossi','BOOKED']];const rows=people.map((n,i)=>({public_id:'a'+i,location_public_id:'loc1',practitioner_public_id:'pr1',service_public_id:'svc1',room_name:'Ambulatorio Cardiologia '+(i+1),patient:{first_name:n[0],last_name:n[1],date_of_birth:'1984-03-12'},service_name:'Visita dimostrativa specialistica',status:n[2],version:1,late:null,starts_at:day+'T2'+i+':00:00+01:00',ends_at:day+'T2'+i+':30:00+01:00'}));const wrap=items=>({payload:{items,links:{},total:items.length}});const api={listServices:async()=>wrap([{public_id:'svc1',name:'Visita dimostrativa specialistica'}]),listLocations:async()=>wrap([{public_id:'loc1',name:'Sede demo'}]),listPractitioners:async()=>wrap([{public_id:'pr1',first_name:'Daria',last_name:'Dimostrativa',registration_scheme:'DEMO'}])};const session={active_role:{role_code:'RECEPTION'},principal:{email:'qa@demo.example.com'},workplace:{organization_name:'Organizzazione demo',location_name:null}};const store={hasCapability:()=>true};const content=receptionAgenda({session,store,reception:{todayAgenda:async()=>rows},api});document.querySelector('#app').replaceChildren(staffShell({session,store,api:{},path:'/app/reception/agenda',logout:()=>{},content}));}''')
  expect(p.locator('.reception-table--agenda tbody tr')).to_have_count(4)
  for w in (1024,1100,1160,1280,1440):
   p.set_viewport_size({'width':w,'height':900})
   m=p.evaluate('''()=>{const t=document.querySelector('.reception-table--agenda');const wrap=t.closest('.reception-table-wrap');const cell=t.querySelector('tbody td[data-label="Paziente"]');const broken=[];for(const el of t.querySelectorAll('tbody *')){for(const n of el.childNodes){if(n.nodeType!==3||!el.getClientRects().length)continue;const re=/[^\\s\\-]+/g;let x;while((x=re.exec(n.textContent))){const r=document.createRange();r.setStart(n,x.index);r.setEnd(n,x.index+x[0].length);const lines=new Set([...r.getClientRects()].filter(q=>q.width>0).map(q=>Math.round(q.top)));if(lines.size>1)broken.push(x[0]);}}}const rooms=[...t.querySelectorAll('tbody tr')].map(r=>/Ambulatorio Cardiologia/.test(r.innerText));return {overflow:wrap.scrollWidth-wrap.clientWidth,patient:Math.round(cell.getBoundingClientRect().width),broken,rooms,sidebar:!!document.querySelector('#staff-navigation')&&getComputedStyle(document.querySelector('#staff-navigation')).position}}''')
   assert m['overflow']<=1,(w,'the agenda table scrolls horizontally',m)
   assert m['patient']>=176,(w,'the Paziente column is too narrow',m)
   assert not m['broken'],(w,'words broken across lines in the agenda table',m)
   assert all(m['rooms']),(w,'the room is not readable in every row',m)
  contained(p)
 elif key=='C031.U6':
  # C03.1 U6 (real Chrome on rc12, 390 px): in "Dati della visita" the Sede value sat 12 px below the two-line date value
  # beside it, because the stretched row gave the extra height to its label track. Same markup as patientFactLocal.
  p.evaluate('''async()=>{const {h}=await import('/js/components.mjs');const {icon}=await import('/js/icons.mjs');const fact=(ic,label,value)=>h('div',{className:'reception-appointment-summary-row'},icon(ic),h('span',{className:'reception-appointment-summary-label',text:label}),h('strong',{text:value}));const main=h('main',{className:'page-main reception-page reception-appointment-page'},h('article',{className:'card reception-appointment-summary reception-appointment-summary--mockup'},h('div',{className:'reception-section-title'},h('h2',{text:'Dati della visita'})),h('div',{className:'reception-appointment-summary-list'},fact('user-round','Paziente','Alba Esempio'),fact('calendar-days','Data e ora','6 dicembre 2026 · 00:53'),fact('map-pin','Sede','Sede Demo'))));document.querySelector('#app').replaceChildren(main);}''')
  for w in (390,375,320):
   p.set_viewport_size({'width':w,'height':800})
   m=p.evaluate('''()=>{const rows=[...document.querySelectorAll('.reception-appointment-summary-row')];const pos=rows.map(r=>({label:Math.round(r.querySelector('span').getBoundingClientRect().top),value:Math.round(r.querySelector('strong').getBoundingClientRect().top)}));return {pos,lines:Math.round(rows[1].querySelector('strong').getBoundingClientRect().height)}}''')
   d,s=m['pos'][1],m['pos'][2]
   if d['label']==s['label']:assert abs(d['value']-s['value'])<=1,(w,'the Sede value is not aligned with the date value beside it',m)
   assert all(x['value']-x['label']<=30 for x in m['pos']),(w,'a value sits far below its label',m)
  contained(p)
 elif key=='C031.U9':
  # C03.1 U9 (C03 review, J43): the selected slot showed "Selezionato" with the outline button style; the selected state
  # needs a filled button too. Same markup as the booking slot rows (workflow-pages.mjs renderSlotRows).
  p.evaluate('''async()=>{const {h}=await import('/js/components.mjs');const row=(active)=>h('div',{className:'reception-slot-row'+(active?' is-selected':'')},h('span',{className:'reception-slot-row__time'},h('strong',{text:'09:00'})),h('button',{className:'button button--secondary reception-slot-select',type:'button','aria-pressed':String(active),text:active?'Selezionato':'Seleziona'}));const main=h('main',{className:'page-main reception-page reception-booking-page'},h('div',{className:'reception-slot-list'},row(true),row(false)));document.querySelector('#app').replaceChildren(main);}''')
  for w in (1440,390):
   p.set_viewport_size({'width':w,'height':800})
   m=p.evaluate('''()=>{const [on,off]=[...document.querySelectorAll('.reception-slot-select')].map(b=>getComputedStyle(b));const probe=document.createElement('span');probe.className='button';document.body.append(probe);const primary=getComputedStyle(probe).backgroundColor;probe.remove();return {on:on.backgroundColor,onText:on.color,off:off.backgroundColor,primary}}''')
   assert m['on']==m['primary'] and m['on']!=m['off'],(w,'the selected slot button is not filled',m)
   assert contrast(m['onText'],m['on'])>=4.5,(w,'selected slot label contrast below 4.5:1',m)

 elif key.startswith('C031.R1A'):
  # Independent review C031-R1: the rectify dialog of the real receptionAppointment page (ADR-044 D8): identity rows
  # including the date of birth, consequences, a closed reason list with no preselected reason, and the command bound
  # to the patient shown; the administrative timeline lists every server event.
  p.evaluate("""async()=>{const {receptionAppointment}=await import('/js/workflow-pages.mjs');STUB
  const at=(h)=>day+'T'+h+':00+01:00';const row={public_id:'ap1',patient_public_id:'pa1',service_public_id:'svc1',location_public_id:'loc1',practitioner_public_id:'pr1',service_name:'Visita dimostrativa',status:'CHECKED_IN',version:2,starts_at:at('23:30'),ends_at:at('23:59'),clinical_access_invalidated:false,administrative_history:[{sequence:1,event_code:'BOOKED',occurred_at:at('08:00'),reason_code:null,before_starts_at:null,after_starts_at:at('23:30'),after_start:false},{sequence:2,event_code:'CHECKED_IN',occurred_at:at('08:10'),reason_code:null,before_starts_at:at('23:30'),after_starts_at:at('23:30'),after_start:false}]};
  window.__rectify=[];const scheduling={load:async()=>row,selectedAppointment:()=>row,rectifyCheckIn:async(reason,patient)=>{window.__rectify.push([reason,patient]);return row;}};
  const reception={loadPatient:async()=>({public_id:'pa1',first_name:'Alba',last_name:'Esempio',date_of_birth:'1984-03-12',status:'ACTIVE'})};
  const store={hasCapability:()=>true};document.querySelector('#app').replaceChildren(receptionAppointment({id:'ap1',reception,scheduling,api,store}));}""".replace('STUB',C031_STUB))
  timeline=p.locator('.reception-admin-timeline li')
  expect(timeline).to_have_count(2)
  expect(timeline.nth(0)).to_contain_text('Prenotazione registrata');expect(timeline.nth(1)).to_contain_text('Check-in registrato')
  p.get_by_role('button',name='Rettifica check-in').click()
  dialog=p.locator('dialog[open]');expect(dialog).to_have_count(1)
  labels=dialog.locator('.state-dialog__summary dt').all_inner_texts()
  assert labels==['Paziente','Data di nascita','Orario','Professionista','Prestazione','Check-in'],labels
  expect(dialog.locator('.state-dialog__summary dd').nth(1)).to_contain_text('1984')
  expect(dialog.locator('.reason-dialog__consequences li')).to_have_count(3)
  select=dialog.locator('select#appointment-reason');expect(select).to_have_count(1)
  values=select.locator('option').evaluate_all('o=>o.map(x=>x.value)')
  assert values==['','WRONG_APPOINTMENT_SELECTED','WRONG_PATIENT_IDENTIFIED','PATIENT_NOT_PRESENT','DUPLICATE_ARRIVAL_REGISTRATION'],values
  assert select.evaluate('s=>s.value')=='','a reason is preselected'
  dialog.get_by_role('button',name='Rettifica check-in').click()
  assert p.evaluate('window.__rectify.length')==0,'submitted without a reason'
  select.select_option('WRONG_PATIENT_IDENTIFIED');dialog.get_by_role('button',name='Rettifica check-in').click()
  p.wait_for_function('window.__rectify.length===1')
  assert p.evaluate('window.__rectify[0]')==['WRONG_PATIENT_IDENTIFIED','pa1']
 elif key=='C031.N1':
  # Real-Chrome QA C03.1 (rc3, 1024 px with the sidebar): the Reception notification row had a 3-column grid for its four
  # parts between 768 and 1152 px (icon alone, copy pushed right, actions wrapped below) and no gap in the meta line
  # ("18:58Prenotazioni"). Real staffShell + notificationsPage, controlled API.
  p.evaluate('''async()=>{const {staffShell}=await import('/js/shells.mjs');const {notificationsPage}=await import('/js/workflow-pages.mjs');
  const n=(id,state,type,title,msg,at)=>({public_id:id,version:1,state,type,title,message:msg,created_at:at,resource_type:'APPOINTMENT',resource_public_id:'ap'+id});
  const items=[n('1','UNREAD','APPOINTMENT_CANCELLED_BY_PATIENT','Disdetta dal portale','Un paziente ha annullato una visita dal portale.',new Date().toISOString()),n('2','READ','APPOINTMENT_BOOKED_BY_PATIENT','Prenotazione dal portale','Un paziente ha prenotato una visita dal portale.',new Date(Date.now()-3600e3).toISOString())];
  const page=(list,total)=>({payload:{items:list,links:{},total,page:1,page_size:25}});
  const api={listNotifications:async(q={})=>q.page_size===1?page([],q.state==='UNREAD'?1:2):page(items,2),markNotificationRead:async()=>({}),markAllNotificationsRead:async()=>({updated:1})};
  const session={active_role:{role_code:'RECEPTION'},principal:{email:'qa@demo.example.com'},workplace:{organization_name:'Organizzazione demo',location_name:null}};const store={hasCapability:()=>true};
  const content=notificationsPage({api,session,signal:new AbortController().signal});document.querySelector('#app').replaceChildren(staffShell({session,store,api:{listNotifications:api.listNotifications},path:'/app/reception/notifications',logout:()=>{},content}));}''')
  expect(p.locator('article.reception-notification')).to_have_count(2)
  for w in (1440,1024,958,800,768,430,375,320):
   p.set_viewport_size({'width':w,'height':900})
   rows=p.evaluate('''()=>[...document.querySelectorAll('article.reception-notification')].map(a=>{const r=s=>a.querySelector(s).getBoundingClientRect();const icon=r('.reception-notification__icon'),copy=r('.reception-notification__copy'),act=r('.reception-notification__actions'),dot=r('.reception-notification__dot');const meta=[...a.querySelectorAll('.reception-notification__meta > *')].map(e=>e.getBoundingClientRect());return {iconL:icon.left,iconT:icon.top,copyL:copy.left,copyT:copy.top,actL:act.left,actT:act.top,dotW:dot.width,unread:a.classList.contains('is-unread'),metaGap:meta.length>1?(meta[1].top>=meta[0].bottom-1?99:meta[1].left-meta[0].right):99};})''')
   for i,m in enumerate(rows):
    assert m['iconL']<m['copyL'] and abs(m['iconT']-m['copyT'])<24,(w,i,'icon and copy not side by side',m)
    assert m['metaGap']>=6,(w,i,'meta items run together',m)
    if m['unread']:assert m['dotW']>=6,(w,i,'unread dot not visible',m)
    if w>=768:assert m['actL']>m['copyL'] and m['actT']<m['copyT']+24,(w,i,'actions not on the row of the copy',m)
    else:assert m['actL']>=m['copyL']-1,(w,i,'actions not aligned under the copy',m)
   # Real-Chrome QA C03.1 U5 (rc6, 1440 px): the result count touched the card edge (card padding 0 above 72rem).
   inset=p.evaluate('''()=>{const c=document.querySelector('.reception-notification-card').getBoundingClientRect();const t=document.querySelector('.reception-notification-list > p');const r=document.createRange();r.selectNodeContents(t);return Math.round(r.getBoundingClientRect().left-c.left)}''')
   assert inset>=8,(w,'result count flush with the card edge',inset)
   contained(p)
  # Real-Chrome QA C03.1: the bulk feedback said "1 notifiche segnate come lette." (plural with one item).
  p.get_by_role('button',name='Segna tutte come lette').click()
  expect(p.locator('main [role=status]').first).to_have_text('1 notifica segnata come letta.')
 elif key=='C031.R1B':
  # Independent review C031-R1: the real closures page (S6): two server sections in chronological order, the backlog
  # with its date column, a site filter that is sent to the server, and no bulk or automatic closure control.
  p.evaluate("""async()=>{const {receptionClosures}=await import('/js/reception-pages.mjs');STUB
  const item=(id,d,h)=>({public_id:id,location_public_id:'loc1',practitioner_public_id:'pr1',service_public_id:'svc1',service_name:'Visita dimostrativa',status:'CHECKED_IN',clinical_access_invalidated:true,version:3,starts_at:d+'T'+h+':00+01:00',ends_at:d+'T'+h+':30+01:00',patient:{first_name:'Alba',last_name:'Esempio',date_of_birth:'1984-03-12'}});
  window.__queries=[];const reception={closureQueue:async(scope,today,opts)=>{window.__queries.push([scope,opts.locationPublicId||null]);const items=scope==='today'?[item('t1',day,'08:00')]:[item('b1','2026-11-02','09:00'),item('b2','2026-11-20','10:00')];return {items,total:items.length,page:1,pageSize:25,hasNext:false};}};
  document.querySelector('#app').replaceChildren(receptionClosures({reception,api}));}""".replace('STUB',C031_STUB))
  expect(p.locator('#closures-today')).to_have_text('Da chiudere oggi (1)');expect(p.locator('#closures-backlog')).to_have_text('Chiusure arretrate (2)')
  backlog=p.locator('section[aria-labelledby="closures-backlog"]')
  expect(backlog.locator('tbody tr')).to_have_count(2)
  # Real-Chrome QA C03.1 (closures page showed a literal "null" when no pagination is needed): no stray text nodes.
  stray=p.evaluate("""()=>[...document.querySelectorAll('section[aria-labelledby^="closures-"]')].flatMap(s=>[...s.childNodes].filter(n=>n.nodeType===3&&n.textContent.trim()).map(n=>n.textContent))""")
  assert stray==[],('stray text in closures sections',stray)
  first=backlog.locator('tbody tr').nth(0).inner_text();assert '2' in first and ('nov' in first.lower() or '/11' in first),('backlog rows show no date',first)
  today_row=p.locator('section[aria-labelledby="closures-today"] tbody tr').nth(0).inner_text()
  assert 'nov' not in today_row.lower(),today_row
  expect(p.locator('#closures-site option')).to_have_count(3)
  p.locator('#closures-site').select_option('loc2');p.wait_for_function("window.__queries.filter(q=>q[1]==='loc2').length===2")
  assert not p.get_by_role('button',name=re.compile('chiudi tutt|chiusura automatica',re.I)).count(),'bulk closure control'
 elif key=='C031.R1C':
  # Independent review C031-R1: the consent card of the real Reception patient page (F34): current state per purpose,
  # history behind a disclosure, read-only note; no operator identity.
  p.evaluate("""async()=>{const {receptionPatientDetail}=await import('/js/reception-pages.mjs');STUB
  const rec=(id,purpose,decision,at,extra={})=>({public_id:id,notice_version:'2026.1',status:'RECORDED',decision,purpose_code:purpose,collection_channel:'IN_PERSON',reason_code:null,recorded_at:at,superseded:false,...extra});
  api.listAppointments=async()=>wrap([]);api.getPatientConsents=async()=>({current:[rec('c1','CARE_DELIVERY','GRANTED','2026-11-02T10:00:00Z'),rec('c3','REMINDERS','WITHDRAWN','2026-11-05T10:00:00Z')],history:[rec('c3','REMINDERS','WITHDRAWN','2026-11-05T10:00:00Z'),rec('c2','REMINDERS','GRANTED','2026-11-03T10:00:00Z'),rec('c1','CARE_DELIVERY','GRANTED','2026-11-02T10:00:00Z')],history_total:3});
  const reception={loadPatient:async()=>({public_id:'pa1',first_name:'Alba',last_name:'Esempio',date_of_birth:'1984-03-12',status:'ACTIVE',portal_access:{status:'NONE'}})};
  const store={hasCapability:()=>true};document.querySelector('#app').replaceChildren(receptionPatientDetail({id:'pa1',reception,portal:{},api,store}));}""".replace('STUB',C031_STUB))
  card=p.locator('.reception-consent-card');expect(card).to_have_count(1)
  current=card.locator('ul[aria-label="Stato attuale dei consensi"] > li');expect(current).to_have_count(2)
  expect(current.nth(1)).to_contain_text('REMINDERS');expect(current.nth(1)).to_contain_text('Non acconsente')
  expect(card.locator('details summary')).to_have_text('Storico delle registrazioni (3)')
  expect(card).to_contain_text('Sola consultazione')
 elif key=='C031.R2':
  # Independent review C031-R2 (SEC-C031-01): the real staff shell badge refresh: the timed request carries
  # {background:true} (no idle-session extension); the first, user-driven read does not.
  p.clock.install()
  p.evaluate("""async()=>{const {staffShell}=await import('/js/shells.mjs');window.__calls=[];const api={listNotifications:async(query,options)=>{window.__calls.push(options||null);return {payload:{items:[],total:2}};}};
  const session={active_role:{role_code:'RECEPTION'},principal:{email:'qa@demo.example.com'},workplace:{organization_name:'Organizzazione demo',location_name:null}};const store={hasCapability:()=>true};
  document.querySelector('#app').replaceChildren(staffShell({session,store,api,path:'/app/reception/today',logout:()=>{},content:document.createElement('main'),signal:new AbortController().signal}));}""")
  p.wait_for_function('window.__calls.length>=1')
  first=p.evaluate('window.__calls[0]');assert not (first or {}).get('background'),('the first read is marked background',first)
  p.clock.run_for(61000);p.wait_for_function('window.__calls.length>=2')
  timed=p.evaluate('window.__calls.slice(1)');assert timed and all((c or {}).get('background') is True for c in timed),('timed refresh without background',timed)
 elif key=='C031.R4F':
  # Independent review C031-R4: if the closure counter request fails, the dashboard still links the closure queue and
  # says that the count is not available (it no longer falls back silently to today's rows).
  p.evaluate("""async()=>{const {receptionToday}=await import('/js/reception-pages.mjs');STUB
  const session={active_role:{role_code:'RECEPTION'},principal:{email:'qa@demo.example.com'},workplace:{organization_name:'Organizzazione demo',location_name:null}};
  document.querySelector('#app').replaceChildren(receptionToday({reception:{todayAgenda:async()=>[],closureCount:async()=>{throw new Error('network');}},api,session,store:{hasCapability:()=>true}}));}""".replace('STUB',C031_STUB))
  callout=p.locator('a.reception-closure-callout');expect(callout).to_have_count(1)
  expect(callout).to_have_attribute('href','/app/reception/closures');expect(callout).to_contain_text('non disponibile')
 else:raise ValueError(key)
 return {'case':key,'status':'PASS','level':'Browser component: real modules/CSS, controlled API; no database'}
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--case',required=True,choices=list(MUTANTS));parser.add_argument('--mutant',action='store_true');parser.add_argument('--evidence');args=parser.parse_args();http=server(args.case if args.mutant else None);evidence=Path(args.evidence) if args.evidence else None
 if evidence:evidence.mkdir(parents=True,exist_ok=True)
 result=None;failed=None
 try:
  with sync_playwright() as pw:
   b=pw.chromium.launch();c=b.new_context(viewport={'width':1440,'height':900},locale='it-IT',timezone_id='Europe/Rome');p=c.new_page();p.set_default_timeout(4000);errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
   # C05.1 flake diagnosis: record transport failures of static resources (URL + network error) in the failure output.
   failed_requests=[];p.on('requestfailed',lambda r:failed_requests.append(f'{r.url} {r.failure}'))
   # Mobile data fixture is served explicitly, never as a production module.
   p.route('**/__mobile__.mjs',lambda route:route.fulfill(status=200,content_type='text/javascript',body=(ROOT/'tests_v2/mobile_contract_fixture.mjs').read_bytes()))
   if evidence:c.tracing.start(screenshots=True,snapshots=True,sources=False)
   try:
    p.goto(f'http://127.0.0.1:{http.server_port}/__contract__');p.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}");result=case(p,args.case);assert not errors,errors
    if args.mutant:assert http.mutated,'Mutation was not served'
   except Exception:
    failed=traceback.format_exc()+''.join(f'requestfailed: {x}\n' for x in failed_requests);result={'case':args.case,'status':'FAIL','error':failed,'mutation_served':http.mutated};
   finally:
    if evidence:
     stem=args.case+('-mutant' if args.mutant else '-control');p.screenshot(path=str(evidence/(stem+'.png')),full_page=True,animations='disabled');c.tracing.stop(path=str(evidence/(stem+'.zip')));(evidence/(stem+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    c.close();b.close()
 finally:http.shutdown();http.server_close()
 if failed:sys.stderr.write(failed)
 print(json.dumps(result,ensure_ascii=False));return int(failed is not None)
if __name__=='__main__':raise SystemExit(main())
