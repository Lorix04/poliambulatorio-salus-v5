/** F43 Governance — metadata-only UI on the existing V2 capability-scoped API.
 * Do not invent mutating endpoints or expose clinical contents to governance roles.
 */
import { alertBox, confirmationDialog, dataTable, emptyState, formatDate, h, labelWithCode, loadingState, mountDialog, pageHeader, pagination, serviceError, setBusy, statusBadge } from './components.mjs';
import { METADATA_LABELS, UUID_PATTERN, manifestMatches, metadataValue, reachableEvents, reachableTargets, reasonWords } from './audit-registry.mjs';
import { icon } from './icons.mjs';
import { auditDayBoundary, blocksRetry, busyText, commandOutcome, confirmedText, rateLimitedText, romeDay, sessionText } from './manager-logic.mjs';
import { deactivatePractitioner } from './practitioner-deactivation.mjs';
import { changeLifecycleStep, createLocation, createRoom, createService, lifecycleSteps } from './structure-commands.mjs';

const mk = (tag, cls, ...children) => h(tag, { className: cls }, ...children);
const main = (title, intro) => h('main', { className: 'page-main governance-main', id:'main-content', tabindex:'-1' }, pageHeader(title, intro));
// C07 INT-06: each Health Manager page opens only with the capability its read projection needs (the server checks it
// again on every request; this guard only avoids rendering a page whose data the active role cannot obtain).
export const MANAGER_PAGE_CAPABILITY = Object.freeze({
  'manager-organization': 'organization.read', 'manager-locations-rooms': 'organization.read', 'manager-staff': 'staff.read',
  'manager-services': 'catalog.manage', 'manager-practitioners': 'staff.read', 'manager-availability': 'organization.manage',
  'manager-privacy': 'privacy.notice.manage', 'manager-care-relationships': 'care_relationship.manage',
});
export function managerPageGuard(routeName, store) {
  const capability = MANAGER_PAGE_CAPABILITY[routeName];
  if (!capability || store?.hasCapability?.(capability)) return null;
  const node = main('Funzione non disponibile', 'Il ruolo attivo non dispone dell’autorizzazione necessaria per questa pagina.');
  node.append(emptyState('Nessun dato mostrato', 'Le informazioni di questa pagina non sono disponibili per il ruolo attivo. Torna alla panoramica.'));
  return node;
}
const card = (title, ...children) => mk('section','card gov-card', title ? h('h2', {text:title}) : null, ...children);
const sectionHeading = (glyph,title,description) => mk('div','gov-section-heading',mk('span','gov-section-heading__icon',icon(glyph)),mk('div','gov-section-heading__copy',h('h2',{text:title}),h('p',{text:description})));
const rowIdentity = (glyph,label,abbr='') => mk('span','gov-cell-identity',mk('span','gov-cell-identity__icon',abbr ? h('strong',{text:abbr}) : icon(glyph)),h('strong',{text:label}));
const btn = (label, action, cls='button button--secondary') => h('button',{type:'button',className:cls,text:label,onClick:action});
const action = (label, handler) => btn(label,handler,'button button--secondary gov-mini-button');
const wrap = (title, children) => mk('section','gov-section',h('h2',{text:title}),children);
// C07 rc4 axe landmark-unique: each complementary landmark is named by its heading (a page may show more than one).
// RV-C07-08 N1: a notice inside a detail panel (itself an aside) is a named note, not a complementary landmark nested in one.
const info = (heading, body, nested=false) => h(nested?'div':'aside',{className:'gov-info','aria-label':heading,...(nested?{role:'note'}:{})},icon('info'),mk('div','gov-info__copy',h('strong',{text:heading}),h('p',{text:body})));
const field = (label, input) => h('label',{className:`gov-field${input.type==='search'?' gov-field--search':''}`},h('span',{text:label}),input);
const input = (name, placeholder='',type='search') => h('input',{type,name,placeholder,autocomplete:'off'});
const select = (name, options) => h('select',{name}, ...options.map(([value,label])=>h('option',{value,text:label})));
const anyOpt = [['','Tutti']];
const visible = (value) => value == null || value === '' ? '—' : String(value);
const date = (value) => value ? formatDate(value,{day:'numeric',month:'long',year:'numeric'}) : '—';
// A published notice takes effect on publication until the API exposes a distinct effective date. Drafts do not have a confirmed start date.
const privacyValidFrom = (row) => row.valid_from || row.published_at || null;
const initials = (v) => String(v||'').split(/\s+/).slice(0,2).map(v=>v.charAt(0)).join('').toUpperCase();
const emptyOrTable = (cols, items, title='Nessun risultato') => items.length ? dataTable(cols, items) : emptyState(title,'Nessun elemento corrisponde ai filtri applicati.');
const localSearch = (row, search) => JSON.stringify(row).toLocaleLowerCase('it').includes(search.toLocaleLowerCase('it'));
const rowAction = (label, callback) => action(label,callback);
// F46 — compact, keyboard-accessible pager; same callbacks and disabled
// conditions as the pre-existing pagination component.
const govPager = ({page,hasNext,onPrevious,onNext}) => h('nav',{
  className:'gov-page-nav','aria-label':'Paginazione'},
  h('button',{type:'button',className:'gov-page-arrow',disabled:page<=1,'aria-label':'Pagina precedente',onClick:onPrevious},icon('chevron-left')),
  h('span',{className:'gov-page-current','aria-current':'page',text:String(page)}),
  h('button',{type:'button',className:'gov-page-arrow',disabled:!hasNext,'aria-label':'Pagina successiva',onClick:onNext},icon('chevron-right')));

// C07-T9: a page change replaces the pager; focus returns to the arrow used (or to the current page when that arrow is
// now disabled) and the new page is announced, instead of falling to the document body.
function pagerFocus(){
  let intent=null;
  const announcer=h('p',{className:'sr-only',role:'status'});
  return {announcer,
    go:(direction,callback)=>()=>{intent=direction;callback();},
    restore(root,page){
      if(!intent)return;const direction=intent;intent=null;
      const nav=root.querySelector('.gov-page-nav');if(!nav)return;
      const arrow=nav.querySelector(`button[aria-label="${direction==='next'?'Pagina successiva':'Pagina precedente'}"]`);
      const current=nav.querySelector('.gov-page-current');current.tabIndex=-1;
      (arrow&&!arrow.disabled?arrow:current).focus();
      announcer.textContent=`Pagina ${page}`;
    },
    // A failed page load drops the intent, so a later unrelated render never steals focus.
    reset(){intent=null;},
  };
}

const detailHeading = (title,glyph='file-text') => mk('div','gov-detail-heading',mk('span','gov-detail-heading__icon',icon(glyph)),h('h2',{text:title}));
const detailPanel = (title, description='') => h('aside',{className:'card gov-detail','aria-label':title},detailHeading(title),description ? h('p',{className:'muted',text:description}):null);
function richDetail(entries){return mk('dl','gov-detail-facts',...entries.map(([glyph,label,value])=>mk('div','gov-detail-item',h('dt',{},h('span',{className:'gov-detail-item__icon','aria-hidden':'true'},icon(glyph)),h('span',{text:label})),h('dd',{className:'gov-detail-item__body'},value instanceof Node?value:visible(value)))));}

const dl = (entries) => mk('dl','gov-facts',...entries.flatMap(([k,v])=>[h('dt',{text:k}),h('dd',{},v instanceof Node?v:visible(v))]));
const summary = (title, entries, lead='') => mk('div','gov-detail__content',lead ? h('h3',{text:lead}):null, dl(entries));
// C08-E: a command of the structure pages states its outcome once, on the page, with the focus; `steps` are the buttons of a row.
const orgWide = (session) => Boolean(session?.workplace && session.workplace.location_name == null);
function commandOutcomeLine(){const node=h('p',{role:'status','aria-atomic':'true',className:'gov-command-outcome',tabIndex:-1});return {node,say:(text)=>{node.textContent=text;node.focus();}};}
const stepButtons=({api,resource,row,name,onDone,onStatus,small=true,suffix=null})=>lifecycleSteps(row.status).map(({action:step,label})=>{
  const trigger=h('button',{type:'button',className:`button button--secondary${small?' gov-mini-button':''}`,text:suffix?`${label} ${suffix}`:label,...(suffix?{}:{'aria-label':`${label} ${name}`})});
  trigger.addEventListener('click',()=>(['staff','practitioners'].includes(resource)&&step==='inactivate')
    ?deactivatePractitioner({api,resource,row:{...row,display_name:name},trigger,onDone,onStatus})
    :changeLifecycleStep({api,resource,row,name,action:step,trigger,onDone,onStatus}));
  return trigger;
});
const actionsCell=(...buttons)=>mk('div','gov-row-actions',...buttons.filter(Boolean));
const notice = (text) => h('p',{className:'gov-scope-note',text});
const message = (node,text,tone='danger') => {node.querySelector('.gov-inline-feedback')?.remove();const feedback=mk('div','gov-inline-feedback',alertBox(text,tone));node.prepend(feedback);};
const dialog = (title,children,trigger) => {
  const d=h('dialog',{className:'gov-dialog','aria-label':title},mk('div','gov-dialog__head',h('h2',{text:title}),h('button',{className:'gov-dialog__close',type:'button',text:'×','aria-label':'Chiudi finestra',onClick:()=>d.close()})),mk('div','gov-dialog__content',children));
  mountDialog(d,trigger);return d;
};
const promisePage = (loader, onRows, {page=1, pageSize=25,hideSinglePageFooter=false}={}) => {
  const root=mk('div','gov-paged',loadingState());let current=page;let run=0;
  const load=async(p=current)=>{const call=++run;root.replaceChildren(loadingState());try{const raw=await loader(p,pageSize);if(call!==run||!root.isConnected)return;current=p;const data=raw.payload||raw;const items=data.items||[];const total=Number.isFinite(Number(data.total))?Number(data.total):null;const panel=onRows(items);const footer=mk('div','gov-list-footer',h('span',{text:total!==null?`${total} elementi trovati`:`Pagina ${p}`}),pagination({page:p,hasNext: Boolean(data.links?.next),onPrevious:()=>load(p-1),onNext:()=>load(p+1)}));const onePage=hideSinglePageFooter&&p===1&&!data.links?.next&&total!==null&&total<=pageSize;root.replaceChildren(panel,...(onePage?[]:[footer]));}catch(error){if(call===run&&root.isConnected)root.replaceChildren(serviceError(error,()=>load(p)));}};
  // Asynchronous loading starts after the caller mounts the element.
  queueMicrotask(()=>load(current));root.refresh=()=>load(current);return root;
};

export const auditEvents = Object.freeze({PATIENT_READ:'Lettura dati paziente',ACCESS_DENIED:'Accesso negato',LOGIN_SUCCESS:'Accesso riuscito',LOGIN_FAILED:'Accesso fallito',USER_ROLE_ASSIGNED:'Assegnazione ruolo',USER_ROLE_REASSIGNED:'Cambio ruolo',REPORT_DOWNLOADED:'Download documento',REPORT_FINALIZED:'Referto finalizzato',AUDIT_QUERY:'Consultazione registro',AUDIT_EXPORT_CREATED:'Esportazione audit',
  // C02 / ADR-042 D9: second factor lifecycle and verified alternative login.
  MFA_CHALLENGE_STARTED:'Password verificata, secondo fattore richiesto',MFA_FACTOR_ENROLLED:'Secondo fattore aggiunto',MFA_FACTOR_REVOKED:'Secondo fattore rimosso',MFA_CHALLENGE_SUCCEEDED:'Secondo fattore verificato',
  MFA_CHALLENGE_FAILED:'Secondo fattore non valido',MFA_RECOVERY_CODE_USED:'Codice di recupero usato',MFA_RECOVERY_CODES_REGENERATED:'Codici di recupero rigenerati',
  MFA_FACTORS_RESET:'Secondo fattore reimpostato da amministratore',LOGIN_VERIFIED_ALTERNATIVE:'Accesso con verifica rafforzata',
  SESSION_REVOKED:'Sessioni revocate',AUTH_THROTTLE_ACTIVATED:'Blocco temporaneo dei tentativi',
  // C05.1 C05-XR-02: the Doctor's clinical events are named, not shown as raw codes (the filter list is C09 scope).
  ENCOUNTER_STARTED:'Accesso clinico avviato',ENCOUNTER_COMPLETED:'Accesso clinico completato',ENCOUNTER_ENTERED_IN_ERROR:'Accesso clinico invalidato',
  ENCOUNTER_PARTICIPANT_ASSIGNED:'Infermiere assegnato',ENCOUNTER_PARTICIPANT_ENDED:'Assegnazione infermiere terminata',
  OBSERVATION_CREATED:'Parametro registrato',OBSERVATION_CORRECTED:'Parametro corretto',OBSERVATION_ENTERED_IN_ERROR:'Parametro invalidato',
  CLINICAL_ASSERTION_CREATED:'Allergia, problema o terapia registrati',DOSSIER_READ:'Consultazione dossier clinico',
  // C05.2 ADR-048: assertion lifecycle (verify, refute, correct, entered-in-error, resolve).
  ASSERTION_VERIFIED:'Voce clinica verificata',ASSERTION_REFUTED:'Voce clinica esclusa dopo verifica',ASSERTION_CORRECTED:'Voce clinica corretta',
  ASSERTION_ENTERED_IN_ERROR:'Voce clinica annullata per errore',ASSERTION_RESOLVED:'Voce clinica risolta',
  REPORT_DRAFT_CREATED:'Bozza di referto creata',REPORT_DRAFT_UPDATED:'Bozza di referto aggiornata',REPORT_AMENDED:'Referto rettificato',
  REPORT_ENTERED_IN_ERROR:'Referto invalidato',REPORT_READ:'Consultazione referto',DOCUMENT_UPLOADED:'Documento caricato',
  DOCUMENT_DOWNLOAD:'Download documento',APPOINTMENT_CANCELLED:'Appuntamento annullato',
  // C09: every code the server can write has a name (app/v2/identity/audit.py IDENTITY_AUDIT_CODES).
  DOCUMENT_INTEGRITY_FAILED:'Controllo di integrità del documento non superato',DOCUMENT_ARCHIVED:'Documento archiviato',DOCUMENT_RESTORED:'Documento ripristinato',
  APPOINTMENT_CREATED:'Appuntamento creato',APPOINTMENT_RESCHEDULED:'Appuntamento spostato',PATIENT_CHECKED_IN:'Arrivo del paziente registrato',APPOINTMENT_CHECK_IN_RECTIFIED:'Arrivo del paziente rettificato',
  NO_SHOW_MARKED:'Assenza del paziente registrata',APPOINTMENT_ADMINISTRATIVELY_CLOSED:'Appuntamento chiuso amministrativamente',
  ENCOUNTER_CREATED:'Accesso clinico creato',ENCOUNTER_CANCELLED:'Accesso clinico annullato',CARE_RELATIONSHIP_CREATED:'Relazione di cura creata',CARE_RELATIONSHIP_REVOKED:'Relazione di cura revocata',
  PATIENT_CREATED:'Anagrafica paziente creata',PATIENT_UPDATED:'Anagrafica paziente modificata',PATIENT_RECORD_READ:'Consultazione anagrafica paziente',
  PATIENT_ACCOUNT_LINK_CREATED:'Collegamento account paziente creato',PATIENT_ACCOUNT_LINK_ACTIVATED:'Collegamento account paziente attivato',PATIENT_ACCOUNT_LINK_REVOKED:'Collegamento account paziente revocato',
  PATIENT_ACCOUNT_LINK_RELINK_ISSUED:'Ricollegamento account paziente richiesto',PATIENT_ACCOUNT_LINK_RELINKED:'Account paziente ricollegato',
  PRIVACY_NOTICE_CREATED:'Bozza di informativa creata',PRIVACY_NOTICE_PUBLISHED:'Informativa pubblicata',CONSENT_RECORDED:'Decisione sul consenso registrata',CONSENT_HISTORY_READ:'Consultazione storico consensi',
  PRIVACY_ACCESS_LOG_READ:'Consultazione registro accessi del paziente',
  ORGANIZATION_CREATED:'Organizzazione creata',LOCATION_CREATED:'Sede creata',ROOM_CREATED:'Stanza creata',SPECIALTY_CREATED:'Specialità creata',HEALTHCARE_SERVICE_CREATED:'Prestazione creata',HEALTHCARE_SERVICE_UPDATED:'Prestazione modificata',
  STAFF_MEMBER_CREATED:'Anagrafica del personale creata',PRACTITIONER_CREATED:'Professionista creato',PRACTITIONER_ROLE_CREATED:'Ruolo professionale assegnato',PROFESSIONAL_CREDENTIAL_CREATED:'Titolo professionale registrato',
  PRACTITIONER_SERVICE_CREATED:'Prestazione abilitata al professionista',CLINICAL_CODE_CREATED:'Codice clinico creato',RESOURCE_LIFECYCLE_CHANGED:'Stato della risorsa modificato',
  AVAILABILITY_TEMPLATE_CREATED:'Regola di disponibilità creata',AVAILABILITY_TEMPLATE_DEACTIVATED:'Regola di disponibilità disattivata',AVAILABILITY_EXCEPTION_CREATED:'Eccezione di disponibilità creata',
  AVAILABILITY_EXCEPTION_DEACTIVATED:'Eccezione di disponibilità disattivata',CLOSURE_DAY_CREATED:'Giorno di chiusura creato',CLOSURE_DAY_REVOKED:'Giorno di chiusura revocato',SCHEDULE_BLOCK_CREATED:'Blocco agenda creato',SCHEDULE_BLOCK_CANCELLED:'Blocco agenda annullato',
  LOGOUT:'Uscita dal sistema',ROLE_CONTEXT_CHANGED:'Cambio del contesto di ruolo',AUTH_THROTTLE_SUMMARY:'Riepilogo dei tentativi bloccati',
  USER_CREATED:'Account creato',USER_ACTIVATED:'Account attivato',USER_LOCKED:'Account bloccato',USER_UNLOCKED:'Account sbloccato',USER_SUSPENDED:'Account sospeso',USER_DISABLED:'Account disabilitato',USER_REENABLED:'Account riattivato',
  INVITATION_CREATED:'Invito creato',INVITATION_USED:'Invito usato',PASSWORD_RESET_REQUESTED:'Recupero password richiesto',PASSWORD_RESET_COMPLETED:'Password reimpostata',PASSWORD_CHANGED:'Password cambiata',PASSWORD_CHANGE_FAILED:'Cambio password non riuscito'});
export const roleNames = Object.freeze({DOCTOR:'Medico',NURSE:'Infermiere',PATIENT:'Paziente',RECEPTION:'Reception',AUDITOR:'Auditor',HEALTH_MANAGER:'Health Manager',SYSADMIN:'Amministratore'});
const targetNames = Object.freeze({PATIENT:'Paziente',REPORT:'Referto',SESSION:'Sessione',DOCUMENT:'Documento',USER:'Utente',ENCOUNTER:'Accesso clinico',
  // C05.2 C052-AUD-01: resource type only (never clinical content); lookup is case-insensitive (the server stores model names).
  ALLERGY:'Allergia',PROBLEM:'Problema clinico',MEDICATIONSTATEMENT:'Farmaco dichiarato',OBSERVATION:'Parametro clinico',APPOINTMENT:'Appuntamento',
  ORGANIZATION:'Organizzazione',LOCATION:'Sede',ROOM:'Stanza',SPECIALTY:'Specialità',HEALTHCARESERVICE:'Prestazione',STAFFMEMBER:'Anagrafica del personale',PRACTITIONER:'Professionista',PRACTITIONERROLE:'Ruolo professionale',
  PRACTITIONERSERVICE:'Prestazione abilitata',PROFESSIONALCREDENTIAL:'Titolo professionale',CLINICALCODE:'Codice clinico',PRIVACYNOTICEVERSION:'Informativa privacy',CARERELATIONSHIP:'Relazione di cura',
  AVAILABILITYTEMPLATE:'Regola di disponibilità',AVAILABILITYEXCEPTION:'Eccezione di disponibilità',CLOSUREDAY:'Giorno di chiusura',SCHEDULEBLOCK:'Blocco agenda',PATIENTACCOUNTLINK:'Collegamento account paziente',
  ENCOUNTERPARTICIPANT:'Assegnazione infermiere',USERROLE:'Ruolo utente',REPORTVERSION:'Versione del referto'});
const scopeNames = Object.freeze({LONGITUDINAL:'Longitudinale',FOLLOW_UP:'Follow-up'});
const roomNames = Object.freeze({VISIT:'Visita specialistica',CARDIOLOGY:'Cardiologia',DERMATOLOGY:'Dermatologia'});
export const nameOf = (dict, code) => dict[code] || String(code || '—').replaceAll('_',' ');
export const targetName = (type) => targetNames[String(type || '').toUpperCase()] || nameOf(targetNames, type);
// C09: the register speaks of the days and the hours of the clinic, like its filters, whatever the time zone of the browser.
const romeTime = (value, options) => formatDate(value, {...options, timeZone:'Europe/Rome'});
function showAuditDetail(row,trigger){
  const metadata=Object.entries(row.metadata||{}),known=metadata.filter(([key])=>METADATA_LABELS[key]),unknown=metadata.length-known.length,reason=row.metadata?.reason_code;
  dialog('Dettaglio evento di audit',mk('div','gov-detail-modal',
    dl([['Evento',nameOf(auditEvents,row.event_code)],['Data e ora',`${romeTime(row.occurred_at,{dateStyle:'long',timeStyle:'medium'})} (ora italiana)`],['Esito',statusBadge(row.outcome)],['Ruolo',nameOf(roleNames,row.active_role_code)],['Risorsa',targetName(row.target_type)],
      ...(reason?[['Motivo',reasonWords(reason)]]:[])]),
    h('section',{role:'group','aria-labelledby':'gov-audit-technical-title',className:'gov-audit-technical'},h('h3',{id:'gov-audit-technical-title',text:'Dati tecnici'}),
      dl([['Codice evento',row.event_code],['Tipo di risorsa',row.target_type],['Identificativo risorsa',row.target_public_id],['Identificativo utente che ha agito',row.actor_public_id],...known.map(([key,value])=>[METADATA_LABELS[key],metadataValue(value)]),
        ['Request ID',row.request_id],['Identificativo evento',row.public_id]])),
    unknown?notice(`${unknown===1?'1 dato non riconosciuto non è mostrato':`${unknown} dati non riconosciuti non sono mostrati`}.`):null,
    notice('Questa vista non espone corpi clinici o altri dati sensibili.')
  ),trigger).classList.add('gov-audit-dialog')}
const EXPORT_LIMIT=1000; // app/v2/audit/service.py
const civilDay = (value) => value.split('-').reverse().join('/');      // the date typed in the filter, as the reader wrote it
const count = (value) => Number(value).toLocaleString('it-IT',{useGrouping:'always'});
/** C09: what is certain after an export that gave no file. A repetition is a new export with its own trace, so it is the reader
 * who decides it, from a new dialog, when the first request may have been recorded. */
export function exportFailure(error){
  const outcome=commandOutcome(error);
  if(outcome==='uncertain')return 'Esito non confermato: il file non è arrivato, ma l’esportazione potrebbe essere già stata registrata. Non viene ripetuta da sola: una nuova richiesta sarebbe registrata come un’altra esportazione.';
  if(outcome==='confirmed')return 'La risposta non è leggibile: l’esportazione è stata registrata, ma nessun file è stato salvato. Una nuova richiesta sarebbe registrata come un’altra esportazione.';
  if(outcome==='session')return 'Sessione scaduta: nessuna esportazione è stata eseguita. Accedi di nuovo e ripeti la richiesta.';
  if(outcome==='rate_limited')return rateLimitedText('nessuna esportazione è stata eseguita');
  if(outcome==='busy')return busyText('nessuna esportazione è stata eseguita');
  if(outcome==='validation')return 'Motivo o filtri non accettati: nessuna esportazione è stata eseguita. Correggi il motivo o cambia i filtri.';
  // C10.1 D4 (error-catalog: CSRF/Origin refused, no automatic retry): the page is stale, the reader is not unauthorized.
  if(error?.status===403&&(error.code==='INVALID_CSRF'||error.code==='INVALID_ORIGIN'))return 'La pagina non è più aggiornata: nessuna esportazione è stata eseguita. Ricaricala e riprova.';
  if(error?.status===403)return 'Operazione non autorizzata: nessuna esportazione è stata eseguita.';
  return 'Richiesta rifiutata: nessuna esportazione è stata eseguita.';
}
// The answer arrived, so the export is recorded: what fails afterwards happens in this browser only.
const savedNothing='L’esportazione è stata registrata, ma nessun file è stato salvato da questo browser. Una nuova richiesta sarebbe registrata come un’altra esportazione.';
// RV-C09-05-2: leaving while the export travels loses the file, and the register of the Auditor does not show the export.
const LEAVE_DURING_EXPORT='L’esportazione è in corso. Uscire non annulla la richiesta: l’esportazione potrebbe essere registrata comunque e il file non sarà salvato.';
const fileStamp=(instant)=>{const parts=Object.fromEntries(new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Rome',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).formatToParts(new Date(instant)).map(({type,value})=>[type,value]));
  return `${parts.year}-${parts.month}-${parts.day}-${parts.hour}${parts.minute}${parts.second}`;};
const exportRetry = (error) => ['rate_limited','busy','validation'].includes(commandOutcome(error));
function exportModal({api,holdLeave=()=>()=>{},filters,total,appliedFilters,unapplied=false,trigger,page,onStatus}){
  const content=mk('div','gov-export-form',
    h('p',{className:'muted',text:'Il server esporta solo metadati autorizzati in JSON, massimo 1.000 eventi. Il motivo è obbligatorio e viene registrato nel log audit.'}),
    mk('section','gov-export-summary',h('h3',{text:'Riepilogo esportazione'}),richDetail([['file-text','Filtri applicati',appliedFilters||'Nessuno'],['calendar-days','Eventi trovati',total==null?'Da verificare':count(total)],['file-text','Formato disponibile','JSON · fino a 1.000 eventi']])),
    unapplied?alertBox('Ci sono filtri modificati ma non applicati: l’esportazione usa i filtri applicati, elencati qui sopra. Per usare quelli nuovi, chiudi e premi «Filtra».','warning'):null,
    total>EXPORT_LIMIT?alertBox(`Il file conterrà solo i 1.000 eventi più recenti su ${count(total)}. Per averli tutti, restringi il periodo ed esporta più volte.`,'warning'):null
  );
  const form=h('form',{className:'gov-export-form__fields'},field('Codice motivo dell’esportazione *',h('input',{name:'reason_code',required:true,pattern:'[A-Z0-9_]{1,64}',maxlength:'64',placeholder:'VERIFICA_ACCESSI','aria-describedby':'gov-export-hint'})),h('small',{id:'gov-export-hint',text:'Inserisci un codice da 1 a 64 caratteri, con lettere maiuscole, cifre e trattini bassi. L’esportazione viene registrata nel registro di sicurezza dell’amministratore di sistema, che riconosce VERIFICA_ACCESSI; un altro codice viene registrato ma compare come motivo non riconosciuto.'}));
  const feedback=mk('div','gov-inline-feedback');
  const submit=h('button',{className:'button',type:'submit',text:'Esporta JSON'}),cancel=btn('Annulla',()=>d.close());
  // RV9-3: `data-command-actions` lets mountDialog hold Escape while the request travels; the two ways out are held here.
  form.append(h('div',{className:'gov-export-actions','data-command-actions':''},cancel,submit));content.append(feedback,form);
  const d=dialog('Esporta eventi audit',content,trigger),close=d.querySelector('.gov-dialog__close');
  d.classList.add('gov-audit-dialog');
  let sending=false,blocked=false;
  const say=(text)=>{const alert=alertBox(text,'danger');alert.tabIndex=-1;feedback.replaceChildren(alert);alert.focus();};
  form.onsubmit=async(event)=>{event.preventDefault();if(sending||blocked||!form.reportValidity())return;
    sending=true;feedback.replaceChildren();setBusy(submit,true);cancel.disabled=close.disabled=true;const release=holdLeave('',LEAVE_DURING_EXPORT);let outcome=null,failure=null,received=false;
    try{
      const exportData=await api.exportAuditEvents({...filters,reason_code:form.elements.namedItem('reason_code').value});
      if(!Array.isArray(exportData?.items)||!exportData.manifest)throw Object.assign(Error('invalid export response'),{bodyUnreadable:true});
      received=true;
      const matches=await manifestMatches(exportData);
      if(matches===false){blocked=true;failure='Gli eventi ricevuti non corrispondono al loro manifesto (numero o impronta SHA-256): il file non è stato salvato. L’esportazione è stata registrata.';}
      else if(page.isConnected){
        const {manifest}=exportData,name=`salus-audit-${fileStamp(manifest.created_at||Date.now())}.json`;
        const url=URL.createObjectURL(new Blob([JSON.stringify(exportData,null,2)],{type:'application/json;charset=utf-8'}));const link=h('a',{href:url,download:name});document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
        const found=manifest.total_matching??manifest.row_count;
        outcome=`${manifest.truncated?`Esportazione incompleta: il file ${name} contiene i ${count(manifest.row_count)} eventi più recenti su ${count(found)}.`:`Esportazione inviata al browser: ${manifest.row_count===1?'1 evento':`${count(manifest.row_count)} eventi`} nel file ${name}; controlla i download.`}${
          total!=null&&found!==total?` La consultazione ne mostrava ${count(total)}: il registro è cambiato nel frattempo o i filtri non erano applicati.`:''} ${
          matches?'L’impronta SHA-256 ricalcolata in questo browser corrisponde al manifesto.':'L’impronta SHA-256 non è stata ricalcolata: questo browser non lo consente.'}`;
      }
    }catch(error){blocked=received||!exportRetry(error);failure=received?savedNothing:exportFailure(error);}
    finally{release();sending=false;setBusy(submit,false);submit.disabled=blocked;cancel.disabled=close.disabled=false;if(blocked)cancel.textContent='Chiudi';}
    if(failure){if(d.open)say(failure);else onStatus(failure);}
    else if(outcome){d.close();onStatus(outcome);}
  };
  return d;
}
export function auditorRegistry({api,session,holdLeave}, {exportMode=false}={}){
  const node=main(exportMode?'Esportazioni audit':'Registro audit',exportMode
    ? 'Filtra gli eventi da esportare in JSON.'
    : 'Consulta gli eventi e verifica gli accessi.');
  node.classList.add('gov-audit');
  const start=h('input',{type:'date',name:'from'}),end=h('input',{type:'date',name:'to'});
  const filterSelect = (name, label, items) => {
    const control = select(name, [...anyOpt, ...items]);
    control.setAttribute('aria-label', label);
    return field(label, control);
  };
  const wide=orgWide(session);
  const eventFilter=filterSelect('event_code','Evento',[]);
  eventFilter.querySelector('select').append(...reachableEvents(wide).map(([label,codes])=>h('optgroup',{label},...codes.map(code=>h('option',{value:code,text:nameOf(auditEvents,code)})))));
  const resource=input('target_public_id','');resource.maxLength=64;
  // An error is written next to its own field and announced with it; nothing is sent.
  const problems=new Map();
  // A hint, when given, stays under its field (a placeholder disappears while typing).
  const checked=(label,control,id,hint='')=>{const error=h('span',{id,className:'field__error',hidden:true});problems.set(control,error);const note=hint?h('small',{id:`${id}-hint`,className:'gov-audit-hint',text:hint}):null;if(note)control.setAttribute('aria-describedby',note.id);return mk('div','gov-audit-field',field(label,control),note,error);};
  const problem=(control,text='')=>{const error=problems.get(control),hint=error.previousElementSibling?.id?`${error.previousElementSibling.id} `:'';error.textContent=text;error.hidden=!text;if(text){control.setAttribute('aria-invalid','true');control.setAttribute('aria-describedby',`${hint}${error.id}`);}else{control.removeAttribute('aria-invalid');if(hint)control.setAttribute('aria-describedby',hint.trim());else control.removeAttribute('aria-describedby');}};
  const form=h('form',{className:'gov-filter-card',noValidate:true},mk('div','gov-filter-grid',field('Dal',start),checked('Al',end,'gov-audit-end-error'),
    eventFilter,
    filterSelect('outcome','Esito',[['SUCCESS','Successo'],['FAILURE','Fallito'],['DENIED','Negato']]),
    filterSelect('active_role_code','Ruolo',Object.entries(roleNames)),
    filterSelect('target_type','Tipo di risorsa',reachableTargets(wide).map(type=>[type,targetName(type)]))));
  const query=input('request_id','');query.maxLength=128;
  // Always rendered (visually hidden while empty), so that its first text is announced.
  const exportOutcome=h('p',{role:'status',className:'gov-audit-export-outcome'});
  const formState=()=>JSON.stringify([...new FormData(form)]);let appliedForm=null;
  const exportButton=btn('Esporta JSON',(event)=>{exportOutcome.textContent='';exportModal({api,holdLeave,filters,total:lastTotal,appliedFilters,unapplied:formState()!==appliedForm,trigger:event.currentTarget,page:node,onStatus:(text)=>{exportOutcome.textContent=text;}});},'button');
  exportButton.disabled = true;
  const reset=btn('Azzera filtri',()=>{form.reset();apply();},'gov-reset');
  const refresh=btn('Aggiorna',()=>{page=1;asOf=null;pager.reset();exportOutcome.textContent='';resultHeading.focus();load();});
  const search= h('button',{type:'submit',className:'button',text:'Filtra'});
  form.append(mk('div','gov-filter-toolbar',checked('Identificativo risorsa',resource,'gov-audit-resource-error','Identificativo completo, come nel dettaglio di un evento.'),
    checked('Request ID',query,'gov-audit-request-error','Valore completo, come nel dettaglio di un evento.'),mk('div','gov-filter-buttons',reset,search)));
  appliedForm=formState();      // no filter yet: what the form shows is what is applied
  const filterStatus = h('span', {className:'gov-audit-filter-status', text:'Nessun filtro attivo'});
  const filterSummary = h('summary', {}, h('strong', {text:'Filtri'}), filterStatus);
  const compact = matchMedia('(max-width: 63.99rem)');
  const filterPanel = h('details', {className:'card gov-audit-filters', open: !compact.matches}, filterSummary, form);
  // `asOf` is the instant of the first page as the server declares it: the next pages are read up to it, so an event recorded
  // meanwhile never moves a row from one page to another. A refresh, a new search or a new page size reads the register again.
  let filters={},appliedFilters='',page=1,pageSize=10,lastTotal=null,serial=0,asOf=null;
  const pager=pagerFocus();
  function getFilters(){
    problem(end);problem(resource);
    const values=Object.fromEntries(new FormData(form)),out={};
    const from=auditDayBoundary(values.from),to=auditDayBoundary(values.to, 1),id=values.target_public_id.trim().toLowerCase();
    let wrong=null;
    if(id&&!UUID_PATTERN.test(id)){problem(resource,'Inserisci l’identificativo completo della risorsa, come appare nel dettaglio di un evento.');wrong=resource;}
    if(from&&to&&from>=to){problem(end,'La data finale precede la data iniziale.');wrong=end;}
    if(wrong){wrong.focus();return null;}
    if(from)out.occurred_from=from;if(to)out.occurred_to=to;
    for(const key of ['event_code','outcome','active_role_code','target_type','request_id'])if(values[key]?.trim())out[key]=values[key].trim();
    if(out.request_id&&UUID_PATTERN.test(out.request_id))out.request_id=out.request_id.toLowerCase();     // the server writes them in lower case
    if(id)out.target_public_id=id;
    return out;
  }
  const resultHeading = h('h2', { id:'gov-audit-results-title', tabindex:'-1', text:'Risultati audit' });
  const resultStatus = h('p', { className:'gov-audit-result-status', role:'status', text:'Caricamento eventi…' });
  const readAt = h('p', { className:'gov-audit-read-at' });
  const commands = h('section', { className:'gov-audit-actions', 'aria-labelledby':resultHeading.id },
    mk('div','gov-audit-results-label',resultHeading,resultStatus,readAt),mk('div','gov-audit-commands',refresh,exportButton));
  const result=card();result.classList.add('gov-audit-results');
  const resultBody=mk('div','gov-result-body');result.replaceChildren(resultBody);
  // One voice per reading: the status line; the waiting block inside the results is not a second live region.
  const waiting=()=>{const block=loadingState();block.removeAttribute('role');return block;};
  const load=async({keepSizeFocus=false}={})=>{
    const current=++serial;
    exportButton.disabled = true;
    lastTotal = null;
    resultStatus.textContent = 'Caricamento eventi…';
    readAt.textContent = '';
    resultBody.replaceChildren(waiting());
    try{const query = {...filters, page, page_size: 25}; // Canonical API default; UI can request another bounded page size.
    if (pageSize !== 25) query.page_size = pageSize;
    if (asOf && !(query.occurred_to && new Date(query.occurred_to) <= new Date(asOf))) query.occurred_to = asOf;
    const response=await api.listAuditEvents(query);if(current!==serial||!result.isConnected)return;const payload=response.payload;const data=payload;lastTotal=typeof data.total==='number'?data.total:null;asOf=asOf||data.as_of||null;const cols=[{label:'Data e ora',render:r=>h('span',{id:`gov-audit-when-${r.public_id}`,text:romeTime(r.occurred_at,{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'})})},{label:'Evento',render:r=>h('span',{id:`gov-audit-what-${r.public_id}`,text:nameOf(auditEvents,r.event_code)})},{label:'Ruolo',render:r=>nameOf(roleNames,r.active_role_code)},{label:'Esito',render:r=>statusBadge(r.outcome)},{label:'Risorsa',render:r=>targetName(r.target_type)},{label:'Request ID',render:r=>mk('span','gov-request',r.request_id?.slice(0,8)||'—')},{label:'Azioni',render:r=>{const open=rowAction('Dettagli',(event)=>showAuditDetail(r,event.currentTarget));open.setAttribute('aria-describedby',`gov-audit-when-${r.public_id} gov-audit-what-${r.public_id}`);return open;}}];
    const changePage = delta => { page += delta; resultHeading.focus(); load(); };
    const arrows=govPager({page,hasNext:Boolean(payload.links?.next),onPrevious:pager.go('previous',()=>changePage(-1)),onNext:pager.go('next',()=>changePage(1))});
    const size=select('size',[[10,'10'],[25,'25'],[50,'50'],[100,'100']]);
    size.setAttribute('aria-label','Per pagina');
    size.value=String(pageSize);
    // RV-C09-07-1: some browsers change a closed select at every arrow key; the focus stays on the choice.
    size.onchange=()=>{pageSize=Number(size.value);page=1;asOf=null;pager.reset();load({keepSizeFocus:true})};
    const controls=mk('div','gov-result-head__actions',arrows,field('Per pagina',size));
    resultBody.replaceChildren(data.items.length||appliedFilters?emptyOrTable(cols,data.items,'Nessun evento'):emptyState('Nessun evento','Nel tuo perimetro non risultano eventi registrati.'),controls);
    if(asOf)readAt.textContent=`Situazione alle ${romeTime(asOf,{timeStyle:'medium'})}`;
    pager.restore(resultBody,page);
    if(keepSizeFocus)size.focus();
    const found=lastTotal??data.items.length;
    resultStatus.textContent = found===1?'1 evento trovato':`${count(found)} eventi trovati`;
    exportButton.disabled = false;
    }catch(error){
      if(current!==serial||!result.isConnected)return;
      resultStatus.textContent = 'Risultati non disponibili';
      pager.reset();
      resultBody.replaceChildren(serviceError(error,()=>{resultHeading.focus();load()}));
    }
  };
  const apply = () => {
    const chosen = getFilters();
    if (!chosen) return;
    filters = chosen;
    const values = [
      ['Dal', start.value && civilDay(start.value)], ['Al', end.value && civilDay(end.value)],
      ['Evento', filters.event_code && nameOf(auditEvents, filters.event_code)],
      ['Esito', filters.outcome && form.elements.outcome.selectedOptions[0].textContent],
      ['Ruolo', filters.active_role_code && nameOf(roleNames, filters.active_role_code)],
      ['Tipo di risorsa', filters.target_type && targetName(filters.target_type)],
      ['Identificativo risorsa', filters.target_public_id], ['Request ID', filters.request_id],
    ];
    const active = values.filter(([, value]) => value);
    appliedFilters = active.map(([label, value]) => `${label}: ${value}`).join(' · ');
    filterStatus.replaceChildren('Nessun filtro attivo');
    if (active.length) {
      filterStatus.replaceChildren(...active.flatMap(([label,value],index)=>{
        const line = `${label}: ${value}`;
        return [index ? ' · ' : '',['Request ID','Identificativo risorsa'].includes(label)
          ? h('span',{className:'gov-audit-filter-request',title:line,text:line})
          : line];
      }));
    }
    if (compact.matches && filterPanel.open) {
      filterPanel.open = false;
      resultHeading.focus();
    }
    page = 1;
    asOf = null;
    appliedForm = formState();
    pager.reset();
    exportOutcome.textContent = '';
    load();
  };
  form.onsubmit=e=>{e.preventDefault();apply()};
  // Place the metadata-only notice in the page header (as in the selected Audit A mockup).
  const contextNotice=info('Vista limitata ai metadati',`Solo metadati autorizzati per le attività di verifica. Gli eventi la cui ${wide?'organizzazione':'sede'} non è dimostrabile non sono mostrati.`);
  contextNotice.classList.add('gov-audit-context');
  node.querySelector('.page-header').append(contextNotice);
  node.append(pager.announcer,exportOutcome,mk('div','gov-audit-top',commands,filterPanel,result));
  if(exportMode)node.querySelector('.page-header').append(notice('Le esportazioni non sono una cronologia: il server fornisce il file JSON al momento della richiesta.'));
  queueMicrotask(()=>{if(result.isConnected)load()});return node;
}
export function auditorExports(ctx){return auditorRegistry(ctx,{exportMode:true})}

export function governanceOrganization({api,store,session},{commands=false}={}){
  const node=main('Organizzazione','Dati dell’organizzazione, sedi e stanze nel tuo perimetro.');node.classList.add('gov-organization','gov-manager-page');
  const overview=card('',loadingState());overview.classList.add('gov-organization-hero');
  api.governanceOrganization().then(o=>{if(!overview.isConnected)return;overview.replaceChildren(mk('div','gov-org-hero__identity',mk('span','gov-org-icon',icon('building')),mk('div','gov-org-hero__description',mk('div','gov-org-hero__title',h('h2',{text:o?.name||'Organizzazione'}),statusBadge(o?.status)),h('p',{text:'Struttura sanitaria e organizzativa del poliambulatorio'})),dl([['Codice organizzazione',o?.code],['Stato',statusBadge(o?.status)]])));}).catch(e=>overview.replaceChildren(serviceError(e)));
  // Read-only details open in a dialog: the former unattached panel made “Apri” ineffective.
  const locationDetail = (title, facts, trigger) => dialog(title, richDetail(facts), trigger);
  const outcome=commandOutcomeLine();const manage=commands&&Boolean(store?.hasCapability('organization.manage'));const manageSites=manage&&orgWide(session);
  const reload=()=>{locations.refresh();rooms.refresh();};
  const steps=(resource,r,allowed)=>allowed?stepButtons({api,resource,row:r,name:r.name,onDone:reload,onStatus:outcome.say}):[];
  const locations=pagedList((page)=>api.governanceLocations(page),['Sede','Indirizzo','Stato','Azioni'],r=>[rowIdentity('building',r.name,(r.code||r.name).slice(0,2).toUpperCase()),r.address,statusBadge(r.status),actionsCell(rowAction('Apri',(e)=>locationDetail('Dettaglio sede', [['building','Sede',r.name],['file-text','Codice',r.code],['map-pin','Indirizzo',r.address],['shield-check','Stato',statusBadge(r.status)]],e.currentTarget)),...steps('locations',r,manageSites))],{hideSinglePageFooter:true});
  const rooms=pagedList((page)=>api.governanceRooms(page),['Stanza','Tipo','Sede','Stato','Azioni'],r=>[rowIdentity(r.room_type==='CARDIOLOGY'?'heart-pulse':r.room_type==='DERMATOLOGY'?'shield-check':'door-open',r.name),nameOf(roomNames,r.room_type),r.location_name,statusBadge(r.status),actionsCell(rowAction('Apri',(e)=>locationDetail('Dettaglio stanza', [['door-open','Stanza',r.name],['file-text','Codice',r.code],['file-text','Tipo',nameOf(roomNames,r.room_type)],['building','Sede',r.location_name],['users','Capienza',r.capacity],['shield-check','Stato',statusBadge(r.status)]],e.currentTarget)),...steps('rooms',r,manage))],{hideSinglePageFooter:true});
  // The data a form needs is read when it is opened; without it nothing can be created and the page says so.
  const create=(label,read,open)=>{const trigger=h('button',{type:'button',className:'button'},icon('plus'),h('span',{text:label}));
    trigger.addEventListener('click',async()=>{setBusy(trigger,true);let data;try{data=await read();}catch{data=null;}finally{setBusy(trigger,false);}
      if(!trigger.isConnected)return;if(!data){outcome.say('Impossibile leggere i dati necessari: nulla è stato creato. Riprova.');return;}
      open({...data,api,trigger,onDone:reload,onStatus:outcome.say});});return trigger;};
  if(manage)node.append(mk('div','gov-page-commands',
    manageSites?create('Nuova sede',async()=>({organization:(await api.governanceOrganization()).public_id}),createLocation):null,
    create('Nuova stanza',async()=>({locations:(await careCatalog((page)=>api.governanceLocations(page))).filter((row)=>row.status==='ACTIVE'),roomTypes:await roomTypeOptions(api)}),createRoom)),outcome.node);
  node.append(overview,mk('div','gov-grid gov-grid--side',
    card('',sectionHeading('building','Sedi','Elenco delle sedi operative del poliambulatorio nel tuo perimetro autorizzato.'),locations),
    mk('aside','gov-info gov-info--organization',mk('span','gov-info__badge',icon('info')),mk('div','gov-info__copy',
      h('strong',{text:'Governance organizzativa'}),
      h('p',{text:'Questa sezione permette di consultare i dati organizzativi e di configurazione del poliambulatorio, inclusi sedi, stanze, prestazioni e personale.'}),
      h('p',{text:'Non contiene dati clinici dei pazienti.'}),
      h('p',{text:manage?'Le modifiche vengono registrate. Gli appuntamenti già presenti non vengono annullati né spostati.':'Puoi consultare questi dati: le modifiche spettano a chi gestisce l’organizzazione.'}))),
    card('',sectionHeading('door-open','Stanze','Elenco delle stanze operative e relativa destinazione d’uso.'),rooms)));
  return node;
}
/** Room types: the known ones and those already in use (a service asks for a room of exactly the same type). */
async function roomTypeOptions(api){const used=(await careCatalog((page)=>api.governanceRooms(page))).map((row)=>row.room_type);return [...new Set([...Object.keys(roomNames),...used])].filter(Boolean).map((code)=>[code,nameOf(roomNames,code)]);}
// C07-T11: one tariff format for list and detail (a zero amount is a tariff, a missing one is «Non definita»).
const servicePrice=(r)=>r.price_amount!=null&&r.price_amount!==''?new Intl.NumberFormat('it-IT',{style:'currency',currency:r.price_currency||'EUR'}).format(Number(r.price_amount)):'Non definita';
// Lists rely on server-side pagination; rows are not filtered across pages.
function pagedList(load,labels,cells,options){return promisePage(load,(items)=>emptyOrTable(labels.map((label,i)=>({label,render:row=>{const content=cells(row)[i];return content instanceof Node?content:visible(content)}})),items),options);}
export function governanceServices({api,store,session}){
  const outcome=commandOutcomeLine();const manage=Boolean(store?.hasCapability('catalog.manage'))&&orgWide(session);let reselect=null;
  const node=main('Prestazioni','Catalogo dell’organizzazione. Cerca una prestazione per consultarne durata e tariffa.');node.classList.add('gov-services','gov-manager-page');
  const detail=detailPanel('Dettaglio prestazione','Seleziona una prestazione per visualizzarne i dati.');
  let selectedService=null;function showService(r){selectedService=r.code;detail.replaceChildren(detailHeading('Dettaglio prestazione','file-text'),h('h3',{className:'gov-detail-lead',text:r.name}),statusBadge(r.status),richDetail([['clock','Durata standard',`${r.duration_minutes} minuti`],['file-text','Tariffa corrente',servicePrice(r)],['heart-pulse','Specialità',r.specialty],['file-text','Codice',r.code],['shield-check','Stato',statusBadge(r.status)]]),
    ...(manage?[mk('div','gov-detail-actions',...stepButtons({api,resource:'services',row:r,name:r.name,small:false,onDone:()=>{reselect=r.public_id;load();},onStatus:outcome.say}))]:[]));}
  const results=mk('div','gov-service-results',loadingState());const search=input('search','Cerca prestazione…');const specialty=select('specialty',anyOpt);const status=select('status',[...anyOpt,['ACTIVE','Attive'],['INACTIVE','Inattive']]);
  const filters=mk('div','gov-service-filters',field('Cerca',search),field('Specialità',specialty),field('Stato',status));
  let page=1,current=[],hasNext=false,total=0,serial=0,searchTimer=null;
  const load=async()=>{
    const currentRequest=++serial;
    results.replaceChildren(loadingState());
    try{
      const res=await api.governanceServices(page,{q:search.value.trim()||undefined,specialty:specialty.value||undefined,status:status.value||undefined});
      if(currentRequest!==serial||!results.isConnected)return;
      const data=res.payload;current=data.items;total=data.total;hasNext=Boolean(data.links?.next);
      render();
    }catch(e){if(currentRequest===serial)results.replaceChildren(serviceError(e,load));}
  };
  const render=()=>{
    const list=current;
    results.replaceChildren(emptyOrTable([{label:'Prestazione',key:'name'},{label:'Specialità',key:'specialty'},{label:'Durata',render:r=>`${r.duration_minutes} min`},{label:'Tariffa',render:servicePrice},{label:'Stato',render:r=>statusBadge(r.status)},{label:'Azioni',render:r=>rowAction('Apri',()=>{showService(r);const heading=detail.querySelector('h2');heading.tabIndex=-1;heading.focus();})}],list),mk('div','gov-list-footer',notice(`${total} ${total === 1 ? "prestazione corrispondente" : "prestazioni corrispondenti"} · ricerca sull’intero perimetro autorizzato.`),govPager({page,hasNext,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}})));
    const again=reselect&&list.find(r=>r.public_id===reselect);reselect=null;
    if(again)showService(again);else if(list.length&&!list.some(r=>r.code===selectedService))showService(list[0]);
  };
  const newSearch=()=>{page=1;++serial;results.replaceChildren(loadingState());clearTimeout(searchTimer);searchTimer=setTimeout(load,160);};
  search.addEventListener('input',newSearch);
  [specialty,status].forEach(el=>el.addEventListener('change',()=>{page=1;clearTimeout(searchTimer);load();}));
  if(manage){const trigger=h('button',{type:'button',className:'button'},icon('plus'),h('span',{text:'Nuova prestazione'}));
    trigger.addEventListener('click',async()=>{setBusy(trigger,true);let data=null;
      try{const [organization,specialties,roomTypes]=await Promise.all([api.governanceOrganization(),api.listSpecialties(1,100),roomTypeOptions(api)]);data={organization:organization.public_id,specialties:specialties.payload.items,roomTypes};}catch{data=null;}finally{setBusy(trigger,false);}
      if(!trigger.isConnected)return;if(!data){outcome.say('Impossibile leggere i dati necessari: nulla è stato creato. Riprova.');return;}
      createService({...data,api,trigger,onDone:()=>load(),onStatus:outcome.say});});
    node.append(mk('div','gov-page-commands',trigger),outcome.node);}
  node.append(mk('div','gov-grid gov-grid--side',card('Prestazioni',filters,results),card('Specialità',mk('div','gov-specialties',loadingState()),h('p',{className:'muted',text:'Catalogo in sola consultazione.'})),detail));
  // C07-T11: the specialty catalog is read once, for the filter and the side card, and independently of the services list
  // (its failure no longer hides the list; the filter then offers «Tutti» only).
  const specBox=node.querySelector('.gov-specialties');
  const loadSpecialties=()=>{specBox.replaceChildren(loadingState());api.listSpecialties(1,100).then(r=>{if(!specBox.isConnected)return;const rows=r.payload.items;specBox.replaceChildren(...rows.map(x=>mk('div','gov-specialty-row',icon('heart-pulse'),h('span',{text:x.name}))));if(specialty.options.length===1)for(const row of rows)specialty.append(h('option',{value:row.name,text:row.name}));}).catch(e=>{if(specBox.isConnected)specBox.replaceChildren(serviceError(e,loadSpecialties));});};
  loadSpecialties();
  queueMicrotask(()=>load());return node;
}
export function governancePractitioners({api,store,session}){
 const node=main('Professionisti','Consulta assegnazioni, qualifiche e abilitazioni professionali.');node.classList.add('gov-practitioners','gov-manager-page');
 // DEC-C07-01/06: deactivation only for an organization-wide manager (the server refuses a site-bound one anyway).
 const canDeactivate=Boolean(store?.hasCapability('staff.manage')&&session?.workplace&&session.workplace.location_name==null);
 const outcome=h('p',{role:'status','aria-atomic':'true',className:'gov-practitioner-outcome',tabIndex:-1});let reselect=null;
 const listing=select('listing',[['current','Attuali'],['archived','Archiviati']]);
 const search=input('search','Cerca professionista…'),specialty=select('specialty',anyOpt),location=select('location',anyOpt),credential=select('credential',[...anyOpt,['VALID','Valida'],['EXPIRED','Scaduta'],['PENDING','In verifica']]);
 const filters=mk('div','gov-filter-panel',field('Ricerca',search),mk('div','gov-filter-grid gov-filter-grid--three',field('Specialità',specialty),field('Sede',location),field('Credenziale',credential),field('Elenco',listing)),notice('La sede filtra le assegnazioni nella pagina corrente.'));
 const detail=detailPanel('Dettaglio professionista','Seleziona un professionista per visualizzare abilitazioni e scadenze.');const root=mk('div','gov-practitioner-list',loadingState());let page=1,current=[],hasNext=false,run=0;const pager=pagerFocus();
 // R01-E: the projection of a site has no registration data and marks the links that start later; absent fields are not shown.
 const future=r=>r.membership==='FUTURE'&&r.membership_from?date(r.membership_from):null;
 function show(r){
  const c=(r.credentials||[])[0];
  // Keep all existing credential fields, but group them in one visual section
  // instead of adding two extra rows missing from the reference mockup.
  const credential=mk('div','gov-credential-composite',c?statusBadge(c.status):h('span',{text:'Nessuna'}),
    mk('span','gov-credential-meta',h('strong',{text:'Scadenza: '}),date(c?.valid_until)),
    'registration_number' in r?mk('span','gov-credential-meta',h('strong',{text:'Iscrizione: '}),`${r.registration_scheme||'—'} · ${r.registration_number||'—'}`):null);
  const named=(x,name)=>name&&x.valid_from&&romeDay(new Date(x.valid_from))>romeDay()?`${name} (dal ${date(x.valid_from)})`:name;
  const services=(r.services||[]).map(x=>named(x,x.name)).filter(Boolean);
  detail.replaceChildren(detailHeading('Dettaglio professionista','user-round'),
    mk('div','gov-person-header',mk('span','gov-avatar',initials(r.display_name)),mk('div','',h('h3',{text:r.display_name}),statusBadge(r.status),h('p',{className:'gov-person-subtitle',text:'Professionista sanitario'}),
      future(r)?h('p',{className:'gov-person-subtitle',text:`In questa sede dal ${future(r)}`}):null,
      r.also_at_other_sites?h('p',{className:'gov-person-subtitle',text:'Attivo anche in altre sedi'}):null)),
    richDetail([['heart-pulse','Specialità',(r.roles||[]).map(v=>named(v,v.specialty)).filter(Boolean).join(', ')],
      ['map-pin','Sedi',(r.roles||[]).map(v=>named(v,v.location)).filter(Boolean).join(', ')],
      ['file-text','Prestazioni abilitate',services.length?mk('ul','gov-enabled-services',...services.map(name=>h('li',{text:name}))):'Nessuna'],
      ['shield-check','Credenziale professionale',credential]]));
  if(canDeactivate&&r.status==='ACTIVE'){const trigger=h('button',{type:'button',className:'button button--danger',text:'Disattiva professionista'});
   trigger.addEventListener('click',()=>deactivatePractitioner({api,row:r,trigger,onDone:()=>{reselect=r.public_id;load();},onStatus:(text)=>{outcome.textContent=text;outcome.focus();}}));
   detail.append(mk('div','gov-detail-actions',trigger));}
  else if(canDeactivate)detail.append(mk('div','gov-detail-actions',...stepButtons({api,resource:'practitioners',row:r,name:r.display_name,small:false,suffix:'professionista',onDone:()=>{reselect=r.public_id;load();},onStatus:(text)=>{outcome.textContent=text;outcome.focus();}})));
 }
 function fillOpts(items){if(specialty.options.length!==1)return;for(const [selectEl,values] of [[specialty,new Set(items.flatMap(r=>(r.roles||[]).map(x=>x.specialty).filter(Boolean)))],[location,new Set(items.flatMap(r=>(r.roles||[]).map(x=>x.location).filter(Boolean)))]])for(const v of [...values].sort())selectEl.append(h('option',{value:v,text:v}));}
 function render(){const found=current.filter(r=>localSearch(r.display_name,search.value)&&(!specialty.value||(r.roles||[]).some(x=>x.specialty===specialty.value))&&(!location.value||(r.roles||[]).some(x=>x.location===location.value))&&(!credential.value||(r.credentials||[]).some(x=>x.status===credential.value)));
  root.replaceChildren(h('h2',{text:`Professionisti (${found.length})`}),emptyOrTable([{label:'Professionista',key:'display_name'},{label:'Specialità',render:r=>(r.roles||[]).map(x=>x.specialty).filter(Boolean).join(', ')||'—'},{label:'Sede',render:r=>(r.roles||[]).map(x=>x.location).filter(Boolean).join(', ')||'—'},{label:'Credenziale',render:r=>(r.credentials||[])[0]?statusBadge(r.credentials[0].status):'—'},{label:'Scadenza',render:r=>date((r.credentials||[])[0]?.valid_until)},{label:'Stato',render:r=>future(r)?mk('span','',statusBadge(r.status),h('span',{className:'muted',text:` Dal ${future(r)}`})):statusBadge(r.status)},{label:'Azioni',render:r=>rowAction('Apri',()=>show(r))}],found),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:pager.go('previous',()=>{page--;load()}),onNext:pager.go('next',()=>{page++;load()})})));pager.restore(root,page);}
 const load=async()=>{const call=++run;root.replaceChildren(loadingState());try{const response=await (listing.value==='archived'?api.governancePractitioners(page,{archived:true}):api.governancePractitioners(page));if(call!==run)return;current=response.payload.items;hasNext=Boolean(response.payload.links?.next);fillOpts(current);render();const again=reselect&&current.find(r=>r.public_id===reselect);reselect=null;if(again)show(again);else if(current.length&&!detail.querySelector('.gov-detail__content'))show(current[0]);else if(!current.length)detail.replaceChildren(detailHeading('Dettaglio professionista'),h('p',{className:'muted',text:'Nessun professionista in questo elenco.'}));}catch(e){if(call!==run)return;pager.reset();root.replaceChildren(serviceError(e,load));}};
 listing.addEventListener('change',()=>{page=1;load();});
 [search,specialty,location,credential].forEach(el=>el.addEventListener(el===search?'input':'change',render));
 node.append(outcome,mk('div','gov-grid gov-grid--side',mk('div','gov-column',card('',filters),card('',root)),detail),pager.announcer);queueMicrotask(load);return node;
}
// C07-T7: publishing replaces the notice shown to patients, so it is confirmed explicitly; the outcome stated is the
// server's (success only from its answer; 412, 409 and a lost answer are told apart and the list is re-read).
const privacyPublishError = (error) => {
  // C07 final N5: 401 and 429 are refused before any change, so they are never reported as an uncertain outcome.
  if (commandOutcome(error) === 'session') return sessionText('nulla è stato pubblicato');
  if (commandOutcome(error) === 'rate_limited') return rateLimitedText('nulla è stato pubblicato');
  if (commandOutcome(error) === 'busy') return busyText('nulla è stato pubblicato');
  if (commandOutcome(error) === 'confirmed') return confirmedText('la versione risulta inviata per la pubblicazione');
  if (error?.status === 412) return 'La versione è stata modificata nel frattempo. Torna indietro: l’elenco viene aggiornato, verifica prima di riprovare.';
  // DEC-C07-16: the notice in force changed after the confirmation; nothing was published, no automatic retry.
  if (error?.status === 409 && error?.code === 'PRIVACY_NOTICE_CURRENT_CHANGED') return 'L’informativa in vigore è cambiata dopo la tua conferma: nulla è stato pubblicato. Torna indietro, verifica la versione in vigore e conferma di nuovo.';
  // 409: INVALID_STATE_TRANSITION (no longer a draft) or another conflict with the current state.
  if (error?.status === 409) return 'La versione non è più una bozza oppure un’altra versione è stata pubblicata nel frattempo. Torna indietro: l’elenco viene aggiornato con lo stato attuale.';
  if (error?.status === 403) return 'Operazione non autorizzata.';
  if (error?.status === 404) return 'Versione non disponibile. Torna indietro: l’elenco viene aggiornato.';
  // RV-C07-08 N4: the request was rejected before any change; it is the only failure that may be corrected and resent.
  if (error?.status === 422) return 'Richiesta non valida: nulla è stato pubblicato. Verifica i dati e riprova.';
  if (commandOutcome(error) !== 'uncertain') return 'Richiesta rifiutata: nulla è stato pubblicato. Torna indietro e verifica l’elenco aggiornato.';   // R02-7
  return 'Esito non confermato: la versione potrebbe essere stata pubblicata. Torna indietro e verifica l’elenco aggiornato prima di riprovare.';
};
/** R02-8: the creation of a draft changes nothing patients see; what is certain is said, and an uncertain creation is checked in
 * the list before another one (the server refuses a second draft with the same code anyway). */
const privacyDraftError = (error) => {
  const outcome = commandOutcome(error); const nothing = 'nulla è stato creato';
  if (outcome === 'session') return sessionText(nothing);
  if (outcome === 'rate_limited') return rateLimitedText(nothing);
  if (outcome === 'busy') return busyText(nothing);
  if (outcome === 'confirmed') return confirmedText('la bozza risulta creata');
  if (outcome === 'uncertain') return 'Esito non confermato: la bozza potrebbe essere stata creata. Chiudi e verifica l’elenco aggiornato prima di riprovare.';
  if (outcome === 'conflict') return 'Codice versione già in uso o stato cambiato. Nulla è stato creato: usa un altro codice.';
  if (error?.status === 403) return 'Operazione non autorizzata. Nulla è stato creato.';
  return 'Dati non accettati. Nulla è stato creato: controlla codice, titolo e testo.';
};
export function governancePrivacy({api, store, session}){
 const node=main('Privacy','Gestisci le versioni dell’informativa privacy pubblicata ai pazienti.');node.classList.add('gov-privacy');
 const canManage=Boolean(store?.hasCapability('privacy.notice.manage'));
 // C07 final F60: publication is organization-wide (privacy/service.py refuses a site-bound manager with 403); the command is
 // offered only with the capability and without a site workplace, the same perimeter test as practitioner deactivation.
 const canPublish=canManage&&Boolean(session?.workplace)&&session.workplace.location_name==null;
 const list=mk('div','gov-privacy-list',loadingState()),current=detailPanel('Informativa attuale','Seleziona una versione.');let page=1,items=[],hasNext=false,selectedPrivacyId=null,run=0;const pager=pagerFocus();
 const feedback=h('p',{className:'gov-privacy-feedback',role:'status',tabIndex:-1});
 const tell=(text)=>{feedback.textContent=text;feedback.focus();};
 const search=input('search','Cerca versione…');
 // EXT-C07-01 / DEC-C07-16: the version in force is asked to the server (never inferred from the page shown) and is the
 // one the confirmation names and sends; if it cannot be determined nothing is opened and nothing is sent.
 async function publish(row,trigger){
  let inForce;
  setBusy(trigger,true);
  try{inForce=await api.getCurrentPrivacyNotice();}
  catch{feedback.textContent='Impossibile verificare quale informativa è in vigore: nulla è stato inviato. Riprova.';if(trigger.isConnected)setBusy(trigger,false);feedback.focus();return;}
  if(trigger.isConnected)setBusy(trigger,false);
  const published=inForce&&inForce.public_id?inForce:null;let failed=false,done=null;
  const d=confirmationDialog({title:`Pubblicare la versione ${row.version_code}?`,
   message:'La versione pubblicata diventa l’informativa mostrata ai pazienti. Le versioni precedenti restano conservate nello storico.',
   confirmLabel:'Pubblica versione',
   contextRows:[['Versione da pubblicare',`${row.version_code} · ${row.title||'—'}`],['Versione in vigore che verrà ritirata',published?`${published.version_code} · ${published.title||'—'}`:'Nessuna versione pubblicata']],
   errorMessage:(error)=>{failed=true;return privacyPublishError(error);},
   // RV-C07-07 F3: after 409/412 or an uncertain outcome the list is re-read on close; only a 422 may be corrected here.
   retryAfter:(error)=>error?.status===422||['rate_limited','busy'].includes(commandOutcome(error)),
   onConfirm:async()=>{
    const result=await api.publishPrivacyNotice(row.public_id,`"privacy-notice:${row.public_id}:${row.version}"`,published?published.public_id:null);
    const data=result?.payload?.data||result?.data||result;
    done={id:data?.public_id||row.public_id,text:data?.status==='PUBLISHED'?`Versione ${data.version_code||row.version_code} pubblicata.`:'Richiesta completata: verifica lo stato nell’elenco aggiornato.'};
   }});
  // R01-BL-06: the dialog closes on the outcome; only then it is said (the page was inert) and the list is read again.
  d.addEventListener('close',()=>{if(done){tell(done.text);load(done.id);return;}if(failed)load(row.public_id);if(!trigger.isConnected)queueMicrotask(()=>{if(feedback.isConnected)feedback.focus();});},{once:true});
 }
 // RV-C07-08 N2: the panel is named by the heading it shows, so a draft is never announced as the notice in force.
 const titleDetail=(title)=>{current.setAttribute('aria-label',title);return detailHeading(title,'file-text');};
 function show(row){selectedPrivacyId=row.public_id;list.querySelectorAll('tbody tr').forEach(tr=>tr.classList.toggle('gov-row-selected',tr.dataset.publicId===row.public_id));current.replaceChildren(titleDetail(row.status==='PUBLISHED'?'Informativa attuale':'Dettaglio informativa'),richDetail([['file-text','Versione',h('strong',{text:row.version_code})],['calendar-days','Pubblicata',date(row.published_at)],['calendar-check','Valida dal',date(privacyValidFrom(row))],['shield-check','Stato',statusBadge(row.status)]]),btn('Visualizza testo',e=>dialog('Testo informativa',mk('div','gov-privacy-text',h('h3',{text:row.title}),h('p',{text:row.body||'Testo non disponibile'})),e.currentTarget)), ...(canPublish&&row.status==='DRAFT'?[btn('Pubblica questa bozza',e=>publish(row,e.currentTarget))]:[]),...(canManage&&!canPublish&&row.status==='DRAFT'?[notice('La pubblicazione è riservata alla Direzione dell’intera organizzazione: la bozza resta disponibile per la revisione.')]:[]),info('Versioni conservate','La pubblicazione di una nuova versione non elimina quelle precedenti.',true));}
 function render(){const found=items.filter(r=>localSearch(`${r.version_code} ${r.title}`,search.value));list.replaceChildren(emptyOrTable([{label:'Versione',key:'version_code'},{label:'Stato',render:r=>statusBadge(r.status)},{label:'Pubblicata',render:r=>date(r.published_at)},{label:'Valida dal',render:r=>date(privacyValidFrom(r))},{label:'Azioni',render:r=>rowAction('Apri',()=>show(r))}],found),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:pager.go('previous',()=>{page--;load()}),onNext:pager.go('next',()=>{page++;load()})})));list.querySelectorAll('tbody tr').forEach((tr,i)=>{tr.dataset.publicId=found[i]?.public_id||'';tr.classList.toggle('gov-row-selected',found[i]?.public_id===selectedPrivacyId);});pager.restore(list,page);}
 // preferredId keeps the version the user acted on in the detail after a re-read (else the published one).
 // EXT-C07-01: a detail is never left showing a version the last read did not return (page change, failed re-read).
 function clearDetail(text){selectedPrivacyId=null;current.replaceChildren(titleDetail('Dettaglio informativa'),h('p',{className:'muted',text}));}
 async function load(preferredId){const call=++run;list.replaceChildren(loadingState());try{const response=await api.governancePrivacyNotices(page);if(call!==run)return;items=response.payload.items;hasNext=Boolean(response.payload.links?.next);render();const chosen=items.find(x=>x.public_id===preferredId)||items.find(x=>x.status==='PUBLISHED');if(chosen)show(chosen);else clearDetail('Seleziona una versione di questa pagina.');}catch(e){if(call!==run)return;pager.reset();clearDetail('Dettaglio non disponibile: l’elenco non è stato aggiornato.');list.replaceChildren(serviceError(e,()=>load(preferredId)));}}
 function createDraft(e){const trigger=e.currentTarget;const form=h('form',{className:'gov-create-form'},field('Codice versione',h('input',{name:'version_code',required:true,pattern:'[A-Za-z0-9._-]+',maxlength:'64'})),field('Titolo',h('input',{name:'title',required:true})),field('Testo dell’informativa',h('textarea',{name:'body',required:true,rows:'8'})));const save=h('button',{type:'submit',className:'button',text:'Crea bozza'});const content=mk('div','',form);const d=dialog('Nuova bozza informativa',content,trigger);
  const slot=mk('div','gov-inline-feedback');const cancel=btn('Annulla',()=>d.close());const actions=mk('div','gov-export-actions',cancel,save);actions.dataset.commandActions='';form.append(slot,actions);
  const close=d.querySelector('.gov-dialog__close');let sending=false,blocked=false,created=null;
  const finish=()=>{if(created){tell(`Bozza ${created} creata: pubblicala quando è pronta.`);page=1;load();}else if(blocked)load();};
  d.addEventListener('close',()=>{if(!sending||created)finish();},{once:true});
  form.onsubmit=async(ev)=>{ev.preventDefault();if(sending||blocked||!form.reportValidity())return;const values=Object.fromEntries(new FormData(form));sending=true;close.disabled=cancel.disabled=true;setBusy(save,true);slot.replaceChildren();
   try{await api.createPrivacyNotice(values);created=values.version_code;if(d.open)d.close();else finish();}
   catch(error){blocked=blocksRetry(commandOutcome(error))&&error?.status!==409;if(!d.open){tell(privacyDraftError(error));finish();return;}const alert=alertBox(privacyDraftError(error),'danger');alert.tabIndex=-1;slot.replaceChildren(alert);alert.focus();}
   finally{sending=false;close.disabled=cancel.disabled=false;setBusy(save,false);save.disabled=blocked;}};}
 if(canManage)node.querySelector('.page-header .cluster').append(btn('＋ Nuova versione',createDraft,'button'));
 node.append(feedback,mk('div','gov-grid gov-grid--side',card('Informative privacy',field('Ricerca',search),list),current),pager.announcer);search.addEventListener('input',render);queueMicrotask(()=>load());return node;
}
const careDate = (value) => value ? `${formatDate(value, {dateStyle:'medium', timeStyle:'short', timeZone:'UTC'})} UTC` : '—';

async function careCatalog(loadPage) {
  const rows = [];
  for (let page = 1; ; page++) {
    const {payload} = await loadPage(page);
    rows.push(...payload.items);
    if (!payload.links?.next) return rows;
  }
}

// C07-T10: each refusal of the care-relationship API is told apart (docs/v2/error-catalog.md); 409 and 412 also re-read
// the list behind the dialog, so the state the user returns to is the server's.
// C07 final N5: the class of the failure comes from commandOutcome (manager-logic.mjs); 401 and 429 have their own text.
function careCommandError(error) {
  const outcome = commandOutcome(error);
  if (outcome === 'confirmed') return 'Richiesta accettata dal server, ma la risposta non è leggibile: non ripetere la richiesta. L’elenco viene riletto per mostrare lo stato attuale.';
  if (outcome === 'uncertain') return 'Esito della richiesta non confermato: l’operazione potrebbe essere stata eseguita. Non ripetere la richiesta: l’elenco viene riletto per verificare.';
  if (outcome === 'session') return sessionText();
  if (outcome === 'rate_limited') return rateLimitedText();
  if (error.status === 403) return 'Operazione non autorizzata.';
  if (error.status === 404) return 'Paziente, professionista, sede o relazione non disponibile.';
  // EXT-C07-02: the refusal itself is stated here; whether the list was re-read is reported separately (careRereadStatus).
  if (error.status === 412) return 'La relazione è stata modificata nel frattempo: questa richiesta non ha modificato nulla.';
  if (error.status === 409 && error.code === 'CARE_RELATIONSHIP_CONFLICT') return 'Esiste già una relazione efficace che copre questo periodo: questa richiesta non ha creato nulla.';
  if (error.status === 409) return 'La relazione non è più attiva o lo stato non consente l’operazione: questa richiesta non ha modificato nulla.';
  if (error.status === 422 && error.code === 'CARE_LOCATION_REQUIRED') return 'Seleziona la sede della relazione: il professionista non ha una sede di riferimento.';
  if (error.status === 422) return 'Verifica identificativi, sede, periodo e codice motivo.';
  return 'Richiesta rifiutata: nulla è stato modificato.';
}

// C07 final B2: manual revocation of a longitudinal relationship takes one of six closed administrative reasons (no free
// text reaches the audit trail); automatic revocations keep their internal codes and are not offered here.
export const CARE_REVOKE_REASONS = [
  ['END_OF_CARE', 'Presa in carico conclusa'],
  ['PATIENT_REQUEST', 'Richiesta del paziente (validata)'],
  ['PRACTITIONER_UNAVAILABLE', 'Professionista non più disponibile'],
  ['CREATED_IN_ERROR', 'Relazione creata per errore'],
  ['DUPLICATE_RELATIONSHIP', 'Relazione duplicata'],
  ['ADMINISTRATIVE_CORRECTION', 'Correzione amministrativa'],
];

// C07 final N5: after an uncertain outcome the re-read list is compared with the relationship the command was about.
// The text reports what the list shows, never that this request succeeded or failed.
function careReconciliation(before, found) {
  if (found?.status === 'REVOKED') return 'Elenco aggiornato: la relazione risulta revocata. Chiudi e verifica il dettaglio.';
  if (found && found.status === before.status && found.version === before.version)
    return 'Elenco aggiornato: la relazione risulta ancora attiva e invariata, la revoca non risulta applicata. Chiudi e, se serve, riapri la revoca dall’elenco aggiornato.';
  return 'Impossibile stabilire l’esito dall’elenco aggiornato: chiudi e verifica la relazione prima di decidere.';
}

function careCommandDialog({title, content, trigger, submitLabel, cancelFirst = false, missingFocus, submit, onDone = () => {}, onConflict = () => {}, onUncertain = null}) {
  const feedback = mk('div', 'gov-inline-feedback');
  const reason = h('select', {name:'reason_code', id:'care-revoke-reason', required:true, 'aria-describedby':'care-reason-hint'},
    h('option', {value:'', text:'Seleziona un motivo'}), ...CARE_REVOKE_REASONS.map(([value, text]) => h('option', {value, text})));
  // An explicit label (not a wrapping one): the accessible name is exactly «Motivo della revoca», without the option text.
  const form = mk('form', 'gov-create-form', content, feedback,
    mk('div', 'gov-field', h('label', {for:reason.id, text:'Motivo della revoca'}), reason),
    h('small', {id:'care-reason-hint', className:'muted', text:'Motivo amministrativo dall’elenco: nessun testo libero viene registrato.'}));
  const save = h('button', {type:'submit', className:cancelFirst?'button button--danger':'button', text:submitLabel});
  const cancel = btn('Annulla', () => modal.close());
  const actions = mk('div', 'gov-export-actions', cancel, save);
  actions.dataset.commandActions = '';   // a running command holds the dialog (mountDialog)
  form.append(actions);
  const modal = dialog(title, form, trigger);
  let pending = false, blocked = false, done = null;
  const close = modal.querySelector('.gov-dialog__close');
  // R01-BL-06: the dialog closes on the outcome; only then it is said (the page was inert) and the list is read again.
  modal.addEventListener('close', () => { if (done) onDone(done.result); else if (!trigger.isConnected) missingFocus(); }, {once:true});
  (cancelFirst ? cancel : reason).focus();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (pending || blocked || !form.reportValidity()) return;
    const values = Object.fromEntries(new FormData(form));
    pending = true;
    close.disabled = cancel.disabled = true;
    setBusy(save, true);
    feedback.replaceChildren();
    try {
      done = {result: await submit(values)};
      if (modal.open) modal.close(); else onDone(done.result);
    } catch (error) {
      const outcome = commandOutcome(error);
      blocked = blocksRetry(outcome);
      if (modal.open) {
        const alert = alertBox(careCommandError(error), 'danger');
        alert.tabIndex = -1;
        feedback.replaceChildren(alert);
        alert.focus();
      }
      if (outcome === 'conflict' || ((outcome === 'uncertain' || outcome === 'confirmed') && onUncertain)) {
        // N5 "re-read in progress", then "re-read failed", "reconciled" or "cannot reconcile".
        const reread = h('p', {role:'status', text:'Aggiornamento dell’elenco in corso…'});
        if (modal.open) feedback.append(reread);
        if (outcome === 'conflict') {
          const refreshed = await onConflict();
          reread.textContent = refreshed ? 'Elenco aggiornato con lo stato attuale: chiudi e verifica prima di decidere.'
            : 'Aggiornamento dell’elenco non riuscito: chiudi e ricarica l’elenco prima di decidere.';
        } else {
          const result = await onUncertain();
          reread.textContent = result ? careReconciliation(result.before, result.found)
            : outcome === 'confirmed' ? 'Aggiornamento dell’elenco non riuscito: la revoca è stata accettata dal server, ma l’elenco mostrato non è aggiornato. Chiudi e ricarica l’elenco.'   // R02-7
            : 'Aggiornamento dell’elenco non riuscito: l’esito resta non confermato. Chiudi e ricarica l’elenco prima di decidere.';
        }
      }
    } finally {
      pending = false;
      close.disabled = cancel.disabled = false;
      setBusy(save, false);
      if (blocked) save.disabled = true;
    }
  });
  return {modal, save, feedback};
}

export function governanceCareRelationships({api, store}){
  const node = main('Relazioni assistenziali', 'Consulta e gestisci le relazioni assistenziali nel tuo ambito.');
  node.classList.add('gov-relationships','gov-manager-page');
  const canManage = store.hasCapability('care_relationship.manage');
  const search = input('search', 'Cerca paziente o professionista…');
  const type = select('type', [...anyOpt, ['LONGITUDINAL','Longitudinale'], ['FOLLOW_UP','Follow-up']]);
  const status = select('status', [...anyOpt, ['ACTIVE','Attive'], ['EXPIRED','Scadute'], ['REVOKED','Revocate']]);
  const practitioner = select('practitioner', anyOpt);
  const root = mk('div', 'gov-relationship-list', loadingState());
  const detail = detailPanel('Dettaglio relazione', 'Seleziona una relazione assistenziale.');
  const feedback = h('p', {role:'status', tabIndex:-1});
  let page = 1, items = [], selectedId, requestNumber = 0, hasNext = false, loading = true;
  const pager = pagerFocus();
  let sites;
  const focusDetail = () => {
    const heading = detail.querySelector('h2');
    heading.tabIndex = -1;
    heading.focus();
  };
  const siteLabel = (row) => {
    if (row.scope_level === 'UNRESOLVED') return 'Sede non determinata';
    if (row.scope_level === 'ORGANIZATION') return 'Organizzazione';
    return sites?.get(row.location_public_id) || row.location_public_id || 'Sede non disponibile';
  };

  function show(row) {
    selectedId = row?.public_id;
    if (!row) {
      detail.replaceChildren(detailHeading('Dettaglio relazione', 'users'), h('p', {text:'Seleziona una relazione assistenziale.'}));
      return;
    }
    detail.replaceChildren(detailHeading('Dettaglio relazione','users'), richDetail([
      ['user-round','Paziente',mk('span','gov-detail-person',h('strong',{text:row.patient?.display_name}),
        h('small',{text:row.patient?.date_of_birth ? `Nato/a il ${date(row.patient.date_of_birth)}` : 'Anagrafica riservata'}))],
      ['user-round','Professionista',h('strong',{text:row.practitioner?.display_name})],
      ['file-text','Tipo',nameOf(scopeNames,row.scope)],
      ['map-pin','Ambito',siteLabel(row)],
      ['calendar-days','Periodo',`${careDate(row.valid_from)} – ${row.valid_until ? careDate(row.valid_until) : 'senza termine'}`],
      ['shield-check','Stato',statusBadge(row.status)],
    ]));
    if (row.scope_level === 'UNRESOLVED') {
      detail.append(info('Sede non determinata', 'Lo storico resta consultabile. Una relazione manuale con sede non determinata non concede accesso clinico.', true));
    }
    if (canManage && row.scope === 'LONGITUDINAL' && row.source === 'MANUAL' && row.status === 'ACTIVE') {
      detail.append(btn('Revoca relazione', event => revoke(row, event.currentTarget), 'button button--danger'));
    }
  }

  function render() {
    if (loading) return;
    const rows = items.filter(row => localSearch(`${row.patient?.display_name} ${row.practitioner?.display_name}`, search.value)
      && (!type.value || row.scope === type.value) && (!status.value || row.status === status.value)
      && (!practitioner.value || row.practitioner?.public_id === practitioner.value));
    root.replaceChildren(emptyOrTable([
      {label:'Paziente',render:row=>row.patient?.display_name}, {label:'Professionista',render:row=>row.practitioner?.display_name},
      {label:'Tipo relazione',render:row=>nameOf(scopeNames,row.scope)}, {label:'Ambito',render:siteLabel}, {label:'Valida dal',render:row=>careDate(row.valid_from)},
      {label:'Valida fino al',render:row=>careDate(row.valid_until)}, {label:'Stato',render:row=>statusBadge(row.status)},
      {label:'Azioni',render:row=>rowAction('Apri',()=>{show(row);focusDetail();})},
    ], rows), mk('div','gov-list-footer', notice('Ricerca e filtri sulla pagina corrente.'),
      govPager({page,hasNext,onPrevious:pager.go('previous',()=>load(page-1)),onNext:pager.go('next',()=>load(page+1))})));
    pager.restore(root, page);
    show(rows.find(row => row.public_id === selectedId) ?? rows[0]);
  }

  async function load(targetPage = page, preferredId = selectedId) {
    const run = ++requestNumber;
    loading = true;
    root.replaceChildren(loadingState());
    show();
    try {
      const [{payload}, locations] = await Promise.all([
        api.governanceCareRelationships(targetPage), sites ? null : careCatalog(api.governanceLocations).catch(() => null),
      ]);
      if (run !== requestNumber || !node.isConnected) return false;
      if (locations) sites = new Map(locations.map(row => [row.public_id, labelWithCode(row.name,row.code)]));
      page = targetPage;
      items = payload.items;
      hasNext = Boolean(payload.links?.next);
      const oldFilter = practitioner.value;
      const practitioners = new Map(items.filter(row=>row.practitioner).map(row=>[row.practitioner.public_id,row.practitioner.display_name]));
      practitioner.replaceChildren(h('option',{value:'',text:'Tutti'}),
        ...[...practitioners].sort((a,b)=>a[1].localeCompare(b[1],'it')).map(([value,text])=>h('option',{value,text})));
      practitioner.value = practitioners.has(oldFilter) ? oldFilter : '';
      selectedId = preferredId;
      loading = false;
      render();
      return true;
    } catch (error) {
      if (run !== requestNumber || !node.isConnected) return false;
      items = [];
      pager.reset();
      root.replaceChildren(serviceError(error, () => load(targetPage, preferredId)));
      return false;
    }
  }

  function afterMutation(result, targetPage, text) {
    search.value = type.value = status.value = practitioner.value = '';
    feedback.textContent = text; feedback.focus();
    load(targetPage, result.public_id);
  }

  function revoke(row, trigger) {
    const before = {status: row.status, version: row.version};   // the state the command was confirmed against
    careCommandDialog({
      title:'Revoca relazione',trigger,submitLabel:'Conferma revoca',cancelFirst:true,missingFocus:focusDetail,onConflict:()=>load(page,row.public_id),
      onUncertain:async()=>(await load(page,row.public_id))?{before,found:items.find(item=>item.public_id===row.public_id)}:null,
      content:[
        h('p',{text:'La revoca termina la relazione e conserva il record nello storico.'}),
        dl([['Paziente',row.patient?.display_name],['Professionista',row.practitioner?.display_name],['Ambito',siteLabel(row)]]),
      ],
      submit:({reason_code})=>api.revokeCareRelationship(row.public_id,reason_code,row.version),
      onDone:(result)=>afterMutation(result,page,'Relazione revocata.'),
    });
  }

  // C07 DEC-C07-04: creating a relationship from the UI would need the patient's identifier typed by hand (ADR-031 §9 asks
  // for a guided, minimized search that does not exist yet). The command stays unavailable here, with its reason stated.
  if (canManage) node.append(info('Nuove relazioni non disponibili da questa pagina',
    'La creazione richiede una ricerca guidata e minimizzata del paziente, non ancora disponibile. Le relazioni esistenti restano consultabili e revocabili.'));
  for (const control of [search,type,status,practitioner]) control.addEventListener(control===search?'input':'change',render);
  node.append(feedback, mk('div','gov-grid gov-grid--side',mk('div','gov-column',
    card('',mk('div','gov-filter-panel',field('Ricerca',search),mk('div','gov-filter-grid gov-filter-grid--three',
      field('Tipo',type),field('Stato',status),field('Professionista',practitioner))),root)),detail), pager.announcer);
  queueMicrotask(()=>load());
  return node;
}

// F43 auxiliary navigation surfaces: each uses existing read-only projections.
// C07-T8 directional overview: documented aggregates from existing read projections, each scoped by the server
// (site scope included) and requested only with its capability. Counts only: no patient identifiers are shown.
const APPOINTMENT_STATUSES=[['BOOKED','Prenotati'],['CHECKED_IN','Accettati'],['FULFILLED','Erogati'],['CANCELLED','Annullati'],['NO_SHOW','Non presentati']];
let kpiSerial=0;
function kpiSection({title,glyph,definition,links=[],load}){
 const id=`gov-kpi-${++kpiSerial}`;let calls=0;
 const body=mk('div','gov-kpi-body',loadingState(`Caricamento: ${title}…`));
 const region=h('section',{className:'card gov-card gov-kpi-section','aria-labelledby':id},
  mk('div','gov-section-heading',mk('span','gov-section-heading__icon',icon(glyph)),mk('div','gov-section-heading__copy',h('h2',{id,text:title}),h('p',{text:definition}))),
  body,links.length?mk('div','gov-kpi-links',...links.map(([href,label])=>h('a',{className:'button button--quiet',href,'data-route':true,text:label}))):null);
 // RV-C07-07 F2: only the latest request renders (a slow answer for a site no longer selected is ignored).
 const run=async()=>{
  const call=++calls;
  body.replaceChildren(loadingState(`Caricamento: ${title}…`));
  try{const entries=await load();if(call!==calls||!region.isConnected)return;
   body.replaceChildren(h('dl',{className:'gov-kpi-grid'},...entries.map(([label,value])=>mk('div','gov-kpi',h('dt',{className:'gov-kpi__label',text:label}),h('dd',{className:'gov-kpi__value',text:Number.isFinite(value)?String(value):'Non disponibile'})))));
  }catch(error){if(call===calls&&region.isConnected)body.replaceChildren(serviceError(error,run,{headingLevel:3}));}
 };
 region.refresh=run;queueMicrotask(run);return region;
}
// EXT-C07-04: a count is shown only when the server sent a non-negative integer; null, "", a missing field, a negative or a
// fractional value is "Non disponibile", never 0. A total that depends on an unavailable count is unavailable too.
export const countOf=(value)=>(typeof value==='number'&&Number.isInteger(value)&&value>=0)?value:NaN;
const sumOf=(values)=>values.every(Number.isFinite)?values.reduce((sum,value)=>sum+value,0):NaN;
export function governanceOverview({api,store,session}){
 const node=main('Panoramica','Indicatori di sintesi del perimetro autorizzato. Ogni valore indica la propria definizione e la fonte.');
 node.classList.add('gov-manager-page','gov-overview');
 const can=(code)=>Boolean(store?.hasCapability(code));
 const today=romeDay();
 const grid=mk('div','gov-grid gov-overview-kpis');
 // DEC-C07-10: an organization-wide manager may narrow the site-scoped aggregates to one site (the server re-checks the
 // site and never widens a site-bound manager). Credentials and structure stay organization-level.
 let site='';const scoped=[];const scope=(region)=>(scoped.push(region),region);
 const orgWide=session?.workplace&&session.workplace.location_name==null&&can('organization.read')&&(can('appointment.manage')||can('care_relationship.manage'));
 if(orgWide){
  const siteSelect=h('select',{name:'overview_site',id:'overview-site'},h('option',{value:'',text:'Tutte le sedi'}));
  const filterBar=mk('div','gov-overview-filter',field('Sede degli indicatori di sede',siteSelect),h('p',{className:'muted',text:'Il filtro riguarda appuntamenti e relazioni assistenziali; credenziali e struttura restano dell’intera organizzazione.'}));
  node.append(filterBar);
  careCatalog(api.governanceLocations).then(rows=>{if(!siteSelect.isConnected)return;siteSelect.append(...rows.map(r=>h('option',{value:r.public_id,text:labelWithCode(r.name,r.code)})));})
   .catch(()=>{siteSelect.disabled=true;filterBar.append(h('p',{className:'muted',text:'Elenco delle sedi non disponibile: gli indicatori restano dell’intera organizzazione.'}));});
  siteSelect.addEventListener('change',()=>{site=siteSelect.value;scoped.forEach(region=>region.refresh());});
 }
 node.append(grid);
 if(can('appointment.manage'))grid.append(scope(kpiSection({title:'Appuntamenti di oggi',glyph:'calendar-days',
  definition:`Appuntamenti del giorno ${date(today)} (calendario Europe/Rome) nel perimetro di sede autorizzato, per stato attuale. Solo totali.`,
  // DEC-C07-17 / EXT-C07-03: one server-side aggregate (counts only) instead of one list request per status.
  load:async()=>{const data=await api.governanceAppointmentCounts(today,site);const totals=APPOINTMENT_STATUSES.map(([status])=>countOf(data?.counts?.[status]));
   return [...APPOINTMENT_STATUSES.map(([,label],i)=>[label,totals[i]]),['Totale',sumOf(totals)]];}})));
 if(can('staff.read'))grid.append(kpiSection({title:'Credenziali professionali',glyph:'shield-check',
  definition:'Professionisti dell’organizzazione per stato della credenziale oggi. In vigore: stato valido, verificata e oggi compreso tra inizio e fine (la stessa regola sulle credenziali usata per le prenotazioni). Scaduta: nessuna in vigore e una è terminata. In scadenza: la copertura, rinnovi contigui compresi, termina entro 30 giorni. Ogni professionista è contato una volta.',
  links:[['/app/manager/practitioners','Apri professionisti']],
  // C07 final EXT-C07-05: one server aggregate (app/v2/governance/kpis.py, same rule and case table as credentialSummary).
  load:async()=>{const counts=(await api.governanceCredentialCounts())?.counts;
   return [['Scadute',countOf(counts?.expired)],['In scadenza entro 30 giorni',countOf(counts?.expiring)],['Non in vigore (revocata, in attesa o futura)',countOf(counts?.not_in_force)],
    ['Valida ma non verificata (non prenotabile)',countOf(counts?.unverified)],['Senza credenziale registrata',countOf(counts?.without)]];}}));
 if(can('care_relationship.manage'))grid.append(scope(kpiSection({title:'Relazioni assistenziali',glyph:'arrow-left-right',
  definition:'Relazioni longitudinali attive che terminano nei prossimi 30 giorni, nel perimetro autorizzato. Solo conteggio: nessun dato dei pazienti è mostrato.',
  links:[['/app/manager/care-relationships','Apri relazioni assistenziali']],
  load:async()=>{const data=await api.governanceCareRelationshipCounts(site);return [['Longitudinali in scadenza entro 30 giorni',countOf(data?.longitudinal_expiring)]];}})));
 // C07 final EXT-C07-05: one server aggregate (GET /governance/structure-counts, organization.read) with one key per list the
 // manager may read; a label is shown only with the capability of its list (catalog.manage for services, RV01-2).
 const structure=can('organization.read')?[['Sedi','locations'],['Stanze','rooms'],can('catalog.manage')&&['Prestazioni','services'],
  can('staff.read')&&['Professionisti','practitioners']].filter(Boolean):[];
 if(structure.length)grid.append(kpiSection({title:'Struttura',glyph:'building',
  definition:'Elementi presenti nel perimetro consentito, in qualsiasi stato.',
  links:[can('organization.read')&&['/app/manager/locations-rooms','Apri sedi e stanze'],can('catalog.manage')&&['/app/manager/services','Apri prestazioni']].filter(Boolean),
  load:async()=>{const data=await api.governanceStructureCounts();return structure.map(([label,key])=>[label,countOf(data?.[key])]);}}));
 node.append(info('Indicatori non disponibili','Accessi clinici in corso e altri dati clinici non sono mostrati: la Direzione non ha accesso al dossier clinico e non esiste una proiezione aggregata autorizzata.'));
 return node;
}
export function governanceLocationsRooms(ctx){
 const node=governanceOrganization(ctx,{commands:true});node.querySelector('.page-header h1').textContent='Sedi e stanze';node.querySelector('.page-intro').textContent='Consulta e gestisci sedi operative, locali e relative destinazioni d’uso.';node.querySelector('.gov-organization-hero')?.remove();return node;
}
export function governanceStaff({api,store,session}){
 const outcome=commandOutcomeLine();const manage=Boolean(store?.hasCapability('staff.manage'))&&orgWide(session);
 const node=main('Staff','Consulta il personale del poliambulatorio nel perimetro autorizzato.');const search=input('search','Cerca nome o codice…');const listing=select('listing',[['current','Attuali'],['archived','Archiviati']]);const root=mk('div','gov-staff-list',loadingState());let page=1,items=[],hasNext=false,run=0;const pager=pagerFocus();
 function render(){const filtered=items.filter(r=>localSearch(`${r.first_name} ${r.last_name} ${r.employee_code}`,search.value));root.replaceChildren(emptyOrTable([{label:'Nome',render:r=>`${r.first_name} ${r.last_name}`},{label:'Codice',key:'employee_code'},{label:'Stato',render:r=>statusBadge(r.status)},...(manage?[{label:'Azioni',render:r=>actionsCell(...stepButtons({api,resource:'staff',row:r,name:`${r.first_name} ${r.last_name}`,onDone:load,onStatus:outcome.say}))}]:[])],filtered),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:pager.go('previous',()=>{page--;load()}),onNext:pager.go('next',()=>{page++;load()})})));pager.restore(root,page);}
 // C07-T9: only the latest request may render (a slow earlier page never replaces a later one).
 async function load(){const call=++run;root.replaceChildren(loadingState());try{const result=await (listing.value==='archived'?api.listStaff(page,25,{archived:true}):api.listStaff(page,25));if(call!==run)return;items=result.payload.items;hasNext=Boolean(result.payload.links?.next);render();}catch(e){if(call!==run)return;pager.reset();root.replaceChildren(serviceError(e,load));}}
 search.addEventListener('input',render);listing.addEventListener('change',()=>{page=1;load();});if(manage)node.append(outcome.node);node.append(card('Personale',manage?field('Elenco',listing):null,field('Ricerca',search),root),pager.announcer);queueMicrotask(load);return node;
}
