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
}
HTML=b'<!doctype html><html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/identity.css"></head><body><a class="skip-link" href="#main-content">Vai al contenuto</a><div id="app"></div><div id="overlay-root"></div></body></html>'
def server(mutant):
 class Handler(SimpleHTTPRequestHandler):
  def __init__(self,*args,**kw):super().__init__(*args,directory=str(FRONT),**kw)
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
  cells=p.locator('.admin-sessions-table tbody tr td');expect(cells.nth(1)).to_have_text('8 nov 2026, 11:30');expect(cells.nth(2)).to_have_text('8 nov 2026, 12:30');expect(cells.nth(0)).to_have_text('Non disponibile dall’API');expect(cells.nth(3)).to_have_text('Non esposto dall’API')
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
  mount(p,'detail');trigger=p.get_by_role('button',name='Sospendi account',exact=True);trigger.click();dialog=p.get_by_role('dialog');expect(dialog).to_be_visible();cancel=dialog.get_by_role('button',name='Indietro',exact=True);expect(cancel).to_be_focused()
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
 else:raise ValueError(key)
 return {'case':key,'status':'PASS','level':'Browser component: real modules/CSS, controlled API; no database'}
def main():
 parser=argparse.ArgumentParser();parser.add_argument('--case',required=True,choices=list(MUTANTS));parser.add_argument('--mutant',action='store_true');parser.add_argument('--evidence');args=parser.parse_args();http=server(args.case if args.mutant else None);evidence=Path(args.evidence) if args.evidence else None
 if evidence:evidence.mkdir(parents=True,exist_ok=True)
 result=None;failed=None
 try:
  with sync_playwright() as pw:
   b=pw.chromium.launch();c=b.new_context(viewport={'width':1440,'height':900},locale='it-IT',timezone_id='Europe/Rome');p=c.new_page();p.set_default_timeout(4000);errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
   # Mobile data fixture is served explicitly, never as a production module.
   p.route('**/__mobile__.mjs',lambda route:route.fulfill(status=200,content_type='text/javascript',body=(ROOT/'tests_v2/mobile_contract_fixture.mjs').read_bytes()))
   if evidence:c.tracing.start(screenshots=True,snapshots=True,sources=False)
   try:
    p.goto(f'http://127.0.0.1:{http.server_port}/__contract__');p.evaluate("async()=>{const {setupAdmin}=await import('/__fixture__.mjs');await setupAdmin();}");result=case(p,args.case);assert not errors,errors
    if args.mutant:assert http.mutated,'Mutation was not served'
   except Exception:
    failed=traceback.format_exc();result={'case':args.case,'status':'FAIL','error':failed,'mutation_served':http.mutated};
   finally:
    if evidence:
     stem=args.case+('-mutant' if args.mutant else '-control');p.screenshot(path=str(evidence/(stem+'.png')),full_page=True,animations='disabled');c.tracing.stop(path=str(evidence/(stem+'.zip')));(evidence/(stem+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    c.close();b.close()
 finally:http.shutdown();http.server_close()
 if failed:sys.stderr.write(failed)
 print(json.dumps(result,ensure_ascii=False));return int(failed is not None)
if __name__=='__main__':raise SystemExit(main())
