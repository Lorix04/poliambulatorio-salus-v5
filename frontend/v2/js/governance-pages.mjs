/** F43 Governance — metadata-only UI on the existing V2 capability-scoped API.
 * Do not invent mutating endpoints or expose clinical contents to governance roles.
 */
import { alertBox, dataTable, emptyState, formatDate, h, labelWithCode, loadingState, mountDialog, pageHeader, pagination, serviceError, setBusy, statusBadge } from './components.mjs';
import { icon } from './icons.mjs';

const mk = (tag, cls, ...children) => h(tag, { className: cls }, ...children);
const main = (title, intro) => h('main', { className: 'page-main governance-main', id:'main-content', tabindex:'-1' }, pageHeader(title, intro));
const card = (title, ...children) => mk('section','card gov-card', title ? h('h2', {text:title}) : null, ...children);
const sectionHeading = (glyph,title,description) => mk('div','gov-section-heading',mk('span','gov-section-heading__icon',icon(glyph)),mk('div','gov-section-heading__copy',h('h2',{text:title}),h('p',{text:description})));
const rowIdentity = (glyph,label,abbr='') => mk('span','gov-cell-identity',mk('span','gov-cell-identity__icon',abbr ? h('strong',{text:abbr}) : icon(glyph)),h('strong',{text:label}));
const btn = (label, action, cls='button button--secondary') => h('button',{type:'button',className:cls,text:label,onClick:action});
const action = (label, handler) => btn(label,handler,'button button--secondary gov-mini-button');
const wrap = (title, children) => mk('section','gov-section',h('h2',{text:title}),children);
const info = (heading, body) => mk('aside','gov-info',icon('info'),mk('div','gov-info__copy',h('strong',{text:heading}),h('p',{text:body})));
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

const detailHeading = (title,glyph='file-text') => mk('div','gov-detail-heading',mk('span','gov-detail-heading__icon',icon(glyph)),h('h2',{text:title}));
const detailPanel = (title, description='') => mk('aside','card gov-detail',detailHeading(title),description ? h('p',{className:'muted',text:description}):null);
function richDetail(entries){return mk('dl','gov-detail-facts',...entries.map(([glyph,label,value])=>mk('div','gov-detail-item',h('dt',{},h('span',{className:'gov-detail-item__icon','aria-hidden':'true'},icon(glyph)),h('span',{text:label})),h('dd',{className:'gov-detail-item__body'},value instanceof Node?value:visible(value)))));}

const dl = (entries) => mk('dl','gov-facts',...entries.flatMap(([k,v])=>[h('dt',{text:k}),h('dd',{},v instanceof Node?v:visible(v))]));
const summary = (title, entries, lead='') => mk('div','gov-detail__content',lead ? h('h3',{text:lead}):null, dl(entries));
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

const auditDayOffset = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/Rome',
  timeZoneName: 'longOffset',
});

function auditDayBoundary(day, daysLater = 0) {
  if (!day) return null;
  // Compute the calendar date in UTC first. Rome's DST transitions do not occur at midnight.
  const midnight = new Date(day + 'T00:00:00Z');
  midnight.setUTCDate(midnight.getUTCDate() + daysLater);
  const offset = auditDayOffset.formatToParts(midnight).find(part => part.type === 'timeZoneName').value;
  const localMidnight = midnight.toISOString().slice(0, -1) + (offset.slice(3) || 'Z');
  return new Date(localMidnight).toISOString();
}

const auditEvents = Object.freeze({PATIENT_READ:'Lettura dati paziente',ACCESS_DENIED:'Accesso negato',LOGIN_SUCCESS:'Accesso riuscito',LOGIN_FAILED:'Accesso fallito',USER_ROLE_ASSIGNED:'Assegnazione ruolo',USER_ROLE_REASSIGNED:'Cambio ruolo',REPORT_DOWNLOADED:'Download documento',REPORT_FINALIZED:'Referto finalizzato',AUDIT_QUERY:'Consultazione registro',AUDIT_EXPORT_CREATED:'Esportazione audit',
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
  DOCUMENT_DOWNLOAD:'Download documento',APPOINTMENT_CANCELLED:'Appuntamento annullato'});
const roleNames = Object.freeze({DOCTOR:'Medico',NURSE:'Infermiere',PATIENT:'Paziente',RECEPTION:'Reception',AUDITOR:'Auditor',HEALTH_MANAGER:'Health Manager',SYSADMIN:'Amministratore'});
const targetNames = Object.freeze({PATIENT:'Paziente',REPORT:'Referto',SESSION:'Sessione',DOCUMENT:'Documento',USER:'Utente',ENCOUNTER:'Accesso clinico',
  // C05.2 C052-AUD-01: resource type only (never clinical content); lookup is case-insensitive (the server stores model names).
  ALLERGY:'Allergia',PROBLEM:'Problema clinico',MEDICATIONSTATEMENT:'Farmaco dichiarato',OBSERVATION:'Parametro clinico',APPOINTMENT:'Appuntamento'});
const scopeNames = Object.freeze({LONGITUDINAL:'Longitudinale',FOLLOW_UP:'Follow-up'});
const roomNames = Object.freeze({VISIT:'Visita specialistica',CARDIOLOGY:'Cardiologia',DERMATOLOGY:'Dermatologia'});
const nameOf = (dict, code) => dict[code] || String(code || '—').replaceAll('_',' ');
const targetName = (type) => targetNames[String(type || '').toUpperCase()] || nameOf(targetNames, type);
const allowedMeta=['reason_code','permission_code','session_count','role_code','delivery_channel_kind'];
function showAuditDetail(row,trigger){dialog('Dettaglio evento di audit',mk('div','gov-detail-modal',
  dl([['Evento',nameOf(auditEvents,row.event_code)],['Data e ora',formatDate(row.occurred_at,{dateStyle:'long',timeStyle:'medium'})],['Esito',statusBadge(row.outcome)],['Ruolo',nameOf(roleNames,row.active_role_code)],['Risorsa',targetName(row.target_type)],['Request ID',row.request_id],['Identificativo evento',row.public_id]]),
  h('h3',{text:'Metadati consentiti'}),
  dl(Object.entries(row.metadata||{}).filter(([key])=>allowedMeta.includes(key)).map(([k,v])=>[k, String(v)]).length?Object.entries(row.metadata||{}).filter(([key])=>allowedMeta.includes(key)).map(([k,v])=>[k,String(v)]):[['Dettagli','Nessun altro metadato disponibile']]),
  notice('Questa vista non espone corpi clinici o altri dati sensibili.')
),trigger).classList.add('gov-audit-dialog')}
function exportModal(api, filters, total, appliedFilters, trigger){
  const content=mk('div','gov-export-form',
    h('p',{className:'muted',text:'Il server esporta solo metadati autorizzati in JSON, massimo 1.000 eventi. Il motivo è obbligatorio e viene registrato nel log audit.'}),
    mk('section','gov-export-summary',h('h3',{text:'Riepilogo esportazione'}),richDetail([['file-text','Filtri applicati',appliedFilters||'Nessuno'],['calendar-days','Eventi trovati',total==null?'Da verificare':total],['file-text','Formato disponibile','JSON · fino a 1.000 eventi']]))
  );
  const form=h('form',{className:'gov-export-form__fields'},field('Codice motivo dell’esportazione *',h('input',{name:'reason_code',required:true,pattern:'[A-Z0-9_]{1,64}',maxlength:'64',placeholder:'VERIFICA_ACCESSI','aria-describedby':'gov-export-hint'})),h('small',{id:'gov-export-hint',text:'Inserisci un codice da 1 a 64 caratteri. Usa solo lettere maiuscole, cifre e trattini bassi (es. VERIFICA_ACCESSI).'}));
  const submit=h('button',{className:'button',type:'submit',text:'Esporta JSON'});form.append(mk('div','gov-export-actions',btn('Annulla',()=>d.close()),submit));content.append(form);
  const d=dialog('Esporta eventi audit',content,trigger);
  d.classList.add('gov-audit-dialog');
  form.onsubmit=async(event)=>{event.preventDefault();if(!form.reportValidity())return;setBusy(submit,true);try{
    const reason=form.elements.namedItem('reason_code').value;
    const exportData=await api.exportAuditEvents({...filters,reason_code:reason});
    if(!exportData || !Array.isArray(exportData.items) || !exportData.manifest)throw Error('invalid export response');
    const payload=new Blob([JSON.stringify(exportData,null,2)],{type:'application/json;charset=utf-8'});
    const url=URL.createObjectURL(payload);const link=h('a',{href:url,download:`salus-audit-${new Date().toISOString().slice(0,10)}.json`});document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
    d.close();
  }catch{message(content,'Export non riuscito: verifica permessi, filtri e connessione.');}finally{setBusy(submit,false);}};
  return d;
}
export function auditorRegistry({api}, {exportMode=false}={}){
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
  // C02: the identity/MFA events are labelled (auditEvents) but not offered here: the scoped Auditor cannot see User-target
  // events (fail-closed ownership scope, app/v2/audit/scope.py); offering them would add unreachable filters (C00 FE-88).
  const codes = ['LOGIN_SUCCESS','LOGIN_FAILED','ACCESS_DENIED','AUDIT_QUERY','AUDIT_EXPORT_CREATED','USER_ROLE_ASSIGNED','REPORT_FINALIZED'];
  const form=h('form',{className:'gov-filter-card'},mk('div','gov-filter-grid',field('Dal',start),field('Al',end),
    filterSelect('event_code','Evento',codes.map(code=>[code,nameOf(auditEvents,code)])),
    filterSelect('outcome','Esito',[['SUCCESS','Successo'],['FAILURE','Fallito'],['DENIED','Negato']]),
    filterSelect('active_role_code','Ruolo',Object.entries(roleNames))));
  const query=input('request_id','Request ID');query.maxLength=128;
  const exportButton=btn('Esporta JSON',(event)=>exportModal(api,filters,lastTotal,appliedFilters,event.currentTarget),'button');
  exportButton.disabled = true;
  const reset=btn('Azzera filtri',()=>{form.reset();apply();},'gov-reset');
  const search= h('button',{type:'submit',className:'button',text:'Filtra'});
  form.append(mk('div','gov-filter-toolbar',field('Request ID',query),mk('div','gov-filter-buttons',reset,search)));
  const filterStatus = h('span', {className:'gov-audit-filter-status', text:'Nessun filtro attivo'});
  const filterSummary = h('summary', {}, h('strong', {text:'Filtri'}), filterStatus);
  const compact = matchMedia('(max-width: 63.99rem)');
  const filterPanel = h('details', {className:'card gov-audit-filters', open: !compact.matches}, filterSummary, form);
  let filters={},appliedFilters='',page=1,pageSize=10,lastTotal=null,serial=0;
  function getFilters(){const values=Object.fromEntries(new FormData(form));const from=auditDayBoundary(values.from),to=auditDayBoundary(values.to, 1);if(from&&to&&from>=to)throw Error('Intervallo di date non valido.');const out={};if(from)out.occurred_from=from;if(to)out.occurred_to=to;for(const key of ['event_code','outcome','active_role_code','request_id'])if(values[key]?.trim())out[key]=values[key].trim();return out;}
  const resultHeading = h('h2', { id:'gov-audit-results-title', tabindex:'-1', text:'Risultati audit' });
  const resultStatus = h('p', { className:'gov-audit-result-status', role:'status', text:'Caricamento eventi…' });
  const commands = h('section', { className:'gov-audit-actions', 'aria-labelledby':resultHeading.id },
    mk('div','gov-audit-results-label',resultHeading,resultStatus),exportButton);
  const result=card();result.classList.add('gov-audit-results');
  const resultBody=mk('div','gov-result-body');result.replaceChildren(resultBody);
  const load=async()=>{
    const current=++serial;
    exportButton.disabled = true;
    lastTotal = null;
    resultStatus.textContent = 'Caricamento eventi…';
    resultBody.replaceChildren(loadingState());
    try{const query = {...filters, page, page_size: 25}; // Canonical API default; UI can request another bounded page size.
    if (pageSize !== 25) query.page_size = pageSize;
    const response=await api.listAuditEvents(query);if(current!==serial||!result.isConnected)return;const payload=response.payload;const data=payload;lastTotal=typeof data.total==='number'?data.total:null;const cols=[{label:'Ora',render:r=>formatDate(r.occurred_at,{hour:'2-digit',minute:'2-digit'})},{label:'Evento',render:r=>nameOf(auditEvents,r.event_code)},{label:'Ruolo',render:r=>nameOf(roleNames,r.active_role_code)},{label:'Esito',render:r=>statusBadge(r.outcome)},{label:'Risorsa',render:r=>targetName(r.target_type)},{label:'Request ID',render:r=>mk('span','gov-request',r.request_id?.slice(0,8)||'—')},{label:'Azioni',render:r=>rowAction('Dettagli',(event)=>showAuditDetail(r,event.currentTarget))}];
    const changePage = delta => { page += delta; resultHeading.focus(); load(); };
    const pager=govPager({page,hasNext:Boolean(payload.links?.next),onPrevious:()=>changePage(-1),onNext:()=>changePage(1)});
    const size=select('size',[[10,'10'],[25,'25'],[50,'50'],[100,'100']]);
    size.setAttribute('aria-label','Per pagina');
    size.value=String(pageSize);
    size.onchange=()=>{pageSize=Number(size.value);page=1;resultHeading.focus();load()};
    const controls=mk('div','gov-result-head__actions',pager,field('Per pagina',size));
    resultBody.replaceChildren(emptyOrTable(cols,data.items,'Nessun evento'),controls);
    resultStatus.textContent = `${lastTotal??data.items.length} eventi trovati`;
    exportButton.disabled = false;
    }catch(error){
      if(current!==serial||!result.isConnected)return;
      resultStatus.textContent = 'Risultati non disponibili';
      resultBody.replaceChildren(serviceError(error,()=>{resultHeading.focus();load()}));
    }
  };
  const apply = () => {
    try {
      filters = getFilters();
      const values = [
        ['Dal', start.value], ['Al', end.value],
        ['Evento', filters.event_code && nameOf(auditEvents, filters.event_code)],
        ['Esito', filters.outcome && form.elements.outcome.selectedOptions[0].textContent],
        ['Ruolo', filters.active_role_code && nameOf(roleNames, filters.active_role_code)],
        ['Request ID', filters.request_id],
      ];
      const active = values.filter(([, value]) => value);
      appliedFilters = active.map(([label, value]) => `${label}: ${value}`).join(' · ');
      filterStatus.replaceChildren('Nessun filtro attivo');
      if (active.length) {
        filterStatus.replaceChildren(...active.flatMap(([label,value],index)=>{
          const line = `${label}: ${value}`;
          return [index ? ' · ' : '',label === 'Request ID'
            ? h('span',{className:'gov-audit-filter-request',title:line,text:line})
            : line];
        }));
      }
      node.querySelector('.gov-inline-feedback')?.remove();
      if (compact.matches && filterPanel.open) {
        filterPanel.open = false;
        resultHeading.focus();
      }
      page = 1;
      load();
    } catch {
      message(node, 'L’intervallo di date non è valido.');
    }
  };
  form.onsubmit=e=>{e.preventDefault();apply()};
  // Place the metadata-only notice in the page header (as in the selected Audit A mockup).
  const contextNotice=info('Vista minimizzata','Solo metadati autorizzati per le attività di verifica.');
  contextNotice.classList.add('gov-audit-context');
  node.querySelector('.page-header').append(contextNotice);
  node.append(mk('div','gov-audit-top',commands,filterPanel,result));
  if(exportMode)node.querySelector('.page-header').append(notice('Le esportazioni non sono una cronologia: il server fornisce il file JSON al momento della richiesta.'));
  queueMicrotask(()=>{if(result.isConnected)load()});return node;
}
export function auditorExports(ctx){return auditorRegistry(ctx,{exportMode:true})}

export function governanceOrganization({api}){
  const node=main('Organizzazione','Dati dell’organizzazione, sedi e stanze nel tuo perimetro.');node.classList.add('gov-organization','gov-manager-page');
  const overview=card('',loadingState());overview.classList.add('gov-organization-hero');
  api.governanceOrganization().then(o=>{if(!overview.isConnected)return;overview.replaceChildren(mk('div','gov-org-hero__identity',mk('span','gov-org-icon',icon('building')),mk('div','gov-org-hero__description',mk('div','gov-org-hero__title',h('h2',{text:o?.name||'Organizzazione'}),statusBadge(o?.status)),h('p',{text:'Struttura sanitaria e organizzativa del poliambulatorio'})),dl([['Codice organizzazione',o?.code],['Stato',statusBadge(o?.status)]])));}).catch(e=>overview.replaceChildren(serviceError(e)));
  // Read-only details open in a dialog: the former unattached panel made “Apri” ineffective.
  const locationDetail = (title, facts, trigger) => dialog(title, richDetail(facts), trigger);
  const locations=pagedList((page)=>api.governanceLocations(page),['Sede','Indirizzo','Stato','Azioni'],r=>[rowIdentity('building',r.name,(r.code||r.name).slice(0,2).toUpperCase()),r.address,statusBadge(r.status),rowAction('Apri',(e)=>locationDetail('Dettaglio sede', [['building','Sede',r.name],['file-text','Codice',r.code],['map-pin','Indirizzo',r.address],['shield-check','Stato',statusBadge(r.status)]],e.currentTarget))],{hideSinglePageFooter:true});
  const rooms=pagedList((page)=>api.governanceRooms(page),['Stanza','Tipo','Sede','Stato','Azioni'],r=>[rowIdentity(r.room_type==='CARDIOLOGY'?'heart-pulse':r.room_type==='DERMATOLOGY'?'shield-check':'door-open',r.name),nameOf(roomNames,r.room_type),r.location_name,statusBadge(r.status),rowAction('Apri',(e)=>locationDetail('Dettaglio stanza', [['door-open','Stanza',r.name],['file-text','Codice',r.code],['file-text','Tipo',nameOf(roomNames,r.room_type)],['building','Sede',r.location_name],['users','Capienza',r.capacity],['shield-check','Stato',statusBadge(r.status)]],e.currentTarget))],{hideSinglePageFooter:true});
  node.append(overview,mk('div','gov-grid gov-grid--side',
    card('',sectionHeading('building','Sedi','Elenco delle sedi operative del poliambulatorio nel tuo perimetro autorizzato.'),locations),
    mk('aside','gov-info gov-info--organization',mk('span','gov-info__badge',icon('info')),mk('div','gov-info__copy',
      h('strong',{text:'Governance organizzativa'}),
      h('p',{text:'Questa sezione permette di consultare i dati organizzativi e di configurazione del poliambulatorio, inclusi sedi, stanze, prestazioni e personale.'}),
      h('p',{text:'Non contiene dati clinici dei pazienti.'}),
      h('p',{text:'Le operazioni di modifica richiedono le autorizzazioni e le API dedicate.'}))),
    card('',sectionHeading('door-open','Stanze','Elenco delle stanze operative e relativa destinazione d’uso.'),rooms)));
  return node;
}
// Lists rely on server-side pagination; rows are not filtered across pages.
function pagedList(load,labels,cells,options){return promisePage(load,(items)=>emptyOrTable(labels.map((label,i)=>({label,render:row=>{const content=cells(row)[i];return content instanceof Node?content:visible(content)}})),items),options);}
export function governanceServices({api}){
  const node=main('Prestazioni','Catalogo dell’organizzazione. Cerca una prestazione per consultarne durata e tariffa.');node.classList.add('gov-services','gov-manager-page');
  const detail=detailPanel('Dettaglio prestazione','Seleziona una prestazione per visualizzarne i dati.');
  let selectedService=null;function showService(r){selectedService=r.code;detail.replaceChildren(detailHeading('Dettaglio prestazione','file-text'),h('h3',{className:'gov-detail-lead',text:r.name}),statusBadge(r.status),richDetail([['clock','Durata standard',`${r.duration_minutes} minuti`],['file-text','Tariffa corrente',r.price_amount!=null?new Intl.NumberFormat('it-IT',{style:'currency',currency:r.price_currency||'EUR'}).format(Number(r.price_amount)):'Non definita'],['heart-pulse','Specialità',r.specialty],['file-text','Codice',r.code],['shield-check','Stato',statusBadge(r.status)]]));}
  const results=mk('div','gov-service-results',loadingState());const search=input('search','Cerca prestazione…');const specialty=select('specialty',anyOpt);const status=select('status',[...anyOpt,['ACTIVE','Attive'],['INACTIVE','Inattive']]);
  const filters=mk('div','gov-service-filters',field('Cerca',search),field('Specialità',specialty),field('Stato',status));
  let page=1,current=[],hasNext=false,total=0,serial=0,searchTimer=null;
  const load=async()=>{
    const currentRequest=++serial;
    results.replaceChildren(loadingState());
    try{
      const [res,sp]=await Promise.all([
        api.governanceServices(page,{q:search.value.trim()||undefined,specialty:specialty.value||undefined,status:status.value||undefined}),
        specialty.options.length===1?api.listSpecialties(1,100):Promise.resolve(null),
      ]);
      if(currentRequest!==serial||!results.isConnected)return;
      const data=res.payload;current=data.items;total=data.total;hasNext=Boolean(data.links?.next);
      if(sp&&specialty.options.length===1)for(const row of sp.payload.items)specialty.append(h('option',{value:row.name,text:row.name}));
      render();
    }catch(e){if(currentRequest===serial)results.replaceChildren(serviceError(e,load));}
  };
  const render=()=>{
    const list=current;
    results.replaceChildren(emptyOrTable([{label:'Prestazione',key:'name'},{label:'Specialità',key:'specialty'},{label:'Durata',render:r=>`${r.duration_minutes} min`},{label:'Tariffa',render:r=>r.price_amount?new Intl.NumberFormat('it-IT',{style:'currency',currency:r.price_currency||'EUR'}).format(Number(r.price_amount)):'Non definita'},{label:'Stato',render:r=>statusBadge(r.status)},{label:'Azioni',render:r=>rowAction('Apri',()=>{showService(r);const heading=detail.querySelector('h2');heading.tabIndex=-1;heading.focus();})}],list),mk('div','gov-list-footer',notice(`${total} ${total === 1 ? "prestazione corrispondente" : "prestazioni corrispondenti"} · ricerca sull’intero perimetro autorizzato.`),govPager({page,hasNext,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}})));
    if(list.length&&!list.some(r=>r.code===selectedService))showService(list[0]);
  };
  const newSearch=()=>{page=1;++serial;results.replaceChildren(loadingState());clearTimeout(searchTimer);searchTimer=setTimeout(load,160);};
  search.addEventListener('input',newSearch);
  [specialty,status].forEach(el=>el.addEventListener('change',()=>{page=1;clearTimeout(searchTimer);load();}));
  node.append(mk('div','gov-grid gov-grid--side',card('Prestazioni',filters,results),card('Specialità',mk('div','gov-specialties',loadingState()),h('p',{className:'muted',text:'Catalogo in sola consultazione.'})),detail));
  const specBox=node.querySelector('.gov-specialties');api.listSpecialties(1,100).then(r=>specBox.replaceChildren(...r.payload.items.map(x=>mk('div','gov-specialty-row',icon('heart-pulse'),h('span',{text:x.name}))))).catch(e=>specBox.replaceChildren(serviceError(e)));
  queueMicrotask(()=>load());return node;
}
export function governancePractitioners({api}){
 const node=main('Professionisti','Consulta assegnazioni, qualifiche e abilitazioni professionali.');node.classList.add('gov-practitioners','gov-manager-page');
 const search=input('search','Cerca professionista…'),specialty=select('specialty',anyOpt),location=select('location',anyOpt),credential=select('credential',[...anyOpt,['VALID','Valida'],['EXPIRED','Scaduta'],['PENDING','In verifica']]);
 const filters=mk('div','gov-filter-panel',field('Ricerca',search),mk('div','gov-filter-grid gov-filter-grid--three',field('Specialità',specialty),field('Sede',location),field('Credenziale',credential)),notice('La sede filtra le assegnazioni nella pagina corrente.'));
 const detail=detailPanel('Dettaglio professionista','Seleziona un professionista per visualizzare abilitazioni e scadenze.');const root=mk('div','gov-practitioner-list',loadingState());let page=1,current=[],hasNext=false;
 function show(r){
  const c=(r.credentials||[])[0];
  // Keep all existing credential fields, but group them in one visual section
  // instead of adding two extra rows missing from the reference mockup.
  const credential=mk('div','gov-credential-composite',c?statusBadge(c.status):h('span',{text:'Nessuna'}),
    mk('span','gov-credential-meta',h('strong',{text:'Scadenza: '}),date(c?.valid_until)),
    mk('span','gov-credential-meta',h('strong',{text:'Iscrizione: '}),`${r.registration_scheme||'—'} · ${r.registration_number||'—'}`));
  const services=(r.services||[]).map(x=>x.name).filter(Boolean);
  detail.replaceChildren(detailHeading('Dettaglio professionista','user-round'),
    mk('div','gov-person-header',mk('span','gov-avatar',initials(r.display_name)),mk('div','',h('h3',{text:r.display_name}),statusBadge(r.status),h('p',{className:'gov-person-subtitle',text:'Professionista sanitario'}))),
    richDetail([['heart-pulse','Specialità',(r.roles||[]).map(v=>v.specialty).filter(Boolean).join(', ')],
      ['map-pin','Sedi',(r.roles||[]).map(v=>v.location).filter(Boolean).join(', ')],
      ['file-text','Prestazioni abilitate',services.length?mk('ul','gov-enabled-services',...services.map(name=>h('li',{text:name}))):'Nessuna'],
      ['shield-check','Credenziale professionale',credential]]));
 }
 function fillOpts(items){if(specialty.options.length!==1)return;for(const [selectEl,values] of [[specialty,new Set(items.flatMap(r=>(r.roles||[]).map(x=>x.specialty).filter(Boolean)))],[location,new Set(items.flatMap(r=>(r.roles||[]).map(x=>x.location).filter(Boolean)))]])for(const v of [...values].sort())selectEl.append(h('option',{value:v,text:v}));}
 function render(){const found=current.filter(r=>localSearch(r.display_name,search.value)&&(!specialty.value||(r.roles||[]).some(x=>x.specialty===specialty.value))&&(!location.value||(r.roles||[]).some(x=>x.location===location.value))&&(!credential.value||(r.credentials||[]).some(x=>x.status===credential.value)));
  root.replaceChildren(h('h2',{text:`Professionisti (${found.length})`}),emptyOrTable([{label:'Professionista',key:'display_name'},{label:'Specialità',render:r=>(r.roles||[]).map(x=>x.specialty).filter(Boolean).join(', ')||'—'},{label:'Sede',render:r=>(r.roles||[]).map(x=>x.location).filter(Boolean).join(', ')||'—'},{label:'Credenziale',render:r=>(r.credentials||[])[0]?statusBadge(r.credentials[0].status):'—'},{label:'Scadenza',render:r=>date((r.credentials||[])[0]?.valid_until)},{label:'Stato',render:r=>statusBadge(r.status)},{label:'Azioni',render:r=>rowAction('Apri',()=>show(r))}],found),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}})));}
 const load=async()=>{root.replaceChildren(loadingState());try{const response=await api.governancePractitioners(page);current=response.payload.items;hasNext=Boolean(response.payload.links?.next);fillOpts(current);render();if(current.length&&!detail.querySelector('.gov-detail__content'))show(current[0]);}catch(e){root.replaceChildren(serviceError(e,load));}};
 [search,specialty,location,credential].forEach(el=>el.addEventListener(el===search?'input':'change',render));
 node.append(mk('div','gov-grid gov-grid--side',mk('div','gov-column',card('',filters),card('',root)),detail));queueMicrotask(load);return node;
}
export function governancePrivacy({api}){
 const node=main('Privacy','Gestisci le versioni dell’informativa privacy pubblicata ai pazienti.');node.classList.add('gov-privacy');
 const list=mk('div','gov-privacy-list',loadingState()),current=detailPanel('Informativa attuale','Seleziona una versione.');let page=1,items=[],hasNext=false,selectedPrivacyId=null;
 const search=input('search','Cerca versione…');
 function show(row){selectedPrivacyId=row.public_id;list.querySelectorAll('tbody tr').forEach(tr=>tr.classList.toggle('gov-row-selected',tr.dataset.publicId===row.public_id));current.replaceChildren(detailHeading(row.status==='PUBLISHED'?'Informativa attuale':'Dettaglio informativa','file-text'),richDetail([['file-text','Versione',h('strong',{text:row.version_code})],['calendar-days','Pubblicata',date(row.published_at)],['calendar-check','Valida dal',date(privacyValidFrom(row))],['shield-check','Stato',statusBadge(row.status)]]),btn('Visualizza testo',e=>dialog('Testo informativa',mk('div','gov-privacy-text',h('h3',{text:row.title}),h('p',{text:row.body||'Testo non disponibile'})),e.currentTarget)), ...(row.status==='DRAFT'?[btn('Pubblica questa bozza',async(e)=>{const trigger=e.currentTarget;setBusy(trigger,true);try{await api.publishPrivacyNotice(row.public_id,`"privacy-notice:${row.public_id}:${row.version}"`);load();}catch{message(current,'Impossibile pubblicare: verifica che la versione non sia cambiata.')}finally{setBusy(trigger,false)}})]:[]),info('Versioni conservate','La pubblicazione di una nuova versione non elimina quelle precedenti.'));}
 function render(){const found=items.filter(r=>localSearch(`${r.version_code} ${r.title}`,search.value));list.replaceChildren(emptyOrTable([{label:'Versione',key:'version_code'},{label:'Stato',render:r=>statusBadge(r.status)},{label:'Pubblicata',render:r=>date(r.published_at)},{label:'Valida dal',render:r=>date(privacyValidFrom(r))},{label:'Azioni',render:r=>rowAction('Apri',()=>show(r))}],found),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}})));list.querySelectorAll('tbody tr').forEach((tr,i)=>{tr.dataset.publicId=found[i]?.public_id||'';tr.classList.toggle('gov-row-selected',found[i]?.public_id===selectedPrivacyId);});}
 async function load(){list.replaceChildren(loadingState());try{const response=await api.governancePrivacyNotices(page);items=response.payload.items;hasNext=Boolean(response.payload.links?.next);render();const published=items.find(x=>x.status==='PUBLISHED');if(published)show(published);}catch(e){list.replaceChildren(serviceError(e,load));}}
 function createDraft(e){const trigger=e.currentTarget;const form=h('form',{className:'gov-create-form'},field('Codice versione',h('input',{name:'version_code',required:true,pattern:'[A-Za-z0-9._-]+',maxlength:'64'})),field('Titolo',h('input',{name:'title',required:true})),field('Testo dell’informativa',h('textarea',{name:'body',required:true,rows:'8'})));const save=h('button',{type:'submit',className:'button',text:'Crea bozza'});const content=mk('div','',form);const d=dialog('Nuova bozza informativa',content,trigger);form.append(mk('div','gov-export-actions',btn('Annulla',()=>d.close()),save));form.onsubmit=async(ev)=>{ev.preventDefault();if(!form.reportValidity())return;setBusy(save,true);try{await api.createPrivacyNotice(Object.fromEntries(new FormData(form)));d.close();page=1;await load()}catch{message(content,'Creazione non riuscita. Verifica dati e permessi.')}finally{setBusy(save,false)}};}
 node.querySelector('.page-header .cluster').append(btn('＋ Nuova versione',createDraft,'button'));
 node.append(mk('div','gov-grid gov-grid--side',card('Informative privacy',field('Ricerca',search),list),current));search.addEventListener('input',render);queueMicrotask(load);return node;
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

function careCommandError(error) {
  if (error.status === 403) return 'Operazione non autorizzata.';
  if (error.status === 404) return 'Paziente, professionista, sede o relazione non disponibile.';
  if (error.status === 409 || error.status === 412) return 'La richiesta è in conflitto con i dati attuali. Chiudi e aggiorna l’elenco.';
  if (error.status === 422) return 'Verifica identificativi, sede, periodo e codice motivo.';
  return 'Esito della richiesta non confermato. Verifica l’elenco prima di riprovare.';
}

function careCommandDialog({title, content, trigger, submitLabel, cancelFirst = false, missingFocus, submit}) {
  const feedback = mk('div', 'gov-inline-feedback');
  const reason = h('input', {name:'reason_code', required:true, maxlength:64,
    'aria-describedby':'care-reason-hint', autocomplete:'off'});
  const form = mk('form', 'gov-create-form', content, feedback, field('Codice motivo', reason),
    h('small', {id:'care-reason-hint', text:'Indica il codice amministrativo del motivo. Evita dati clinici o personali.'}));
  const save = h('button', {type:'submit', className:cancelFirst?'button button--danger':'button', text:submitLabel});
  const cancel = btn('Annulla', () => modal.close());
  form.append(mk('div', 'gov-export-actions', cancel, save));
  const modal = dialog(title, form, trigger);
  let pending = false;
  const close = modal.querySelector('.gov-dialog__close');
  modal.addEventListener('cancel', event => { if (pending) event.preventDefault(); });
  modal.addEventListener('close', () => { if (!trigger.isConnected) missingFocus(); }, {once:true});
  (cancelFirst ? cancel : form.querySelector('input')).focus();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (pending || !form.reportValidity()) return;
    const values = Object.fromEntries(new FormData(form));
    pending = true;
    close.disabled = cancel.disabled = true;
    setBusy(save, true);
    feedback.replaceChildren();
    try {
      if (await submit(values)) modal.close();
    } catch (error) {
      if (modal.open) feedback.replaceChildren(alertBox(careCommandError(error), 'danger'));
    } finally {
      pending = false;
      close.disabled = cancel.disabled = false;
      setBusy(save, false);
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
  const feedback = h('p', {role:'status'});
  let page = 1, items = [], selectedId, requestNumber = 0, hasNext = false, loading = true;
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
      detail.append(info('Sede non determinata', 'Lo storico resta consultabile. Una relazione manuale con sede non determinata non concede accesso clinico.'));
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
      govPager({page,hasNext,onPrevious:()=>load(page-1),onNext:()=>load(page+1)})));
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
      if (run !== requestNumber || !node.isConnected) return;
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
    } catch (error) {
      if (run !== requestNumber || !node.isConnected) return;
      items = [];
      root.replaceChildren(serviceError(error, () => load(targetPage, preferredId)));
    }
  }

  async function afterMutation(result, targetPage, text) {
    search.value = type.value = status.value = practitioner.value = '';
    feedback.textContent = text;
    await load(targetPage, result.public_id);
    return true;
  }

  function create(trigger) {
    const patient = h('input',{name:'patient_public_id',required:true,autocomplete:'off',
      pattern:'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}'});
    const doctor = select('practitioner_public_id', [['','Seleziona un professionista']]);
    const site = select('location_public_id', [['','Seleziona una sede']]);
    // The options are not part of the accessible name of the native selects.
    doctor.setAttribute('aria-label','Professionista');
    site.setAttribute('aria-label','Sede');
    doctor.required = site.required = true;
    const catalogs = h('div', {role:'status', text:'Caricamento di sedi e professionisti…'});
    const content = [
      field('ID pubblico del paziente', patient), catalogs, field('Professionista', doctor), field('Sede', site),
      field('Valida dal (UTC)', h('input',{type:'datetime-local',name:'valid_from',required:true})),
      field('Valida fino al (UTC)', h('input',{type:'datetime-local',name:'valid_until',required:true})),
    ];
    const {modal,save,feedback:formFeedback} = careCommandDialog({
      title:'Nuova relazione longitudinale',content,trigger,submitLabel:'Crea relazione',missingFocus:focusDetail,
      submit:async values => {
        const from = new Date(`${values.valid_from}Z`);
        const until = new Date(`${values.valid_until}Z`);
        if (until <= from || until - from > 365 * 86400000) {
          formFeedback.replaceChildren(alertBox('Indica un termine successivo all’inizio, entro 365 giorni.', 'danger'));
          modal.querySelector('[name=valid_until]').focus();
          return false;
        }
        const result = await api.createCareRelationship({...values,valid_from:from.toISOString(),valid_until:until.toISOString()});
        return afterMutation(result, 1, 'Relazione creata.');
      },
    });
    save.disabled = true;
    async function loadCatalogs() {
      catalogs.textContent = 'Caricamento di sedi e professionisti…';
      try {
        const [locations, doctors] = await Promise.all([careCatalog(api.governanceLocations),careCatalog(api.governancePractitioners)]);
        if (!modal.open) return;
        for (const row of locations.filter(item=>item.status==='ACTIVE')) site.append(h('option',{value:row.public_id,text:labelWithCode(row.name,row.code)}));
        for (const row of doctors.filter(item=>item.status==='ACTIVE' && item.staff_status==='ACTIVE')) {
          doctor.append(h('option',{value:row.public_id,text:`${row.display_name} · ${row.employee_code}`}));
        }
        save.disabled = site.options.length < 2 || doctor.options.length < 2;
        catalogs.textContent = save.disabled ? 'Sedi o professionisti attivi non disponibili.' : '';
      } catch {
        if (modal.open) catalogs.replaceChildren(alertBox('Impossibile caricare sedi e professionisti.', 'danger'), btn('Riprova',loadCatalogs));
      }
    }
    loadCatalogs();
  }

  function revoke(row, trigger) {
    careCommandDialog({
      title:'Revoca relazione',trigger,submitLabel:'Conferma revoca',cancelFirst:true,missingFocus:focusDetail,
      content:[
        h('p',{text:'La revoca termina la relazione e conserva il record nello storico.'}),
        dl([['Paziente',row.patient?.display_name],['Professionista',row.practitioner?.display_name],['Ambito',siteLabel(row)]]),
      ],
      submit:async ({reason_code})=>afterMutation(await api.revokeCareRelationship(row.public_id,reason_code,row.version),page,'Relazione revocata.'),
    });
  }

  if (canManage) node.querySelector('.page-header .cluster').append(btn('Nuova relazione',event=>create(event.currentTarget),'button'));
  for (const control of [search,type,status,practitioner]) control.addEventListener(control===search?'input':'change',render);
  node.append(feedback, mk('div','gov-grid gov-grid--side',mk('div','gov-column',
    card('',mk('div','gov-filter-panel',field('Ricerca',search),mk('div','gov-filter-grid gov-filter-grid--three',
      field('Tipo',type),field('Stato',status),field('Professionista',practitioner))),root)),detail));
  queueMicrotask(()=>load());
  return node;
}

// F43 auxiliary navigation surfaces: each uses existing read-only projections.
export function governanceOverview({api}){
 const node=main('Panoramica','Quadro sintetico delle risorse organizzative disponibili nel perimetro autorizzato.');
 node.classList.add('gov-manager-page');
 const grid=mk('div','gov-grid gov-overview-grid');node.append(grid);
 const sections=[['Sedi',()=>api.governanceLocations(1)],['Stanze',()=>api.governanceRooms(1)],['Prestazioni',()=>api.governanceServices(1)],['Professionisti',()=>api.governancePractitioners(1)]];
 for(const [title,load] of sections){const value=card(title,loadingState());grid.append(value);load().then(r=>{if(!value.isConnected)return;const count=r.payload?.total;value.replaceChildren(h('h2',{text:title}),h('strong',{className:'gov-overview-count',text:Number.isFinite(count)?String(count):'—'}),notice('Elementi presenti nel perimetro consentito.'));}).catch(e=>value.replaceChildren(h('h2',{text:title}),serviceError(e)));}
 node.append(info('Governance organizzativa','La panoramica non include dati clinici. Per operazioni di gestione usa soltanto le funzionalità esplicitamente autorizzate dal server.'));return node;
}
export function governanceLocationsRooms(ctx){
 const node=governanceOrganization(ctx);node.querySelector('.page-header h1').textContent='Sedi e stanze';node.querySelector('.page-intro').textContent='Consulta sedi operative, locali e relative destinazioni d’uso.';node.querySelector('.gov-organization-hero')?.remove();return node;
}
export function governanceStaff({api}){
 const node=main('Staff','Consulta il personale del poliambulatorio nel perimetro autorizzato.');const search=input('search','Cerca nome o codice…');const root=mk('div','gov-staff-list',loadingState());let page=1,items=[],hasNext=false;
 function render(){const filtered=items.filter(r=>localSearch(`${r.first_name} ${r.last_name} ${r.employee_code}`,search.value));root.replaceChildren(emptyOrTable([{label:'Nome',render:r=>`${r.first_name} ${r.last_name}`},{label:'Codice',key:'employee_code'},{label:'Stato',render:r=>statusBadge(r.status)}],filtered),mk('div','gov-list-footer',notice('Ricerca sulla pagina corrente.'),govPager({page,hasNext,onPrevious:()=>{page--;load()},onNext:()=>{page++;load()}})));}
 async function load(){root.replaceChildren(loadingState());try{const result=await api.listStaff(page,25);items=result.payload.items;hasNext=Boolean(result.payload.links?.next);render();}catch(e){root.replaceChildren(serviceError(e,load));}}
 search.addEventListener('input',render);node.append(card('Personale',field('Ricerca',search),root));queueMicrotask(load);return node;
}
