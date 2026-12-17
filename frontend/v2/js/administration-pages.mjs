import { alertBox, backLink, confirmationDialog, dataTable, emptyState, formatDate, h, labelWithCode, loadingState, pagination, serviceError, setBusy, staleDataAlert, statusBadge, summaryList, validationSummary } from './components.mjs';
import { icon } from './icons.mjs';
import { authErrorMessage, sessionNotice } from './auth-errors.mjs';
import { rememberReturnPath } from './mfa-pages.mjs';
import { blocksRetry, busyText, commandOutcome, rateLimitedText, sessionText } from './manager-logic.mjs';
import { ACCOUNT_ROLES, reasonText } from './administration-security.mjs';

/** C08: what is certain after a failed administrative command. Only a certain rollback may be repeated from the same dialog. */
function commandError(error){
 const outcome=commandOutcome(error);
 if(outcome==='busy')return busyText();
 if(outcome==='rate_limited')return rateLimitedText();
 if(outcome==='session')return sessionText();
 if(outcome==='confirmed')return 'Richiesta accettata dal server, ma la risposta non è leggibile. Non ripetere l’operazione: verifica lo stato dell’account.';
 if(outcome==='conflict')return 'L’account è cambiato nel frattempo: nulla è stato modificato. Controlla i dati aggiornati prima di procedere.';
 if(outcome==='validation')return 'Dati non accettati: nulla è stato modificato.';
 if(outcome==='refused')return error.status===404?'Account non disponibile: nulla è stato modificato.':'Operazione non autorizzata per questo account: nulla è stato modificato.';
 return 'Esito non confermato: la modifica potrebbe essere stata eseguita. Verifica lo stato dell’account prima di riprovare.';
}
const mayRetry=(error)=>!blocksRetry(commandOutcome(error))&&commandOutcome(error)!=='refused';
const OWN_ACCOUNT='È il tuo account: stato, assegnazione e sessioni possono essere modificati solo da un altro amministratore.';

const root = (name) => h('main', { className: `page-main administration-main administration-main--${name}`, id:'main-content', tabindex:'-1' });
const link = (href,label,style='button button--secondary') => h('a',{href,'data-route':true,className:style,text:label});
const heading = (title,intro,action) => h('header',{className:'admin-page-head'},h('div',{},h('h1',{text:title}),h('p',{className:'page-intro',text:intro})),action||null);
const section = (title,iconName,desc,children=[]) => h('section',{className:'admin-card'},h('div',{className:'admin-section-head'},iconName?h('span',{className:'admin-symbol','aria-hidden':'true'},icon(iconName)):null,h('div',{},h('h2',{text:title}),desc?h('p',{text:desc}):null)),...children);
const table = (columns,rows,extra='') => {const block=dataTable(columns,rows);block.classList.add('admin-table-wrap');block.querySelector('table').classList.add(extra||'admin-data-table');return block;};
const button = (label,click,klass='button button--secondary',ic) => h('button',{className:klass,type:'button',onClick:click},ic?icon(ic):null,h('span',{text:label}));
const actionLink=(id)=>link(`/administration/users/${id}`,'Apri','button button--secondary admin-open');
const badge=(status)=>statusBadge(status);
const initials=(value)=>String(value||'').split(' ').map(x=>x[0]).filter(Boolean).slice(0,2).join('').toUpperCase()||'?';
const avatar=(row,large=false)=>h('span',{className:`admin-avatar${large?' admin-avatar--large':''}`,'aria-hidden':'true',text:initials(row.display_name||row.email)});
const date=(value)=>value?formatDate(value,{day:'numeric',month:'long',year:'numeric'}):'Non disponibile';
const shortDate=(value)=>value?formatDate(value,{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'}):'Non disponibile';
const countFooter=(total,page,hasNext,change)=>h('footer',{className:'admin-table-footer'},h('span',{text:`${total} ${total===1?'utente':'utenti'}`}),h('nav',{'aria-label':'Paginazione utenti'},button('Precedente',()=>change(page-1),'admin-pager', 'chevron-left'),h('span',{className:'admin-page-current','aria-current':'page',text:String(page)}),button('Successiva',()=>change(page+1),'admin-pager','chevron-right')));
function textFilter(id,name,label,place){return h('label',{className:'field admin-search-field'},h('span',{text:label}),h('span',{className:'admin-search-control'},icon('search'),h('input',{id,name,placeholder:place})));}
function selectFilter(id,name,label,values){return h('label',{className:'field'},h('span',{text:label}),h('select',{id,name},h('option',{value:'',text:'Tutti'}),...values.map(x=>h('option',{value:x.value,text:x.label}))));}
const statusOptions=['ACTIVE','INVITED','LOCKED','SUSPENDED','DISABLED'].map(x=>({value:x,label:({ACTIVE:'Attivo',INVITED:'Invitato',LOCKED:'Bloccato',SUSPENDED:'Sospeso',DISABLED:'Disabilitato'})[x]}));
function roleChoices(rows){return rows.filter(Boolean).map(row=>({value:row.code||row.role_code,label:row.display_name||row.role_name||row.code||row.role_code}));}

export function administrationUsers({api, mode = "users"}) {
 const sessions = mode === "sessions";
 const node=root('users');const newAccount=link('/administration/users/new','Nuovo account','button admin-primary-link');newAccount.prepend(icon('plus'));
 node.append(sessions
   ? heading('Sessioni per account','Cerca un account e apri il dettaglio per consultare o revocare tutte le sue sessioni.')
   : heading('Utenti','Gestisci gli account, i ruoli assegnati e lo stato di accesso al sistema.',newAccount));
 if (!sessions) node.append(h('section',{className:'admin-info-banner'},h('span',{className:'admin-symbol'},icon('info')),h('div',{},h('h2',{text:'Area di amministrazione'}),h('p',{text:'Questa sezione è riservata alla gestione tecnica di account, ruoli e sessioni.'}),h('p',{text:'Comprende anche gli account dei pazienti, con i dati tecnici dell’account: e-mail, organizzazione, stato, ruolo, data di creazione, ultimo accesso e sessioni. Il nome, gli altri dati anagrafici e i dati sanitari dei pazienti non sono mostrati.'}))));
 const form=h('form',{className:'admin-filters',noValidate:true},
  textFilter('admin-user-search','q','Cerca per nome o e-mail','Nome o e-mail'),
  selectFilter('admin-user-status','status','Stato',statusOptions),
  selectFilter('admin-user-role','role_code','Ruolo',ACCOUNT_ROLES.map(([value,label])=>({value,label}))),
  h('div',{className:'admin-filter-actions'},h('button',{type:'submit',className:'button',text:'Cerca'}),
   button('Azzera filtri',()=>{form.reset();page=1;load();},'admin-clear-filters')));
 const card=h('section',{className:'admin-card admin-users-card'},form);const body=h('div',{className:'admin-list-content'},loadingState());card.append(body);node.append(card);
 // C08: the figures of the overview open this list already filtered; an unknown value in the address is ignored.
 const asked=new URLSearchParams(location.search);
 if(statusOptions.some(x=>x.value===asked.get('status')))form.querySelector('#admin-user-status').value=asked.get('status');
 if(ACCOUNT_ROLES.some(([code])=>code===asked.get('role_code')))form.querySelector('#admin-user-role').value=asked.get('role_code');
 let page=1,roleRows=[],lastRequest=0;const formData=()=>Object.fromEntries([...new FormData(form)].filter(([,v])=>Boolean(v)));
 async function load(){const req=++lastRequest;body.replaceChildren(loadingState());try{const response=await api.listAdminUsers({...formData(),page,page_size:10});if(req!==lastRequest)return;const payload=response.payload;const rows=payload.items||[];body.replaceChildren(rows.length?table([
 {label:'Utente',render:row=>h('span',{className:'admin-user-identity'},avatar(row),h('span',{text:row.display_name||row.email}))},
 {label:'E-mail',render:row=>h('span',{className:'admin-email',text:row.email})},
 {label:'Stato',render:row=>badge(row.status)},
 {label:'Ruoli',render:row=>h('span',{className:'admin-role-pill',text:row.assignment?.role_name||'Non assegnato'})},
 {label:'Ultimo accesso',render:row=>shortDate(row.last_access_at)},
 {label:'Azioni',render:row=>h('div',{className:'admin-actions'},sessions
   ? h('a',{className:'button button--secondary admin-open',href:'/administration/users/'+row.public_id+'?view=sessions',
       'data-route':true,'aria-label':'Gestisci sessioni di '+row.email,text:'Gestisci sessioni'})
   : actionLink(row.public_id))}
 ],rows,'admin-user-table'):emptyState('Nessun account','Nessun utente corrisponde ai filtri.'));
 const nav=countFooter(Number(payload.total??rows.length),page,Boolean(payload.links?.next),(to)=>{if(to>0&&(to<page||Boolean(payload.links?.next))){page=to;load();}});
 const controls=nav.querySelectorAll('button');controls[0].disabled=page<=1;controls[1].disabled=!payload.links?.next;body.append(nav);
 }catch(error){if(req===lastRequest)body.replaceChildren(serviceError(error,load));}}
 const roleSelect=form.querySelector('#admin-user-role');
 Promise.resolve(api.listAdminRoles()).then(result=>{roleRows=result.payload?.items||[];const chosen=roleSelect.value;roleSelect.replaceChildren(h('option',{value:'',text:'Tutti'}),...roleChoices(roleRows).map(v=>h('option',{value:v.value,text:v.label})));roleSelect.value=chosen;}).catch(()=>{});
 form.onsubmit=e=>{e.preventDefault();page=1;load();};form.onchange=e=>{if(e.target.matches('select')){page=1;load();}};
 load();return node;
}

function accountContext(row) {
 return [
  ['Account',row.email],
  ['Organizzazione',labelWithCode(row.assignment?.organization,row.assignment?.organization_code) || 'Nessuna organizzazione specifica'],
  ['Sede',labelWithCode(row.assignment?.location,row.assignment?.location_code) || 'Nessuna sede specifica'],
  ['Ruolo',row.assignment?.role_name || 'Non assegnato']
 ];
}
const MFA_RESET_REASONS=[['DEVICE_LOST','Dispositivo o codici persi'],['FACTOR_COMPROMISED','Fattore compromesso']];
// C02.1 (C02-EXT-01): the administrator attests the out-of-band identity check (required by the server too) and, when the
// server asks for a recent sign-in (REAUTHENTICATION_REQUIRED), signs in again and comes back to this exact account page.
// C02.1 browser QA (C021-UI-03): the page re-renders after a successful reset and nothing visible changes, so the next
// render of the panel states the outcome once (role=status) and takes the focus left by the closed dialog. The one-shot
// flag lives in the page view that made the reset (review R4), so a later visit never announces a reset it did not make.
function mfaResetControl(api,id,row,load,logout,resetNotice){
 const reason=h('select',{id:'admin-mfa-reason',name:'reason_code'},...MFA_RESET_REASONS.map(([value,label])=>h('option',{value,text:label})));
 const attest=h('input',{id:'admin-mfa-identity',name:'identity_verified',type:'checkbox'});
 const attestError=h('p',{className:'field__error',id:'admin-mfa-identity-error',hidden:true,text:'Conferma di aver verificato l’identità della persona prima di reimpostare il secondo fattore.'});
 const clearAttestError=()=>{attestError.hidden=true;attest.removeAttribute('aria-invalid');attest.removeAttribute('aria-describedby');};
 attest.addEventListener('change',()=>{if(attest.checked)clearAttestError();});
 const outcome=h('div',{className:'admin-mfa-reset__outcome'});
 if(resetNotice.pending){resetNotice.pending=false;const done=alertBox('Secondo fattore reimpostato. Fattori, codici di recupero e sessioni dell’account sono stati revocati: al prossimo accesso la persona dovrà configurare un nuovo secondo fattore.','success');done.id='admin-mfa-reset-done';done.tabIndex=-1;outcome.append(done);}
 const reauthenticate=()=>{rememberReturnPath(`/administration/users/${id}`);sessionNotice.remember('reauthAdmin');logout?.();};
 let dialog=null;
 const showReauth=(error)=>{
  // announced once, as the description of the focused action (C021-A11Y-01: no live region nested in another)
  const message=alertBox(authErrorMessage(error,'adminReset'),'warning');message.id='admin-mfa-reauth-message';message.removeAttribute('role');
  const again=h('button',{type:'button',className:'button',onClick:reauthenticate,'aria-describedby':message.id},icon('log-out'),h('span',{text:'Accedi di nuovo'}));
  outcome.replaceChildren(h('div',{className:'mfa-reauth'},message,again));
  // the dialog returns focus to its trigger when it closes; move it to the next action only afterwards
  dialog?.addEventListener('close',()=>again.focus(),{once:true});
 };
 const trigger=button('Reimposta secondo fattore',()=>{
  let stale=false;   // after an uncertain outcome the account is read again when the dialog closes
  if(!attest.checked){attestError.hidden=false;attest.setAttribute('aria-invalid','true');attest.setAttribute('aria-describedby','admin-mfa-identity-error');attest.focus();return;}
  outcome.replaceChildren();
  dialog=confirmationDialog({
   title:'Reimpostare il secondo fattore?',danger:true,confirmLabel:'Reimposta',
   message:'Fattori, codici di recupero e sessioni dell’account saranno revocati; al prossimo accesso la persona dovrà configurare un nuovo secondo fattore.',
   contextRows:[...accountContext(row),['Motivo',reason.selectedOptions[0]?.textContent||''],['Identità','Verificata con un canale indipendente']],
   errorMessage:(error)=>error.status===403?'Operazione non consentita per questo account.':commandError(error),
   retryAfter:(error)=>{const again=mayRetry(error);stale=stale||!again;return again;},
   onConfirm:async()=>{
    try{await api.resetAdminUserMfa(id,{reasonCode:reason.value,identityVerified:true});}
    catch(error){if(error?.code==='REAUTHENTICATION_REQUIRED'){showReauth(error);return;}throw error;}
    resetNotice.pending=true;
    dialog?.addEventListener('close',()=>document.getElementById('admin-mfa-reset-done')?.focus(),{once:true});
    await load();
   }
  });
  dialog.addEventListener('close',()=>{if(stale)load({focus:true});},{once:true});
 },'button admin-warning-outline','key-round');
 return h('div',{className:'admin-mfa-reset'},h('h3',{text:'Secondo fattore'}),h('p',{text:'Recupero assistito: usalo quando la persona ha perso tutti i fattori e i codici di recupero. Procedi solo dopo aver verificato la sua identità con un canale indipendente da questo account.'}),
  h('label',{className:'field',for:'admin-mfa-reason'},h('span',{text:'Motivo'}),reason),
  h('div',{className:'admin-mfa-reset__attest'},h('label',{className:'checkbox',for:'admin-mfa-identity'},attest,h('span',{text:'Ho verificato l’identità della persona con un canale indipendente da questo account'})),attestError),
  trigger,outcome);
}
// C08: the reason of a status change is recorded in the audit trail; these are the codes this page offers.
const STATUS_REASONS=['ADMIN_REQUEST','SECURITY_CHECK','LEFT_ORGANIZATION','ADMINISTRATIVE_CORRECTION'];
const STATUS_DONE={ACTIVE:'Account riattivato.',SUSPENDED:'Account sospeso: le sue sessioni sono state revocate.',DISABLED:'Account disabilitato: le sue sessioni e gli inviti aperti sono stati revocati.'};
const STATUS_EFFECT={ACTIVE:'La persona potrà accedere di nuovo con la propria password e il secondo fattore.',SUSPENDED:'Le sessioni aperte vengono revocate e la persona non potrà accedere finché l’account non viene riattivato.',
 DISABLED:'L’operazione non può essere annullata: l’account non potrà essere riattivato. Le sessioni e gli inviti aperti vengono revocati.'};
/** A confirmed command: states its outcome on the re-read page; after a failure that forbids a retry the account is read again. */
function commandDialog({notice,load,run,done,...options}){
 let stale=false;
 const dialog=confirmationDialog({...options,errorMessage:commandError,retryAfter:(error)=>{const again=mayRetry(error);stale=stale||!again;return again;},
  onConfirm:async()=>{const result=await run();stale=false;const [text,tone='success']=[].concat(done(result));Object.assign(notice,{text,tone});
   dialog.addEventListener('close',()=>document.getElementById('admin-account-notice')?.focus(),{once:true});await load();}});
 dialog.addEventListener('close',()=>{if(stale)load({focus:true});},{once:true});
}
function invitationPanel(api,row,load,notice){
 if(row.status!=='INVITED')return null;
 const state={ISSUED:'In attesa: la persona non ha ancora attivato l’account.',EXPIRED:'Scaduto: il collegamento non è più utilizzabile.',REVOKED:'Revocato.',USED:'Usato.'}[row.invitation?.status]||'Nessun invito registrato.';
 const assignment=row.assignment;const repeatable=assignment?.organization_public_id&&assignment.role_code!=='SYSADMIN';
 return h('section',{className:'admin-card admin-invitation','aria-labelledby':'admin-invitation-title'},h('h2',{id:'admin-invitation-title',text:'Invito'}),
  summaryList([['Stato',state],...(row.invitation?[[row.invitation.status==='EXPIRED'?'Scaduto il':'Valido fino al',shortDate(row.invitation.expires_at)]]:[])]),
  repeatable?button('Invia di nuovo l’invito',()=>commandDialog({notice,load,title:'Inviare un nuovo invito?',confirmLabel:'Invia invito',
   message:'Il collegamento precedente smette di funzionare. Il nuovo invito vale 24 ore.',contextRows:accountContext(row),
   run:()=>api.provisionStaffAccount({email:row.email,role_code:assignment.role_code,organization_public_id:assignment.organization_public_id,location_public_id:assignment.location_public_id||null}),
   done:(result)=>result?.delivery_succeeded===false?['Nuovo invito creato, ma l’invio non è riuscito: riprova più tardi.','warning']:'Nuovo invito inviato. Il collegamento precedente non è più valido.'
  }),'button button--secondary','mail'):h('p',{className:'muted',text:'L’invito di questo account non può essere ripetuto da questa pagina.'}));
}
function statusControl(api,id,row,etag,load,session,logout,resetNotice,notice){
 const events=h('p',{className:'admin-security-events'},link(`/administration/security?account=${id}`,'Eventi di sicurezza dell’account','button button--secondary'));
 const transitions={ACTIVE:[{status:'SUSPENDED',label:'Sospendi account'},{status:'DISABLED',label:'Disabilita account'}],SUSPENDED:[{status:'ACTIVE',label:'Riattiva account'},{status:'DISABLED',label:'Disabilita account'}],LOCKED:[{status:'ACTIVE',label:'Riattiva account'},{status:'SUSPENDED',label:'Sospendi account'},{status:'DISABLED',label:'Disabilita account'}],INVITED:[{status:'DISABLED',label:'Disabilita account'}],DISABLED:[]}[row.status]||[];
 const own=row.public_id===session?.principal?.public_id;
 if(own||!transitions.length){const closed=section('Sicurezza account','shield',null,[h('p',{text:own?OWN_ACCOUNT:'L’account è disabilitato e non può essere riattivato.'}),events]);closed.classList.add('admin-security');return closed;}
 const reason=h('select',{id:'admin-status-reason'},h('option',{value:'',text:'Seleziona un motivo'}),...STATUS_REASONS.map(value=>h('option',{value,text:reasonText(value)})));
 // RV6-11: the recorded reason is a conscious choice, asked before the confirmation.
 const reasonError=h('p',{className:'field__error',id:'admin-status-reason-error',hidden:true,text:'Seleziona un motivo prima di modificare lo stato dell’account.'});
 const missing=(yes)=>{reasonError.hidden=!yes;if(yes){reason.setAttribute('aria-invalid','true');reason.setAttribute('aria-describedby',reasonError.id);reason.focus();}else{reason.removeAttribute('aria-invalid');reason.removeAttribute('aria-describedby');}};
 reason.addEventListener('change',()=>missing(false));
 return h('section',{className:'admin-card admin-security'},h('div',{className:'admin-section-head'},h('span',{className:'admin-symbol'},icon('shield')),h('div',{},h('h2',{text:'Sicurezza account'}),h('p',{text:'Queste azioni influenzano l’accesso dell’utente al sistema.'}))),h('div',{className:'admin-security-actions'},h('p',{className:'admin-warning'},icon('triangle-alert'),h('span',{text:'La sospensione interrompe temporaneamente l’accesso. La disabilitazione rende l’account inutilizzabile. Le azioni disponibili dipendono dallo stato corrente.'})),
 h('label',{className:'field admin-status-reason'},h('span',{text:'Motivo della modifica'}),reason),reasonError,...transitions.map(({status,label})=>button(label,()=>!reason.value?missing(true):commandDialog({notice,load,
  title:`${label}?`,message:STATUS_EFFECT[status]+(status==='DISABLED'&&row.status!=='INVITED'?' Per un’interruzione temporanea usa la sospensione.':''),
  contextRows:[...accountContext(row),['Nuovo stato',badge(status).textContent],['Motivo',reasonText(reason.value)]],
  danger:status!=='ACTIVE',run:()=>api.changeAdminUserStatus(id,{status,reason_code:reason.value},etag),done:()=>STATUS_DONE[status]
 }),`button ${status==='DISABLED'?'admin-danger-outline':'admin-warning-outline'}`)),
 row.status!=='INVITED'?mfaResetControl(api,id,row,load,logout,resetNotice):null),events);
}
function sessionBlock(api,id,row,loadParent,own,notice){
 const panel=section('Sessioni attive','clock','Sessioni attualmente attive per questo account.');const body=h('div',{},loadingState());panel.append(body);let page=1;
 async function load(){body.replaceChildren(loadingState());try{const response=await api.listAdminUserSessions(id,page);const p=response.payload;body.replaceChildren(p.items?.length?table([
 {label:'Ultimo utilizzo',render:s=>shortDate(s.last_seen_at)},
 {label:'Scadenza',render:s=>shortDate(s.idle_expires_at)}
 ],p.items,'admin-sessions-table'):emptyState('Nessuna sessione','Non risultano sessioni attive.'));
 if(p.links?.next||page>1)body.append(pagination({page,hasNext:!!p.links?.next,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}}));
 if(row.active_session_count>0&&!own)body.append(h('div',{className:'admin-session-actions'},button('Revoca tutte le sessioni',()=>commandDialog({notice,load:loadParent,
  title:'Revocare tutte le sessioni?',message:'Le sessioni dell’account saranno revocate e sarà necessario eseguire di nuovo l’accesso.',
  contextRows:accountContext(row),confirmLabel:'Revoca tutte',danger:true,
  run:()=>api.revokeAdminUserSessions(id),done:()=>'Sessioni revocate: per rientrare la persona dovrà accedere di nuovo.'
 }),'button admin-danger-outline')));
 }catch(err){body.replaceChildren(serviceError(err,load));}}
 load();return panel;
}
export function administrationUserDetail({api,id,session,logout}){
 let sessionHeadingFocused=false;
 const resetNotice={pending:false};
 // C08: the outcome of the last confirmed command, stated once; it survives a failed re-read because the change is committed.
 const notice={text:'',tone:'success'};
 const outcome=()=>{if(!notice.text)return null;const node=alertBox(notice.text,notice.tone);node.id='admin-account-notice';node.tabIndex=-1;return node;};
 const node=root('detail');const body=h('div',{className:'admin-detail-body'},loadingState());node.append(body);
 async function load({focus=false}={}){body.replaceChildren(loadingState());try{const result=await api.getAdminUser(id);const row=result.payload.data;const own=row.public_id===session?.principal?.public_id;const etag=result.headers?.get('ETag');const assignment=row.assignment;
 const intro=h('header',{className:'admin-detail-heading'},backLink('/administration/users','Utenti'),h('div',{className:'admin-detail-title'},h('h1',{text:row.display_name||row.email}),badge(row.status)),h('p',{className:'page-intro',text:'Dettagli dell’account e gestione di ruoli, sessioni e sicurezza.'}));
 const personal=section('Informazioni account','users',null,[h('div',{className:'admin-user-summary'},h('div',{className:'admin-profile'},avatar(row,true),h('div',{},h('strong',{text:row.display_name||row.email}),h('p',{text:row.email}),row.employee_code?h('small',{text:`Codice: ${row.employee_code}`}):null)),h('div',{className:'admin-summary-piece'},icon('calendar-days'),h('div',{},h('span',{text:'Creato il'}),h('strong',{text:date(row.created_at)}))),h('div',{className:'admin-summary-piece'},icon('user-round'),h('div',{},h('span',{text:'Stato account'}),badge(row.status))))]);
 const rolePanel=section('Ruoli assegnati','users','Perimetro dell’assegnazione corrente.',[own?null:h('div',{className:'admin-role-toolbar'},link(`/administration/users/${id}/assignment`,'Cambia assegnazione','button admin-primary-link')),table([{label:'Organizzazione',render:()=>labelWithCode(assignment?.organization,assignment?.organization_code)||'Nessuna specifica'},{label:'Sede',render:()=>labelWithCode(assignment?.location,assignment?.location_code)||'Nessuna specifica'},{label:'Ruolo',render:()=>assignment?.role_name||'Non assegnato'},{label:'Stato',render:()=>badge(row.status)}],[row],'admin-role-table')]);
 const sessions = sessionBlock(api,id,row,load,own,notice);
 body.replaceChildren(...[intro,outcome(),personal,invitationPanel(api,row,load,notice),rolePanel,sessions,statusControl(api,id,row,etag,load,session,logout,resetNotice,notice)].filter(Boolean));
 notice.text='';
 if(focus){const title=intro.querySelector('h1');title.tabIndex=-1;title.focus();}
 if (new URLSearchParams(location.search).get('view') === 'sessions' && !sessionHeadingFocused) {
   sessionHeadingFocused=true;
   const heading=sessions.querySelector('h2');
   heading.tabIndex=-1;
   heading.focus();
 }
 }catch(error){body.replaceChildren(...[outcome(),serviceError(error,()=>load({focus:true}))].filter(Boolean));}}
 load();return node;
}
function populate(select,rows,getValue,getLabel,placeholder='Seleziona'){select.replaceChildren(h('option',{value:'',text:placeholder}),...rows.map(row=>h('option',{value:getValue(row),text:getLabel(row)})));}
function populateScope(organization, location, options, onChange = () => {}) {
 populate(organization,options.organizations,row=>row.public_id,row=>labelWithCode(row.name,row.code));
 organization.disabled=options.organizations.length===0;
 function updateLocations() {
  const rows=options.locations.filter(row=>row.organization_public_id===organization.value);
  location.disabled=rows.length===0;
  const placeholder=!organization.value?'Seleziona prima l’organizzazione':rows.length?'Nessuna sede specifica':'Nessuna sede disponibile';
  populate(location,rows,row=>row.public_id,row=>labelWithCode(row.name,row.code),placeholder);
  onChange();
 }
 organization.onchange=updateLocations;
 updateLocations();
}
const selectedLabel = (select, fallback) => select.value ? select.selectedOptions[0]?.textContent || fallback : fallback;
const inputField=(title,id,name,type='text',required=true)=>h('label',{className:'field'},h('span',{text:title}),h('input',{id,name,type,required,autocomplete:name==='email'?'email':undefined}));
const selectField=(title,id,name,required=false)=>h('label',{className:'field'},h('span',{text:title}),h('select',{id,name,required},h('option',{value:'',text:'Caricamento…'})));
export function administrationNewAccount({api,navigate}){
 const node=root('new');const top=h('header',{className:'admin-detail-heading'},backLink('/administration/users','Utenti'),h('h1',{text:'Nuovo account'}),h('p',{className:'page-intro',text:'Crea un account e assegna il ruolo necessario alla funzione lavorativa.'}));
 const form=h('form',{className:'admin-new-form',noValidate:true});
 const personal=section('Dati account','user-round','Inserisci i dati anagrafici e l’e-mail di lavoro dell’utente.',[h('div',{className:'admin-input-grid'},inputField('Nome','staff-first-name','first_name'),inputField('Cognome','staff-last-name','last_name'),inputField('E-mail di lavoro','staff-email','email','email')),h('div',{className:'admin-support-field'},inputField('Codice dipendente','staff-code','employee_code'))]);
 const roleArea=section('Ruolo assegnato','users','Seleziona il ruolo operativo dell’utente.',[selectField('Ruolo','staff-role','role_code',true),alertBox('Il ruolo determina le funzioni disponibili e può essere modificato solo dagli amministratori autorizzati.')]);
 const scope=section('Ambito organizzativo','building','Definisci l’ambito operativo dell’utente.',[selectField('Organizzazione','staff-organization','organization_public_id',true),selectField('Sede','staff-location','location_public_id')]);
 const submit=h('button',{className:'button admin-submit',type:'submit',text:'Crea account'});
 const activation=section('Attivazione account','mail','L’utente riceverà un invito per attivare il proprio account.',[alertBox('L’utente riceverà un invito per attivare l’account e impostare la propria password. L’amministratore non sceglie la password.'),h('div',{className:'admin-form-actions'},link('/administration/users','Annulla','button button--secondary'),submit)]);
 roleArea.classList.add('admin-stage-role');
 scope.classList.add('admin-stage-scope');
 const optionsStatus=h('div',{className:'admin-options-status'});
 form.append(optionsStatus,scope,roleArea,personal,activation);
 const hints=section('Informazioni utili','info',null,[h('div',{className:'admin-hints'},...[
 ['user-round','Ogni account ha un solo ruolo operativo assegnato.'],['lock','L’utente non sceglie e non può modificare il proprio ruolo.'],['users','Assegna solo i privilegi necessari alla funzione lavorativa.']].map(([ic,txt])=>h('div',{className:'admin-hint'},icon(ic),h('p',{text:txt}))),h('p',{text:'La gestione dei ruoli e degli accessi contribuisce alla sicurezza del sistema e alla protezione dei dati.'}))]);
 const success=h('section',{className:'admin-card admin-created',hidden:true,role:'status'},h('div',{className:'admin-success-title'},icon('circle-check-big'),h('h2',{text:'Account creato'})),h('p',{className:'admin-success-text'}),h('a',{className:'button admin-primary-link admin-open-created','data-route':true,href:'#',text:'Apri account'}));
 const side=h('aside',{className:'admin-new-side'},hints,success);
 node.append(h('div',{className:'admin-new-grid'},h('div',{},top,form),side));
 const role=form.querySelector('#staff-role'),org=form.querySelector('#staff-organization'),loc=form.querySelector('#staff-location');
 async function loadOptions() {
  role.disabled=org.disabled=loc.disabled=submit.disabled=true;
  optionsStatus.replaceChildren(loadingState('Caricamento delle opzioni account…'));
  try {
   const options=await api.getProvisioningOptions();
   optionsStatus.replaceChildren();
   populate(role,options.roles,row=>row.code,row=>row.display_name);
   populateScope(org,loc,options);
   role.disabled=options.roles.length===0;
   submit.disabled=org.disabled||role.disabled;
   if(submit.disabled)optionsStatus.append(alertBox('Non ci sono organizzazioni o ruoli disponibili per creare un account.','warning'));
  }catch(error){optionsStatus.replaceChildren(serviceError(error,loadOptions));}
 }
 loadOptions();
 form.onsubmit=async e=>{e.preventDefault();if(submit.disabled)return;if(validationSummary(form))return;const values=Object.fromEntries(new FormData(form));if(!values.location_public_id)values.location_public_id=null;
 setBusy(submit,true);form.querySelector('.service-error')?.remove();form.querySelector('.admin-form-error')?.remove();
 try{const result=await api.provisionStaffAccount(values);const id=result.public_id;const name=[values.first_name,values.last_name].join(' ');const note=success.querySelector('.admin-success-text');const done=result.reissued?'Account già invitato':'Account creato',failed=result.delivery_succeeded===false;
 // An e-mail still INVITED is not a new account: the server only renews its invitation (provision_staff_user).
 success.querySelector('h2').textContent=done;
 note.textContent=result.reissued?`Esisteva già un invito per ${values.email}: ${failed?'l’invio di quello nuovo non è riuscito, verifica la consegna prima di procedere':'è stato predisposto un nuovo invito'} e il precedente non è più valido. Nome e codice già registrati non sono cambiati.`
  :failed?`Account ${name} creato. L’invio dell’invito non è riuscito: verifica la consegna prima di procedere.`:`Account ${name} creato. Invito di attivazione predisposto.`;success.querySelector('a').href=`/administration/users/${id}`;success.hidden=false;setBusy(submit,false);submit.textContent=done;submit.disabled=true;success.scrollIntoView({block:'nearest'});
 }catch(error){const result=commandOutcome(error);const unknown=result==='uncertain'||result==='confirmed';
 const text=result==='conflict'?'Account già esistente. Verifica i dati e riprova.':result==='validation'?'Creazione non completata. Verifica i dati e riprova.'
  :result==='uncertain'?'Creazione non completata o non confermata: l’account potrebbe essere stato creato. Cercalo prima di riprovare.':commandError(error);
 const alert=alertBox(text,'danger');alert.tabIndex=-1;
 form.prepend(h('div',{className:'admin-form-error'},alert,unknown?link('/administration/users','Cerca l’account'):null));setBusy(submit,false);if(result==='confirmed')submit.disabled=true;alert.focus();}}
 return node;
}

export function administrationAssignment({api, id, navigate, session}) {
  const node = root('assignment');
  const body = h('div');
  node.append(backLink(`/administration/users/${id}`, 'Torna all’account'), body);

  async function load() {
    if (id === session?.principal?.public_id) { body.replaceChildren(h('h1', {text:'Cambia assegnazione'}), alertBox(OWN_ACCOUNT)); return; }
    body.replaceChildren(loadingState('Caricamento delle opzioni di assegnazione…'));
    try {
      const [result, options] = await Promise.all([api.getAdminUser(id), api.getProvisioningOptions()]);
      const user = result.payload.data;
      const etag = result.headers.get('ETag');
      const roleField = selectField('Nuovo ruolo', 'assignment-role', 'role_code', true);
      const orgField = selectField('Organizzazione', 'assignment-org', 'organization_public_id', true);
      const locationField = selectField('Sede', 'assignment-location', 'location_public_id');
      const role = roleField.querySelector('select');
      const org = orgField.querySelector('select');
      const loc = locationField.querySelector('select');
      const submit = h('button', {type:'submit', className:'button', text:'Conferma riassegnazione'});
      const current = h('section', {className:'admin-assignment-context','aria-labelledby':'admin-current-assignment'},
        h('h2', {id:'admin-current-assignment',text:'Assegnazione attuale'}), summaryList(accountContext(user)));
      const destination = h('div', {className:'admin-assignment-preview','aria-live':'polite'});
      const target = h('section', {className:'admin-assignment-context','aria-labelledby':'admin-new-assignment'},
        h('h2', {id:'admin-new-assignment',text:'Nuova assegnazione'}), destination);
      const feedback = h('div', {className:'admin-assignment-feedback'});
      const form = h('form', {className:'admin-card admin-assignment-form',noValidate:true},
        h('h1', {text:'Cambia assegnazione'}),
        current,
        alertBox('Un account ha un solo ruolo operativo corrente. Modificarlo revoca tutte le sessioni.', 'warning'),
        h('div', {className:'admin-assignment-fields'}, orgField, locationField, roleField,
          h('div', {className:'field'}, h('label', {for:'assignment-reason',text:'Motivo'}),
            h('input', {id:'assignment-reason',name:'reason_code',type:'text',required:true,maxLength:64,'aria-describedby':'assignment-reason-hint'}),
            h('p', {id:'assignment-reason-hint',className:'field__hint',text:'Codice di lettere maiuscole, cifre e trattini bassi, ad esempio CAMBIO_REPARTO. Non scrivere nomi o dati personali.'}))),
        target, feedback, h('div',{className:'admin-assignment-actions'},submit));
      populate(role, options.roles, row => row.code, row => row.display_name);
      function updateDestination() {
        destination.replaceChildren(summaryList([
          ['Account',user.email],
          ['Organizzazione',selectedLabel(org,'Da selezionare')],
          ['Sede',selectedLabel(loc,org.value?'Nessuna sede specifica':'Da selezionare dopo l’organizzazione')],
          ['Ruolo',selectedLabel(role,'Da selezionare')]
        ]));
      }
      populateScope(org, loc, options, updateDestination);
      loc.onchange = role.onchange = updateDestination;
      role.disabled = options.roles.length===0;
      submit.disabled = org.disabled || role.disabled;
      if (submit.disabled) feedback.append(alertBox('Non ci sono organizzazioni o ruoli disponibili per riassegnare l’account.','warning'));
      form.onsubmit = async event => {
        event.preventDefault();
        if (submit.disabled) return;
        if (validationSummary(form)) return;
        const say = (text) => { const alert = alertBox(text, 'danger'); alert.tabIndex = -1; feedback.replaceChildren(alert); alert.focus(); };
        const values = Object.fromEntries(new FormData(form));
        // C08: the recorded reason is a code (UserRoleRequest pattern), never free text about the person.
        if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(values.reason_code)) { say('Motivo non valido: usa un codice di lettere maiuscole, cifre e trattini bassi (es. CAMBIO_REPARTO).'); return; }
        feedback.replaceChildren();
        setBusy(submit, true);
        if (!values.location_public_id) values.location_public_id = null;
        try {
          await api.reassignAdminUser(id, values, etag);
          navigate(`/administration/users/${id}`, {replace:true});
        } catch (error) {
          setBusy(submit, false);
          submit.disabled = !mayRetry(error);
          if (error.status===412) feedback.replaceChildren(staleDataAlert(load));
          else say(commandOutcome(error)==='validation' ? 'Motivo non valido o dati non accettati: nulla è stato modificato.' : commandError(error));
        }
      };
      body.replaceChildren(form);
    } catch (error) {
      body.replaceChildren(serviceError(error, load));
    }
  }

  load();
  return node;
}
export function administrationRoles({api}){
 const node=root('roles');const body=h('div',{},loadingState());
 node.append(heading('Ruoli','Catalogo dei ruoli disponibili. Ogni account ha una sola assegnazione operativa corrente.'),body);
 async function load(){try{const result=await api.listAdminRoles();body.replaceChildren(table([{label:'Ruolo',key:'display_name'},{label:'Codice',key:'code'}],result.payload.items));}catch(error){body.replaceChildren(serviceError(error,load));}}
 load();return node;
}
export function administrationSessions({api}) {
 return administrationUsers({api, mode: 'sessions'});
}
