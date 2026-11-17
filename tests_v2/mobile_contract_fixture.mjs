/** Existing mobile flows, controlled data only. No backend mutations. */
export async function mountMobile(role, {emptyAgenda=false}={}) {
 const shells=await import('/js/shells.mjs');const {h}=await import('/js/components.mjs');
 const session={principal:{display_name:'Gaia QA',email:'gaia@demo.example.com'},active_role:{role_code:role,role_display_name:role==='DOCTOR'?'Medico':role==='RECEPTION'?'Reception':'Paziente'},organization:{name:'Organizzazione demo'},location:{name:'Sede demo'}};
 const store={hasCapability:()=>true};const empty=()=>({payload:{items:[],links:{},total:0}});const common={listNotifications:async()=>empty()};let content,path;
 if(role==='PATIENT') {
  const {patientHome}=await import('/js/patient-pages.mjs');path='/app/patient/home';content=patientHome({store,portal:{loadProfile:async()=>({first_name:'Gaia',last_name:'QA',date_of_birth:'1984-03-12',email:'gaia@demo.example.com'})},scheduling:{listAll:async()=>[]},api:{...common,listReports:async()=>empty()}});
 } else if(role==='RECEPTION') {
  const {receptionAgenda}=await import('/js/workflow-pages.mjs');path='/app/reception/agenda';const wrap=items=>({payload:{items,links:{},total:items.length}});content=receptionAgenda({session,store,reception:{todayAgenda:async day=>emptyAgenda?[]:[{public_id:'a1',location_public_id:'loc1',practitioner_public_id:'pr1',service_public_id:'svc1',patient:{first_name:'Alba',last_name:'QA',date_of_birth:'1984-03-12'},service_name:'Visita demo',room_name:'Stanza demo',status:'BOOKED',version:1,service_code:'QA_VISIT',price_amount:'75.00',price_currency:'EUR',late:null,ends_at:day+'T09:30:00+01:00',starts_at:day+'T09:00:00+01:00'}]},api:{...common,listServices:async()=>wrap([{public_id:'svc1',name:'Visita demo'}]),listLocations:async()=>wrap([{public_id:'loc1',name:'Sede demo'}]),listPractitioners:async()=>wrap([{public_id:'pr1',first_name:'Medico',last_name:'Demo'}])}});
 } else {
  const {doctorEncounterPage}=await import('/js/doctor-pages.mjs');path='/app/doctor/encounters/e1';const encounter={public_id:'e1',status:'IN_PROGRESS',patient:{public_id:'p1',display_name:'Gaia QA',date_of_birth:'1984-03-12'},appointment:{service_name:'Visita demo',starts_at:'2026-11-08T10:00:00Z'},location:{name:'Sede demo'}};
  content=doctorEncounterPage({id:'e1',api:{...common,getEncounter:async()=>({payload:{data:encounter},headers:new Headers({'ETag':'"e1"'})}),getDossier:async()=>({observations:[],allergies:[],problems:[],medications:[]}),listReports:async()=>empty(),listNurseOptions:async()=>empty(),listNurseAssignments:async()=>empty()}});
 }
 const args={session,store,api:common,path,content,logout:()=>{}};document.querySelector('#app').replaceChildren(role==='PATIENT'?shells.patientShell(args):shells.staffShell(args));await document.fonts.ready;
}
